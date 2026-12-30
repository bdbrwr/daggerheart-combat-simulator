"""Tests for the hook kinds, the spotlight budget, and the area-effect rule.

There are no turns here to test - only the spotlight, and the one roll that can
pass it. So these check the shape of a spotlight: consumables outside the
budget, a capped number of no-roll abilities, and exactly one roll, with riders
and damage responses free of the count.

The `action` and `free` hooks are exercised against throwaway content declared
here, so these don't break every time a real card is written. The `damage_bonus`
and `on_hit` hooks are exercised against the real Body Basher and Whirlwind.
"""

import json
import random
from pathlib import Path
from unittest.mock import patch

import pytest

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.policy import FREE_BUDGET_ALONE, FREE_BUDGET_BEFORE_A_ROLL, take_pc_turn
from combat.state import FightState
from content import (
    action,
    damage_bonus,
    free,
    hope_die,
    roll_bonus,
    take_action,
    use_free_abilities,
)
from content.aoe import MANY_ADVERSARIES, Range, chance_within, targets_reached
from content.conditions import Condition
from content.names import ADVERSARY, qualified
from content.registry import before_attacked
from dice.common import AdvantageState
from dice.damage import DiceGroup
from items.weapons import attack_with

FIRED: list[str] = []


def _make_character(**overrides) -> PlayerCharacter:
    defaults = dict(
        name="Test PC",
        level=2,
        character_class="Guardian",
        subclass="Stalwart",
        ancestry="Human",
        community="Orderborne",
        traits={"agility": 1, "strength": 3, "finesse": -1, "instinct": 1, "presence": 1, "knowledge": 0},
        evasion=8,
        proficiency=2,
        major_threshold=11,
        severe_threshold=22,
        hp_max=7,
        stress_max=7,
        hope_max=6,
        hope_marked=6,
        armor_max=4,
        primary_weapon="Greatsword",
        secondary_weapon=None,
        armor_item="Irontree Breastplate Armor",
        domain_cards_loadout=[],
        domain_cards_vault=[],
        experiences=[],
        consumables=[],
    )
    defaults.update(overrides)
    return PlayerCharacter(**defaults)


def _make_adversary(**overrides) -> Adversary:
    defaults = dict(
        name="Dummy",
        tier=1,
        difficulty=0,  # every attack lands
        major_threshold=100,
        severe_threshold=200,
        hp_max=500,
        stress_max=3,
        attack_modifier=0,
        damage_dice=[DiceGroup(count=1, sides=4)],
        damage_modifier=0,
    )
    defaults.update(overrides)
    return Adversary(**defaults)


def _state(party, adversaries) -> FightState:
    return FightState(encounter_name="Test", party=party, adversaries=adversaries)


@pytest.fixture(autouse=True)
def _clear_fired():
    FIRED.clear()


# --- Throwaway content, to exercise the hooks without real cards -------------


@free("Test Free A")
def _free_a(holder, fight) -> bool:
    FIRED.append("A")
    return True


@free("Test Free B")
def _free_b(holder, fight) -> bool:
    FIRED.append("B")
    return True


@free("Test Free Declines")
def _free_declines(holder, fight) -> bool:
    FIRED.append("declined")
    return False


@action("Test Action")
def _test_action(holder, target, fight):
    FIRED.append("action")
    return "an-attack-result"


@action("Test Action Two")
def _test_action_two(holder, target, fight):
    FIRED.append("action-two")
    return "the-other-result"


@action("Test Action Declines")
def _test_action_declines(holder, target, fight):
    FIRED.append("action-declined")
    return None


@roll_bonus("Test Weapon Attack Preparation")
def _weapon_roll_bonus(holder, target, fight, trait):
    FIRED.append(f"roll:{trait}:hope={holder.hope_marked}")
    return 2


@damage_bonus("Test Weapon Attack Preparation")
def _weapon_damage_bonus(holder, target, fight):
    FIRED.append("damage")
    return 4


@hope_die("Test Weapon Attack Preparation")
def _weapon_hope_die(holder, fight):
    FIRED.append("hope")
    return 20


@before_attacked(qualified(ADVERSARY, "Test Weapon Attack Interruption"))
def _weapon_interruption(holder, attacker, weapon, fight):
    FIRED.append("target")


# --- The action hook ---------------------------------------------------------


def test_the_first_action_that_wants_the_roll_gets_it():
    pc = _make_character(domain_cards_loadout=["Test Action"])

    assert take_action(pc, _make_adversary(), _state([pc], [])) == "an-attack-result"


