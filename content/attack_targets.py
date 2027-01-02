"""Shared target selection policies and attackable objects."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from content.aoe import Range, reach_outcomes, targets_reached

if TYPE_CHECKING:
    from adversaries.adversary import Adversary
    from characters.player_character import PlayerCharacter


def focus_fire_target(candidates: Iterable["Adversary"]) -> "Adversary":
    """Pick the adversary with the most marked HP, breaking ties in input order.

    The caller supplies eligible candidates and handles an empty field.
    """
    return max(candidates, key=lambda adversary: adversary.hp_marked)


@dataclass(eq=False)
class AttackObject:
    """An attackable object is not a combatant and does not take Spotlights."""

    name: str
    major_threshold: int
    severe_threshold: int
    hp_max: int
    on_break: Callable[[], None]
    occupants: tuple["PlayerCharacter", ...] = ()
    hp_marked: int = 0

    @property
    def intact(self) -> bool:
        return self.hp_marked < self.hp_max

    def take_damage(self, amount: int) -> int:
        if not self.intact or amount <= 0:
            return 0

        if amount >= self.severe_threshold:
            hp = 3
        elif amount >= self.major_threshold:
            hp = 2
        else:
            hp = 1
        return self.mark_hp(hp)

    def mark_hp(self, hp: int) -> int:
        if not self.intact:
            return 0
        marked = min(hp, self.hp_max - self.hp_marked)
        self.hp_marked += marked
        if not self.intact:
            self.on_break()
        return marked


def targetable_pcs(fight) -> list:
    """Conscious PCs available for a non-attack action's target selection.

    As with exposed attack targets without a dome, a cloak protects the
    individual, not the whole party: if everyone is cloaked, use the whole list.
    """
    conscious = fight.conscious_party
    visible = [pc for pc in conscious if not fight.cannot_be_targeted(pc)]
    return visible or conscious


def exposed_pcs(fight, *, include_cloaked=False) -> list:
    """Keep the caller's Cloaked policy unless a dome is available instead."""
    pcs = [pc for pc in fight.conscious_party if not fight.attack_targeting_is_blocked(pc)]
    visible = [pc for pc in pcs if not fight.cannot_be_targeted(pc)]
    if fight.intact_attack_objects:
        return visible
    return pcs if include_cloaked else visible or pcs


def _area_pcs(fight, include_cloaked, wounded_first):
    pcs = exposed_pcs(fight, include_cloaked=include_cloaked)
    if wounded_first:
        pcs.sort(key=lambda pc: pc.hp_marked, reverse=True)
    return pcs


def object_area_pc_outcomes(band: Range, fight, limit: int | None):
    """Possible PC targets of a sweep that reserves its first place for a dome."""
    pcs = _area_pcs(fight, include_cloaked=False, wounded_first=True)
    for probability, reached in reach_outcomes(band, len(pcs) + 1):
        reached = max(1, reached)
        if limit is not None:
            reached = min(reached, limit)
        yield probability, pcs[:reached - 1]


def adversary_area_targets(
    band, fight, primary=None, *, include_cloaked=True, limit=None, wounded_first=True,
) -> list:
    """Snapshot a sweep's targets, reserving one place for the chosen object."""
    pcs = _area_pcs(fight, include_cloaked, wounded_first)

    objects = [primary] if isinstance(primary, AttackObject) and primary.intact else []
    reach = targets_reached(band, len(pcs) + len(objects))
    if limit is not None:
        reach = min(reach, limit)
    return objects + pcs[: reach - len(objects)]
