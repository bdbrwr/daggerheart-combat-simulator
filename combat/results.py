"""Outcomes of a resolved action, shared by both sides of a fight.

A PC attacking an adversary and an adversary attacking a PC produce the same
shape of outcome - an attack roll, plus a damage roll if it landed - even
though the two roll against different numbers with different dice (duality vs
d20). One result type for both keeps a simulation loop from having to care
which side of the table an attack came from.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dice.d20 import D20RollResult
from dice.damage import DamageRollResult
from dice.duality import DualityRollResult

if TYPE_CHECKING:
    from characters.player_character import PlayerCharacter
    from content.damage_types import DamageType
    from content.incoming import IncomingAttack


@dataclass(frozen=True)
class AreaMiss:
    """One target's miss on a shared adversary attack roll."""

    target: "PlayerCharacter"
    roll: D20RollResult | None
    damage_type: "DamageType | frozenset[DamageType] | None"


@dataclass(frozen=True)
class DamageImpact:
    hp_marked: int
    # Whether damage survived mitigation, before HP can be converted to Stress.
    got_through: bool
    amount_before_defenses: int | None = None


@dataclass(frozen=True)
class AttackDamage:
    """Damage from a single-target Attack Roll, before and after defense."""

    roll: DualityRollResult
    # Amount the original target received before type defenses and thresholds.
    amount: int
    damage_type: "DamageType | frozenset[DamageType] | None"
    got_through: bool


@dataclass(frozen=True)
class AttackResult:
    """Outcome of one action: the attack roll if there was one, the damage if it hit.

    `attack_roll` is None for an action that used its combatant's spotlight
    without rolling to hit anybody. The SRD has several - the Acid Burrower's
    Earth Eruption bursts out of the ground and makes every PC nearby roll to
    keep their feet, which is a Reaction Roll from *them* and no attack from it.

    Such an action still has to return something rather than declining, because
    returning None means "I passed, offer the spotlight to something else" and
    would hand the adversary a second action in the same turn.
    """

    attack_roll: DualityRollResult | D20RollResult | None
    damage_roll: DamageRollResult | None

    # How many HP the hit actually marked, once thresholds, an Armor Slot and
    # any damage response had their say. Not derivable from `damage_roll`: only
    # the target knows its own thresholds. Content that fires on a landed attack
    # needs the distinction - Unstoppable grows only on a hit that marked 1 or
    # more HP, which is not the same as a hit that dealt damage.
    hp_marked: int = 0

    # When provided, the resolved damage type for the original target. An area
    # roll can deal damage without reaching that target.
    damage_type: "DamageType | frozenset[DamageType] | None" = None

    # For a PC area attack, the total newly marked on adversary HP tracks.
    # Keep the existing hp_marked value for other on-hit consumers.
    area_adversary_hp_marked: int | None = None

    # None for other attacks; an empty tuple means the sweep missed nobody.
    area_misses: tuple[AreaMiss, ...] | None = None

    # An attack can succeed against an object without a to-hit roll.
    automatic_hit: bool = False

    # Separate the PCs from the objects hit by a sweep for creature-only riders.
    area_pc_hits: tuple["PlayerCharacter", ...] = ()
    area_pc_hp_marked: int = 0

    # A Tag Team counts as one action, but each participant reads its outcome
    # with their own roll context (trait and source of a Hope Die override).
    tag_team_rolls: tuple[tuple["PlayerCharacter", DualityRollResult], ...] = ()

    attack_damage: AttackDamage | None = None
    incoming_hit: bool | None = None
    interrupted: bool = False
    incoming_attack: "IncomingAttack | None" = None
    resolution_dispatched: bool = False
    damage_roll_targets: tuple[object, ...] | None = None
    action_effects_applied: bool = False
    standard: bool = False  # A printed adversary attack, not just its damage formula.

    @property
    def copyable_hit(self) -> AttackDamage | None:
        hit = self.attack_damage
        if (
            hit is not None
            and self.damage_roll is not None
            and hit.roll.is_success
            and self.area_adversary_hp_marked is None
            and not self.tag_team_rolls
        ):
            return hit
        return None

    @property
    def made_an_attack(self) -> bool:
        """Legacy reporting predicate for a rolled action or an automatic hit."""
        return self.incoming_hit is not None or self.attack_roll is not None or self.automatic_hit

    @property
    def hit(self) -> bool:
        if self.interrupted:
            return False
        if self.incoming_hit is not None:
            return self.incoming_hit
        return self.automatic_hit or (
            self.attack_roll is not None and self.attack_roll.is_success
        )


@dataclass
class AreaDamage:
    """Track both the existing hit total and the HP the attack actually marked."""

    hp_marked: int = 0
    adversary_hp_marked: int = 0

    def deal(
        self, target, amount: int, fight=None, *, damage_type=None, friendly=False,
        source=None, attack=False, critical=False, recipient_resolved=False,
    ) -> None:
        unmarked = target.hp_unmarked
        if source is not None and not friendly:
            marked = target.take_damage(
                amount, fight, damage_type=damage_type, source=source,
                attack=attack, critical=critical,
                **({"recipient_resolved": True} if recipient_resolved else {}),
            )
        else:
            marked = target.take_damage(amount, fight, damage_type=damage_type)
        self.record(marked, unmarked, friendly=friendly)

    def record(self, marked: int, unmarked: int, *, friendly=False) -> None:
        self.hp_marked += marked
        if not friendly:
            self.adversary_hp_marked += min(marked, unmarked)

    def result(self, attack_roll, damage_roll, *, damage_type=None) -> AttackResult:
        return AttackResult(
            attack_roll=attack_roll,
            damage_roll=damage_roll,
            hp_marked=self.hp_marked,
            damage_type=damage_type,
            area_adversary_hp_marked=self.adversary_hp_marked,
        )
