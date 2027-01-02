"""Shared preparation for explicit Spellcast Rolls and ordinary trait rolls."""

from dataclasses import replace

from dice.common import AdvantageState, combined
from dice.duality import roll_duality

from .action_cost import commit_action_roll
from .aoe import targets_beaten
from .help import help_with_roll
from .pc_resolution import begin_attack, check_attack_targets, compared, redirect_landed_hits
from .rolls import is_tag_team_roll
from .registry import (
    Fight,
    Holder,
    apply_attack_missed,
    apply_final_party_roll,
    apply_final_spellcast,
    granted_action_roll_advantage,
    hope_die_choice_for,
    remake_action_roll,
    total_roll_bonus,
    total_spellcast_bonus,
)

__all__ = ["spellcast", "trait_action_roll"]


def spellcast(
    caster: Holder, target, fight: Fight = None, *, difficulty: int | None = None,
    area: bool = False, domain=None, basic=False, opposed=None, attack=False,
    opponents=(),
):
    """Make an explicit Spellcast Roll, or decline if the caster has no trait."""
    return prepared_action_roll(
        caster,
        target,
        fight,
        getattr(caster, "spellcast_trait", ""),
        None if area and is_tag_team_roll(caster) else difficulty,
        is_spellcast=True, domain=domain, basic=basic,
        opposed=(difficulty is None if opposed is None else opposed) and not opponents,
        attack=attack, opponents=opponents, redirect_attack=attack,
    )


def trait_action_roll(
    actor: Holder,
    target,
    fight: Fight = None,
    *,
    trait: str,
    difficulty: int | None = None,
    opponents=(),
    attack=False,
    weapon=None,
    redirect_attack=False,
):
    """Roll a named trait without Spellcast effects, even if the traits match."""
    return prepared_action_roll(
        actor, target, fight, trait, difficulty, is_spellcast=False,
        opposed=difficulty is None and not opponents,
        opponents=opponents, attack=attack, weapon=weapon, redirect_attack=redirect_attack,
    )


def target_disadvantage(target, fight, *, attack=False):
    if target is not None and fight is not None and fight.is_hidden(target, attack=attack):
        return AdvantageState.DISADVANTAGE
    return AdvantageState.NONE


def trait_disadvantage(actor, trait, fight):
    if fight is not None and fight.disadvantaged_on(actor, trait):
        return AdvantageState.DISADVANTAGE
    return AdvantageState.NONE


def action_disadvantage(actor, trait, fight):
    if fight is not None and fight.disadvantaged_on_actions(actor):
        return AdvantageState.DISADVANTAGE
    return trait_disadvantage(actor, trait, fight)


def _area_comparison(opponents, fight, *, attack):
    defenses = [
        (foe, foe.difficulty, target_disadvantage(foe, fight, attack=attack))
        for foe in opponents
    ]

    def compare(roll_dice, *, advantage_state, difficulty, **inputs):
        states = tuple(
            (id(foe), combined(advantage_state, state)) for foe, _, state in defenses
        )
        swing = next(
            (state for _, state in states if state is not AdvantageState.NONE),
            AdvantageState.NONE,
        )
        roll = roll_dice(advantage_state=swing, difficulty=difficulty, **inputs)
        outcomes = [
            replace(roll, difficulty=against, advantage_state=state)
            for (_, against, _), (_, state) in zip(defenses, states)
        ]
        return replace(
            max(outcomes, key=lambda result: result.total - result.difficulty),
            opposed_advantages=states,
            missed_targets=tuple(
                foe_id for (foe_id, _), result in zip(states, outcomes)
                if attack and result.is_success is False
            ),
        )

    return compare


def pc_reaction_roll(
    actor, trait, difficulty, fight=None, *, source=None, swap_hope_die=False, roll_dice=None,
):
    """Resolve a save without Action Roll preparation, rerolls, or payout."""
    hope_die = {"hope_die": hope_die_choice_for(actor, fight, reaction=True)} if swap_hope_die else {}
    roll = (roll_dice or roll_duality)(
        modifier=actor.traits.get(trait, 0), difficulty=difficulty, trait=trait,
        advantage_state=combined(
            trait_disadvantage(actor, trait, fight), target_disadvantage(source, fight),
        ),
        **hope_die,
    )
    apply_final_party_roll(actor, roll, fight, reaction=True)
    return roll