def test_content_that_declines_falls_through():
    pc = _make_character(domain_cards_loadout=["Test Action Declines"])

    assert take_action(pc, _make_adversary(), _state([pc], [])) is None
    assert FIRED == ["action-declined"]


def test_loadout_order_does_not_decide_between_two_willing_actions():
    """A loadout is unordered data, so it must never pick the ability.

    Both orderings are asked the same question many times; a first-wins
    implementation would answer one of them identically every single time.
    """
    random.seed(1)
    written_one_way = {
        take_action(
            _make_character(domain_cards_loadout=["Test Action", "Test Action Two"]),
            _make_adversary(),
            _state([], []),
        )
        for _ in range(40)
    }
    written_the_other = {
        take_action(
            _make_character(domain_cards_loadout=["Test Action Two", "Test Action"]),
            _make_adversary(),
            _state([], []),
        )
        for _ in range(40)
    }

    assert written_one_way == {"an-attack-result", "the-other-result"}
    assert written_the_other == written_one_way


def test_an_ability_that_declines_still_lets_another_act():
    pc = _make_character(domain_cards_loadout=["Test Action Declines", "Test Action"])

    assert take_action(pc, _make_adversary(), _state([pc], [])) == "an-attack-result"


def test_a_loadout_with_no_actions_wants_the_weapon():
    pc = _make_character(domain_cards_loadout=["Get Back Up"])

    assert take_action(pc, _make_adversary(), _state([pc], [])) is None


# --- The free hook and the budget --------------------------------------------


def test_free_abilities_stop_at_the_limit():
    pc = _make_character(domain_cards_loadout=["Test Free A", "Test Free B"])

    used = use_free_abilities(pc, _state([pc], []), limit=1)

    assert len(used) == 1
    assert len(FIRED) == 1


def test_which_free_ability_fires_is_not_decided_by_loadout_order():
    random.seed(2)
    pc = _make_character(domain_cards_loadout=["Test Free A", "Test Free B"])

    fired = {
        use_free_abilities(pc, _state([pc], []), limit=1)[0] for _ in range(40)
    }

    assert fired == {"Test Free A", "Test Free B"}


def test_an_ability_that_declines_does_not_spend_from_the_budget():
    pc = _make_character(domain_cards_loadout=["Test Free Declines", "Test Free A"])

    used = use_free_abilities(pc, _state([pc], []), limit=1)

    assert used == ["Test Free A"]  # the decliner never counted


def test_a_limit_of_zero_fires_nothing():
    pc = _make_character(domain_cards_loadout=["Test Free A"])

    assert use_free_abilities(pc, _state([pc], []), limit=0) == []
    assert FIRED == []


def test_the_budget_is_smaller_when_a_roll_will_follow():
    """Two no-roll actions, or one plus the roll that ends the spotlight."""
    assert FREE_BUDGET_BEFORE_A_ROLL == 1
    assert FREE_BUDGET_ALONE == 2


def test_a_spotlight_with_a_roll_allows_one_free_ability():
    random.seed(3)
    pc = _make_character(domain_cards_loadout=["Test Free A", "Test Free B"])
    state = _state([pc], [_make_adversary()])

    take_pc_turn(pc, state)

    assert len(FIRED) == 1


def test_a_spotlight_with_nothing_to_attack_allows_two():
    """No target means no roll, so the wider half of the budget applies."""
    random.seed(3)
    pc = _make_character(domain_cards_loadout=["Test Free A", "Test Free B"])

    assert take_pc_turn(pc, _state([pc], [])) is None
    assert sorted(FIRED) == ["A", "B"]


# --- Riders ------------------------------------------------------------------


