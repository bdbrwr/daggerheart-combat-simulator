"""Player character state - loaded from characters/*.json, then mutated over the course of a simulated fight.

Unlike the roll-result dataclasses in dice/, PlayerCharacter is NOT frozen:HP, Stress, Hope, and Armor Slots all change turn to turn during combat, and an instance of this class is where that state lives for the length of a fight. The values loaded from JSON are just the starting point.

Marking the last HP slot now triggers a death move. Simulated PCs always take
Avoid Death - it's the safest choice and the only one that leaves a fight
recoverable - so `take_damage` applies it automatically rather than asking a
policy which move to make. Blaze of Glory and Risk It All are not modeled.

An unconscious PC can't act and can't be targeted, and per the SRD only comes
back when an ally clears one of their marked HP. Nothing in the simulator
heals a downed PC yet, so in practice going unconscious removes a PC for the
rest of the fight; `clear_hp` deliberately does NOT wake them, because the
decision to spend a turn reviving someone isn't modeled and inferring it from
a stray heal would quietly change fight outcomes.
"""

import json
import random
from dataclasses import dataclass, field
from pathlib import Path

from content import (
    ally_extra_armor_slots,
    ally_soften_damage,
    apply_adversary_on_damaged,
    apply_ally_on_damaged,
    apply_on_damaged,
    death_move_prevented,
    extra_armor_slots,
    bearer_of_marked_hp,
    harden_damage,
    marks_armor_instead_of_stress,
    party_damage_reduction,
    soften_damage,
)
from content.damage_types import damage_type_named, reduced
from content.conditions import Condition, ConditionKey
from content.names import CONSUMABLE, qualified
from content.registry import (
    armor_reduction_cost,
    buy_surcharged_armor_reductions,
    ArmorSlotPolicy, apply_incoming_attack_hp, damage_defense, prevents_incoming_attack_damage,
)
from items.catalogue import Armor, Weapon
from items.equipment import sheet_armor, sheet_weapon
from items.registry import find_armor, find_weapon

# How little unmarked HP counts as being on the edge.
#
# It started as a reporting threshold - `simulation/summary.py` reads it for the
# near-death rate - and it is now also a trigger content keys on, since the
# Wizard's Not This Time steps in for a PC who is one hit from the floor. Both
# are asking the same question, so both read the same number rather than each
# picking one: two HP is roughly one solid hit from unconsciousness for a tier 1
# PC. It lives here because it is a fact about a PC's HP, and because content in
# features/ can reach a character but not the simulation layer.
NEAR_DEATH_HP_UNMARKED = 2


