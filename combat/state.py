"""Everything one fight in progress needs to know about itself.

Split out from the loop so decision-making (combat/policy.py) can read the
same state the loop writes without the two importing each other.

Holds the Fear pool, the running counters the report is built from, and the
small amount of memory targeting needs - who hit whom last.
"""

from collections.abc import Callable
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.common import Side
from combat.rest import Rest
from combat.session import Session
from content.attack_targets import AttackObject
from content.conditions import HIDDEN, UNNERVED, UNSEEN, Condition, ConditionKey
from content.names import canonical
from content.registry import (
    ArmorSlotPolicy, Interception, apply_adversary_on_spotlight,
    extra_spotlight_cost, refuses_condition,
)

# Per the SRD the GM can hold up to 12 Fear at once. Fear generated past the
# cap is simply lost, which matters for balance: a party that rolls badly for
# a long stretch doesn't bank an unlimited GM turn later on.
MAX_FEAR = 12


@dataclass(frozen=True)
class _SpotlightHazard:
    pending: frozenset[int]
    on_entry: Callable
    ends_on_roll: Callable


@dataclass
class FightState:
    """One fight, mid-flight: both sides, the Fear pool, and the tally so far."""

    encounter_name: str
    party: list[PlayerCharacter]
    adversaries: list[Adversary]

    spotlight: Side = Side.PCS
    fear: int = 0

    pc_actions: int = 0
    unaffordable_pc_spotlights: int = 0
    adversary_activations: int = 0
    gm_turns: int = 0
    fear_gained: int = 0
    fear_spent: int = 0

    # PCs who have already acted in the current pass. The spotlight stays with
    # the party on a success with Hope, so something has to stop one lucky PC
    # acting forever: everyone goes once before anyone goes twice. Tracked by
    # id() because PlayerCharacter is a mutable dataclass and so unhashable.
    acted_this_pass: set[int] = field(default_factory=set)
    temporary_allies: set[int] = field(default_factory=set)

    # Targeting memory: an adversary hits back at whoever hit it, so it needs
    # to remember who that was. Keyed by id() for the same reason.
    last_attacker_of: dict[int, PlayerCharacter] = field(default_factory=dict)
    last_pc_to_attack: PlayerCharacter | None = None

    _attack_interception: tuple[Adversary, Interception] | None = field(
        default=None, init=False, repr=False, compare=False,
    )

    @contextmanager
    def track_attack_interception(self):
        """Scope an unclaimed interception to the current action selection."""
        previous = self._attack_interception
        self._attack_interception = None
        try:
            yield
        finally:
            self._attack_interception = previous

    def record_attack_interception(self, attacker: Adversary, interception: Interception):
        self._attack_interception = attacker, interception

    def discard_attack_interception(self, attacker: Adversary) -> None:
        """A sweep replaces the chosen single-target attack, not its targets."""
        if self._attack_interception is not None and self._attack_interception[0] is attacker:
            self._attack_interception = None

    def take_intercepted_attack_armor(self, attacker, target) -> ArmorSlotPolicy | None:
        """Claim at the start of the single-target attack, even if it misses."""
        if self._attack_interception is None:
            return None
        intercepted_attacker, interception = self._attack_interception
        if attacker is intercepted_attacker and target is interception.shielder:
            self._attack_interception = None
            return interception.armor_for_hit
        return None

    # What the party got before this fight, and what they've burned since.
    # Keyed by (id(holder), ability name) because PlayerCharacter is unhashable.
    rest: Rest = Rest.LONG
    spent_per_rest: set[tuple[int, str]] = field(default_factory=set)

    # And where in the session this fight sits, which is a coarser limit than any
    # rest - see `combat/session.py`. Kept in its own set rather than sharing
    # `spent_per_rest`, because the two answer different questions and a name
    # could honestly appear in both: nothing stops a stat block carrying a
    # once-per-rest and a once-per-session ability under one feature name.
    session: Session = Session.FRESH
    spent_per_session: set[tuple[int, str]] = field(default_factory=set)

    # Tokens content places on itself during a fight - Know the Tide's, and the
    # several domain cards built the same way. Generic rather than per-feature,
    # keyed by (id(holder), name) like the per-rest uses above.
    tokens: dict[tuple[int, str], int] = field(default_factory=dict)

    # **Pools** - tokens that belong to no single combatant, keyed by name alone.
    # SRD 2.0 p. 94 defines one as "a collection of tokens shared by multiple
    # adversaries", which the GM "collects in a separate location" rather than on
    # any stat block, and the Mechanorb's *Adaptive Tactics* is the first.
    #
    # Kept beside `tokens` rather than folded into it. Overloading that map by
    # allowing None in the holder slot was the alternative and was not taken: the
    # two answer different questions, and a signature that accepted either would
    # not say which kind a caller meant. Nothing that reads `tokens` changes.
    #
    # The consequence that makes it worth having: a pool outlives the combatant
    # that filled it. Every Mechanorb reads the same bonus, and one of them dying
    # does not take the tokens with it - only the printed clear does.
    pools: dict[str, int] = field(default_factory=dict)

    # Temporary conditions on either side, keyed the same way. Separate from
    # tokens because a condition is a record rather than a count - it carries the
    # predicate that says when it's over.
    conditions: dict[tuple[int, ConditionKey], Condition] = field(default_factory=dict)
    _spotlight_hazards: list[_SpotlightHazard] = field(default_factory=list)
    paid_activations_this_turn: int = 0
    paid_activations_closed: bool = False
    attack_objects: list[AttackObject] = field(default_factory=list)

    @property
    def intact_attack_objects(self) -> list[AttackObject]:
        return [target for target in self.attack_objects if target.intact]

    def attack_targeting_is_blocked(self, pc: PlayerCharacter) -> bool:
        """Shelter is physical cover and lasts exactly as long as its object."""
        return any(
            occupant is pc
            for target in self.intact_attack_objects
            for occupant in target.occupants
        )

    # Extra spotlights content handed out during the current GM turn, by id().
    # Cleared at the start of each one - "take the spotlight again" means this
    # turn, not a credit carried forward.
    granted: dict[int, int] = field(default_factory=dict)
    immediate_activation: Adversary | None = None

    # Extra spotlights that cost the GM **nothing** - no Fear, and not counted
    # against the turn's cap. Kept apart from `granted` rather than merged with a
    # flag, because the loop has to ask two different questions of them: whether
    # this adversary may act again, and whether acting is free. Cleared with
    # `granted` at the start of each GM turn.
    #
    # `free_granted` is what content handed out; `free_used` is how much of it the
    # loop has spent. Two counters rather than one that decrements, so
    # `_next_adversary` can still see the whole allowance when it works out who
    # is eligible.
    free_granted: dict[int, list[float]] = field(default_factory=dict)
    queued_free_activations: list[Adversary] = field(default_factory=list)
    active_attack_multiplier: float = 1
    free_used: dict[int, int] = field(default_factory=dict)

    # Whoever is acting on a free spotlight *right now*, or None. Set by the GM
    # turn around the activation it is resolving, so content can ask whether this
    # particular attack is happening on a spotlight somebody else paid for. The
    # Young Dryad's `Voice of the Forest` needs it: the allies it rallies deal
    # half damage "while spotlighted this way", and nothing else can tell that
    # activation apart from the ally's own.
    acting_free: Adversary | None = None

    # Whoever is taking a spotlight *right now*, free or paid, or None. Set by
    # the GM turn around every activation, so it is None for the whole of a PC's
    # spotlight and between activations.
    #
    # It exists because damage arrives at a PC with no idea who threw it -
    # `take_damage` carries an amount and a type and nothing else - and content
    # that responds to being hit sometimes has to know. Arcana's Counterspell
    # rolls against the attacker's own Difficulty, and there is no other way to
    # reach it: threading an attacker through `take_damage` would change that
    # signature on both sides of the table and in every stand-in that implements
    # the Target protocol.
    #
    # None is an answer, not a gap. Damage arriving while nothing is spotlighted
    # is the party's own - On Fire burning whoever is carrying it - and content
    # asking about an adversary should decline rather than guess at one.
    spotlighted: Adversary | None = None

    # Spotlights content has *used up* on somebody other than whoever is acting,
    # during the current GM turn. The mirror of `granted`, cleared with it. A
    # Minion's Group Attack spotlights the whole swarm in one activation, and the
    # rest of the swarm must not then act again in the same turn.
    consumed: dict[int, int] = field(default_factory=dict)

    # Adversaries taken off the field by `remove` rather than defeated. Not a
    # graveyard and not read by the loop: an adversary in here is as absent as it
    # was before, out of `living_adversaries` and out of `defeated_adversaries`.
    # It exists so content that took something off the field can find it again -
    # the Codex spell *Banish* prints a way back, and something has to be holding
    # the object when that way back is rolled. The Green Ooze's *Split* leaves its
    # original here too and nothing ever looks for it, which is correct.
    removed: list[Adversary] = field(default_factory=list)

    logging: bool = False
    log: list[str] = field(default_factory=list)

    def checkpoint_move(self):
        """Return a one-use restore operation for an ordinary PC move.

        Copy mutable state together, but retain combatant and object identity:
        ledgers are keyed by identity, and condition callbacks can close over
        their holders. Dice draws and narration aren't combat state.
        """
        rosters = {
            "party": self.party,
            "adversaries": self.adversaries,
            "removed": self.removed,
            "attack_objects": self.attack_objects,
        }
        entities = {id(entity): entity for roster in rosters.values() for entity in roster}
        memo = {id(self): self, **entities}
        saved_fight = deepcopy(
            {name: value for name, value in vars(self).items() if name != "log"}, memo,
        )
        saved_entities = [(entity, deepcopy(vars(entity), memo)) for entity in entities.values()]

        def restore():
            for entity, state in saved_entities:
                vars(entity).clear()
                vars(entity).update(state)
            for name, roster in rosters.items():
                roster[:] = saved_fight[name]
                saved_fight[name] = roster
            vars(self).update(saved_fight)

        return restore

    @property
    def conscious_party(self) -> list[PlayerCharacter]:
        """PCs who can still act and still be targeted."""
        return [pc for pc in self.party if pc.is_conscious]

    @property
    def living_adversaries(self) -> list[Adversary]:
        return [adversary for adversary in self.adversaries if not adversary.is_defeated]

    @property
    def defeated_adversaries(self) -> list[Adversary]:
        """Adversaries that have fallen but are still on the field.

        The bodies. Nothing in the loop reads this - a defeated adversary is out
        of `living_adversaries` and that is all the loop needs - but content can
        ask, and one does: the Patchwork Zombie Hulk's `Another for the Pile`
        eats a corpse to clear an HP and a Stress, and the user's ruling is that
        a defeated adversary is what a corpse means here.

        An adversary taken off the field by `remove` rather than defeated - the
        Green Ooze splitting - leaves no body, which is right: it did not die.
        """
        return [adversary for adversary in self.adversaries if adversary.is_defeated]

    @property
    def removed_adversaries(self) -> list[Adversary]:
        """Adversaries off the field but not defeated, in the order they left.

        The counterpart of `defeated_adversaries`, and read for the same kind of
        reason: nothing in the loop needs it, and content does. Codex's *Banish*
        looks here for the adversary it sent away, by the `id()` it recorded when
        the spell landed.
        """
        return list(self.removed)

    @property
    def party_is_down(self) -> bool:
        return not self.conscious_party

    @property
    def party_is_defeated(self) -> bool:
        return not any(
            not any(condition.prevents_contesting_fight for condition in self.conditions_on(pc))
            for pc in self.conscious_party
        )

    @property
    def adversaries_are_cleared(self) -> bool:
        return not self.living_adversaries

    @property
    def max_activations_per_gm_turn(self) -> int:
        """How many activations the GM gets in one turn.

        Activations, not distinct adversaries: `Relentless (X)` lets one
        adversary take several, and they all count against this.

        Party size + 1. The SRD lets the GM spend Fear to spotlight as many
        adversaries as they can afford; that's fine at a table where a GM is
        reading the room, but a simulator with a greedy Fear policy would just
        empty the pool into the first turn. Capping it keeps a GM turn to
        roughly "everyone gets answered, plus a bit of pressure". A knob worth
        sweeping later.
        """
        return len(self.party) + 1

    def gain_fear(self) -> int:
        """Gain one Fear and return the amount gained (zero at the cap)."""
        if not self.can_gain_fear():
            return 0
        self.fear += 1
        self.fear_gained += 1
        return 1

    def can_gain_fear(self) -> bool:
        return self.fear < MAX_FEAR

    def spend_fear(self, amount: int = 1) -> bool:
        """Spend Fear if there's enough; return whether it went through."""
        if self.fear < amount:
            return False
        self.fear -= amount
        self.fear_spent += amount
        return True

    def can_use_once_per_rest(self, holder, ability: str, long: bool = False) -> bool:
        """Whether `holder` still has their per-rest use of `ability`.

        `long` marks an ability limited to once per *long* rest - a short rest
        doesn't give it back. Content asks this rather than assuming a fresh
        slate, because an encounter can be set up as following straight on from
        another with no rest at all.
        """
        refreshed = self.rest.refreshes_long if long else self.rest.refreshes_short
        if not refreshed:
            return False
        return (id(holder), ability) not in self.spent_per_rest

    def use_once_per_rest(self, holder, ability: str, long: bool = False) -> bool:
        """Spend `holder`'s per-rest use of `ability`; return whether it was there."""
        if not self.can_use_once_per_rest(holder, ability, long):
            return False
        self.spent_per_rest.add((id(holder), ability))
        return True

    def spent_once_per_rest(self, holder=None) -> list[tuple[int, str]]:
        """Which per-rest uses have been spent, optionally narrowed to one holder.

        Content generally asks whether *its own* use is still there, which
        `can_use_once_per_rest` answers. This is for content that asks the
        opposite question about somebody else: Splendor's *Invigoration* gives a
        spent use back and has to find one first, without knowing what any of them
        are.
        """
        if holder is None:
            return list(self.spent_per_rest)
        return [entry for entry in self.spent_per_rest if entry[0] == id(holder)]

    def refresh_once_per_rest(self, holder, ability: str) -> bool:
        """Give `holder` their per-rest use of `ability` back; return whether it was spent.

        The exact inverse of `use_once_per_rest`, and the only way a spent use ever
        comes back inside a fight. Splendor's *Invigoration* is the one thing that
        does it - "the feature can be used again" - and nothing else should, since
        a per-rest limit is most of what prices the cards that carry one.
        """
        entry = (id(holder), ability)
        if entry not in self.spent_per_rest:
            return False
        self.spent_per_rest.discard(entry)
        return True

    def can_use_once_per_session(self, holder, ability: str) -> bool:
        """Whether `holder` still has their once-per-session use of `ability`.

        The session's answer to `can_use_once_per_rest`, and deliberately not a
        third flag on it: a session is a coarser limit than either rest, so an
        ability limited to one a session is available in strictly fewer fights
        than one limited to a long rest. The Bard's *Rally* is the first.

        A continued session assumes the use was already spent, exactly as
        `Rest.NONE` assumes every per-rest ability was.
        """
        if not self.session.refreshes:
            return False
        return (id(holder), ability) not in self.spent_per_session

    def use_once_per_session(self, holder, ability: str) -> bool:
        """Spend `holder`'s once-per-session use of `ability`; return whether it was there."""
        if not self.can_use_once_per_session(holder, ability):
            return False
        self.spent_per_session.add((id(holder), ability))
        return True

    def grant_activation(self, holder) -> None:
        """Grant `holder` one extra spotlight under the usual Fear cost and cap.

        The Construct's Overload ("the Construct can then take the spotlight
        again") grants one mid-turn, which a feature registered on
        `activation_limit` can't express - that answers before the turn starts.
        """
        self.granted[id(holder)] = self.granted_activations(holder) + 1

    def grant_immediate_activation(self, holder: Adversary) -> None:
        """Offer one paid follow-up before the GM next chooses an adversary."""
        self.immediate_activation = holder

    def take_immediate_activation(self) -> Adversary | None:
        holder, self.immediate_activation = self.immediate_activation, None
        if (
            holder is not None and any(actor is holder for actor in self.living_adversaries)
            and self.regular_activation_room
            and self.fear >= self.regular_activation_cost(holder, follow_up=True)
        ):
            self.grant_activation(holder)
            return holder
        return None

    @property
    def regular_activation_room(self) -> bool:
        return (
            not self.paid_activations_closed
            and self.paid_activations_this_turn < self.max_activations_per_gm_turn
        )

    def regular_activation_cost(self, holder, *, follow_up=False) -> int:
        return int(follow_up or self.paid_activations_this_turn > 0) + extra_spotlight_cost(holder, self)

    def can_buy_another_activation(self, holder) -> bool:
        return self.regular_activation_room and self.fear >= self.regular_activation_cost(holder)

    def add_spotlight_hazard(self, targets, on_entry: Callable, *, ends_on_roll: Callable) -> None:
        """A sampled zone that catches each entrant once on their spotlight."""
        self._spotlight_hazards.append(_SpotlightHazard(
            frozenset(map(id, targets)), on_entry, ends_on_roll,
        ))

    def enter_spotlight_hazards(self, holder) -> None:
        if not self._spotlight_hazards:
            return
        key = id(holder)
        reached = [zone for zone in self._spotlight_hazards if key in zone.pending]
        self._spotlight_hazards = [
            replace(zone, pending=pending) if key in zone.pending else zone
            for zone in self._spotlight_hazards if (pending := zone.pending - {key})
        ]
        for zone in reached:
            down = not holder.is_conscious if isinstance(holder, PlayerCharacter) else holder.is_defeated
            if down:
                break
            zone.on_entry(holder, self)

    def observe_spotlight_hazard_roll(self, roll) -> None:
        if self._spotlight_hazards:
            self._spotlight_hazards = [
                zone for zone in self._spotlight_hazards if not zone.ends_on_roll(roll)
            ]

    def grant_free_activation(self, holder, *, attack_multiplier: float = 1) -> None:
        """Grant `holder` one extra spotlight that bypasses Fear and the GM turn cap."""
        self.free_granted.setdefault(id(holder), []).append(attack_multiplier)

    def queue_free_activation(self, holder) -> None:
        """Take a free activation after the current action, on either side's Spotlight."""
        self.queued_free_activations.append(holder)

    def granted_activations(self, holder) -> int:
        return self.granted.get(id(holder), 0)

    def free_activations(self, holder) -> int:
        """How many free spotlights `holder` was handed this GM turn, spent or not."""
        return len(self.free_granted.get(id(holder), ()))

    def spotlight_attack_multiplier(self, holder) -> float:
        return self.active_attack_multiplier if self.spotlighted is holder else 1

    @contextmanager
    def spotlighting_adversary(self, holder, *, free_multiplier: float | None = None):
        self.acting_free = holder if free_multiplier is not None else None
        self.spotlighted = holder
        self.active_attack_multiplier = 1 if free_multiplier is None else free_multiplier
        try:
            yield
        finally:
            self.acting_free = None
            self.spotlighted = None
            self.active_attack_multiplier = 1

    def has_free_activation(self, holder) -> bool:
        """Whether `holder` still has a free spotlight left to take."""
        return self.free_used.get(id(holder), 0) < self.free_activations(holder)

    def take_free_activation(self, holder) -> float | None:
        """Spend one free spotlight and return its attack multiplier, if any.

        The GM takes a free spotlight before a paid one whenever both are
        available, which is what anybody would do - the paid one is still there
        afterwards if the turn has room for it.
        """
        if not self.has_free_activation(holder):
            return None
        index = self.free_used.get(id(holder), 0)
        self.free_used[id(holder)] = index + 1
        return self.free_granted[id(holder)][index]

    def acting_freely(self, combatant) -> bool:
        """Whether `combatant` is taking a free spotlight at this very moment.

        False everywhere except inside the activation itself, which is what makes
        it the right question for content scoped to "while spotlighted this way".
        Asked rather than inferred from `free_used`, which would still read as
        spent for the rest of the GM turn.
        """
        return self.acting_free is combatant

    def consume_activation(self, holder) -> None:
        """Use up one of `holder`'s spotlights without them choosing to act.

        The mirror of `grant_activation`, and the piece that lets one feature
        move several combatants. The SRD's Group Attack "spotlights all Giant
        Rats within Close range" and resolves them as one shared attack: that is
        a single activation as far as the GM turn's budget goes, but every Rat
        in it has now been spotlighted and must not come round again this turn.

        Deliberately separate from the loop's own tally of who has acted. That
        tally is about who the loop *chose*; this is about spotlights content
        spent on its own account, and keeping them apart means the loop never has
        to know which feature did it.
        """
        self.consumed[id(holder)] = self.consumed.get(id(holder), 0) + 1
        self.enter_spotlight_hazards(holder)
        if not holder.is_defeated:
            apply_adversary_on_spotlight(holder, self, shared=True)

    def consumed_activations(self, holder) -> int:
        return self.consumed.get(id(holder), 0)

    def summon(self, adversary: Adversary) -> None:
        """Add an adversary to the fight already under way.

        The Jagged Knife Lieutenant's *More Where That Came From* is the first
        thing that does this, and it is a bigger change than it looks: until now
        the field an encounter spawned was the field the fight ended with, and
        several places assume only that it can shrink.

        What follows from adding one here rather than anywhere else: it is a
        living adversary immediately, so it can be targeted and can be
        spotlighted this same GM turn (the loop re-reads `living_adversaries`
        each time it picks). It has no activations spent, so it goes before
        anything that has already acted. And it counts toward victory - the
        party has to clear it like anything else.

        The caller passes a **spawned** combatant, not a catalogue definition, so
        summoning twice never shares one HP track.

        An adversary that had been `remove`d is taken back off that list as it
        returns, so nothing is both on the field and off it. That is the Codex
        spell *Banish* coming back: it is the same object, with the HP and Stress
        it left with, which is what the page describes.
        """
        self.adversaries.append(adversary)
        self.removed = [gone for gone in self.removed if gone is not adversary]

    def summon_ally(self, combatant: PlayerCharacter) -> None:
        """Add a temporary combatant to the **party** already under way.

        The party-side mirror of `summon`, and the Book of Exota's *Create
        Construct* is the first thing that needs it: the user's ruling is that
        the construct "becomes a temporary party member with 1 HP" - so it can be
        swung at, it draws attacks away from the PCs, and it falls apart to any
        damage that reaches it, which is what the card says happens.

        **Rebinds `party` rather than appending to it**, and that is the whole
        trick. `combat/fight.py` holds the list the encounter spawned and hands
        that same list to the `FightResult`, so an append would put the construct
        into every per-member statistic the report prints - unmarked HP, near
        death, Hope - as though it were one of the party. Rebinding means the
        fight sees it and the report does not.

        Two consequences that follow from it being a party member, both real and
        both intended by the ruling. It counts toward `party_is_down`, so a fight
        is not lost while the construct still stands; and
        `max_activations_per_gm_turn` is party size + 1, so summoning one also
        buys the GM an extra activation each turn. See SIMULATION-RULES.md.
        """
        self.party = [*self.party, combatant]
        self.temporary_allies.add(id(combatant))

    def remove(self, adversary: Adversary) -> None:
        """Take an adversary out of the fight **without** defeating it.

        The mirror of `summon`, and the Green Ooze's *Split* is why it exists:
        the Ooze becomes two Tiny Green Oozes, so it leaves the field at a moment
        when the party is worse off than before, not better.

        Marking its HP would have done the same job to the loop - everything asks
        `is_defeated` - and told a lie to the reader. A play-by-play saying "the
        Green Ooze is defeated" as the field doubles reads as a win, and any
        future statistic counting adversaries defeated would have counted it.

        Nothing else changes. The removed adversary is not in `living_adversaries`
        so it can't be targeted or spotlighted, and it no longer counts toward
        victory - which is right, since it isn't there. Stale entries it leaves in
        the targeting memory and the token tables are harmless: both are keyed by
        `id()` and nothing looks up a combatant that isn't on the field.

        Its **conditions are not** harmless, which is why they are released here -
        see `release_conditions_from`. A hold whose only printed way out is
        something happening to this adversary can never end once it has left.

        **What left is kept**, in `removed`, which is not a graveyard: it is how
        content that took something off the field can find it again. The Codex
        spell *Banish* is why - it removes an adversary and the page prints a way
        back, so something has to still be holding the object when the way back is
        rolled. Nothing in the loop reads the list, so an adversary in it is as
        absent as it was before; and holding the object alive also closes the
        `id()`-reuse hazard above for exactly the case that cares, since a live
        object's id can never be handed to something else.
        """
        self.release_conditions_from(adversary)
        self.adversaries = [
            standing for standing in self.adversaries if standing is not adversary
        ]
        # Identity, not equality: `Adversary` is a plain dataclass, so two spawned
        # copies of one stat block compare equal and `in` would drop the second.
        if not any(gone is adversary for gone in self.removed):
            self.removed.append(adversary)

    # --- Conditions ----------------------------------------------------------

    def apply_condition(self, holder, condition: Condition) -> None:
        """Put `condition` on `holder`, replacing the same application.

        Replacing rather than stacking: nothing in the SRD makes being Vulnerable
        twice worse than once. Most applications refresh by name; ones with
        different explicit keys expire on their own terms.

        **Content the holder carries can refuse it outright** - the Valor card
        Bold Presence shrugs one off per rest - so this is the moment "when you
        would gain a condition" happens, and the only place it can be asked.
        Asked generically; nothing here knows what any such content is.

        A refresh is *not* gaining a condition, so a holder who already carries
        one of that name is never offered the refusal. Otherwise a once-per-rest
        dodge would be spent on a Vulnerable the PC already had.
        """
        if not self.has_condition(holder, condition.name) and refuses_condition(
            holder, condition, self
        ):
            self.note(f"{holder.name} shrugs off {condition.name}")
            return
        # A replacement goes through `_clear_condition_key` rather than overwriting the
        # entry, so a condition that changed a number gets to put it back before
        # the new one changes it again - see `Condition.on_end`. Nothing without an
        # `on_end` behaves any differently, which is every condition but one.
        self._clear_condition_key(holder, condition.key)
        self.conditions[(id(holder), condition.key)] = condition
        if isinstance(holder, PlayerCharacter):
            holder.set_damage_condition(condition.key, condition)

    def has_condition(self, holder, name: str) -> bool:
        return self.condition_on(holder, name) is not None

    def end_granted_conditions(self, source, name: str) -> None:
        for holder in (*self.party, *self.adversaries, *self.removed):
            for condition in self.conditions_on(holder):
                if condition.source is source and condition.name == name:
                    self._clear_condition_key(holder, condition.key)

    def condition_on(self, holder, name: str) -> Condition | None:
        """The condition record itself, for content that needs more than its name.

        `has_condition` answers the usual question. This one exists because a
        condition knows **who applied it**, and some content asks: the Jagged
        Knife Kneebreaker's `I've Got 'Em` doubles damage against creatures
        *it* has Restrained, not against anyone who happens to be held.
        """
        return self.conditions.get((id(holder), name)) or next(
            (condition for condition in self.conditions_on(holder) if condition.name == name), None,
        )

    def clear_condition(self, holder, name: ConditionKey) -> None:
        """Take a condition off, letting it undo anything it did on the way.

        Clearing by name removes every application of that condition. Expiration
        and source exit instead remove a single application by its key.

        Most conditions have no `on_end` and nothing changes for them. It exists
        for a condition whose effect is a *number it moved* rather than a state
        other code reads back: the Bard's *Make a Scene* takes 2 off an adversary's
        Difficulty, recorded on the stat block itself so every reader of Difficulty
        sees it, and something has to put it back when the GM shakes the condition
        off. Nothing here knows what any of that is.
        """
        if isinstance(name, str):
            for condition in self.conditions_on(holder):
                if condition.name == name:
                    self._clear_condition_key(holder, condition.key)
        else:
            self._clear_condition_key(holder, name)

    def _clear_condition_key(self, holder, key) -> None:
        ending = self.conditions.pop((id(holder), key), None)
        if ending is not None and isinstance(holder, PlayerCharacter):
            holder.set_damage_condition(key, None)
        if ending is not None and ending.on_end is not None:
            ending.on_end(holder, self)

    def conditions_on(self, holder) -> list[Condition]:
        """Every condition sitting on `holder` right now, in no meaningful order.

        `has_condition` and `condition_on` both ask about a condition somebody
        already has in mind. This one exists for content that doesn't: Splendor's
        *Restoration* spends a token to clear a condition without naming which,
        and the SRD prints several more that lift "a condition" generically.

        The order is the insertion order of a dict keyed by `(id, name)`, which
        carries no meaning at all - so a caller choosing between several must
        choose at random rather than taking the first.
        """
        return [
            condition
            for (holder_id, _), condition in self.conditions.items()
            if holder_id == id(holder)
        ]

    def release_conditions_from(self, source) -> list[str]:
        """End the conditions `source` applied that **only `source`** could end.

        Called whenever an adversary leaves the fight, by either route: defeated,
        or removed outright by something like the Green Ooze's *Split*.

        The discriminator is a condition with a `source` and **no way to end
        on its own**. Such a condition is written to be lifted by something happening to
        whoever applied it - Envelop ends when the Ooze takes Severe damage, Grab
        and Drag when the Defender does - and once that adversary is off the
        field it can never take any damage again. Without this the condition
        would sit on the PC for the rest of the fight with no way out, which is
        harsher than anything the SRD prints.

        **A condition that can end on its own is left alone**, and that is the
        important half. The Minor Chaos Elemental's Sickening Flux makes a PC
        Vulnerable "until their next rest or they clear a HP" - it names its own
        exit, so killing the Elemental must not cure it. Same for the holds that
        offer an escape roll: a PC Restrained by a dead Bear can still roll out,
        and nothing is stranded.

        Returns the names lifted, so a caller can report them.
        """
        released: list[str] = []
        for holder in [*self.party, *self.adversaries]:
            for (holder_id, key), condition in list(self.conditions.items()):
                if holder_id != id(holder):
                    continue
                if (
                    condition.source is not source or not condition.release_on_source_exit
                    or condition.end is not None
                    or condition.hp_cleared_at_application is not None
                    or condition.next_action_roll_disadvantage
                ):
                    continue
                self._clear_condition_key(holder, key)
                if self.has_condition(holder, condition.name):
                    self.note(f"{holder.name}'s {condition.name} from {source.name} ends")
                else:
                    self.note(f"{holder.name} is no longer {condition.name} - {source.name} is gone")
                released.append(condition.name)
        return released

    def expire_conditions(self, holder, moment: str, *, narrate: bool = False) -> list[str]:
        """Offer every condition on `holder` the chance to end; return those that did.

        The loop announces a moment - a combatant acting, a GM turn coming round -
        and each condition decides for itself whether that is its cue. Nothing
        here knows what any condition is or how long it should last.

        With `narrate=True`, add the standard expiry notes after all expiry
        predicates and removal callbacks have run.

        A condition with no `end` never ends, which is how "until the scene ends"
        is expressed.
        """
        ended = []
        for (holder_id, key), condition in list(self.conditions.items()):
            if holder_id != id(holder):
                continue
            if condition.ended_by_healing(holder) or (
                condition.end is not None and condition.end(holder, self, moment)
            ):
                self._clear_condition_key(holder, key)
                ended.append(condition.name)
        if narrate:
            for name in dict.fromkeys(ended):
                if not self.has_condition(holder, name):
                    self.note(f"{holder.name} is no longer {name}")
        return ended

    def apply_condition_effects(self, holder, moment: str) -> None:
        """Let every condition on `holder` do whatever it does at `moment`.

        The twin of `expire_conditions`, and announced the same way: the loop
        says what is happening and each condition decides whether that is its
        cue. Most have no `effect` at all, because their effect is already asked
        for somewhere else - Vulnerable is read where Advantage is worked out.

        The Giant Scorpion's Poison is the case this exists for: "roll a d6
        before you make an action roll; on 4 or lower, mark a Stress" is a cost
        nothing else in the simulator was already asking about.
        """
        for (holder_id, _), condition in list(self.conditions.items()):
            if holder_id != id(holder) or condition.effect is None:
                continue
            condition.effect(holder, self, moment)

    def disadvantaged_on(self, holder, trait: str) -> bool:
        """Whether a condition on `holder` hobbles rolls made with `trait`.

        The counterpart to `is_vulnerable`, for conditions that reach a roll
        rather than the rolls made against one. The Archer Guard's Hobbling Shot
        is the first: "disadvantage on Agility Rolls until they clear at least
        1 HP".

        Matched canonically, like every other name in the project - a condition
        written with "Agility" and a sheet keyed "agility" are the same trait,
        and a lookup that missed on capitalisation would leave the condition
        sitting on the PC doing nothing at all.
        """
        wanted = canonical(trait)
        return any(
            holder_id == id(holder)
            and not condition.ended_by_healing(holder)
            and any(canonical(hobbled) == wanted for hobbled in condition.disadvantage_on)
            for (holder_id, _), condition in self.conditions.items()
        )

    def disadvantaged_on_actions(self, holder) -> bool:
        return any(condition.next_action_roll_disadvantage for condition in self.conditions_on(holder))

    def finish_action_roll(self, holder) -> None:
        """Consume conditions that disadvantaged this roll, not escape checks."""
        for condition in self.conditions_on(holder):
            if condition.next_action_roll_disadvantage:
                self.clear_condition(holder, condition.name)
                self.note(f"{holder.name} is no longer {condition.name}")

    def is_hidden(self, combatant, *, attack=True) -> bool:
        """Check concealment for an attack or an opposed non-attack roll."""
        if attack:
            return any(self.has_condition(combatant, name) for name in UNSEEN)
        hidden = self.condition_on(combatant, HIDDEN)
        return hidden is not None and not hidden.hidden_from_attacks_only

    def cannot_react(self, combatant) -> bool:
        """Whether a condition prevents this combatant from using Reactions."""
        return any(
            holder_id == id(combatant) and condition.prevents_reaction
            for (holder_id, _), condition in self.conditions.items()
        )

    def cannot_act(self, combatant) -> bool:
        """Whether a condition currently stops `combatant` acting at all.

        Read off `Condition.prevents_action` rather than by name, so nothing here
        or in the loop knows that Stunned is what answers - and a second such
        condition would need no change.

        The activation is still spent when this is true, and the Fear it cost is
        still gone. That is deliberate and it is the whole weight of the thing:
        the GM turn charges before an adversary is asked what it does, exactly as
        it does for the Green Ooze's `Slow`.

        **The two sides answer this differently, and should.** A GM *paid* for the
        activation, so it is spent on nothing; the party's spotlight is not bought,
        so `combat/fight.py` skips a PC who cannot act and gives it to somebody who
        can - passing it to the GM only when nobody in the party can use it. Sage's
        *Wild Fortress* also puts a PC in this state while their shelter stands.
        """
        return self.attack_targeting_is_blocked(combatant) or any(
            holder_id == id(combatant) and condition.prevents_action
            for (holder_id, _), condition in self.conditions.items()
        )

    def cannot_swing(self, combatant) -> bool:
        """Whether a condition currently stops `combatant` attacking with a weapon.

        Read off `Condition.prevents_weapon_attack` rather than by name, exactly as
        its three neighbours are read off theirs - so nothing here or in the turn
        policy knows that the Waxwork Creation's *Splutch!* is what answers.

        Narrower than `cannot_act` above: this leaves the spotlight alone and takes
        only the swing, so a PC whose sword is stuck in a wax giant still casts and
        still plays their cards. A PC with nothing but a weapon spends the turn
        wrenching at it, which is the cost.
        """
        return any(
            holder_id == id(combatant) and condition.prevents_weapon_attack
            for (holder_id, _), condition in self.conditions.items()
        )

    def cannot_be_targeted(self, combatant) -> bool:
        """Whether a condition currently puts `combatant` out of reach of an attack.

        The exact opposite number of `cannot_act`, and read the same way - off
        `Condition.untargetable` rather than by name, so nothing here or in the
        targeting rule knows that Cloaked is what answers, and a second such
        condition would need no change.

        Distinct from being unconscious, which the SRD also puts out of reach:
        that is a standing fact about the PC and is read off `is_conscious`. This
        one is something content did.
        """
        return any(
            holder_id == id(combatant) and condition.untargetable
            for (holder_id, _), condition in self.conditions.items()
        )

    def searchable_condition(self, combatant):
        """The condition on `combatant` that somebody could spend a roll to end.

        Returns the `Condition` carrying a `found_by`, or None. Asked by the turn
        policy when it decides whether a PC spends their action roll hunting for
        something rather than swinging at it; nothing here knows that Hidden is
        the only such condition today.
        """
        for (holder_id, _), condition in self.conditions.items():
            if holder_id == id(combatant) and condition.found_by is not None:
                return condition
        return None

    def is_vulnerable(self, combatant) -> bool:
        """Whether rolls against `combatant` have Advantage right now.

        Two sources, and the caller shouldn't have to know there are two: a PC
        with every Stress marked is Vulnerable by the rules, and anybody can be
        made Vulnerable by content. Asking here keeps `PlayerCharacter` from
        needing to see the fight it's in.

        Immunity is *not* checked here - that's a separate question with its own
        dispatch, and the one caller that cares asks both.

        **Several condition names, one effect**, exactly as `is_hidden` reads
        `UNSEEN`. Midnight's *Night Terror* leaves its targets *Horrified*, which
        the card defines as being Vulnerable; the two stay separate names so a
        report says which one is running, and `content/conditions.py`'s `UNNERVED`
        holds the list so this reader never grows a branch.
        """
        return combatant.is_vulnerable or any(
            condition.name in UNNERVED and not condition.ended_by_healing(combatant)
            for condition in self.conditions_on(combatant)
        )

    def token_count(self, holder, name: str) -> int:
        """How many `name` tokens `holder` is currently holding."""
        return self.tokens.get((id(holder), name), 0)

    def add_token(self, holder, name: str, cap: int) -> bool:
        """Place one token, up to `cap`. Returns whether there was room for it."""
        if self.token_count(holder, name) >= cap:
            return False
        self.tokens[(id(holder), name)] = self.token_count(holder, name) + 1
        return True

    def set_token(self, holder, name: str, value: int) -> None:
        """Set a token to an exact value, rather than counting up to a cap.

        Some content doesn't hold a *count* of anything - it remembers a single
        number for the length of a fight. Strange Patterns remembers which face
        the Wizard is watching for; Ranger's Focus remembers which adversary is
        marked, as the `id()` of that adversary. Both are one value that gets
        overwritten rather than incremented, which `add_token` can't express.
        """
        self.tokens[(id(holder), name)] = value

    def spend_tokens(self, holder, name: str, amount: int) -> int:
        """Spend up to `amount` tokens; return how many were actually spent."""
        spent = min(amount, self.token_count(holder, name))
        if spent > 0:
            self.tokens[(id(holder), name)] = self.token_count(holder, name) - spent
        return spent

    # --- Pools ---------------------------------------------------------------
    #
    # The three below are the whole of the Pool machinery. They are deliberately
    # the same shape as the token methods above with the holder taken out, so a
    # feature that reads a pool reads like one that reads its own tokens.

    def pool_count(self, name: str) -> int:
        """How many tokens the pool called `name` is holding."""
        return self.pools.get(name, 0)

    def add_to_pool(self, name: str, amount: int = 1) -> int:
        """Add to a pool and return its new size.

        **No cap**, which is where this parts company with `add_token` next door.
        A holder's tokens are nearly always bounded by the card that places them -
        five candles, three uses - and the SRD's pools are not: *Adaptive Tactics*
        adds one on every failed attack roll and says nothing about a ceiling.
        Content that wants one enforces it for itself.
        """
        self.pools[name] = self.pool_count(name) + amount
        return self.pools[name]

    def clear_pool(self, name: str) -> None:
        """Empty a pool outright.

        Pools are cleared rather than spent down: the SRD's wording for the one
        that exists is "clear **all** tokens when any Mechanorb takes Severe
        damage or is defeated". A partial spend would be `add_to_pool` with a
        negative amount, and nothing needs it.
        """
        self.pools.pop(name, None)

    def note(self, message: str) -> None:
        """Record a line of play-by-play, if this run asked for one."""
        if self.logging:
            self.log.append(message)
