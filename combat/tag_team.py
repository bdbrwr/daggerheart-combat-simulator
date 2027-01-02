"""Selecting, rolling, and resolving a pair of offensive actions."""

from dataclasses import replace
from itertools import product
import random

from combat.results import AttackResult
from content.action_cost import action_roll_hope_cost, reserve_action_roll
from content.conditions import BEFORE_AN_ACTION_ROLL
from content.damage_types import damage_type_named, types_in
from content.offense import OffensiveOption, finish_attack
from content.registry import apply_damage_dealt
from content.aoe import targets_beaten
from content.pc_resolution import (
    begin_attack, check_attack_targets, compared, finish_pc_action, redirect_landed_hits,
)
from content.registry import (
    apply_final_spellcast,
    adjust_damage_pool,
    apply_ally_on_hit,
    apply_attack_missed,
    apply_before_attacked,
    apply_weapon_attack_attempt,
    apply_on_attacked,
    apply_on_hit,
    DamagePool,
    forced_party_target,
    offensive_spell_options,
    preview_tag_team_hope_die,
    projected_roll_bonus,
    projected_weapon_damage_bonus,
    total_live_difficulty_bonus,
)
from content.rolls import (
    EXPERIENCE_HOPE_FLOOR, clear_experience_utilised, participating_in_tag_team,
    rolling_tag_team_component,
)
from content.spellcast import action_disadvantage, target_disadvantage
from dice.common import combined
from dice.damage import DamageRollResult, DiceGroup
from dice.duality import DualityOutcome
from items.weapons import staged_weapon_attack

TAG_TEAM = "Tag Team Roll"
INITIATION_COST = 3


def _weapon_option(pc, target, fight, available_hope, experience_bonus):
    if not pc.primary_weapon or fight.cannot_swing(pc):
        return None
    weapon = pc.equipped_primary_weapon
    experience = max((entry["modifier"] for entry in pc.experiences), default=0)
    uses_experience = bool(pc.experiences) and available_hope >= EXPERIENCE_HOPE_FLOOR
    pool = adjust_damage_pool(
        pc, weapon,
        DamagePool([DiceGroup(pc.proficiency, weapon.damage_die)], 0, weapon.damage_modifier),
        fight, names=weapon.named_features,
    )
    extra_damage, stress_cost = projected_weapon_damage_bonus(pc, target, fight, weapon)
    return OffensiveOption(
        start=lambda: staged_weapon_attack(
            pc, weapon, target, fight=fight, tag_team=True,
            bonus=experience_bonus(pc, fight),
        ),
        modifier=pc.traits[weapon.trait]
        + projected_roll_bonus(pc, target, fight, weapon.trait)
        + projected_roll_bonus(pc, target, fight, weapon.trait, names=weapon.named_features)
        + (experience if uses_experience else 0),
        difficulty=target.difficulty + total_live_difficulty_bonus(target, pc, fight),
        dice=tuple(pool.dice_groups), damage_bonus=pool.modifier + extra_damage,
        drop_lowest=pool.drop_lowest,
        advantage=combined(
            action_disadvantage(pc, weapon.trait, fight), target_disadvantage(target, fight, attack=True),
        ),
        hope_cost=int(uses_experience), stress_cost=stress_cost, weapon=weapon,
        hope_die=preview_tag_team_hope_die(pc, fight),
    )


def _options(pc, target, fight, hope, experience_bonus):
    hope -= action_roll_hope_cost(pc, fight)
    if hope < 0:
        return
    weapon = _weapon_option(pc, target, fight, hope, experience_bonus)
    if weapon is not None:
        yield weapon
    for option in offensive_spell_options(pc, target, fight, hope=hope):
        if (
            option.hope_cost <= hope
            and (not option.stress_cost or pc.stress_marked + option.stress_cost < pc.stress_max)
            and option.fear_cost <= fight.fear
        ):
            yield replace(option, hope_die=preview_tag_team_hope_die(pc, fight))


