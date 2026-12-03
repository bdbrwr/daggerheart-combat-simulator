import random
from unittest.mock import call, patch

import pytest

from dice import roll_d20, AdvantageState


@pytest.mark.parametrize(
    ("state", "count"),
    [(AdvantageState.NONE, 1), (AdvantageState.ADVANTAGE, 2), (AdvantageState.DISADVANTAGE, 2)],
)
def test_advantage_state_determines_the_number_of_d20s(state, count):
    with patch("random.randint", side_effect=lambda low, high: high) as randint:
        result = roll_d20(advantage_state=state)

    assert randint.call_args_list == [call(1, 20)] * count
    assert result.die_results == [20] * count


def test_modifier_and_evasion_pass_through_unchanged():
    result = roll_d20(modifier=4, evasion=15)
    assert result.modifier == 4
    assert result.evasion == 15


def test_reproducible_under_a_fixed_seed():
    random.seed(77)
    first = roll_d20(advantage_state=AdvantageState.ADVANTAGE)
    random.seed(77)
    second = roll_d20(advantage_state=AdvantageState.ADVANTAGE)
    assert first == second