@pytest.mark.parametrize(("has_card", "stress", "last_die", "hp_marked", "stress_after"), [
    (False, 0, 4, 1, 0),
    (True, 6, 4, 1, 6),
    (True, 5, 4, 1, 5),
    (True, 0, 10, 2, 1),
])
def test_standard_turn_uses_equipment_overrides(
    tmp_path, has_card, stress, last_die, hp_marked, stress_after
):
    example = Path(__file__).parent.parent / "characters" / "example_character.json"
    sheet = json.loads(example.read_text())
    sheet["proficiency"] = 2
    sheet["traits"]["finesse"] = 3
    sheet["stress"]["marked"] = stress
    sheet["domain_cards"]["loadout"] = ["Not Good Enough"]
    if has_card:
        sheet["domain_cards"]["loadout"].append("Versatile Fighter")
    sheet["equipment"] = {
        "primary_weapon": {"name": "Broadsword", "overrides": {
            "trait": "finesse", "damage_die": 10, "damage_modifier": 2,
            "damage_type": "phy/mag", "features": ["Massive"],
        }},
        "secondary_weapon": {"name": "Broadsword", "overrides": {}},
        "armor": None,
    }
    path = tmp_path / "overridden.json"
    path.write_text(json.dumps(sheet))
    pc = PlayerCharacter.from_json(path)
    target = _make_adversary(features=["Arcane Form"], major_threshold=8)
    state = _state([pc], [target])
    state.apply_condition(pc, Condition(name="Hobbled Finesse", disadvantage_on=("finesse",)))

    # Hope, Fear, Disadvantage, the two Proficiency dice plus Massive's die,
    # then Not Good Enough replaces the 1. Only then may the 4 become a 10.
    with patch("random.randint", side_effect=[8, 6, 2, 1, 4, 5, 7]):
        result = take_pc_turn(pc, state)

    assert result.attack_roll.trait == "finesse"
    assert result.attack_roll.modifier == 3  # Neither weapon contributes Reliable.
    assert result.attack_roll.advantage_state is AdvantageState.DISADVANTAGE
    assert result.damage_roll.dice_groups == [DiceGroup(count=3, sides=10)]
    assert result.damage_roll.die_results == [[7, last_die, 5]]
    assert result.damage_roll.modifier == 2
    assert target.hp_marked == hp_marked  # Arcane Form resists the new damage type.
    assert pc.stress_marked == stress_after


def test_domain_card_attack_and_rider_use_equipment_overrides(tmp_path):
    example = Path(__file__).parent.parent / "characters" / "example_character.json"
    sheet = json.loads(example.read_text())
    sheet["domain_cards"]["loadout"] = ["Forceful Push", "Deadly Focus"]
    sheet["equipment"]["primary_weapon"] = {
        "name": "Broadsword", "overrides": {"trait": "strength", "damage_die": 10},
    }
    path = tmp_path / "overridden.json"
    path.write_text(json.dumps(sheet))
    pc = PlayerCharacter.from_json(path)
    target = _make_adversary()

    # Keep Forceful Push before the plain swing in the offered options.
    with patch("random.shuffle"), patch("random.randint", side_effect=[8, 6, 4, 5, 3]):
        result = take_pc_turn(pc, _state([pc], [target]))

    assert result.attack_roll.trait == "strength"
    assert sorted((group.sides, group.count) for group in result.damage_roll.dice_groups) == [
        (6, 1), (10, pc.proficiency + 1),
    ]


@pytest.fixture
def weapon_attack_combatants():
    pc = _make_character(
        community="Unwritten Community",
        primary_weapon="Broadsword",
        domain_cards_loadout=["Test Weapon Attack Preparation"],
    )
    target = _make_adversary(features=["Test Weapon Attack Interruption"])
    return pc, target


@pytest.mark.parametrize("difficulty", [0, 100], ids=["hit", "miss"])
def test_standard_attack_prepares_holder_inputs_before_the_target_reacts(
    difficulty, weapon_attack_combatants
):
    pc, target = weapon_attack_combatants
    pc.experiences = [{"name": "Veteran", "modifier": 3}]
    target.difficulty = difficulty

    with patch("random.randint", side_effect=[2, 3, 5, 6]):
        result = take_pc_turn(pc, _state([pc], [target]))

    assert FIRED == ["roll:agility:hope=5", "damage", "hope", "target"]
    assert result.attack_roll.modifier == 7  # Agility, Experience, holder bonus, Reliable.
    assert result.attack_roll.hope_die_sides == 20
    assert result.attack_roll.advantage_state is AdvantageState.NONE
    if difficulty == 0:
        assert result.damage_roll.modifier == 4
    else:
        assert result.damage_roll is None


def test_direct_weapon_attack_uses_supplied_inputs_without_holder_preparation(
    weapon_attack_combatants
):
    pc, target = weapon_attack_combatants

    with patch("random.randint", side_effect=[2, 3, 4, 5, 6]):
        result = attack_with(
            pc,
            pc.equipped_primary_weapon,
            target,
            AdvantageState.ADVANTAGE,
            bonus=5,
            damage_bonus=6,
            hope_die=10,
            fight=_state([pc], [target]),
        )

    assert FIRED == ["target"]
    assert result.attack_roll.modifier == 7  # Agility, supplied bonus, Reliable.
    assert result.damage_roll.modifier == 6
    assert result.attack_roll.hope_die_sides == 10
    assert result.attack_roll.advantage_state is AdvantageState.ADVANTAGE


