"""Class features that ride on a roll or on an attack that landed.

The Guardian's Unstoppable has its own module; this covers the Wizard's Strange
Patterns, the Ranger's two riders, and the Bard's Rally and Make a Scene. Every
roll here is built by hand, and the two pieces of randomness - the number Strange
Patterns watches for and the Rally Die - are patched, so nothing depends on the
dice.
"""

from unittest.mock import patch

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.results import AttackResult
from combat.session import Session
from combat.state import FightState
from content.conditions import DISTRACTED, ON_A_GM_TURN
from dice.common import AdvantageState
from dice.damage import DamageRollResult, DiceGroup
from dice.duality import DualityRollResult
from features.classes import (
    RALLY_DIE,
    RALLY_DIE_LARGE,
    RALLY_DIE_SMALL,
    RANGERS_FOCUS,
    STRANGE_PATTERNS,
    make_a_scene,
    rally,
    ranger_riders,
    spend_a_rally_die,
    strange_patterns,
)

WATCHED = 7


def _make_pc(character_class: str, **overrides) -> PlayerCharacter:
    defaults = dict(
        name=f"Test {character_class}",
        level=2,
        character_class=character_class,
        # Invented, so nothing else on the sheet joins in.
        subclass="Unwritten Subclass",
        ancestry="Unwritten Ancestry",
        community="Unwritten Community",
        traits={
            "agility": 1, "strength": 1, "finesse": 1,
            "instinct": 1, "presence": 0, "knowledge": 1,
        },
        evasion=10,
        proficiency=1,
        major_threshold=6,
        severe_threshold=12,
        hp_max=6,
        stress_max=6,
        hope_max=6,
        armor_max=0,
        primary_weapon="Shortbow",
        secondary_weapon=None,
        armor_item="Gambeson Armor",
        domain_cards_loadout=[],
        domain_cards_vault=[],
        experiences=[],
        consumables=[],
    )
    defaults.update(overrides)
    return PlayerCharacter(**defaults)


def _make_adversary(name: str = "Bandit", difficulty: int = 11) -> Adversary:
    return Adversary(
        name=name,
        tier=1,
        difficulty=difficulty,
        major_threshold=5,
        severe_threshold=10,
        hp_max=8,
        stress_max=3,
        attack_modifier=1,
    )


def _fight(pc: PlayerCharacter, adversaries: list[Adversary]) -> FightState:
    return FightState(encounter_name="Test", party=[pc], adversaries=adversaries)


def _roll(*, hope: int, fear: int, modifier: int = 5, difficulty: int = 11) -> DualityRollResult:
    return DualityRollResult(
        hope_die_result=hope,
        fear_die_result=fear,
        modifier=modifier,
        advantage_state=AdvantageState.NONE,
        advantage_die_result=None,
        help_dice_results=None,
        difficulty=difficulty,
    )


def _landed(total: int = 6, roll: DualityRollResult | None = None) -> AttackResult:
    """An attack that hit, with a damage roll adding up to `total`."""
    return AttackResult(
        attack_roll=roll or _roll(hope=9, fear=6),  # total 20
        damage_roll=DamageRollResult(
            dice_groups=[DiceGroup(count=1, sides=8)],
            die_results=[[total]],
            modifier=0,
        ),
        hp_marked=2,
    )


# --- Strange Patterns --------------------------------------------------------


def _wizard_watching(**overrides):
    """A Wizard and a fight, with the watched number already drawn."""
    wizard = _make_pc("Wizard", **overrides)
    fight = _fight(wizard, [_make_adversary()])
    fight.set_token(wizard, STRANGE_PATTERNS, WATCHED)
    return wizard, fight


