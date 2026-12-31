"""Facts delivered as combat resolves, not stored in turn state."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AdversaryDefeat:
    target: object
    source: object = None
    attack: bool = False
    allows_revival: bool = True
    stress_full: bool = False


@dataclass(frozen=True)
class DamageDealt:
    target: object
    source: object
    amount: int
    damage_type: object
    attack: bool
    rolled_amount: int
    target_already_defeated: bool
