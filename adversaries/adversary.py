"""Adversary stats and state - the GM-side equivalent of characters/player_character.py.

An Adversary is a plain bag of numbers plus one generic `attack()`. Every stat
that affects how dangerous a fight is - Difficulty, thresholds, HP, Stress,
attack modifier, damage dice, damage modifier - is a field, so tuning an
adversary never means editing code. That's the whole point: this simulator
exists to push those numbers around until an encounter lands on the balance
profile we want, so they have to be reachable as values a run can vary.

Individual adversaries are **authored as JSON**, one file per publication (see
srd.json), and read by catalogue.py - a stat block is data, and this is the side
of the table homebrew is written for. What a stat block *does* beyond a standard
attack is its named features, which are code in features/adversaries.py, exactly
the way a character sheet names domain cards that live in domain_cards/.

Per-encounter tweaks belong in encounters/, not in the catalogue: `spawn()`
copies a definition and applies overrides so the definition itself is never
mutated by a simulated fight.

Adversaries don't have Hope, Armor Slots, or Evasion (PC-only concepts) - the
number PC attacks roll against is Difficulty instead (per the SRD: "attacks
rolled against adversaries use the target's Difficulty instead of Evasion").

Defeat is simply `is_defeated` - all HP marked, and the fight loop drops them.
Adversaries get none of the PC death-move machinery; that asymmetry is in the
rules, not a shortcut.
"""

import random
from dataclasses import dataclass, field, replace
from typing import Protocol

from combat.results import AreaMiss, AttackResult, DamageImpact
from content.names import ADVERSARY, qualified
from content.aoe import Range, band_named
from content.attack_preview import AttackPreview
from content.attack_targets import AttackObject, object_area_pc_outcomes
from content.damage_types import damage_type_named, reduced
from content.incoming import DamageThreat, IncomingAttack, MagicalEffect
from content.resolution import AdversaryDefeat, DamageDealt
from content.registry import (
    ArmorSlotPolicy,
    apply_adversary_damage_reactions,
    apply_adversary_on_damaged,
    apply_ally_defeated,
    apply_attack_failed,
    apply_attack_missed,
    apply_caused_defeat,
    apply_damage_dealt,
    apply_defeated,
    apply_hp_marked,
    apply_on_damaged,
    apply_stress_marked,
    can_preview_area_comparisons,
    deals_direct_damage,
    force_adversary_reroll,
    force_adversary_damage_reroll,
    harden_damage,
    incoming_damage_multiplier,
    incoming_attack_halved,
    marked_as_stress_instead,
    preview_adversary_damage_bonuses,
    preview_standard_attack_damage,
    prevents_incoming_attack,
    refuses_stress,
    resistance_to,
    soften_damage,
    standard_attack_damage,
    offer_standard_hit_replacement,
    standard_attack_damage_type,
    total_ally_damage_bonus,
    total_attack_roll_bonus,
    total_damage_bonus,
    total_difficulty_bonus,
    total_evasion_bonus,
    total_extra_damage,
    damage_recipient,
    total_instance_dice,
)
from content.spellcast import target_disadvantage
from dice.common import AdvantageState, combined
from dice.d20 import d20_success_chance, roll_d20
from dice.damage import DamageRollResult, DiceGroup, mean_damage, roll_damage


class Target(Protocol):
    """Anything an adversary's attack can target - a PC, for now."""

    evasion: int

    # Scanned for content that raises the target's own Evasion against this
    # attack - the Bone card Ferocity. Evasion used to be read straight off the
    # sheet and could not change mid-fight.
    named_features: list[str]

    # Read by nothing here, but handed to the party's forced-reroll content: how
    # close the target is to going down is what decides whether stopping an
    # ordinary hit is worth paying for.
    is_near_death: bool

    def take_damage(
        self, amount: int, fight=None, direct: bool = False, damage_type=None,
        *, armor_for_hit: ArmorSlotPolicy | None = None,
        incoming_attack: IncomingAttack | None = None,
        defense_for_hit=None,
    ) -> int: ...