def test_the_number_is_drawn_once_and_then_kept():
    wizard = _make_pc("Wizard")
    fight = _fight(wizard, [_make_adversary()])

    with patch("features.classes.random.randint", return_value=WATCHED) as mock_randint:
        strange_patterns(wizard, _roll(hope=1, fear=2), fight)
        strange_patterns(wizard, _roll(hope=1, fear=2), fight)

    assert mock_randint.call_count == 1
    assert fight.token_count(wizard, STRANGE_PATTERNS) == WATCHED


def test_the_number_on_the_hope_die_gains_a_hope():
    wizard, fight = _wizard_watching(hope_marked=0)

    strange_patterns(wizard, _roll(hope=WATCHED, fear=2), fight)

    assert wizard.hope_marked == 1


def test_the_number_on_the_fear_die_counts_too():
    """The card says "a Duality Die", not the Hope Die."""
    wizard, fight = _wizard_watching(hope_marked=0)

    strange_patterns(wizard, _roll(hope=2, fear=WATCHED), fight)

    assert wizard.hope_marked == 1


def test_any_other_number_does_nothing():
    wizard, fight = _wizard_watching(hope_marked=0)

    strange_patterns(wizard, _roll(hope=WATCHED + 1, fear=WATCHED - 1), fight)

    assert wizard.hope_marked == 0


def test_a_marked_stress_is_cleared_in_preference_to_gaining_hope():
    wizard, fight = _wizard_watching(hope_marked=0)
    wizard.mark_stress(2)

    strange_patterns(wizard, _roll(hope=WATCHED, fear=2), fight)

    assert wizard.stress_marked == 1
    assert wizard.hope_marked == 0


def test_both_dice_showing_the_number_fires_once():
    wizard, fight = _wizard_watching(hope_marked=0)

    strange_patterns(wizard, _roll(hope=WATCHED, fear=WATCHED), fight)

    assert wizard.hope_marked == 1


# --- Ranger's Focus ----------------------------------------------------------


def test_a_landed_attack_spends_a_hope_to_mark_a_focus():
    ranger = _make_pc("Ranger", hope_marked=2)
    adversary = _make_adversary()
    fight = _fight(ranger, [adversary])

    ranger_riders(ranger, adversary, _landed(), fight)

    assert ranger.hope_marked == 1
    assert fight.token_count(ranger, RANGERS_FOCUS) == id(adversary)
    assert adversary.stress_marked == 0  # the Focus starts after this attack


def test_damaging_the_focus_forces_it_to_mark_a_stress():
    ranger = _make_pc("Ranger", hope_marked=2)
    adversary = _make_adversary()
    fight = _fight(ranger, [adversary])

    ranger_riders(ranger, adversary, _landed(), fight)
    ranger_riders(ranger, adversary, _landed(), fight)

    assert adversary.stress_marked == 1
    assert ranger.hope_marked == 1  # no second Hope for the same Focus


def test_focusing_somebody_else_ends_the_first_focus():
    ranger = _make_pc("Ranger", hope_marked=4)
    first, second = _make_adversary("First"), _make_adversary("Second")
    fight = _fight(ranger, [first, second])

    ranger_riders(ranger, first, _landed(), fight)
    ranger_riders(ranger, second, _landed(), fight)

    assert fight.token_count(ranger, RANGERS_FOCUS) == id(second)


def test_no_focus_is_marked_without_a_hope_to_spend():
    ranger = _make_pc("Ranger", hope_marked=0)
    adversary = _make_adversary()
    fight = _fight(ranger, [adversary])

    ranger_riders(ranger, adversary, _landed(), fight)

    assert fight.token_count(ranger, RANGERS_FOCUS) == 0


def test_a_missed_attack_carries_no_riders():
    ranger = _make_pc("Ranger", hope_marked=6)
    adversary = _make_adversary()
    fight = _fight(ranger, [adversary])
    missed = AttackResult(attack_roll=_roll(hope=1, fear=2), damage_roll=None)

    ranger_riders(ranger, adversary, missed, fight)

    assert ranger.hope_marked == 6
    assert fight.token_count(ranger, RANGERS_FOCUS) == 0


