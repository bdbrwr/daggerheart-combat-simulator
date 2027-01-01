"""Resolution boundaries for incoming attacks and interruptible magic."""

from dataclasses import dataclass, field

from content.attack_targets import AttackObject
from content.damage_types import DamageDefense, DamageType, damage_type_named, reduced
from content.registry import (
    apply_attack_missed,
    apply_incoming_attack_damage,
    apply_on_hit,
    damage_defense,
    interrupt_magical_effect,
    prevents_incoming_hit,
)


@dataclass(frozen=True)
class DamageThreat:
    """One announced damage instance, with one reach/defense check for the hit."""

    target: object
    amount: int
    kind: DamageType | frozenset[DamageType] | None
    defense: DamageDefense

    @classmethod
    def against(cls, target, amount, kind, fight, *, preview=False):
        kind = damage_type_named(kind)
        defense = damage_defense(target, kind, fight, party=True, preview=preview)
        return cls(target, amount, kind, defense)

    @property
    def defended_amount(self) -> int:
        return 0 if self.defense.immune else reduced(self.amount, self.defense.resistance)

    def prevents_hit(self, fight) -> bool:
        return prevents_incoming_hit(self.target, self.defended_amount, fight)

    def deal(self, attack, fight, *, amount=None, direct=False, armor_for_hit=None) -> int:
        return self.target.take_damage(
            self.amount if amount is None else amount, fight, direct=direct, damage_type=self.kind,
            incoming_attack=attack, armor_for_hit=armor_for_hit, defense_for_hit=self.defense,
        )


@dataclass(frozen=True)
class MagicalEffect:
    source: object

    def interrupted(self, fight, threats=(), damage_type=None) -> bool:
        """Check announced damage before armor, without resolving any consequences."""
        if fight is None:
            return False
        party = {id(pc) for pc in fight.conscious_party}
        announced = []
        for threat in threats:
            if not isinstance(threat, DamageThreat):
                target, raw_amount = threat
                if id(target) not in party or raw_amount <= 0:
                    continue
                threat = DamageThreat.against(target, raw_amount, damage_type, fight, preview=True)
            if id(threat.target) in party:
                announced.append(threat)
        return bool(announced) and interrupt_magical_effect(self.source, tuple(announced), fight)


@dataclass
class IncomingAttack:
    attacker: object
    targets: tuple
    other_attackers: tuple = ()
    _damaged: list = field(default_factory=list)
    _hp_marked: set[int] = field(default_factory=set)
    resolved_hit_riders: set[str] = field(default_factory=set)
    _finished: bool = field(default=False, init=False)

    def includes(self, target) -> bool:
        return any(member is target for member in self.targets)

    def record_damage(self, target) -> None:
        if not self.damaged(target):
            self._damaged.append(target)

    def damaged(self, target) -> bool:
        return any(recipient is target for recipient in self._damaged)

    def record_hp_marked(self, target) -> None:
        self._hp_marked.add(id(target))

    def marked_hp(self, target) -> bool:
        return id(target) in self._hp_marked

    def finish(self, fight) -> None:
        if self._finished:
            return
        self._finished = True
        for target in self._damaged:
            apply_incoming_attack_damage(self, target, fight)
            for attacker in self.other_attackers:
                apply_incoming_attack_damage(IncomingAttack(attacker, self.targets), target, fight)


def finish_adversary_attack(attacker, target, result, fight) -> None:
    """Run hit riders, delayed damage responses, then holder-specific miss reactions."""
    incoming = result.incoming_attack
    if incoming is not None:
        attacker = incoming.attacker
    if result.hit and target is not None:
        if result.area_pc_hits and not isinstance(target, AttackObject):
            target = next((pc for pc in result.area_pc_hits if pc is target), result.area_pc_hits[0])
        apply_on_hit(attacker, target, result, fight)
    if incoming is not None:
        incoming.finish(fight)
    if result.area_misses is not None:
        attacker.offer_area_miss_reactions(result.area_misses, fight)
    elif result.made_an_attack and not result.hit and not result.interrupted:
        apply_attack_missed(target, attacker, result.attack_roll, fight)
