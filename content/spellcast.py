"""Shared preparation for explicit Spellcast Rolls and ordinary trait rolls."""

from dataclasses import replace

from dice.duality import roll_duality

from .help import help_with_roll
from .rolls import is_tag_team_roll
from .registry import (
    Fight,
    Holder,
    granted_action_roll_advantage,
    hope_die_choice_for,
    remake_action_roll,
    total_roll_bonus,
    total_spellcast_bonus,
)

__all__ = ["spellcast", "trait_action_roll"]


def spellcast(
    caster: Holder, target, fight: Fight = None, *, difficulty: int | None = None,
    area: bool = False,
):
    """Make an explicit Spellcast Roll, or decline if the caster has no trait."""
    return _action_roll(
        caster,
        target,
        fight,
        getattr(caster, "spellcast_trait", ""),
        None if area and is_tag_team_roll(caster) else difficulty,
        is_spellcast=True,
    )


def trait_action_roll(
    actor: Holder,
    target,
    fight: Fight = None,
    *,
    trait: str,
    difficulty: int | None = None,
):
    """Roll a named trait without Spellcast effects, even if the traits match."""
    return _action_roll(actor, target, fight, trait, difficulty, is_spellcast=False)


def _action_roll(actor, target, fight, trait, difficulty, *, is_spellcast):
    if not trait or trait not in actor.traits:
        return None

    # Being asked commits the cost of these hooks. Prepare once so that a
    # reroll rethrows dice without repaying for the action.
    helped = help_with_roll(actor, fight)
    modifier = actor.traits[trait] + total_roll_bonus(actor, target, fight, trait=trait)
    if is_spellcast:
        modifier += total_spellcast_bonus(actor, target, fight)
    modifier += helped.bonus
    against = target.difficulty if difficulty is None else difficulty
    hope_die = hope_die_choice_for(actor, fight)
    advantage_state = granted_action_roll_advantage(actor, target, fight)

    def roll():
        result = roll_duality(
            modifier=modifier,
            difficulty=against,
            advantage_state=advantage_state,
            hope_die=hope_die,
            help_dice=helped.dice,
            trait=trait,
        )
        return replace(result, is_spellcast=True) if is_spellcast else result

    return remake_action_roll(actor, roll(), roll, fight)