# --- Hold Them Off -----------------------------------------------------------


def test_three_hope_carries_the_roll_to_two_more_adversaries():
    ranger = _make_pc("Ranger", hope_marked=6)
    target = _make_adversary("Target")
    others = [_make_adversary("Second"), _make_adversary("Third")]
    fight = _fight(ranger, [target, *others])

    ranger_riders(ranger, target, _landed(total=6), fight)

    assert all(adversary.hp_marked == 2 for adversary in others)  # 6 is Major
    # Three Hope for Hold Them Off, then one more to mark the Focus.
    assert ranger.hope_marked == 2


def test_hold_them_off_needs_two_others_to_be_worth_it():
    ranger = _make_pc("Ranger", hope_marked=6)
    target, other = _make_adversary("Target"), _make_adversary("Other")
    fight = _fight(ranger, [target, other])

    ranger_riders(ranger, target, _landed(), fight)

    assert other.hp_marked == 0
    assert ranger.hope_marked == 5  # only the Focus was paid for


def test_no_hope_is_spent_when_the_roll_beats_neither_of_them():
    ranger = _make_pc("Ranger", hope_marked=6)
    target = _make_adversary("Target")
    tough = [
        _make_adversary("Second", difficulty=25),
        _make_adversary("Third", difficulty=25),
    ]
    fight = _fight(ranger, [target, *tough])

    ranger_riders(ranger, target, _landed(), fight)

    assert all(adversary.hp_marked == 0 for adversary in tough)
    assert ranger.hope_marked == 5  # the Focus, and nothing else


def test_hold_them_off_is_not_paid_for_without_the_full_three_hope():
    ranger = _make_pc("Ranger", hope_marked=2)
    target = _make_adversary("Target")
    others = [_make_adversary("Second"), _make_adversary("Third")]
    fight = _fight(ranger, [target, *others])

    ranger_riders(ranger, target, _landed(), fight)

    assert all(adversary.hp_marked == 0 for adversary in others)
    assert ranger.hope_marked == 1  # the Focus only


# --- Rally -------------------------------------------------------------------


def _party(party: list[PlayerCharacter], **overrides) -> FightState:
    """A fight with more than one PC, which the songs and the Rally Die need."""
    return FightState(
        encounter_name="Test",
        party=party,
        adversaries=[_make_adversary()],
        **overrides,
    )


def test_rally_hands_a_die_to_everybody_including_the_bard():
    bard, ally = _make_pc("Bard"), _make_pc("Ranger")
    fight = _party([bard, ally])

    assert rally(bard, fight) is True
    assert fight.token_count(bard, RALLY_DIE) == RALLY_DIE_SMALL
    assert fight.token_count(ally, RALLY_DIE) == RALLY_DIE_SMALL


def test_rally_happens_once_a_session():
    bard = _make_pc("Bard")
    fight = _party([bard])

    assert rally(bard, fight) is True
    assert rally(bard, fight) is False


def test_rally_is_gone_in_a_session_already_under_way():
    """The conservative reading, exactly as a no-rest encounter takes it."""
    bard = _make_pc("Bard")
    fight = _party([bard], session=Session.CONTINUED)

    assert rally(bard, fight) is False
    assert fight.token_count(bard, RALLY_DIE) == 0


def test_the_rally_die_grows_at_level_five():
    bard = _make_pc("Bard", level=5)
    fight = _party([bard])

    rally(bard, fight)

    assert fight.token_count(bard, RALLY_DIE) == RALLY_DIE_LARGE


# --- Spending a Rally Die ----------------------------------------------------


def test_a_rally_die_clears_stress_once_its_holder_is_nearly_out():
    bard = _make_pc("Bard")
    fight = _party([bard])
    fight.set_token(bard, RALLY_DIE, RALLY_DIE_SMALL)
    bard.mark_stress(5)  # one free slot of six

    with patch("features.classes.random.randint", return_value=4):
        assert spend_a_rally_die(bard, bard, fight) is True

    assert bard.stress_marked == 1
    assert fight.token_count(bard, RALLY_DIE) == 0