def _expected_damage(options):
    left, right = options
    left_damage, right_damage = left.damage, right.damage
    if left.reaction_scale or right.reaction_scale:
        left_distribution = dict(left.roll_distribution)
        right_distribution = dict(right.roll_distribution)
        cumulative_left = cumulative_right = previous = ev = 0.0
        outcome_index = {1: 1, 2: 0, 3: 2}
        for rank in sorted(left_distribution.keys() | right_distribution.keys()):
            cumulative_left += left_distribution.get(rank, 0)
            cumulative_right += right_distribution.get(rank, 0)
            through = cumulative_left * cumulative_right
            category, total = rank
            if category:
                index = outcome_index[category]
                scaled_left = left_damage[index] * (
                    left.reaction_scale(total) if left.reaction_scale else 1
                )
                scaled_right = right_damage[index] * (
                    right.reaction_scale(total) if right.reaction_scale else 1
                )
                ev += (through - previous) * (scaled_left + scaled_right)
            previous = through
        return ev

    # A category wins when both rolls are in that category or below, minus
    # the cases where both are strictly below it.
    left_chances, right_chances = left.chances, right.chances
    previous = left_chances[0] * right_chances[0]
    h1, f1, c1 = left_damage
    h2, f2, c2 = right_damage
    ev = 0
    for index, damage in enumerate((f1 + f2, h1 + h2, c1 + c2), start=1):
        through = sum(left_chances[:index + 1]) * sum(right_chances[:index + 1])
        ev += (through - previous) * damage
        previous = through
    return ev


def _rank_pair(options):
    return (
        round(_expected_damage(options), 12),
        -sum(option.limited_uses for option in options),
        -sum(option.hope_cost for option in options),
        -sum(option.stress_cost for option in options),
    )


def _roll_rank(roll):
    return roll.is_critical, bool(roll.is_success), roll.outcome is DualityOutcome.HOPE, roll.total


def _main_offer(attack, roll, target, fight, events):
    """Advance to the damage against the main target, if there is any."""
    try:
        offer = attack.send(roll)
        while offer.target is not target:
            marked = offer.apply(fight, damage_events=events)
            offer = attack.send(marked)
        return offer, None
    except StopIteration as finished:
        return None, finished.value


def try_tag_team(initiator, target, fight, experience_bonus):
    if (
        initiator.hope_marked < INITIATION_COST
        or id(initiator) in fight.temporary_allies
        or fight.cannot_act(initiator)
        or not fight.can_use_once_per_session(initiator, TAG_TEAM)
        or target.is_defeated
    ):
        return None

    own = list(_options(
        initiator, target, fight, initiator.hope_marked - INITIATION_COST, experience_bonus,
    ))
    if not own:
        return None
    pairings = []
    for partner in fight.conscious_party:
        if partner is initiator or id(partner) in fight.temporary_allies or fight.cannot_act(partner):
            continue
        forced = forced_party_target(partner, fight)
        if forced is not None and forced is not target:
            continue
        options = _options(partner, target, fight, partner.hope_marked, experience_bonus)
        pairs = [
            pair for pair in product(own, options)
            if sum(option.fear_cost for option in pair) <= fight.fear
        ]
        if pairs:
            pairings.append((partner, pairs))
    if not pairings:
        return None

    partner, _ = random.choice(pairings)
    clear_experience_utilised(partner, fight)
    fight.apply_condition_effects(partner, BEFORE_AN_ACTION_ROLL)
    if not partner.is_conscious or fight.cannot_act(partner):
        return None

    # A before-roll condition can change affordability. Nothing has been
    # committed yet, so re-check and choose on the state the two will roll in.
    own = _options(initiator, target, fight, initiator.hope_marked - INITIATION_COST, experience_bonus)
    other = _options(partner, target, fight, partner.hope_marked, experience_bonus)
    ranked = [
        (_rank_pair(pair), pair) for pair in product(own, other)
        if sum(option.fear_cost for option in pair) <= fight.fear
    ]
    if not ranked:
        return None
    best = max(rank for rank, _ in ranked)
    pair = random.choice([pair for rank, pair in ranked if rank == best])

    fight.use_once_per_session(initiator, TAG_TEAM)
    initiator.spend_hope(INITIATION_COST)
    fight.note(f"{initiator.name} and {partner.name} initiate a Tag Team Roll against {target.name}")
    with (reserve_action_roll(initiator, fight), reserve_action_roll(partner, fight),
          participating_in_tag_team(target, initiator, partner)):
        return _resolve(initiator, partner, pair, target, fight)


