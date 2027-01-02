"""Publish a PC's action from its actual comparisons, not its nominated target."""

from dataclasses import replace

from .registry import (
    apply_attack_attempt,
    apply_attack_success,
    apply_on_effect_landed,
    apply_resolved_hit,
    apply_target_success,
    apply_weapon_attack_attempt,
    decoy_deflects,
    damage_recipient,
    denies_critical_bonus,
)


def begin_attack(source, targets, fight, *, weapon=None):
    if fight is not None:
        for target in targets:
            apply_attack_attempt(source, target, fight)
            if weapon is not None:
                apply_weapon_attack_attempt(target, source, weapon, fight)


def compared(roll, targets, successes, *, attack):
    return replace(
        roll, compared_targets=tuple(targets), successful_targets=tuple(successes),
        is_attack=attack,
    )


def deflected_attack(roll, target):
    """Resolve a redirected single-target attack as a miss, keeping its dice."""
    return replace(
        roll, attack_deflected=True, successful_targets=(), missed_targets=(id(target),),
    )


def check_attack_targets(actor, targets, hits, fight, *, checked=None):
    """Return the comparisons that survived target-specific decoys."""
    hits = {id(target) for target in hits}
    checked = {} if checked is None else checked
    result = []
    for target in targets:
        key = id(target)
        hit = key in hits
        if key not in checked:
            checked[key] = decoy_deflects(target, actor, hit, fight)
        if hit and not checked[key]:
            result.append(target)
    return result


def redirect_landed_hits(roll, hits, fight, *, recipients=None):
    """Keep attack comparisons intact while moving each landed hit once."""
    recipients = {} if recipients is None else recipients
    landed, redirects = [], []
    for target in hits:
        key = id(target)
        if key not in recipients:
            recipients[key] = damage_recipient(target, fight)
        recipient = recipients[key]
        landed.append(recipient)
        if recipient is not target:
            redirects.append((target, recipient))
    return replace(roll, successful_targets=tuple(landed), redirected_hits=tuple(redirects))


def deal_reused_hit(actor, target, result, fight, *, damage_type, divisor=1):
    """An existing attack reached another target, not a second attack roll."""
    if not check_attack_targets(
        actor, (target,), (target,), fight, checked=result.attack_roll.decoy_checks,
    ):
        return 0
    target = damage_recipient(target, fight)
    critical = result.attack_roll.is_critical and not denies_critical_bonus(target, actor, fight)
    damage = replace(result.damage_roll.shared_roll, is_critical=critical).total // divisor
    target.take_damage(
        damage, fight, damage_type=damage_type, source=actor, attack=True, critical=critical,
        recipient_resolved=True,
    )
    apply_resolved_hit(actor, target, result, fight)
    apply_target_success(actor, target, result, fight)
    return damage


def finish_pc_action(actor, preferred, result, fight, *, rolled_targets=None,
                     successes_seen=None):
    if fight is None or result is None or result.resolution_dispatched:
        return result
    roll = result.attack_roll
    hits = getattr(roll, "successful_targets", ())
    if not hits:
        return result
    if rolled_targets is None:
        rolled_targets = result.damage_roll_targets
    if rolled_targets is None:
        rolled_targets = hits if result.damage_roll is not None else ()
    rolled_ids = {id(target) for target in rolled_targets}
    if roll.is_attack:
        for target in hits:
            apply_resolved_hit(actor, target, result, fight)
        preferred = roll.hit_recipient(preferred)
        survivor = next(
            (target for target in hits if target is preferred and not target.is_defeated),
            next((target for target in hits if not target.is_defeated), hits[0]),
        )
        apply_attack_success(actor, survivor, result, fight)
    for target in hits:
        if successes_seen is None or id(target) not in successes_seen:
            apply_target_success(actor, target, result, fight)
            if successes_seen is not None:
                successes_seen.add(id(target))
        if id(target) not in rolled_ids:
            apply_on_effect_landed(actor, target, result, fight)
    return replace(result, resolution_dispatched=True)