@dataclass
class Adversary:
    """An adversary's stats plus whatever HP/Stress have been marked so far.

    Used both as a reusable definition (a stat block, at starting state) and as
    a single combatant in a fight - `spawn()` turns the former into the latter.
    """

    name: str
    tier: int
    difficulty: int
    major_threshold: int
    severe_threshold: int
    hp_max: int
    stress_max: int
    attack_modifier: int
    damage_dice: list[DiceGroup] = field(default_factory=list)
    damage_modifier: int = 0

    # The type the stat block prints beside its standard attack - "Warp Blast:
    # Close, 1d12+6 mag". Either of the SRD's two, spelled as the book spells it
    # or with the book's own abbreviation; `content/damage_types.py` matches both.
    #
    # Optional rather than required, which is the one place this differs from
    # `range`. An omitted range would quietly decide how many combatants an area
    # feature reaches - a silent difference in the numbers. An omitted type can
    # only ever fail to apply somebody's resistance, so it leaves the fight
    # exactly as it was before types existed. Every entry states one anyway; the
    # default is a floor, not a licence.
    damage_type: str = ""
    magical_standard_attack: bool = False

    # The range band the stat block prints beside its standard attack - "Claws:
    # Very Close, 1d12+2".
    #
    # No positioning is tracked, so this never decides whether an ordinary attack
    # connects. It matters when a feature turns the standard attack into an area
    # one: the SRD's Ramp Up is "their standard attack against all targets within
    # range", and *within range* is this. Before it was a field, such a feature
    # had to name a band itself, which meant the Cave Ogre's Very Close was
    # written into the feature - so the same feature on a Melee adversary would
    # have swept the wrong band, and every future one would need its own hand-
    # entered copy of a number already printed on the page.
    #
    # Kept as the printed string, the way `items/catalogue.py` keeps a weapon's,
    # so a catalogue entry and an encounter override are the same vocabulary.
    # `attack_band` is the parsed form.
    range: str = "Melee"

    # What this stat block does beyond a standard attack, by name. Implemented
    # in features/adversaries.py, reached through the same dispatch a PC's
    # domain cards use, and reported in the coverage block either way - so a
    # feature nobody has written is visible rather than silently absent.
    features: list[str] = field(default_factory=list)

    # The role the SRD prints beside the tier - "Solo", "Bruiser", "Minion".
    #
    # Carried as data and **never honoured by the fight loop**, because the SRD
    # gives a type no rules of its own: "An adversary's type represents the role
    # they play in a conflict", followed by one descriptive line each ("Bruisers:
    # tough; deliver powerful attacks"). Everything mechanical that sounds like a
    # type is printed as a named *feature* instead - Minion (X), Horde (X),
    # Relentless (X), Slow, Arcane Form, Armored Carapace are all in the SRD's
    # list of example passives, which is where they reach a fight from.
    #
    # It's here because it's on the printed page and a catalogue entry is meant
    # to be checkable against it, and because it's what a reader filters on -
    # Social adversaries are deliberately not ported, and without this the reason
    # would live nowhere.
    type: str = ""

    # Which book this stat block was printed in, or where a homebrew one came
    # from. Never read by the fight loop; it's how a reader tells an as-printed
    # adversary from one of ours.
    publication: str = ""

    hp_marked: int = 0
    stress_marked: int = 0
    # None before the first full track, otherwise whether that moment allowed
    # a Reaction. Clearing Stress cannot recreate that first trigger.
    first_stress_fill_allows_reaction: bool | None = field(
        default=None, init=False, repr=False, compare=False,
    )

    # What content has added to (or taken off) this combatant's Difficulty during
    # the fight. `difficulty` above is the *effective* number and always has been -
    # `spawn` already resolves `Flying (X)` into it - so a bonus granted here
    # reaches every reader of it: a weapon swing, a Spellcast Roll, the area rule's
    # `area_difficulty` and `targets_beaten`, and Hold Them Off measuring a reused
    # roll against a second Difficulty.
    #
    # This record is what keeps that honest rather than lossy, exactly as
    # `PlayerCharacter.trait_bonuses` does for a temporary trait bonus: the stat
    # block's own number stays recoverable by subtraction, and nothing later has to
    # guess whether a 14 was printed or bought mid-fight. The Bard's *Make a Scene*
    # is the first and only source, and it takes 2 *off*, so this can be negative.
    #
    # Not loaded from a catalogue: a stat block describes an adversary walking into
    # a fight, and nothing has been granted yet.
    difficulty_bonuses: int = 0
    revival_forbidden: bool = field(default=False, init=False)
    _pending_defeat: AdversaryDefeat | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def named_features(self) -> list[str]:
        """This stat block's features, namespaced so dispatch can find them.

        The same input the coverage report takes for a PC. Qualified because a
        catalogue's feature names are not unique across kinds - see
        content/names.py - and because "adversary:Relentless" is what a reader
        of the coverage block needs to see to know which Relentless is missing.
        """
        return [qualified(ADVERSARY, name) for name in self.features]

    @property
    def is_defeated(self) -> bool:
        """True once every HP is marked - adversaries just leave the fight.

        No death move, no unconscious state: the SRD's death rules are a PC
        thing, and for balance purposes an adversary that's out is out.
        """
        return self.hp_marked >= self.hp_max

    @property
    def attack_band(self) -> "Range":
        """This adversary's printed range, as the band the area rule works in.

        Content that sweeps "within range" reads this rather than naming a band,
        so one feature is correct on every stat block that carries it. Raises on
        an unrecognised band, which the catalogue has already rejected at load -
        the check is here too because an `Adversary` built directly in code
        never went through it.
        """
        return band_named(self.range)

    @property
    def hp_unmarked(self) -> int:
        """HP not yet marked - the party side's vocabulary, on the GM side too.

        Damage *marks* HP in Daggerheart, so both sides of the table answer the
        question the same way and nothing anywhere says "HP left".
        """
        return max(self.hp_max - self.hp_marked, 0)

    @property
    def stress_unmarked(self) -> int:
        """Stress slots still free - what a feature's cost has to fit into."""
        return max(self.stress_max - self.stress_marked, 0)

    def spawn(self, **overrides) -> "Adversary":
        """An independent copy at starting state, with any stat overrides applied.

        One definition can back several combatants in the same fight, so each
        one needs its own HP/Stress to mark and its own damage_dice list.
        Overrides are how an encounter tunes a stat block without touching the
        definition - `JAGGED_KNIFE_BANDIT.spawn(hp_max=7, damage_modifier=3)`.

        **Difficulty-modifying features are resolved here**, into the number,
        rather than being consulted on every roll made against this adversary -
        the SRD's `Flying (X)` is the case, and `content/registry.py`'s
        `difficulty_bonus` says why. The bonus lands on top of whatever the
        encounter overrode, so tuning the printed Difficulty and carrying the
        feature are independent.

        The consequence to know: this is a **definition-to-combatant** step and
        spawning a combatant again would apply the bonus a second time. Nothing
        does, and nothing should - `spawn` is called on a catalogue entry.
        """
        changes = {
            "damage_dice": list(self.damage_dice),
            "features": list(self.features),
            "hp_marked": 0,
            "stress_marked": 0,
            # Per-fight state, so a fresh combatant starts with none of it, the
            # same way its HP and Stress tracks do.
            "difficulty_bonuses": 0,
        }
        changes.update(overrides)
        spawned = replace(self, **changes)
        spawned.difficulty += total_difficulty_bonus(spawned)
        return spawned

    def evolve(self, into: "Adversary") -> None:
        """Become a different stat block, in place, keeping what has been marked.

        SRD 2.0 prints an **Evolution** as a sub-block under the adversary it
        belongs to - the Mountain Troll's "Enraged Mountain Troll" loses two
        features, gains a Difficulty, gains an Action and replaces its standard
        attack. Ruled by the user as a change to *this* combatant rather than as a
        swap for a fresh one: the same object stays on the field, so every
        condition, token, targeting memory and granted activation keyed to its
        `id()` survives, and so does the damage the party has already done.

        `into` is a **spawned** copy of the evolved catalogue entry, so the two
        forms are both ordinary JSON records that stay checkable against the page
        and neither is written into Python. Everything that describes the stat
        block is taken from it; everything that describes the state of *this*
        fight - `hp_marked`, `stress_marked` - is deliberately left alone.

        Note `hp_max` is taken from the evolved form, which is what the page
        implies where it states one. If an evolution's `hp_max` were lower than
        the HP already marked the adversary would arrive defeated, which is the
        honest reading of a form that is simply frailer; no printed evolution does
        that, and the Troll's is identical either side.

        The Difficulty is copied whole rather than added to, since `into` came
        through `spawn` and has already had any `difficulty_bonus` resolved into
        it - adding here would count the evolved form's own passives twice. What
        *is* carried across is `difficulty_bonuses`, which is the fight's own
        record rather than the stat block's: a Troll Distracted by a Bard is still
        Distracted after it enrages, and the condition is still sitting on it
        waiting to give the 2 back.
        """
        self.name = into.name
        self.type = into.type
        self.difficulty = into.difficulty + self.difficulty_bonuses
        self.major_threshold = into.major_threshold
        self.severe_threshold = into.severe_threshold
        self.hp_max = into.hp_max
        self.stress_max = into.stress_max
        self.attack_modifier = into.attack_modifier
        self.damage_dice = list(into.damage_dice)
        self.damage_modifier = into.damage_modifier
        self.damage_type = into.damage_type
        self.range = into.range
        self.features = list(into.features)

    def preview_attack(
        self, target: AttackObject, fight, *, damage_dice=None, damage_modifier=None,
        fear: int = 0, stress: int = 0, stress_after_hit: bool = False,
        checks_advantage: bool = False, area: Range | None = None, area_limit: int | None = None,
    ) -> AttackPreview:
        """Preview an ordinary damage roll without running any resolution hooks."""
        base = mean_damage(
            self.damage_dice if damage_dice is None else damage_dice,
            self.damage_modifier if damage_modifier is None else damage_modifier,
        )
        stress_available = self.stress_unmarked - (0 if stress_after_hit else stress)

        def damage_at(damage_target, advantage):
            expected = base if damage_dice is not None else preview_standard_attack_damage(
                self, damage_target, fight, base, advantage,
            )
            bonus, spent = preview_adversary_damage_bonuses(
                self, damage_target, fight, stress_available, checks_advantage,
            )
            return expected + bonus, spent

        expected, bonus_stress = damage_at(target, AdvantageState.NONE)
        if area is not None:
            # The roll is shared. Resolution uses the first PC actually hit as
            # the damage-hook context, or the dome if no PC was hit. Preview
            # just the adjustment to the dome's roll, never damage dealt to PCs.
            expected += sum(
                chance * (damage_at(at, advantage)[0] - expected)
                for chance, at, advantage in self._preview_area_comparisons(
                    target, fight, area, area_limit, checks_advantage,
                )
            )
        return AttackPreview(expected, fear, min(stress + bonus_stress, self.stress_unmarked))

    def _preview_area_comparisons(self, dome, fight, band, limit, checks_advantage):
        from combat.policy import adversary_attack_advantage

        for reach_chance, pcs in object_area_pc_outcomes(band, fight, limit):
            if not pcs or not can_preview_area_comparisons(
                self, pcs, fight, checks_advantage=checks_advantage,
            ):
                # If content can alter the comparison, leave that content to
                # resolution and use the read-only dome context for this branch.
                continue
            advantage = (
                adversary_attack_advantage(self, pcs[0], fight)
                if checks_advantage else AdvantageState.NONE
            )
            earlier_hit = 0.0
            for pc in pcs:
                # Every PC compares the same roll, so the first PC we beat gets
                # only the faces that did not already beat an earlier Evasion.
                hit = d20_success_chance(self.attack_modifier, pc.evasion, advantage)
                if hit > earlier_hit:
                    yield reach_chance * (hit - earlier_hit), pc, advantage
                    earlier_hit = hit
            if earlier_hit < 1:
                yield reach_chance * (1 - earlier_hit), dome, advantage

    def _damage_for(
        self, dice, modifier, attack_roll, target, fight, *, standard=False, landed_costs=None,
    ):
        """Roll this attack's damage, letting content add to it first.

        `dice`/`modifier` default to the stat block's, so a feature that hits
        with something other than the printed attack - the Bear's Bite at
        3d4+10 - passes its own rather than reimplementing the roll.

        **That default is also the discriminator** for content that replaces the
        standard attack's dice: `dice is None` means "the printed attack", which
        is exactly what `Horde (X)` and `Pack Tactics` say they change. A feature
        that brought its own dice is never asked, since "instead of their standard
        damage" says nothing about a different attack.

        `total_damage_bonus` is asked here, which is "before rolling damage" and
        after the hit is known, exactly where the Construct's Overload wants to
        be offered its Stress. The standard-attack swap sits in the same window
        for the same reason: Pack Tactics pays out a Fear on a *successful*
        standard attack, and asking before the roll would pay for a miss.
        """
        if dice is None:
            swapped = standard_attack_damage(self, target, attack_roll, fight)
            if swapped is not None:
                dice, modifier = swapped

        # What this adversary's own features add, plus what the **rest of the
        # field** adds to its swing - the Redcap Candlemaker's Torchbearer lights
        # the pack up. The second is the GM-side twin of `damage_bonus`, which is
        # holder-scoped and so could only ever reach its own holder's dice; see
        # `ally_damage_bonus`. Whether the two are in range is the feature's own
        # business, answered by the area rule. Asked generically, and nothing here
        # knows what any of it is.
        bonus = (
            total_damage_bonus(self, target, fight)
            + total_ally_damage_bonus(self, target, fight)
            if fight is not None
            else 0
        )
        return roll_damage(
            dice_groups=[
                *(self.damage_dice if dice is None else dice),
                *total_extra_damage(
                    self, target, attack_roll, fight, standard=standard, landed_costs=landed_costs,
                ),
            ],
            modifier=(self.damage_modifier if modifier is None else modifier) + bonus,
            is_critical=attack_roll is not None and attack_roll.is_critical,
        )

    def type_of_damage(self, stated=None):
        """The type this attack deals, defaulting to the stat block's own.

        The same arrangement `damage_dice` and `direct` already use, and it says
        the same rule the SRD writes for damage: a feature that states its own
        type on the page passes it - the Construct's Death Quake is magic
        whatever the Construct's fists are - and one that says nothing deals the
        printed attack's type.

        Public, and the one place that rule lives. `attack` and `area_attack`
        call it for their callers, but a feature that rolls damage without going
        through either - a reflection, a splash, a countdown volley - has to ask
        it directly rather than reading `damage_type` off the stat block itself,
        so the fallback can never be spelled two different ways.

        **Content can override the printed attack's type**, which is what the
        Spellblade's `Arcane Steel` does ("considered both physical and magic").
        Asked only when nothing was stated, so it reaches the standard attack and
        never a feature that brought its own type - the same discriminator
        `standard_damage` uses for dice.
        """
        if stated is not None:
            return stated
        overridden = standard_attack_damage_type(self)
        return self.damage_type if overridden is None else overridden

    def _dealt(self, damage_roll, target, fight, *, action_actor=None) -> int:
        """The damage this roll actually delivers, after anything multiplies it.

        Separate from the roll because the roll is what was *thrown* and this is
        what *lands*: the Jagged Knife Kneebreaker's `I've Got 'Em` doubles what
        its allies deal to a creature it has Restrained, and that doubling has to
        happen before the target's thresholds see the number - doubling after
        would double the HP marked instead, which is a far larger effect.

        Asked of the field rather than of either combatant, since the content
        doing it belongs to neither. See `content/registry.py`'s
        `damage_multiplier`.

        **Floored once, at the end.** A multiplier can be a fraction - the Young
        Dryad's `Voice of the Forest` halves what its rallied allies deal - and
        rounding after everything has multiplied is what keeps a halving and a
        doubling on the same attack from depending on which was applied first.
        Half rounds down, following every other halving in the codebase.
        """
        multiplier = incoming_damage_multiplier(target, self, fight, action_actor=action_actor)
        return int(damage_roll.total * multiplier)

    def area_attack(
        self,
        targets: list,
        advantage_state: AdvantageState = AdvantageState.NONE,
        fight=None,
        damage_dice=None,
        damage_modifier=None,
        direct: bool | None = None,
        damage_type=None,
        *,
        defer_miss_reactions: bool = False,
        magical: bool | None = None,
        target_bonuses: dict[int, int] | None = None,
        target_advantages: dict[int, AdvantageState] | None = None,
        intercepted_target: Target | None = None,
        critical_minimum: int = 20,
        standard: bool = False,
    ) -> tuple[AttackResult, list]:
        """One attack roll measured against every target's Evasion.

        The shape the SRD's area features take: "make an attack against all
        targets in front of them within Close range. Targets the Ogre succeeds
        against take 1d10+2." One roll, one damage roll, applied to everyone it
        beat - the same reading `Hold Them Off` already uses for reusing a roll.

        Returns the result and the targets actually struck, since callers need
        the count: several features hand the GM a Fear for beating more than one.

        The party is offered a forced reroll here exactly as it is for a
        single-target attack, and for the same reason - the roll hasn't been read
        yet, so replacing it is indistinguishable from having rolled that way. The
        PC handed to the dispatch is whoever the roll hit who is closest to
        going down, so a miss against a near-death PC cannot prompt a reroll.

        A spotlight action defers miss reactions to the turn policy so the
        feature and the turn's on-hit effects can finish resolving first.
        """
        armor_for_hit = None
        if fight is not None:
            if intercepted_target is not None:
                armor_for_hit = fight.take_intercepted_attack_armor(self, intercepted_target)
            fight.discard_attack_interception(self)
        objects = list({
            id(target): target for target in targets
            if isinstance(target, AttackObject) and target.intact
        }.values())
        targets = [
            target for target in targets if not isinstance(target, AttackObject)
            and (fight is None or not fight.attack_targeting_is_blocked(target))
        ]
        if not targets and not objects:
            return AttackResult(attack_roll=None, damage_roll=None), []
        incoming = IncomingAttack(self, (*objects, *targets))

        kind = damage_type_named(self.type_of_damage(damage_type))
        evasions = {
            id(target): target.evasion + total_evasion_bonus(target, self, fight)
            for target in targets
        }
        prevented = {id(target) for target in targets if prevents_incoming_attack(target, fight)}
        compared_targets = [target for target in targets if id(target) not in prevented]
        attack_roll, struck, rolled_misses, comparisons = (
            self._roll_against_area(
                compared_targets, evasions, advantage_state, fight,
                target_bonuses or {}, target_advantages or {}, critical_minimum, standard=standard,
            )
            if compared_targets else (None, [], (), {})
        )
        misses = list(rolled_misses)
        damage_roll = None
        marked = pc_marked = 0
        if struck or objects:
            landed_costs = []
            damage_roll = self._damage_for(
                damage_dice, damage_modifier, attack_roll,
                struck[0] if struck else objects[0], fight, standard=standard, landed_costs=landed_costs,
            )
            if direct is None and struck:
                direct = deals_direct_damage(self, fight)
            multipliers = {id(target): incoming_damage_multiplier(target, self, fight) for target in struck}

            def amount_for(roll, target):
                if roll.is_critical and not comparisons[id(target)].is_critical:
                    roll = replace(roll, is_critical=False)
                return int(roll.total * multipliers[id(target)])

            preview_divisor = 2 if incoming_attack_halved(self, fight, preview=True) else 1
            damage_roll = force_adversary_damage_reroll(
                self, damage_roll, struck, fight, kind,
                amount_for=lambda roll, target: amount_for(roll, target) // preview_divisor,
            )
            threats = {
                id(target): DamageThreat.against(target, amount_for(damage_roll, target), kind, fight)
                for target in struck
            }
            if self.attack_is_magical(magical, damage_type) and MagicalEffect(self).interrupted(
                fight, threats.values(),
            ):
                return AttackResult(
                    attack_roll, None, interrupted=True, incoming_attack=incoming,
                ), []
            blocked = [
                target for target in struck
                if threats[id(target)].prevents_hit(fight)
            ]
            blocked_ids = {id(target) for target in blocked}
            struck = [target for target in struck if id(target) not in blocked_ids]
            misses.extend((target, comparisons[id(target)]) for target in blocked)
            if struck:
                for commit in landed_costs:
                    commit(self, struck[0], fight)
            divisor = 2 if (objects or struck) and incoming_attack_halved(self, fight) else 1
            for target in objects:
                damage = replace(damage_roll, is_critical=False)
                dealt = self._dealt(damage, target, fight) // divisor
                marked += target.take_damage(dealt)
                if fight is not None:
                    fight.note(
                        f"{self.name} hits {target.name} for {dealt} "
                        f"({target.hp_marked}/{target.hp_max} HP marked)"
                    )
            for target in struck:
                threat = threats[id(target)]
                dealt = threat.amount // divisor
                pc_marked += threat.deal(
                    incoming, fight, amount=dealt, direct=direct,
                    armor_for_hit=armor_for_hit if target is intercepted_target else None,
                )
                if fight is not None:
                    fight.note(
                        f"{self.name} hits {target.name} for {dealt} "
                        f"({target.hp_marked}/{target.hp_max} HP marked)"
                    )
                    if not target.is_conscious:
                        fight.note(f"{target.name} avoids death and drops unconscious")

        if not struck and not objects:
            damage_roll = None
        area_misses = tuple(AreaMiss(target, roll, kind) for target, roll in misses) + tuple(
            AreaMiss(target, None, kind) for target in targets if id(target) in prevented
        )
        if fight is not None and not defer_miss_reactions:
            incoming.finish(fight)
            self.offer_area_miss_reactions(area_misses, fight)
        return AttackResult(
            attack_roll, damage_roll, marked + pc_marked,
            area_misses=area_misses, automatic_hit=bool(objects),
            area_pc_hits=tuple(struck), area_pc_hp_marked=pc_marked,
            incoming_hit=bool(objects or struck),
            incoming_attack=incoming,
            standard=standard,
        ), [*objects, *struck]

    def _roll_against_area(
        self, targets, evasions, advantage_state, fight, target_bonuses, target_advantages,
        critical_minimum, *, standard=False,
    ):
        """Resolve the shared d20 and its reroll offers against PCs only."""
        # The same passive bonus a single-target swing gets; see `attack_roll_bonus`.
        # Asked about the first target, since the hook's registrants key on the
        # attacker's own state rather than on who is being swept.
        sweeps_at = self.attack_modifier + total_attack_roll_bonus(
            self, targets[0], fight
        )

        # Draw an extra d20 if any comparison needs one. Unaffected PCs still
        # compare the first die alone.
        advantages = {
            id(target): combined(
                target_advantages.get(id(target), advantage_state),
                target_disadvantage(target, fight, attack=True),
            )
            for target in targets
        }
        extra_advantage = AdvantageState.NONE

        def compared(roll, target):
            return replace(
                roll, evasion=evasions[id(target)],
                advantage_state=combined(advantages[id(target)], extra_advantage),
                modifier=sweeps_at + target_bonuses.get(id(target), 0),
            )

        def swing():
            rolled_with = next(
                (state for value in advantages.values()
                 if (state := combined(value, extra_advantage)) is not AdvantageState.NONE),
                AdvantageState.NONE,
            )
            return roll_d20(
                modifier=sweeps_at,
                advantage_state=rolled_with,
                critical_minimum=critical_minimum,
            )

        initial = swing()
        threatened = min(
            [target for target in targets if compared(initial, target).is_success] or targets,
            key=lambda target: target.hp_unmarked,
        )

        def remake_miss(advantage):
            nonlocal extra_advantage
            extra_advantage = advantage
            return compared(swing(), threatened)
        # Reroll content sees the comparison for the PC it is protecting.
        # The result returned to the area attack still succeeds on any hit.
        attack_roll = force_adversary_reroll(
            self,
            threatened,
            compared(initial, threatened),
            lambda: compared(swing(), threatened),
            fight,
            remake_miss=remake_miss if standard else None,
        )
        comparisons = [(target, compared(attack_roll, target)) for target in targets]
        struck = [target for target, roll in comparisons if roll.is_success]
        attack_roll = max(
            (roll for _, roll in comparisons),
            key=lambda roll: (roll.is_success, roll.is_critical, roll.total - roll.evasion),
        )
        misses = tuple(
            (target, roll) for target, roll in comparisons if not roll.is_success
        )
        return attack_roll, struck, misses, {id(target): roll for target, roll in comparisons}

    def offer_area_miss_reactions(self, misses: tuple[AreaMiss, ...], fight) -> None:
        """Offer each recorded miss after the sweep and its hit effects settle."""
        shuffled = list(misses)
        random.shuffle(shuffled)
        for miss in shuffled:
            fight.note(f"{self.name} misses {miss.target.name} ({miss.roll})")
            apply_attack_missed(miss.target, self, miss.roll, fight, area_miss=miss)

    def roll_attack_against(
        self, target: Target, advantage_state: AdvantageState, fight,
        *, attack_modifier=None, critical_minimum: int = 20, standard=False,
    ):
        """Resolve one incoming Attack Roll, without rolling or dealing damage."""
        # Snapshot these once: asking again on a forced reroll could spend a
        # one-attack modifier such as Ferocity twice.
        evasion = target.evasion + total_evasion_bonus(target, self, fight)
        if prevents_incoming_attack(target, fight):
            return None
        swings_at = (
            self.attack_modifier if attack_modifier is None else attack_modifier
        ) + total_attack_roll_bonus(self, target, fight)
        advantage_state = combined(
            advantage_state, target_disadvantage(target, fight, attack=True),
        )

        def swing(extra=AdvantageState.NONE):
            return roll_d20(
                modifier=swings_at, evasion=evasion, advantage_state=combined(advantage_state, extra),
                critical_minimum=critical_minimum,
            )

        roll = force_adversary_reroll(
            self, target, swing(), swing, fight, remake_miss=swing if standard else None,
        )
        if not roll.is_success:
            apply_attack_failed(self, target, roll, fight)
        return roll

    def attack(
        self,
        target: Target | AttackObject,
        advantage_state: AdvantageState = AdvantageState.NONE,
        fight=None,
        damage_dice=None,
        damage_modifier=None,
        direct: bool | None = None,
        damage_type=None,
        attack_modifier=None,
        *,
        uses_action_target: bool = True,
        magical: bool | None = None,
        deals_damage: bool = True,
        action_actor=None,
        fixed_damage: int | None = None,
        standard: bool = False,
        critical_minimum: int = 20,
        before_damage=None,
    ) -> AttackResult:
        """Standard attack: d20 + attack_modifier against the target's Evasion.

        `attack_modifier` overrides the stat block's, for a feature whose printed
        text moves the roll itself rather than the damage - the Falcon's *Dive
        Bomb* "gains a +2 bonus to the attack and damage rolls". It is the fourth
        override in this signature and the only one that had been missing: dice,
        flat damage, directness and type could all be stated by a feature, and the
        one number a feature could not state was how well it swings. Content
        passes the whole modifier rather than a delta, the way `damage_modifier`
        already does.

        On a hit, rolls this adversary's damage dice plus its flat modifier and
        applies the total to the target. Adversaries whose attack does something
        a plain roll can't express need their own function alongside their
        definition; nothing does yet.

        `fight` is handed to the target rather than used here: a PC's damage
        responses can depend on state that only lives for the length of a fight
        (Unstoppable's die), and the target has no other way to reach it. It
        stays optional so a damage calculation can still be tested on its own.

        The one thing `fight` *is* used for here is reaching the party: content
        that can force this adversary to re-make its roll belongs to a PC, not to
        the PC being swung at, so the dispatch is asked party-wide. Nothing in
        this module knows which content that is.

        A reaction choosing its own target passes `uses_action_target=False`,
        so it cannot claim a pending substitution from the spotlight action.
        `fixed_damage` supplies an already determined amount, with no damage
        dice, bonuses to the pool, or critical dice bonus.
        `standard` identifies the printed attack, rather than a feature attack
        that happens to use the printed damage dice.
        """
        landed_costs = []

        def attack_damage(roll):
            if fixed_damage is not None:
                return DamageRollResult([], [], fixed_damage)
            return self._damage_for(
                damage_dice, damage_modifier, roll, target, fight, standard=standard,
                landed_costs=landed_costs,
            )

        if isinstance(target, AttackObject):
            if not target.intact:
                return AttackResult(None, None)
            damage = attack_damage(None)
            divisor = 2 if incoming_attack_halved(self, fight) else 1
            marked = target.take_damage(
                self._dealt(damage, target, fight, action_actor=action_actor) // divisor
            )
            return AttackResult(
                None, damage, marked, automatic_hit=True, incoming_attack=IncomingAttack(self, (target,)),
            )
        if fight is not None and fight.attack_targeting_is_blocked(target):
            return AttackResult(None, None)
        incoming = IncomingAttack(self, (target,))

        armor_for_hit = (
            fight.take_intercepted_attack_armor(action_actor or self, target)
            if fight is not None and uses_action_target else None
        )

        attack_roll = self.roll_attack_against(
            target, advantage_state, fight, attack_modifier=attack_modifier,
            critical_minimum=critical_minimum, standard=standard,
        )
        if attack_roll is None:
            return AttackResult(None, None, incoming_hit=False, incoming_attack=incoming)
        if not attack_roll.is_success:
            return AttackResult(attack_roll, None, incoming_hit=False, incoming_attack=incoming)

        if not deals_damage:
            incoming_attack_halved(self, fight)  # A successful condition-only attack spends it.
            return AttackResult(attack_roll, None, incoming_hit=True, incoming_attack=incoming,
                                standard=standard)

        replacement = None
        if standard:
            replacement = offer_standard_hit_replacement(self, target, attack_roll, fight)
        damage_roll = (
            DamageRollResult([], [], replacement.amount) if replacement is not None
            else attack_damage(attack_roll)
        )
        # Whether this attack is direct - no Armor Slot may be marked against it -
        # is a question for the attacker's features, asked generically. Nothing
        # here knows that the Cave Ogre's Bone Breaker is what answers it.
        #
        # Stated explicitly by a feature whose *own* attack is direct without any
        # passive granting it, which is the Dire Wolf's Hobbling Strike. Unstated
        # still means "whatever this adversary's features say", so the two don't
        # interfere - the same arrangement `area_attack` already uses.
        if direct is None:
            direct = deals_direct_damage(self, fight)
        kind = replacement.damage_type if replacement is not None else self.type_of_damage(damage_type)
        multiplier = incoming_damage_multiplier(target, self, fight, action_actor=action_actor)
        if fixed_damage is None and replacement is None:
            preview_divisor = 2 if incoming_attack_halved(self, fight, preview=True) else 1
            damage_roll = force_adversary_damage_reroll(
                self, damage_roll, [target], fight, kind,
                amount_for=lambda roll, _: int(roll.total * multiplier) // preview_divisor,
            )
        amount = int(damage_roll.total * multiplier)
        threat = DamageThreat.against(target, amount, kind, fight)
        if self.attack_is_magical(magical, damage_type) and MagicalEffect(self).interrupted(
            fight, (threat,),
        ):
            return AttackResult(attack_roll, None, interrupted=True, incoming_attack=incoming)
        if threat.prevents_hit(fight):
            return AttackResult(attack_roll, None, incoming_hit=False, incoming_attack=incoming)
        for commit in landed_costs:
            commit(self, target, fight)
        if replacement is not None:
            replacement.commit(incoming)
        if incoming_attack_halved(self, fight):
            amount //= 2
        if before_damage is not None:
            before_damage(target)
        marked = threat.deal(
            incoming, fight, amount=amount, direct=direct, armor_for_hit=armor_for_hit,
        )
        return AttackResult(
            attack_roll=attack_roll, damage_roll=damage_roll, hp_marked=marked,
            incoming_attack=incoming,
            standard=standard,
        )

    def attack_is_magical(self, magical, stated_damage_type=None) -> bool:
        if magical is not None:
            return magical
        # A feature supplying its own type must identify its effect explicitly.
        # Otherwise this is the stat block's printed standard attack.
        return stated_damage_type is None and self.magical_standard_attack

    def gain_difficulty_bonus(self, amount: int) -> int:
        """Move this combatant's Difficulty for the length of the fight.

        The GM-side twin of `PlayerCharacter.gain_trait_bonus`, and it exists for
        the same reason: Difficulty is read in half a dozen places, and a feature
        that changes it should reach all of them rather than one. The number moves
        and `difficulty_bonuses` remembers by how much, so the printed value stays
        recoverable.

        `amount` may be negative - the Bard's *Make a Scene* is a -2 - and the
        result is floored at zero, since a Difficulty below nothing is a number
        every roll beats and the SRD prints no such thing.

        **Returns what was actually granted**, which the floor can make smaller
        than what was asked for. That return value is the only safe thing to undo
        with: giving back a flat 2 after a floor swallowed one of them would leave
        an adversary *harder* to hit than the Bard found it.

        Additive if called twice, which is what two sources of the same penalty
        would be. What takes a bonus away is whoever granted it calling this with
        the opposite sign; for a condition that is its `on_end`.
        """
        granted = max(amount, -self.difficulty)
        self.difficulty += granted
        self.difficulty_bonuses += granted
        return granted

    def mark_hp(self, amount: int, fight=None, *, source=None, attack=False,
                allows_revival=True) -> None:
        was_defeated = self.is_defeated
        self._mark_hp(amount, fight)
        if fight is not None and not was_defeated and self.is_defeated:
            self.revival_forbidden = not allows_revival
            defeat = self._defeat(source, attack, allows_revival)
            apply_defeated(defeat, fight)
            self._finish_defeat(defeat, fight)

    def _mark_hp(self, amount: int, fight) -> None:
        before = self.hp_marked
        self.hp_marked = min(before + amount, self.hp_max)
        apply_hp_marked(self, self.hp_marked - before, fight)

    def _finish_defeat(self, defeat, fight) -> None:
        apply_caused_defeat(defeat, fight)
        if self.is_defeated and self._pending_defeat is defeat:
            self._pending_defeat = None
            fight.release_conditions_from(self)
            apply_ally_defeated(self, fight)

    def _defeat(self, source, attack=False, allows_revival=True):
        defeat = AdversaryDefeat(
            self, source, attack, allows_revival, self.stress_unmarked == 0,
        )
        self._pending_defeat = defeat
        return defeat

    def clear_hp(self, amount: int) -> None:
        if not self.revival_forbidden:
            self.hp_marked = max(self.hp_marked - amount, 0)
            if not self.is_defeated:
                self._pending_defeat = None

    def mark_stress(self, amount: int, fight=None, *, source=None, attack=False) -> None:
        """Mark Stress this adversary is being *forced* to take.

        Per the SRD: "When a character must mark 1 or more Stress but can't, they
        mark 1 HP instead." **That rule applies on both sides of the table**, which
        is the user's ruling - it is not a PC rule, and this method used to clamp at
        `stress_max` and silently lose the overflow. One HP for the whole
        unmarkable requirement rather than one per Stress that wouldn't fit,
        matching `PlayerCharacter.mark_stress` exactly, so the two sides answer the
        question the same way.

        No death check, because adversaries have none: `is_defeated` is simply every
        HP marked, and an adversary stressed out of the fight leaves it the same way
        a damaged one does.

        For a *voluntary* cost - a feature that says "mark a Stress" - use
        `spend_stress` instead. The SRD keeps the two apart: a move requiring Stress
        simply can't be used when the track is full, and must never fall through
        to HP.

        `fight` is optional and is here only so content can be told this happened -
        the Elk's *Bolt* bolts when it marks a Hit Point **or a Stress**. It is
        never used for anything else, which is why it can be left off: a caller
        without one still marks the Stress correctly and simply announces nothing.
        See `content/registry.py`'s `on_stress_marked`.
        """
        # Content that ignores forced Stress outright - the Spellbound Armor's
        # Tireless. Asked first, because a refusal stops the overflow into a Hit
        # Point as well as the marking: the Armor prints `Stress: None`, so without
        # this every forced Stress would cost it an HP, which is the opposite of
        # what the page says. Nothing here knows what answers.
        if fight is not None and refuses_stress(self, amount, fight):
            return

        free = self.stress_max - self.stress_marked
        was_defeated = self.is_defeated
        self._mark_available_stress(min(amount, free), fight)
        if amount > free:
            self._mark_hp(1, fight)

        # Announced after the marking has settled, so content keyed on "marks its
        # last Stress" sees a full track. Told the amount *asked for* rather than
        # the amount that fitted; see the hook. Nothing here knows what answers.
        if fight is not None:
            apply_stress_marked(self, amount, fight)

            if self.is_defeated and not was_defeated:
                defeat = self._defeat(source, attack)
                apply_defeated(defeat, fight)
                self._finish_defeat(defeat, fight)

    def clear_stress(self, amount: int) -> None:
        self.stress_marked = max(self.stress_marked - amount, 0)

    def can_spend_stress(self, amount: int = 1) -> bool:
        """Whether this adversary can pay a feature's Stress cost.

        The SRD is explicit about where it comes from: "If a feature requires the
        GM to spend Stress to activate it, the Stress must come from the adversary
        whose feature is being activated." So this is per-adversary, not a pool.

        Same shape as a PC's voluntary Stress cost, and the same rule - a feature
        whose Stress can't be paid simply isn't available, with no fallback to
        marking HP. That fallback belongs to being *forced* to mark Stress, which
        is `mark_stress` and which several party cards do to an adversary (Death
        Grip, Voice of Dread, Terrify, Night Terror). The two are kept apart on
        this side of the table exactly as they are on the PC's.
        """
        return self.stress_marked + amount <= self.stress_max

    def will_spend_stress(self, amount: int = 1) -> bool:
        """Whether this adversary is hurt enough to pay an **Action**'s Stress cost.

        SIMULATION RULE - policy. `can_spend_stress` answers whether the slots
        exist; this answers whether the GM would spend them, and the two are
        deliberately separate questions. An adversary hoards its last Stress
        while it is healthy and empties the track as it gets closer to going
        down, so a stat block's Stress reads as how much desperation it has in
        it rather than as a budget spent the moment a fight starts.

        The rule, with X the Stress slots still free before this cost is paid:

            hp_unmarked <= X ** 2 + 1

        So with three slots free an adversary spends at 10 or fewer unmarked HP,
        with two at 5 or fewer, and its last slot only at 2 or fewer - the same
        line `NEAR_DEATH_HP_UNMARKED` draws on the party side, which is where
        the +1 comes from. A cost of more than one slot is measured at the last
        slot it would mark, since that is the one that has to be affordable.

        In practice almost every ported tier 1 adversary clears the first
        threshold immediately (three free slots against 9 HP or fewer) and then
        has to be wounded for the rest, which is the intended shape. The Bear is
        the exception worth knowing: 7 HP against only two Stress means it can't
        Bite until it is down to 5 unmarked HP.

        **Reactions do not consult this.** A reaction fires when its trigger
        happens or not at all, so gating it on how hurt the adversary is would
        mean discarding the trigger rather than choosing a moment - which is a
        different decision from the one this rule is about. Reaction features
        call `can_spend_stress` directly.
        """
        if not self.can_spend_stress(amount):
            return False
        slots_left_after = self.stress_unmarked - amount
        return self.hp_unmarked <= (slots_left_after + 1) ** 2 + 1

    def will_spend_hp(self, amount: int = 1) -> bool:
        """Whether this adversary would pay a feature's cost in its **own HP**.

        SIMULATION RULE - policy. The Minor Chaos Elemental's Sickening Flux is
        the first feature in the catalogue that costs HP rather than Stress or
        Fear, and the Stress-desperation rule doesn't reach it.

        The ruling is that HP is spent on the same reading as Stress, with one
        guard: **never the last HP**. Worth being plain about what that comes to,
        because the two halves are not equally load-bearing. The desperation test
        asks whether `hp_unmarked` has fallen to `X**2 + 1` with X the slots left
        after paying - and when the pool being spent *is* the HP track, that
        reduces to `hp_unmarked <= hp_unmarked**2 + 1`, which is true of every
        adversary alive. So the rule that actually bites is the guard: an
        adversary will spend HP freely, from full health, and stops one short of
        killing itself.

        That is deliberate rather than a degenerate case. Such a feature is a
        trade the stat block offers - the Elemental buys the whole party going
        Vulnerable with a slice of its own life - and a GM would take it early,
        when there is still a fight left to win with it.
        """
        return self.hp_unmarked - amount >= 1

    def spend_stress(self, amount: int = 1, fight=None) -> bool:
        """Pay a feature's Stress cost; return whether it went through."""
        if not self.can_spend_stress(amount):
            return False
        self._mark_available_stress(amount, fight)
        return True

    def _mark_available_stress(self, amount: int, fight) -> None:
        self.stress_marked += amount
        if amount > 0 and self.stress_unmarked == 0 and self.first_stress_fill_allows_reaction is None:
            self.first_stress_fill_allows_reaction = fight is None or not fight.cannot_react(self)

    @property
    def is_vulnerable(self) -> bool:
        """Adversaries are never Vulnerable of their own accord.

        A PC becomes Vulnerable by marking their last Stress; nothing in the SRD
        does that to an adversary, so the only route here is content applying the
        condition, which `FightState.is_vulnerable` asks about separately. This
        exists so both sides answer the same question rather than the caller
        having to know which kind of combatant it is holding.
        """
        return False

    def take_damage(
        self, amount: int, fight=None, direct: bool = False, damage_type=None,
        *, source=None, attack=False, critical=False, bonuses_prepared=False,
        damage_events: list[DamageDealt] | None = None, recipient_resolved=False,
    ) -> int:
        """Resolve the hit and return only the HP marked."""
        return self.resolve_damage(
            amount, fight, direct, damage_type, source=source, attack=attack,
            critical=critical, bonuses_prepared=bonuses_prepared,
            damage_events=damage_events,
            recipient_resolved=recipient_resolved,
        ).hp_marked

    def resolve_damage(
        self, amount: int, fight=None, direct: bool = False, damage_type=None,
        *, source=None, attack=False, critical=False, bonuses_prepared=False,
        damage_events: list[DamageDealt] | None = None, recipient_resolved=False,
    ) -> DamageImpact:
        """Resolve one damage instance, tracking mitigation separately from HP.

        Same rule, and same threshold-to-HP-marked math, as
        PlayerCharacter.take_damage - dice/damage.py's own docstring notes
        damage resolution is shared by PCs and adversaries alike. Duplicated
        here rather than factored into a shared base class for now; revisit
        if a third caller needs the same logic.

        The two damage-response hooks are consulted in the same order the PC
        side uses them: softening first, then hardening, so content that fires
        "when this adversary marks HP" is measured against what the hit finally
        cost. Adversaries mark no Armor Slots - they have none - so there is no
        equivalent of the PC's free slot before either.

        `fight` is passed through to both, the way a PC's is, for content whose
        effect only exists for the length of a fight.

        `direct` is accepted and ignored: direct damage means no Armor Slot may
        be marked against it, and adversaries have no Armor Slots to begin with.
        It's in the signature so both sides satisfy one Target protocol.

        Type defenses apply before thresholds, as for PCs, but odd halved
        damage rounds up here in the PCs' favor.
        """
        # Resolved once and carried, exactly as `PlayerCharacter.take_damage`
        # does: the type answers the resistance and is then handed to the two
        # damage-response hooks, where the Construct's physical-only Weak
        # Structure reads it.
        kind = damage_type_named(damage_type)

        # Whether this adversary was already down before the hit landed, so the
        # defeat below can be announced on the *transition* rather than on every
        # later hit against a body - `Won't Stay Dead` means an adversary can be
        # attacked after `is_defeated` first goes true.
        was_defeated = self.is_defeated

        if fight is not None and amount > 0 and not bonuses_prepared:
            dice = total_instance_dice(source, self, fight, attack=attack)
            if dice:
                amount += roll_damage(dice, is_critical=critical).total
        if amount > 0 and not recipient_resolved:
            recipient = damage_recipient(self, fight)
            if recipient is not self:
                return recipient.resolve_damage(
                    amount, fight, direct, kind, source=source, attack=attack, critical=critical,
                    bonuses_prepared=True, damage_events=damage_events, recipient_resolved=True,
                )
        rolled_amount = amount
        amount = reduced(amount, resistance_to(self, kind, fight), round_up=True)
        if amount <= 0:
            hp_to_mark = 0
        elif amount >= self.severe_threshold:
            hp_to_mark = 3
        elif amount >= self.major_threshold:
            hp_to_mark = 2
        else:
            hp_to_mark = 1

        hp_to_mark = soften_damage(self, amount, hp_to_mark, fight, kind, attack=attack)
        hp_to_mark = harden_damage(self, amount, hp_to_mark, fight, kind)
        got_through = hp_to_mark > 0

        # Party content that turns HP this adversary would mark into Stress -
        # Grace's Grace-Touched. Asked after both severity hooks, so it sees what
        # the hit finally costs rather than what it started at, and before the
        # marking, which is the whole point. Clamped to the hit and to the Stress
        # track: content asking for more than either is not a way to mark negative
        # HP or to overflow a track. Nothing here knows what any of it is.
        converted = min(
            max(marked_as_stress_instead(self, hp_to_mark, fight), 0),
            hp_to_mark,
            self.stress_unmarked,
        )
        if converted:
            self.mark_stress(converted, fight)
            hp_to_mark -= converted

        self._mark_hp(hp_to_mark, fight)

        defeat = (self._defeat(source, attack)
                  if not was_defeated and self.is_defeated else None)

        # And the rest of the GM's own side, which the holder-scoped hook above
        # cannot reach - the Sawtoothed Gillbeast's Feeding Frenzy turns on
        # anything bleeding nearby, its own allies included. The mirror of the
        # party's `ally_on_damaged`, announced from both places a combatant can be
        # wounded; see `adversary_on_damaged`.
        if fight is not None:
            damage = DamageDealt(self, source, amount, kind, attack, rolled_amount, was_defeated)
            apply_adversary_damage_reactions(damage, hp_to_mark, defeat, fight)
            apply_adversary_on_damaged(self, amount, hp_to_mark, fight)
            if defeat is not None:
                self._finish_defeat(defeat, fight)
            if damage_events is None:
                apply_damage_dealt(damage, fight)
            else:
                damage_events.append(damage)
        else:
            apply_on_damaged(self, amount, hp_to_mark, fight, False, kind)
        return DamageImpact(hp_to_mark, got_through, rolled_amount)