@dataclass
class PlayerCharacter:
    """A PC's starting stats plus whatever HP/Stress/Hope/Armor Slots have
    been marked so far in the current simulated fight."""

    name: str
    level: int
    character_class: str
    subclass: str
    ancestry: str
    community: str

    traits: dict[str, int]
    evasion: int
    proficiency: int

    major_threshold: int
    severe_threshold: int

    hp_max: int
    stress_max: int
    hope_max: int
    armor_max: int

    primary_weapon: str | Weapon | None
    secondary_weapon: str | Weapon | None
    armor_item: str | Armor | None

    domain_cards_loadout: list[str]
    domain_cards_vault: list[str]
    experiences: list[dict]
    consumables: list[dict]

    # Organisational only - which campaign this PC belongs to. Never read by
    # the fight loop; useful for telling four sheets apart in a report.
    campaign: str = ""

    # Which trait this PC's Spellcast Rolls use, as a key into `traits`. It
    # comes from the subclass, but can be reflavoured to a different trait, so
    # it's genuinely per-character rather than derivable - which is why it sits
    # on the sheet as an already-resolved value, the way thresholds and Evasion
    # do. Blank means this PC makes no Spellcast Rolls: content that needs one
    # declines rather than guessing a trait.
    spellcast_trait: str = ""

    # Things on this sheet the simulator knowingly ignores, by the name the
    # sheet writes them under: {"Wyrmscale Halfplate": "Homebrew. Armor Score
    # and thresholds are already resolved into the numbers above."}
    #
    # This is for the *per-character* case - homebrew gear, mostly - where the
    # thing exists on one sheet and nowhere else. Content shared across
    # characters (domain cards, ancestries, communities) is declared in its own
    # module via content/registry.py instead of being repeated in every sheet
    # that carries it. Both end up in the coverage report.
    not_modelled: dict[str, str] = field(default_factory=dict)

    # What content has added to this character's traits during the fight, by trait
    # name. `traits` above is the *effective* mapping and always has been - it is
    # per-fight state on a per-fight instance - so every existing reader
    # (`items/weapons.py`, `content/spellcast.py`, Rage Up, Cruel Precision, a
    # card counting Spellcast dice) picks a bonus up for free, which is what
    # "a bonus to all of your character traits" has to mean.
    #
    # This record is what keeps that honest rather than lossy: the sheet's authored
    # numbers stay recoverable by subtraction, a report can say what was granted,
    # and nothing has to guess later whether a 4 was written on the sheet or bought
    # mid-fight. Valor's *Full Surge* is the first and only source.
    #
    # Not loaded from JSON: a character sheet describes a PC walking into a fight,
    # and nothing has been granted yet. Nothing carries between fights either - a
    # PC is spawned fresh each time - which is why there is no expiry here.
    trait_bonuses: dict[str, int] = field(default_factory=dict)

    hp_marked: int = 0
    hp_cleared: int = field(default=0, init=False)
    stress_marked: int = 0
    hope_marked: int = 0
    armor_marked: int = 0
    _damage_conditions: dict[ConditionKey, Condition] = field(
        default_factory=dict, init=False, repr=False, compare=False,
    )

    # What this PC's Hope did over a fight, rather than only what was left of it
    # at the end. Counted as it actually lands, the way the Fear pool counts
    # itself: Hope offered past the cap never arrives and is not counted gained,
    # and a cost bigger than the bank spends only what was there.
    hope_gained: int = 0
    hope_spent: int = 0

    # Set by a death move rather than loaded from JSON: a character sheet
    # describes a PC walking into a fight, not one already down in it.
    unconscious: bool = False
    scars: int = 0

    # How many times this PC has made a death move. Counted separately from
    # `scars` because a death move is the event and a scar is one possible
    # outcome of it - a PC can go down without scarring, and reporting only
    # scars would undercount how often the fight went badly wrong.
    death_moves: int = 0

    # The Hope banked when this PC walked into the fight. Never passed in - it's
    # read off `hope_marked` at construction, which is exactly what a sheet's
    # starting state is - but recorded rather than derived from the counters
    # above, because a scar crosses out a filled Hope slot and that loss is
    # neither a gain nor a spend.
    hope_at_start: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        self.hope_at_start = self.hope_marked

    @classmethod
    def from_json(cls, path: str | Path) -> "PlayerCharacter":
        """Build a PlayerCharacter at its starting state from a characters/*.json file."""
        data = json.loads(Path(path).read_text())
        equipment = data["equipment"]
        source = f"{path}: equipment"
        return cls(
            name=data["name"],
            level=data["level"],
            character_class=data["class"],
            subclass=data["subclass"],
            ancestry=data["ancestry"],
            community=data["community"],
            # Trait keys are lowercased for the same reason spellcast_trait is:
            # a sheet writing "Agility" would otherwise miss every lookup, and
            # content that can't find its trait declines silently rather than
            # failing.
            traits={trait.strip().lower(): value for trait, value in data["traits"].items()},
            evasion=data["evasion"],
            proficiency=data["proficiency"],
            major_threshold=data["thresholds"]["major"],
            severe_threshold=data["thresholds"]["severe"],
            hp_max=data["hp"]["max"],
            stress_max=data["stress"]["max"],
            hope_max=data["hope"]["max"],
            armor_max=data["armor"]["max"],
            primary_weapon=sheet_weapon(equipment["primary_weapon"], f"{source}.primary_weapon"),
            secondary_weapon=sheet_weapon(equipment["secondary_weapon"], f"{source}.secondary_weapon"),
            armor_item=sheet_armor(equipment["armor"], f"{source}.armor"),
            domain_cards_loadout=data["domain_cards"]["loadout"],
            domain_cards_vault=data["domain_cards"]["vault"],
            experiences=data["experiences"],
            consumables=data["consumables"],
            # Optional, so older sheets without them still load.
            campaign=data.get("campaign", ""),
            # Lowercased to match the `traits` keys: sheets write "Agility",
            # traits are keyed "agility", and a mismatch would silently make
            # every Spellcast Roll decline rather than fail loudly.
            spellcast_trait=data.get("spellcast_trait", "").strip().lower(),
            not_modelled=data.get("not_modelled", {}),
            hp_marked=data["hp"]["marked"],
            stress_marked=data["stress"]["marked"],
            hope_marked=data["hope"]["marked"],
            armor_marked=data["armor"]["marked"],
        )

    def mark_hp(self, amount: int) -> None:
        self.hp_marked = min(self.hp_marked + amount, self.hp_max)

    def clear_hp(self, amount: int) -> None:
        before = self.hp_marked
        self.hp_marked = max(before - amount, 0)
        self.hp_cleared += max(before - self.hp_marked, 0)

    def mark_stress(self, amount: int, fight=None) -> None:
        """Mark Stress this PC is being *forced* to take.

        Per the SRD: "When a character must mark 1 or more Stress but can't,
        they mark 1 HP instead." One HP for the whole unmarkable requirement,
        not one per Stress that wouldn't fit - and that HP can be the last one,
        so it goes through the same death check damage does.

        For a *voluntary* cost - a domain card that says "mark a Stress" - use
        spend_stress() instead. The SRD treats the two differently: a move
        requiring Stress simply can't be used when Stress is full, and must
        never fall through to HP.
        """
        free = self.stress_max - self.stress_marked
        self.stress_marked = min(self.stress_marked + amount, self.stress_max)
        if amount > free:
            self.mark_hp_and_check_death(1, fight)

    def clear_stress(self, amount: int) -> None:
        self.stress_marked = max(self.stress_marked - amount, 0)

    def can_spend_stress(self, amount: int = 1) -> bool:
        """Whether a move costing `amount` Stress is available at all.

        Per the SRD a character can't use a move that requires marking Stress
        if all of their Stress is marked. Unlike forced Stress, this never
        converts to HP - the move is simply off the table.
        """
        from content.rolls import is_tag_team_participant, reserved_tag_team_stress

        remaining = self.stress_max - self.stress_marked - amount
        if amount > 0 and is_tag_team_participant(self):
            return remaining > reserved_tag_team_stress(self)
        return remaining >= 0

    def will_spend_stress(self, amount: int = 1) -> bool:
        """Whether this PC would *choose* to pay a Stress cost, not just whether
        they can.

        SIMULATION RULE - policy, ruled by the user. `can_spend_stress` answers
        whether the slots exist; this answers whether a player would spend them:

            freely, **except the last slot**, which is only marked once the PC
            is at 2 or fewer unmarked HP.

        Marking the last Stress is a cliff rather than an empty resource. It
        makes the PC Vulnerable - Advantage on every roll against them, per the
        SRD - and it also shuts off every other card that costs a Stress, which
        for a loadout built around them is most of what the character does. So it
        is held back until the PC is close enough to the floor that the immediate
        problem outweighs both.

        `is_near_death` is the same line the near-death rate is reported at and
        the same one `Adversary.will_spend_stress` draws for an adversary's last
        slot, so both sides of the table hold their last Stress until the same
        point. One number, read in one place, rather than three that could drift.

        A cost of several slots is measured at the last one it would mark, since
        that is the one that has to be worth paying.

        Content asks the *holder*, never re-deriving this: the two sides answer
        differently (an adversary follows a desperation curve) and the caller
        should not have to know which kind of combatant it is holding.

        **Content can offer a way round it**, and exactly one does: Grace's
        *Grace-Touched* lets an Armor Slot pay where a Stress would. That is asked
        through `_pays_with_armor` below rather than folded in here, so this stays
        the one statement of the shared rule.
        """
        return self._standing_stress_rule(amount) or self._pays_with_armor(amount)

    def _standing_stress_rule(self, amount: int) -> bool:
        """The shared last-slot rule on its own, before any content reaches it.

        Kept separate from `will_spend_stress` so that content offering a
        substitute can ask what the rule *would* have said - which is the whole of
        how the Armor Slot's scope is defined.
        """
        if not self.can_spend_stress(amount):
            return False
        if self.stress_marked + amount < self.stress_max:
            return True
        return self.is_near_death

    def _pays_with_armor(self, amount: int) -> bool:
        """Whether this Stress cost should come out of Armor Slots instead.

        SIMULATION RULE - policy, ruled. Grace's *Grace-Touched* says only "you can
        mark an Armor Slot instead of marking a Stress", with no rule for when. The
        user's ruling scopes it to **exactly where the standing rule refuses**: the
        substitution unlocks a cost the PC would otherwise decline rather than
        replacing Stress generally, so armor keeps doing its job as the damage
        sponge and is spent at the cliff instead of from the first spotlight.

        Both refusals count, which is what makes the card worth carrying: the last
        slot held back while the PC is healthy, and a Stress track that is already
        full. A PC with no armor left simply has no substitute.
        """
        if self._standing_stress_rule(amount):
            return False
        if self.armor_spendable < amount:
            return False
        return marks_armor_instead_of_stress(self, amount)

    def spend_stress(self, amount: int = 1) -> bool:
        """Pay a voluntary Stress cost; return whether it went through.

        Deliberately *not* gated on `will_spend_stress`: this is the payment, and
        whether the PC wants to make it is the caller's decision. Content that
        should hold the last slot back asks first.

        **The Armor Slot substitution is not a willingness question**, which is why
        it is honoured here rather than only in `will_spend_stress`. Several cards
        call this directly without asking first - I Am Your Shield is one - and the
        card says the slot may be marked *instead of* the Stress, so a PC whose
        track is full pays and the cost goes through where it used to fail.
        """
        if self._pays_with_armor(amount):
            self.mark_armor_slot(amount)
            return True
        if not self.can_spend_stress(amount):
            return False
        self.stress_marked += amount
        return True

    def gain_trait_bonus(self, amount: int, traits: list[str] | None = None) -> None:
        """Add `amount` to some or all of this character's traits for the fight.

        `traits` names which to adjust, defaulting to **all of them** - which is
        what Valor's *Full Surge* grants ("+2 bonus to all of your character
        traits"). Names are matched as the sheet keys them, lowercased, so a caller
        passing "Agility" would miss; content should pass the keys it read.

        The bonus goes into `traits` itself, so everything that reads a trait sees
        it - the roll a swing makes, the dice a Spellcast-trait spell counts, and
        the damage Body Basher, Rage Up and Cruel Precision read off Strength,
        Finesse and Agility. That completeness is the point: a card that says *all
        of your traits* cannot be expressed as a bonus to one kind of roll.

        What it is added to is *effective* state rather than the sheet. `traits` is
        already per-fight state on a per-fight instance, and `trait_bonuses` keeps
        the record of what was granted, so the authored numbers stay recoverable
        and a report can tell a 4 that was written down from a 4 that was bought.

        Amounts can be negative, and multiple adjustments add together. There
        is no expiry because nothing carries between fights.
        """
        for trait in self.traits if traits is None else traits:
            if trait not in self.traits:
                continue
            self.traits[trait] += amount
            self.trait_bonuses[trait] = self.trait_bonuses.get(trait, 0) + amount

    def mark_armor_slot(self, amount: int) -> None:
        self.armor_marked = min(self.armor_marked + amount, self.armor_max)

    def clear_armor_slot(self, amount: int) -> None:
        self.armor_marked = max(self.armor_marked - amount, 0)

    def gain_hope(self, amount: int) -> None:
        """Bank Hope up to the cap; Hope offered past it is simply lost.

        Only what actually lands is counted as gained, which is how the Fear
        pool counts itself too - so the four figures a report shows (start,
        gained, spent, what's left) reconcile.
        """
        gained = min(amount, self.hope_max - self.hope_marked)
        if gained <= 0:
            return
        self.hope_marked += gained
        self.hope_gained += gained

    def can_spend_hope(self, amount: int = 1) -> bool:
        """Whether there's enough Hope banked to pay `amount`.

        Separate from spend_hope, which clamps rather than refusing - content
        that costs Hope has to check first, the same way spend_stress refuses a
        cost it can't cover.
        """
        return self.hope_marked >= amount

    def spend_hope(self, amount: int) -> None:
        """Pay a Hope cost, clamped at nothing; only what was there is spent."""
        spent = min(amount, self.hope_marked)
        self.hope_marked -= spent
        self.hope_spent += spent

    def reserve_hope(self, amount: int):
        """Set Hope aside; the returned callback either commits or releases it."""
        if not self.can_spend_hope(amount):
            return None
        self.hope_marked -= amount

        def settle(*, spent: bool):
            if spent:
                self.hope_spent += amount
            else:
                self.hope_marked += amount

        return settle

    @property
    def equipped_primary_weapon(self) -> Weapon | None:
        """The primary weapon with this sheet's overrides, if any."""
        weapon = self.primary_weapon
        if isinstance(weapon, Weapon):
            return weapon
        return find_weapon(weapon) if weapon else None

    @property
    def armor_features(self) -> list[str]:
        """The features of the armor this PC is wearing, namespaced.

        Scoped to the wearer, so these belong in `named_features` and dispatch
        finds them exactly the way it finds a domain card's - Fortified changes
        what any hit costs, Painful charges for any slot marked. Contrast
        `weapon_features`, which are scoped to the weapon instead.

        An armor nobody has catalogued reports under its own name rather than
        being skipped, so it shows up as *unimplemented* instead of silently
        contributing nothing. A sheet carries its Armor Score and thresholds
        already resolved, so an uncatalogued armor costs a fight nothing - but
        "costs nothing" and "nobody has looked at it" are exactly the two things
        this project refuses to let look alike.
        """
        item = self.armor_item
        if isinstance(item, Armor):
            return item.named_features
        if not item:
            return []
        armor = find_armor(item)
        return armor.named_features if armor is not None else [item]

    @property
    def weapon_features(self) -> list[str]:
        """The features of the weapon this PC carries, namespaced.

        Deliberately *not* part of `named_features`. A weapon's feature applies
        to attacks made with that weapon, not to everything its holder does, so
        letting dispatch scan it holder-wide would quietly add a Broadsword's
        Reliable to a Grimoire spell. items/weapons.py passes these to dispatch
        itself, scoped to the swing being made.

        They still reach the coverage report through `assessed_features`,
        because a weapon feature nobody has written is a real gap and has to be
        visible.
        """
        weapon = self.equipped_primary_weapon
        return weapon.named_features if weapon else []

    @property
    def weapon_damage_type(self) -> str:
        """The damage type of the weapon this PC swings, or "" if they carry none.

        Here for the same reason `weapon_features` is: content that **reuses an
        attack the weapon already made** has to type what it deals, and the
        weapon is what typed the original. Whirlwind's splash and Hold Them Off's
        two extra targets are both that shape - the same damage roll landing on
        somebody else, so the same type.

        Content that rolls damage of its own says so itself and never reads this;
        a Grimoire spell is magic whatever the caster is holding.
        """
        weapon = self.equipped_primary_weapon
        return weapon.damage_type if weapon else ""

    @property
    def named_features(self) -> list[str]:
        """Everything this PC carries that applies to whatever they do.

        The list dispatch scans. Ancestry, community, class and subclass go in as
        single names, which is coarse - a class is really a bundle of features -
        but it's honest, since an undeclared class name reports as unimplemented
        until someone splits it up and declares the parts.
        """
        return [
            self.ancestry,
            self.community,
            self.character_class,
            self.subclass,
            *self.domain_cards_loadout,
            *self.armor_features,
        ]

    @property
    def assessed_features(self) -> list[str]:
        """Everything about this PC the coverage report should account for.

        A superset of `named_features`, because coverage and dispatch are asking
        different questions. Dispatch asks "what applies to this character?" -
        which a weapon's feature does not, since it belongs to the weapon.
        Coverage asks "how much of this character does the simulator run?", and a
        weapon feature nobody has implemented is missing from the fight whether
        or not it is holder-scoped.
        """
        consumables = [
            qualified(CONSUMABLE, item["name"])
            for item in self.consumables
            if item.get("quantity", 0) > 0
        ]
        return [*self.named_features, *self.weapon_features, *consumables]

    @property
    def secondary_weapon_features(self) -> list[str]:
        """Coverage input only: the secondary weapon is not used in combat."""
        weapon = self.secondary_weapon
        if isinstance(weapon, Weapon):
            return weapon.named_features
        if not weapon:
            return []
        try:
            return find_weapon(weapon).named_features
        except KeyError:
            return [qualified("secondary weapon", weapon)]

    @property
    def is_conscious(self) -> bool:
        """False once a death move has put this PC down.

        Unconscious PCs neither act nor can be targeted, so both the spotlight
        and adversary targeting filter on this.
        """
        return not self.unconscious

    @property
    def is_vulnerable(self) -> bool:
        """True once the last Stress is marked - all rolls against them have Advantage."""
        return self.stress_marked >= self.stress_max

    @property
    def hp_unmarked(self) -> int:
        """HP not yet marked - the exact inverse of `hp_marked`.

        Named for the SRD's own vocabulary: damage *marks* HP, so "unmarked" is
        the unambiguous term and "remaining" was ours. Both directions are kept
        because content asks in both - "have I been hit at all?" reads off
        `hp_marked`, "would this drop me?" off this one.
        """
        return self.hp_max - self.hp_marked

    @property
    def is_near_death(self) -> bool:
        """One solid hit from the floor - `NEAR_DEATH_HP_UNMARKED` unmarked or less.

        Content asks this to decide whether a PC is worth spending something
        expensive on. It is true of an unconscious PC too, who has every HP
        marked, but nothing consults it about one: an unconscious PC can't be
        targeted, so no attack is ever aimed at them to answer for.
        """
        return self.hp_unmarked <= NEAR_DEATH_HP_UNMARKED

    @property
    def stress_unmarked(self) -> int:
        """Stress slots still free - the inverse of `stress_marked`.

        Same vocabulary as HP, and for the same reason: the game marks a track,
        so "unmarked" is the unambiguous word for what's left. Reaching zero is
        what makes a PC Vulnerable, which is why it's worth reporting.
        """
        return self.stress_max - self.stress_marked

    @property
    def armor_unmarked(self) -> int:
        """Armor Slots still free - the inverse of `armor_marked`."""
        return self.armor_max - self.armor_marked

    def set_damage_condition(self, name: ConditionKey, condition: Condition | None) -> None:
        """Track standing damage modifiers when the Fight applies or clears a condition."""
        if condition is not None and (condition.denies_armor or condition.severe_threshold_bonus):
            self._damage_conditions[name] = condition
        else:
            self._damage_conditions.pop(name, None)

    @property
    def armor_spendable(self) -> int:
        """Armor Slots voluntarily usable now, not counting forced marks."""
        if any(condition.denies_armor for condition in self._damage_conditions.values()):
            return 0
        return self.armor_unmarked

    @property
    def effective_severe_threshold(self) -> int:
        return self.severe_threshold + sum(
            condition.severe_threshold_bonus for condition in self._damage_conditions.values()
        )

    def should_mark_armor_slot(self) -> bool:
        """Whether to spend an Armor Slot against incoming damage.

        Marking armor is reactive - it happens as damage lands, never as a
        turn's action - so the decision lives here rather than in a PC's
        action policy.

        The rule is unconditional: if a slot is free, mark it and mark one
        less HP. That includes a hit that would only have marked a single HP,
        which then costs the PC nothing but the slot.
        """
        return self.armor_spendable > 0

    def severity_of(self, amount: int) -> int:
        """The HP `amount` marks on its own, before armor or any card softens it.

        Below Major threshold: 1. At/above Major: 2. At/above Severe: 3.

        `amount` is expected to have been through any resistance already -
        `take_damage` halves before it gets here, which is what the SRD's "before
        comparing it to their Hit Point Thresholds" requires.

        Massive Damage (an SRD-optional rule: 2x Severe marks 4 instead of 3) is
        NOT implemented.
        """
        if amount >= self.effective_severe_threshold:
            return 3
        if amount >= self.major_threshold:
            return 2
        return 1

    def passive_damage_severity(
        self, amount: int, fight=None, damage_type=None,
    ) -> int:
        """HP threatened by known defenses, before armor and optional responses."""
        kind = damage_type_named(damage_type)
        defense = damage_defense(self, kind, fight, party=True, preview=True)
        amount = reduced(amount, defense.resistance)
        amount -= party_damage_reduction(
            self, amount, fight, kind, passive_only=True,
        )
        if defense.immune or amount <= 0:
            return 0
        return soften_damage(
            self, amount, self.severity_of(amount), fight, kind, passive_only=True,
        )

    def take_damage(
        self, amount: int, fight=None, direct: bool = False, damage_type=None,
        *, armor_for_hit: ArmorSlotPolicy | None = None,
        incoming_attack=None,
        defense_for_hit=None,
        damage_source=None,
    ) -> int:
        """Mark HP per the SRD's Damage Thresholds rule; return the HP marked.

        <=0 damage: mark nothing, and no slot is spent on a hit that wasn't
        going to land anyway. Otherwise the severity is worked out from the
        thresholds, then softened twice over: a free Armor Slot is always
        marked to drop it by one, and any damage-response domain card in the
        loadout gets its say. Both floor at zero.

        `damage_type` is the SRD's physical or magic, and it is the **first**
        thing consulted: a resistance halves the number and an immunity zeroes it
        *before* the thresholds see it, which is what the SRD says outright and
        what makes resistance change how many HP a hit marks rather than only the
        figure rolled. Armor comes after, in the SRD's own order. Damage arriving
        with no type is never reduced - see `content/damage_types.py`.

        Armor goes first so a card is never asked to spend a resource on a hit
        the free slot already absorbed. Content that marks *additional* Armor
        Slots is asked inside that same step, since "when you mark an Armor Slot"
        is its trigger and there is nothing for a second slot to be additional to
        otherwise. Content that *worsens* a hit is asked
        last, through `harden_damage`, so that "when you mark HP" is measured
        against what the hit finally costs rather than what it started at.
        Nothing on the PC side registers there yet; the call is here so both
        sides of the table run the same pipeline.

        `fight` is passed straight through to the damage responses, which is the
        only way content whose effect lasts a single fight (Unstoppable) can
        tell whether it's currently running. It's optional: damage resolves the
        same way without one, with such content simply declining.

        `direct` is the SRD's direct damage: **no Armor Slot may be marked
        against it**, so it costs HP and nothing else. Thresholds still decide how
        many, and damage responses still get their say - only the free slot is
        skipped. Against this party that is worth roughly a whole HP on every
        such hit, since the policy marks a slot against everything otherwise.

        `armor_for_hit` replaces both the ordinary slot and its extra-slot
        responses for this hit only. It still obeys direct damage and armor denial.

        Marking the last HP triggers Avoid Death.
        """
        # Resolved once, and then carried: the type decides the resistance here
        # and is handed to the two damage-response hooks below, several of whose
        # registrants are restricted to one type on the page (Iron Will,
        # Unstoppable). Parsing it twice would be two chances to disagree.
        kind = damage_type_named(damage_type)

        defense = defense_for_hit if defense_for_hit is not None else damage_defense(
            self, kind, fight, party=True,
        )
        amount = reduced(amount, defense.resistance)
        if incoming_attack is not None and not defense.immune and amount > 0 and (
            prevents_incoming_attack_damage(self, amount, fight)
        ):
            return 0

        # Party content that subtracts from the number itself - Arcana's Rune
        # Ward takes 1d8 off. After the resistance, which the SRD fixes as the
        # first thing to happen, and before the thresholds, which is what lets a
        # ward drop a hit a whole band or take it away entirely. Asked
        # generically; nothing here knows what a ward is.
        amount = max(amount - party_damage_reduction(self, amount, fight, kind), 0)

        if defense.immune or amount <= 0:
            return 0

        hp_to_mark = self.severity_of(amount)

        # Remembered rather than re-derived afterwards, because by the time the
        # damage responses have run there is no way to tell a hit that spent a
        # slot from one that arrived at a PC with none free - and `direct` damage
        # leaves slots untouched with plenty still free. Valor's *Valor-Touched*
        # triggers on exactly that absence; see `on_damaged`.
        marked_armor = False
        source = incoming_attack.attacker if incoming_attack is not None else damage_source
        armor_cost = armor_reduction_cost(source, fight)

        if not direct and self.armor_spendable >= armor_cost and armor_for_hit is not None:
            wanted = armor_for_hit(self, hp_to_mark)
            slots = min(max(wanted, 0), self.armor_spendable // armor_cost, hp_to_mark)
            if slots:
                self.mark_armor_slot(slots * armor_cost)
                hp_to_mark -= slots
                marked_armor = True
        elif (
            not direct and armor_for_hit is None and self.armor_spendable >= armor_cost
            and self.should_mark_armor_slot()
        ):
            marked_armor = True
            self.mark_armor_slot(armor_cost)
            hp_to_mark = max(hp_to_mark - 1, 0)

            # And content that marks *further* slots off the back of that one -
            # the Bone card Brace, which pays a Stress for a second. Asked here
            # rather than beside the severity hooks below, because the card's
            # trigger is literally "when you mark an Armor Slot": this is where
            # the ordinary slot has been marked. So direct damage never
            # reaches it, and neither does a hit on a PC with no slots free.
            #
            # Clamped to what is actually left, so content asking for more slots
            # than the PC has cannot mark negative HP. Nothing here knows what
            # any of it is.
            # Holder-scoped first, then content **another PC** carries that marks
            # a slot for this one - Sage's Forest Sprites, whose sprite stands
            # beside an ally and takes a second slot with them. The two sum, and
            # both inherit the trigger this branch is: a free slot has gone in.
            if armor_cost > 1:
                hp_to_mark = buy_surcharged_armor_reductions(
                    self, amount, hp_to_mark, fight, kind, armor_cost,
                )
            elif self.armor_spendable:
                wanted = extra_armor_slots(
                    self, amount, hp_to_mark, fight, kind
                ) + ally_extra_armor_slots(self, amount, hp_to_mark, fight, kind)
                marked_extra = min(max(wanted, 0), self.armor_spendable)
                if marked_extra:
                    self.mark_armor_slot(marked_extra)
                    hp_to_mark = max(hp_to_mark - marked_extra, 0)

        hp_to_mark = soften_damage(
            self, amount, hp_to_mark, fight, kind,
            armor_cost=None if direct and armor_cost > 1 else armor_cost,
        )

        # And party content that softens somebody *else's* hit in threshold bands -
        # Splendor's Shield Aura, which drops the hit an extra band when its target
        # marked an Armor Slot. After the holder's own cards, so a hit passes what
        # the PC carries first, and before the hardening below, which keeps the
        # ordering rule intact: everything that softens has its say before anything
        # that worsens. `marked_armor` goes through because this hook's first
        # registrant keys on it and nothing else can see it by now.
        hp_to_mark = ally_soften_damage(
            self, amount, hp_to_mark, fight, kind, marked_armor
        )

        hp_to_mark = harden_damage(self, amount, hp_to_mark, fight, kind)

        self.mark_hp_and_check_death(hp_to_mark, fight, incoming_attack=incoming_attack)
        if incoming_attack is not None:
            incoming_attack.record_damage(self)
        apply_on_damaged(self, amount, hp_to_mark, fight, marked_armor, kind)

        # And content another PC carries that watches the *party* take damage,
        # rather than only its own holder - the Codex spell Sigil of Retribution,
        # which charges a die whenever the adversary it marked "deals damage to you
        # or your allies". The party-wide twin of the call above, asked from the
        # same place and on the same trigger. Nothing here knows what any of it is.
        apply_ally_on_damaged(self, amount, hp_to_mark, fight)

        # And the GM's side, which the two calls above cannot reach at all: the
        # Sawtoothed Gillbeast's Feeding Frenzy piles onto whoever is bleeding, and
        # "when a creature marks HP" was ruled to mean any creature. The mirror of
        # the call above, announced from both places a combatant can be wounded.
        # Nothing here knows what any of it is.
        if fight is not None:
            apply_adversary_on_damaged(self, amount, hp_to_mark, fight)
        return hp_to_mark

    def mark_hp_and_check_death(self, amount: int, fight=None, *, incoming_attack=None) -> None:
        """Mark HP and take the death move if that was the last of it.

        Public because HP gets marked by things that aren't damage: Stress that
        won't fit, and features that say "mark an additional HP" outright, like
        the Acid Burrower's Spit Acid. All of them have to be able to be the last
        HP, so none of them may use the raw `mark_hp`.

        Pass `fight` in combat so party content can move the HP before marking
        it or stop a death move afterward. The bearer marks through the same
        method and checks for wards that protect them. Without a fight there
        is no party to offer either effect.

        The check is asked before the death move rather than inside
        `avoid_death`, so a prevented death move leaves nothing behind - no
        unconsciousness, no `death_moves` tally, no scar roll.
        """
        bearer = bearer_of_marked_hp(self, amount, fight)
        if bearer is not None and bearer is not self:
            bearer.mark_hp_and_check_death(amount, fight, incoming_attack=incoming_attack)
            return

        before = self.hp_marked
        self.mark_hp(amount)
        marked = min(self.hp_marked, self.hp_max) - min(before, self.hp_max)
        if incoming_attack is not None and marked:
            incoming_attack.record_hp_marked(self)
        if self.hp_marked >= self.hp_max and not self.unconscious:
            self.make_death_move(fight, last_hp_marked=True)
        if incoming_attack is not None:
            apply_incoming_attack_hp(self, marked, fight)

    def make_death_move(self, fight=None, *, last_hp_marked=False) -> None:
        """Resolve a death move without modifying or transferring any HP marks."""
        if self.is_conscious and not death_move_prevented(self, fight, last_hp_marked=last_hp_marked):
            self.avoid_death()

    def avoid_death(self) -> bool:
        """Take the Avoid Death death move; return whether it left a scar.

        Drops the PC unconscious, then rolls the Hope Die (a d12): on a result
        at or below the PC's level they gain a scar, which permanently crosses
        out a Hope slot. Scars barely bite inside a single fight - a level 1 PC
        scars one time in twelve - but they're counted and reported, since how
        often a party walks away marked is part of what an encounter costs.
        """
        self.unconscious = True
        self.death_moves += 1
        if random.randint(1, 12) > self.level:
            return False
        self.scars += 1
        self.hope_max = max(self.hope_max - 1, 0)
        # A scar crosses out a Hope slot, and a banked Hope sitting in it goes
        # with it. That is neither gained nor spent, so it isn't counted as
        # either - which is the one case where a Hope report's four figures
        # don't add up, and the report says so.
        self.hope_marked = min(self.hope_marked, self.hope_max)
        return True
