"""An offensive action can pause after its roll and before damage is applied."""

from dataclasses import dataclass, replace
from collections import Counter
from functools import lru_cache, wraps
from typing import Callable

from combat.results import AttackDamage, AttackResult, DamageImpact
from dice.common import AdvantageState, combined
from dice.damage import DiceGroup, mean_damage

from .aoe import targets_in_area
from .damage_types import damage_type_named
from .pc_resolution import finish_pc_action
from .registry import apply_damage_dealt, projected_roll_bonus
from .rolls import is_tag_team_participant
from .spellcast import action_disadvantage, target_disadvantage


def offensive_area(caster, target, band, fight):
    foes = fight.living_adversaries
    caught = targets_in_area(band, foes)
    if is_tag_team_participant(caster) and any(foe is target for foe in foes):
        return [target, *(foe for foe in caught if foe is not target)][:len(caught)]
    return caught


def meets_area_floor(caster, area, minimum):
    # Once centered on the shared target, a spell can contribute even if the
    # spread roll leaves its sweep below the usual solo willingness floor.
    return len(area) >= (1 if is_tag_team_participant(caster) else minimum)


def area_damage(tally, target, amount, damage_type, *, source, attack=False,
                friendly=False, critical=False):
    unmarked = target.hp_unmarked
    marked = yield DamageOffer(
        target, amount, damage_type, source=source, attack=attack,
        critical=critical,
    )
    tally.record(marked, unmarked, friendly=friendly)
    return marked


@dataclass(frozen=True)
class DamageOffer:
    target: object
    amount: int
    damage_type: object
    single_target_attack: bool = False
    source: object = None
    attack: bool = False
    critical: bool = False
    bonuses_prepared: bool = False
    recipient_resolved: bool = False

    def apply(self, fight, *, damage_events=None) -> int:
        return self.resolve(fight, damage_events=damage_events).hp_marked

    def resolve(self, fight, *, damage_events=None) -> DamageImpact:
        """Read a target's mitigation outcome without reapplying damage."""
        from adversaries.adversary import Adversary

        if isinstance(self.target, Adversary):
            return self.target.resolve_damage(
                self.amount, fight, damage_type=self.damage_type,
                source=self.source, attack=self.attack, critical=self.critical,
                bonuses_prepared=self.bonuses_prepared,
                recipient_resolved=self.recipient_resolved,
                damage_events=damage_events,
            )
        resolve_damage = getattr(self.target, "resolve_damage", None)
        if resolve_damage is not None:
            return resolve_damage(
                self.amount, fight, damage_type=self.damage_type,
            )
        marked = self.target.take_damage(
            self.amount, fight, damage_type=self.damage_type,
        )
        return DamageImpact(marked, bool(marked))

    def attack_damage(self, roll, impact: DamageImpact) -> AttackDamage:
        return AttackDamage(
            roll, self.amount if impact.amount_before_defenses is None else impact.amount_before_defenses,
            damage_type_named(self.damage_type), impact.got_through,
        )

    def resolve_hit(self, roll, damage, fight, *, action_roll=None) -> AttackResult:
        """Resolve a non-staged single-target attack, optionally after a cast gate."""
        impact = self.resolve(fight)
        hit = self.attack_damage(roll, impact)
        return AttackResult(
            action_roll or roll, damage, impact.hp_marked, hit.damage_type,
            attack_damage=hit,
        )


def finish_attack(attack, rolled, fight, *, damage_events=None):
    """Resolve one staged attack normally, using its own roll and damage."""
    hit = None
    events = [] if damage_events is None else damage_events
    try:
        damage = attack.send(rolled)
        while True:
            if damage.single_target_attack:
                impact = damage.resolve(fight, damage_events=events)
                hit = damage.attack_damage(rolled, impact)
                marked = impact.hp_marked
            else:
                marked = damage.apply(fight, damage_events=events)
            damage = attack.send(marked)
    except StopIteration as finished:
        # Source-side reactions see the attack's own consequences (for example
        # Bolt Beacon's Vulnerable). Target damage/defeat reactions are immediate.
        if damage_events is None:
            for event in events:
                apply_damage_dealt(event, fight)
        result = finished.value
        if hit is not None and result is not None:
            return replace(result, attack_damage=hit)
        return result


def play_attack(attack, fight, *, source=None, target=None):
    try:
        roll = next(attack)
    except StopIteration as declined:
        return declined.value
    result = finish_attack(attack, roll, fight)
    return finish_pc_action(source, target, result, fight) if source is not None else result