def test_body_basher_adds_strength_to_the_damage_roll():
    random.seed(3)
    plain = _make_character()
    without = take_pc_turn(plain, _state([plain], [_make_adversary()]))

    random.seed(3)
    basher = _make_character(domain_cards_loadout=["Body Basher"])
    with_bonus = take_pc_turn(basher, _state([basher], [_make_adversary()]))

    assert with_bonus.damage_roll.total - without.damage_roll.total == 3


def test_whirlwind_reaches_nobody_in_a_small_fight():
    """Very Close catches n // 3 in total, and the original target is one."""
    random.seed(3)
    pc = _make_character(domain_cards_loadout=["Whirlwind"], hope_marked=6)
    others = [_make_adversary(name=f"Other {i}") for i in range(3)]
    state = _state([pc], [_make_adversary(name="Focus"), *others])

    take_pc_turn(pc, state)

    assert all(other.hp_marked == 0 for other in others)
    assert pc.hope_marked == 6  # no Hope spent on nobody


def test_whirlwind_splashes_once_the_fight_is_crowded():
    random.seed(3)
    pc = _make_character(domain_cards_loadout=["Whirlwind"], hope_marked=6)
    crowd = [_make_adversary(name=f"Other {i}") for i in range(7)]
    state = _state([pc], crowd)

    take_pc_turn(pc, state)

    assert sum(1 for adversary in crowd if adversary.hp_marked) > 1
    assert pc.hope_marked == 5


def test_whirlwind_costs_nothing_without_the_hope_for_it():
    random.seed(3)
    pc = _make_character(domain_cards_loadout=["Whirlwind"], hope_marked=0)
    crowd = [_make_adversary(name=f"Other {i}") for i in range(7)]

    take_pc_turn(pc, _state([pc], crowd))

    assert sum(1 for adversary in crowd if adversary.hp_marked) == 1


# --- The area rule -----------------------------------------------------------
#
# Each band's reach is a base count from the field size and then a *spread roll*
# that can cut it, written as `random.randint(1, N) == N`. So a patched roll
# that always returns the top of its range makes the one-in-N case certain, and
# one that always returns the bottom makes it impossible. Both branches are
# pinned that way rather than sampled: these assert what the rule is, and a test
# in tests/ may never depend on how a die landed.


def _spread_roll_fires() -> float:
    """A draw that always lands in the **first** outcome - the 1-in-N case.

    `targets_reached` draws one `random.random()` and walks `reach_outcomes` in
    order, and every band lists its one-in-N case first - Far falling short, Close
    held to its cap, Very Close spreading past it, Melee bunching. So a draw of
    zero selects that case whatever N is, and these tests never have to know each
    band's odds to control it.

    **Patch `random.random`, not `randint`.** The band rules were rewritten to
    draw once from `reach_outcomes` rather than rolling a die per band, and these
    helpers still patched `randint` afterwards - so they silently controlled
    nothing and the cases below were reading real random draws.
    """
    return 0.0


def _spread_roll_does_not() -> float:
    """A draw that always lands in the last outcome - the ordinary case."""
    return 0.999


def test_far_reaches_everyone_unless_the_field_is_strung_out():
    with patch("content.aoe.random.random", _spread_roll_does_not):
        assert targets_reached(Range.FAR, 5) == 5
    with patch("content.aoe.random.random", _spread_roll_fires):
        assert targets_reached(Range.FAR, 5) == 4
    with patch("content.aoe.random.random", return_value=1.0):
        assert targets_reached(Range.FAR, 5) == 5


def test_close_never_reaches_everyone():
    """True on either branch: the base is bounded by n-1 and capping only lowers it."""
    for roll in (_spread_roll_fires, _spread_roll_does_not):
        with patch("content.aoe.random.random", roll):
            for count in range(2, 12):
                assert targets_reached(Range.CLOSE, count) < count


def test_close_is_three_quarters_until_the_cap_bites():
    with patch("content.aoe.random.random", _spread_roll_does_not):
        assert targets_reached(Range.CLOSE, 8) == 6
    with patch("content.aoe.random.random", _spread_roll_fires):
        assert targets_reached(Range.CLOSE, 8) == 3

    # At four the base is already the cap, so the roll changes nothing.
    for roll in (_spread_roll_fires, _spread_roll_does_not):
        with patch("content.aoe.random.random", roll):
            assert targets_reached(Range.CLOSE, 4) == 3