def test_a_rally_die_is_held_while_stress_is_plentiful():
    bard = _make_pc("Bard")
    fight = _party([bard])
    fight.set_token(bard, RALLY_DIE, RALLY_DIE_SMALL)
    bard.mark_stress(1)

    assert spend_a_rally_die(bard, bard, fight) is False
    assert fight.token_count(bard, RALLY_DIE) == RALLY_DIE_SMALL


def test_an_ally_spends_the_die_the_bard_gave_them():
    """The whole point of the hook: the holder cashes it, not the Bard."""
    bard, ally = _make_pc("Bard"), _make_pc("Ranger")
    fight = _party([bard, ally])
    rally(bard, fight)
    ally.mark_stress(5)

    with patch("features.classes.random.randint", return_value=6):
        assert spend_a_rally_die(bard, ally, fight) is True

    assert ally.stress_marked == 0  # the roll overshoots and is floored
    assert bard.stress_marked == 0


def test_nobody_cashes_a_die_they_were_never_given():
    bard = _make_pc("Bard")
    fight = _party([bard])
    bard.mark_stress(5)

    assert spend_a_rally_die(bard, bard, fight) is False


# --- Make a Scene ------------------------------------------------------------


def test_make_a_scene_distracts_the_target_the_party_is_focusing():
    bard = _make_pc("Bard", hope_marked=4)
    fresh, wounded = _make_adversary("Fresh"), _make_adversary("Wounded")
    wounded.hp_marked = 3
    fight = FightState(encounter_name="Test", party=[bard], adversaries=[fresh, wounded])
    printed = wounded.difficulty

    assert make_a_scene(bard, fight) is True

    assert fight.has_condition(wounded, DISTRACTED)
    assert wounded.difficulty == printed - 2
    assert fresh.difficulty == printed
    assert bard.hope_marked == 1


def test_make_a_scene_keeps_a_hope_back():
    bard = _make_pc("Bard", hope_marked=3)
    fight = _party([bard])

    assert make_a_scene(bard, fight) is False
    assert bard.hope_marked == 3


def test_a_target_is_not_distracted_twice():
    """Hope well clear of the floor, so it is the target that declines this."""
    bard = _make_pc("Bard", hope_max=10, hope_marked=10)
    adversary = _make_adversary()
    fight = FightState(encounter_name="Test", party=[bard], adversaries=[adversary])
    printed = adversary.difficulty

    make_a_scene(bard, fight)

    assert make_a_scene(bard, fight) is False
    assert bard.hope_marked == 7  # the one cast, and nothing more
    assert adversary.difficulty == printed - 2


def test_the_gm_paying_a_fear_gives_the_difficulty_back():
    bard = _make_pc("Bard", hope_marked=6)
    adversary = _make_adversary()
    fight = FightState(encounter_name="Test", party=[bard], adversaries=[adversary])
    fight.fear = 1
    printed = adversary.difficulty

    make_a_scene(bard, fight)
    ended = fight.expire_conditions(adversary, ON_A_GM_TURN)

    assert ended == [DISTRACTED]
    assert adversary.difficulty == printed
    assert adversary.difficulty_bonuses == 0
    assert fight.fear == 0


def test_a_distract_never_pushes_a_difficulty_below_nothing():
    """The floor is why the restore uses what was granted, not a flat 2."""
    bard = _make_pc("Bard", hope_marked=6)
    adversary = _make_adversary(difficulty=1)
    fight = FightState(encounter_name="Test", party=[bard], adversaries=[adversary])
    fight.fear = 1

    make_a_scene(bard, fight)
    assert adversary.difficulty == 0

    fight.expire_conditions(adversary, ON_A_GM_TURN)
    assert adversary.difficulty == 1