@dataclass(frozen=True)
class OffensiveOption:
    """Cost and dice known before committing to a staged attack."""

    start: Callable
    modifier: int
    difficulty: int
    dice: tuple[DiceGroup, ...]
    damage_bonus: int = 0
    drop_lowest: int = 0
    hope_die: int = 12
    advantage: AdvantageState = AdvantageState.NONE
    hope_cost: int = 0
    stress_cost: int = 0
    delayed_stress_cost: int = 0
    fear_cost: int = 0
    limited_uses: int = 0
    weapon: object = None
    fear_dice: tuple[DiceGroup, ...] | None = None
    damage_scale: float = 1.0
    reaction_scale: Callable[[int], float] | None = None
    alternate_damage: tuple[float, float, float] | None = None

    @property
    def damage(self) -> tuple[float, float, float]:
        if self.alternate_damage is not None:
            return self.alternate_damage
        mean, maximum = _damage(self.dice, self.damage_bonus, self.drop_lowest)
        fear_mean, _ = _damage(
            self.fear_dice or self.dice, self.damage_bonus, self.drop_lowest,
        )
        return tuple(self.damage_scale * n for n in (mean, fear_mean, mean + maximum))

    @property
    def chances(self) -> tuple[float, float, float, float]:
        return _chances(self.roll_distribution)

    @property
    def roll_distribution(self) -> tuple[tuple[tuple[int, int], float], ...]:
        return _roll_distribution(self.modifier, self.difficulty, self.hope_die, self.advantage)


@lru_cache(maxsize=2048)
def _damage(dice, modifier, drop_lowest):
    faces = [group.sides for group in dice for _ in range(group.count)]
    discardable = [
        group.sides for group in dice if group.discardable for _ in range(group.count)
    ]
    mean = mean_damage(dice, modifier)
    maximum = sum(faces)
    if drop_lowest:
        # E[sum of the k lowest dice] = sum over faces of the number of
        # discarded dice at or above that face, averaged over the dice.
        for face in range(1, max(discardable, default=0) + 1):
            counts = [1.0]
            for sides in discardable:
                below = min(face - 1, sides) / sides
                updated = [0.0] * (len(counts) + 1)
                for count, probability in enumerate(counts):
                    updated[count] += probability * (1 - below)
                    updated[count + 1] += probability * below
                counts = updated
            mean -= sum(max(0, drop_lowest - count) * p for count, p in enumerate(counts))
        maximum -= sum(sorted(discardable)[:drop_lowest])
    return mean, maximum


@lru_cache(maxsize=2048)
def _roll_distribution(modifier, difficulty, hope_die, advantage):
    offsets = (0,) if advantage is AdvantageState.NONE else tuple(
        advantage.value * face for face in range(1, 7)
    )
    possible = hope_die * 12 * len(offsets)
    counts = Counter()
    for hope in range(1, hope_die + 1):
        for fear in range(1, 13):
            for offset in offsets:
                total = hope + fear + modifier + offset
                category = 3 if hope == fear else (
                    2 if hope > fear else 1
                ) if total >= difficulty else 0
                counts[category, total] += 1
    return tuple((rank, count / possible) for rank, count in sorted(counts.items()))


@lru_cache(maxsize=2048)
def _chances(distribution):
    chances = [0.0] * 4
    for (category, _), chance in distribution:
        chances[category] += chance
    return tuple(chances)


def offensive_spell(profile):
    """Make one spell available both normally and as a Tag Team component.

    The profile describes its available damage and costs without committing.
    The staged action yields its roll, then any individual damage offers.
    """
    def decorate(stage):
        @wraps(stage)
        def action(caster, target, fight):
            return play_attack(stage(caster, target, fight), fight, source=caster, target=target)

        def plan(caster, target, fight, *, hope):
            if not caster.spellcast_trait or caster.spellcast_trait not in caster.traits:
                return None
            stats = profile(caster, target, fight, hope)
            if stats is None:
                return None
            return OffensiveOption(
                start=lambda: stage(caster, target, fight),
                modifier=caster.traits[caster.spellcast_trait] + projected_roll_bonus(
                    caster, target, fight, caster.spellcast_trait, spellcast=True,
                ),
                difficulty=stats.pop("difficulty", target.difficulty),
                advantage=combined(
                    action_disadvantage(caster, caster.spellcast_trait, fight),
                    target_disadvantage(target, fight, attack=True),
                ),
                **stats,
            )

        action.offensive_plan = plan
        return action

    return decorate