def _resolve(initiator, partner, pair, target, fight):
    participants = initiator, partner
    begin_attack(initiator, (target,), fight)
    armed = min(
        ((pc, option.weapon) for pc, option in zip(participants, pair) if option.weapon),
        key=lambda entry: entry[1].range != "Melee", default=None,
    )
    if armed is not None:
        apply_weapon_attack_attempt(target, *armed, fight)
        apply_before_attacked(target, *armed, fight)
    attacks = []
    rolled = []
    for pc, option in zip(participants, pair):
        with rolling_tag_team_component(pc, option.delayed_stress_cost):
            attack = option.start()
            rolled.append(next(attack))
        attacks.append(attack)
    shared = max(rolled, key=_roll_rank)
    rolls = tuple(
        replace(shared, trait=own.trait, is_spellcast=own.is_spellcast,
                spell_domain=own.spell_domain,
                hope_die_source=own.hope_die_source)
        for own in rolled
    )
    comparisons = []
    for pc, own, roll in zip(participants, rolled, rolls, strict=True):
        area = own.compared_targets or (target,)
        begin_attack(pc, (foe for foe in area if foe is not target), fight)
        hits = targets_beaten(roll, area) if len(area) > 1 else (
            area if roll.is_success else ()
        )
        comparisons.append((roll, area, hits))
    attempted = {id(foe): foe for _, area, _ in comparisons for foe in area}
    landed = [foe for _, _, hits in comparisons for foe in hits]
    allowed = {
        id(foe) for foe in check_attack_targets(
            initiator, attempted.values(), landed, fight, checked=shared.decoy_checks,
        )
    }
    primary_deflected = shared.is_success and id(target) not in allowed
    recipients = {}
    resolutions = []
    for roll, area, hits in comparisons:
        surviving = [foe for foe in hits if id(foe) in allowed]
        roll = replace(roll, attack_deflected=primary_deflected and not surviving)
        resolutions.append(redirect_landed_hits(
            compared(roll, area, (), attack=True), surviving, fight, recipients=recipients,
        ))
    for pc, roll in zip(participants, resolutions, strict=True):
        if roll.is_spellcast:
            apply_final_spellcast(pc, roll, fight)
    damage_events = []
    hit_target = recipients.get(id(target)) if shared.is_success and not primary_deflected else None
    pending = tuple(
        _main_offer(attack, roll, hit_target, fight, damage_events)
        for attack, roll in zip(attacks, resolutions, strict=True)
    )
    offers = [offer for offer, _ in pending if offer is not None]
    amount = sum(offer.amount for offer in offers)
    kinds = frozenset().union(*(types_in(damage_type_named(offer.damage_type)) for offer in offers))
    marked = 0
    kind = None
    damage = None
    if offers:
        kind = next(iter(kinds)) if len(kinds) == 1 else kinds or None
        marked = hit_target.take_damage(
            amount, fight, damage_type=kind, source=initiator, attack=True,
            critical=shared.is_critical, damage_events=damage_events, recipient_resolved=True,
        )
        damage = DamageRollResult([], [], amount)

    results = [
        finish_attack(attack, marked, fight, damage_events=damage_events) if offer is not None else result
        for attack, (offer, result) in zip(attacks, pending, strict=True)
    ]
    for event in damage_events:
        apply_damage_dealt(event, fight)

    successes_seen = set()
    for pc, roll, result in zip(participants, resolutions, results, strict=True):
        if result is not None and result.damage_roll is not None:
            rider_target = hit_target if hit_target is not None else next(iter(roll.successful_targets), target)
            apply_on_hit(pc, rider_target, result, fight)
            apply_ally_on_hit(pc, rider_target, result, fight)
        if result is not None:
            finish_pc_action(
                pc, target, replace(result, attack_roll=roll), fight,
                rolled_targets=roll.successful_targets, successes_seen=successes_seen,
            )

    if primary_deflected or not shared.is_success:
        miss = replace(shared, attack_deflected=primary_deflected)
        apply_attack_missed(target, armed[0] if armed is not None else initiator, miss, fight)
    elif armed is not None:
        attacker, armed_with = armed
        if offers:
            apply_on_attacked(hit_target, attacker, armed_with, amount, marked, fight)
    if primary_deflected:
        secondary = [result for result in results if result is not None and result.damage_roll is not None]
        shared = replace(
            shared, attack_deflected=not bool(allowed), missed_targets=(id(target),),
            successful_targets=tuple(recipients.values()),
        )
        if secondary:
            marked = sum(result.hp_marked for result in secondary)
            damage = DamageRollResult([], [], sum(result.damage_roll.total for result in secondary))
    if offers:
        fight.note(f"Tag Team hits {hit_target.name} for {amount} ({marked} HP marked)")
    elif damage is not None:
        fight.note(f"Tag Team misses {target.name} but hits other targets ({marked} HP marked)")
    elif shared.is_success:
        fight.note(f"Tag Team succeeds without dealing damage to {target.name}")
    else:
        fight.note(f"Tag Team misses {target.name} ({shared})")
    return AttackResult(shared, damage, marked, kind, tag_team_rolls=tuple(zip(participants, resolutions)))
