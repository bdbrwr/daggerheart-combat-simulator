"""Read-only scoring data for attacks against objects."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AttackPreview:
    """Damage conditional on committing to the attack, before any thresholds."""

    expected_damage: float
    fear: int = 0
    stress: int = 0

    @property
    def priority(self) -> tuple[float, int, int]:
        # Comparing Stress first puts free attacks ahead of Fear-only attacks,
        # and both ahead of any attack that spends Stress.
        return -self.expected_damage, self.stress, self.fear