def prepared_action_roll(
    actor, target, fight, trait, difficulty, *, is_spellcast, compare=None,
    secondary=False, domain=None, basic=False, opposed=False, attack=False, opponents=(),
    weapon=None, redirect_attack=False,
):
    """Prepare once; a comparison can resolve the dice against multiple targets."""
    if not trait or trait not in actor.traits:
        return None
    if not commit_action_roll(actor, fight):
        return None
    if opponents:
        compare = _area_comparison(opponents, fight, attack=attack)

    # Being asked commits the cost of these hooks. Prepare once so that a
    # reroll rethrows dice without repaying for the action.
    helped = help_with_roll(actor, None if secondary else fight)
    modifier = actor.traits[trait]
    if not (secondary or basic):
        modifier += total_roll_bonus(actor, target, fight, trait=trait)
    if is_spellcast and not (secondary or basic):
        modifier += total_spellcast_bonus(actor, target, fight)
    modifier += helped.bonus
    against = target.difficulty if difficulty is None else difficulty
    advantage_state = combined(
        (AdvantageState.NONE if secondary or basic
         else granted_action_roll_advantage(actor, target, fight)),
        action_disadvantage(actor, trait, fight),
        target_disadvantage(target if opposed else None, fight, attack=attack),
    )

    inputs = dict(
        modifier=modifier, difficulty=against, advantage_state=advantage_state,
        help_dice=helped.dice, trait=trait,
    )
    if not secondary:
        inputs["hope_die"] = hope_die_choice_for(actor, fight)

    # A Tag Team component prepares against its target but cannot announce a
    # miss or offer an attack-specific reroll based on a discarded comparison.
    track_attack = attack and not is_tag_team_roll(actor)
    if track_attack:
        begin_attack(actor, opponents or (target,), fight, weapon=weapon)

    def roll():
        result = roll_duality(**inputs) if compare is None else compare(roll_duality, **inputs)
        if is_spellcast:
            result = replace(result, is_spellcast=True, spell_domain=domain)
        if track_attack and compare is None and result.is_success is False:
            result = replace(result, missed_targets=(id(target),))
        return result

    final = remake_action_roll(
        actor, roll(), roll, fight,
        only="secondary_attack" if secondary else "spellcast_rescue" if basic else None,
    )
    if is_spellcast and not secondary and not is_tag_team_roll(actor):
        apply_final_spellcast(actor, final, fight)
    if basic:
        # These casts allow the narrow rescue window without activating other
        # Spellcast-only effects on the spotlight's result.
        final = replace(final, is_spellcast=False)
    if track_attack:
        intended = opponents or (target,)
        ordinary_hits = (
            targets_beaten(final, opponents) if opponents else (target,) if final.is_success else ()
        )
        hits = check_attack_targets(actor, intended, ordinary_hits, fight, checked=final.decoy_checks)
        hit_ids = {id(foe) for foe in hits}
        missed = tuple(foe for foe in intended if id(foe) not in hit_ids)
        final = replace(
            final, missed_targets=tuple(id(foe) for foe in missed),
            attack_deflected=bool(ordinary_hits and not hits),
        )
        if opponents:
            states = dict(final.opposed_advantages)
            for foe in missed:
                apply_attack_missed(
                    foe, actor, replace(final, difficulty=foe.difficulty, advantage_state=states[id(foe)]),
                    fight,
                )
        elif final.is_success is False:
            apply_attack_missed(target, actor, final, fight)
        final = compared(final, intended, hits, attack=True)
        return redirect_landed_hits(final, hits, fight) if redirect_attack else final
    if opponents:
        return compared(final, opponents, targets_beaten(final, opponents), attack=attack)
    if attack or opposed:
        return compared(final, (target,), (target,) if final.is_success else (), attack=attack)
    return final
