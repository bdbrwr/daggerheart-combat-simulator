import random
from unittest.mock import call, patch

import pytest

from dice import roll_duality, AdvantageState


def test_default_hope_and_fear_dice_are_d12s():
    with patch("random.randint", side_effect=lambda low, high: high) as randint:
        result = roll_duality()

    assert randint.call_args_list == [call(1, 12), call(1, 12)]
    assert (result.hope_die_result, result.fear_die_result) == (12, 12)


def test_custom_die_sizes_are_respected():
    with patch("random.randint", side_effect=lambda low, high: high) as randint:
        result = roll_duality(hope_die=20, fear_die=4)

    assert randint.call_args_list == [call(1, 20), call(1, 4)]
    assert (result.hope_die_result, result.fear_die_result) == (20, 4)


def test_advantage_die_absent_when_state_is_none():
    result = roll_duality(advantage_state=AdvantageState.NONE)
    assert result.advantage_die_result is None


@pytest.mark.parametrize("state", [AdvantageState.ADVANTAGE, AdvantageState.DISADVANTAGE])
def test_advantage_or_disadvantage_adds_one_d6(state):
    with patch("random.randint", side_effect=lambda low, high: high) as randint:
        result = roll_duality(advantage_state=state)

    assert randint.call_args_list == [call(1, 12), call(1, 12), call(1, 6)]
    assert result.advantage_die_result == 6


def test_no_help_dice_by_default():
    result = roll_duality()
    assert result.help_dice_results is None


def test_help_dice_count_matches_input():
    result = roll_duality(help_dice=[6, 6, 4])
    assert len(result.help_dice_results) == 3


def test_help_dice_respect_each_die_size():
    with patch("random.randint", side_effect=lambda low, high: high) as randint:
        result = roll_duality(help_dice=[6, 20])

    assert randint.call_args_list == [call(1, 12), call(1, 12), call(1, 6), call(1, 20)]
    assert result.help_dice_results == [6, 20]


def test_modifier_and_difficulty_pass_through_unchanged():
    result = roll_duality(modifier=3, difficulty=15)
    assert result.modifier == 3
    assert result.difficulty == 15


def test_reproducible_under_a_fixed_seed():
    random.seed(123)
    first = roll_duality(help_dice=[6], advantage_state=AdvantageState.ADVANTAGE)
    random.seed(123)
    second = roll_duality(help_dice=[6], advantage_state=AdvantageState.ADVANTAGE)
    assert first == second