def test_very_close_is_held_to_two_unless_the_field_spreads():
    # The spread is the *one-in-ten*, so firing the roll is the rare case that
    # lets the full third through - the opposite way round from the other bands.
    with patch("content.aoe.random.random", _spread_roll_fires):
        assert targets_reached(Range.VERY_CLOSE, 9) == 3
    with patch("content.aoe.random.random", _spread_roll_does_not):
        assert targets_reached(Range.VERY_CLOSE, 9) == 2

    # At four a third is 1, under the cap either way.
    for roll in (_spread_roll_fires, _spread_roll_does_not):
        with patch("content.aoe.random.random", roll):
            assert targets_reached(Range.VERY_CLOSE, 4) == 1


def test_melee_reaches_one_fewer_unless_they_are_bunched():
    with patch("content.aoe.random.random", _spread_roll_fires):
        assert targets_reached(Range.MELEE, 4) == 2
        assert targets_reached(Range.MELEE, MANY_ADVERSARIES) == 3
    with patch("content.aoe.random.random", _spread_roll_does_not):
        assert targets_reached(Range.MELEE, 4) == 1
        assert targets_reached(Range.MELEE, MANY_ADVERSARIES) == 2


# --- The same bands as odds --------------------------------------------------
#
# `chance_within` answers a different question from `targets_reached`: not "how
# many does this band sweep?" but "is this one named person inside it?". Content
# whose condition is a specific ally being in range needs the second, and with no
# positions tracked the band's share of the field stands in for it.


def test_far_nearly_always_reaches_a_named_combatant():
    """Not a certainty any more, and that is the point of the shared definition.

    Far used to carry a hand-written share of 1.0 beside a rolled count that
    could fall one short - two numbers for one rule, which disagreed the moment
    the spread rolls were added. Now the share *is* the count's expectation: Far
    reaches 3 a quarter of the time and 4 otherwise, so any one of the four is
    inside it 3.75/4 of the time.
    """
    assert chance_within(Range.FAR, 4) == pytest.approx(3.75 / 4)


def test_close_is_three_quarters_as_odds_too():
    assert chance_within(Range.CLOSE, 4) == 0.75


def test_very_close_is_held_below_a_third_as_odds_too():
    """The cap reaches the odds too, which the old hand-written 1/3 ignored.

    Nine combatants put a third at 3, but VERY_CLOSE_CAP holds it to 2 in nine
    cases out of ten - so the expectation is 2.1, not 3.
    """
    assert chance_within(Range.VERY_CLOSE, 9) == pytest.approx(2.1 / 9)


def test_melee_odds_come_from_the_field_size():
    """Melee's rule is a count, so it has no share to read off.

    The count is rolled, so the *expectation* stands in - the higher count less
    a half, since the spread roll is an even one. Asking `targets_reached`
    instead would hand back one sample of a random variable and call it a
    likelihood, and the same question would answer differently each time.
    """
    assert chance_within(Range.MELEE, 4) == pytest.approx(1.5 / 4)
    assert chance_within(Range.MELEE, MANY_ADVERSARIES) == pytest.approx(
        2.5 / MANY_ADVERSARIES
    )


def test_range_odds_do_not_draw():
    with patch("content.aoe.random.random") as draw:
        for band in Range:
            chance_within(band, 4)
    draw.assert_not_called()


def test_a_proportional_band_is_not_certain_just_because_the_field_is_small():
    """The bug this exists to prevent.

    `targets_reached` floors at 1 so an area effect never catches nobody - right
    as a count, badly wrong as a probability. Read off it directly, a single
    adversary made Close and Very Close certainties.

    Melee is excluded because it genuinely saturates: its rule is "2 combatants",
    so with only one on the field reaching them is certain, and that is the rule
    rather than a rounding artefact.
    """
    for band in (Range.CLOSE, Range.VERY_CLOSE):
        for count in range(1, 12):
            assert chance_within(band, count) < 1.0


def test_an_empty_field_is_not_certainty_either():
    for band in Range:
        assert chance_within(band, 0) == 0.0


def test_the_odds_are_a_probability_at_every_band():
    for band in Range:
        for count in range(1, 12):
            assert 0.0 <= chance_within(band, count) <= 1.0


# A draw of 1.0 forces the floating-point remainder fallback.
@pytest.mark.parametrize("draw_value", [0.0, 0.999, 1.0])
@pytest.mark.parametrize("count", [1, 2])
def test_an_area_effect_always_reaches_at_least_one(draw_value, count):
    for band in Range:
        with patch("content.aoe.random.random", return_value=draw_value) as draw:
            assert 1 <= targets_reached(band, count) <= count
        draw.assert_called_once_with()


def test_nobody_to_hit_reaches_nobody():
    with patch("content.aoe.random.random") as draw:
        assert targets_reached(Range.FAR, 0) == 0
    draw.assert_not_called()
