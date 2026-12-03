import random
from unittest.mock import call, patch

from dice import roll_damage, DiceGroup


def test_die_count_matches_the_group():
    result = roll_damage([DiceGroup(count=3, sides=6)])
    assert len(result.die_results[0]) == 3


def test_each_group_rolls_its_own_die_count_and_size():
    with patch("random.randint", side_effect=lambda low, high: high) as randint:
        result = roll_damage([DiceGroup(2, 8), DiceGroup(1, 4)])

    assert randint.call_args_list == [call(1, 8), call(1, 8), call(1, 4)]
    assert result.die_results == [[8, 8], [4]]


def test_zero_count_group_rolls_nothing():
    result = roll_damage([DiceGroup(0, 6)])
    assert result.die_results == [[]]


def test_modifier_and_is_critical_pass_through_unchanged():
    result = roll_damage([DiceGroup(1, 6)], modifier=4, is_critical=True)
    assert result.modifier == 4
    assert result.is_critical is True


def test_reproducible_under_a_fixed_seed():
    random.seed(42)
    first = roll_damage([DiceGroup(2, 8), DiceGroup(1, 4)], modifier=3)
    random.seed(42)
    second = roll_damage([DiceGroup(2, 8), DiceGroup(1, 4)], modifier=3)
    assert first == second
