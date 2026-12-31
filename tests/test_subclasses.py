"""Subclass features: School of War's extra-damage hook, and the Bard's two.

Face Your Fear is the first content keyed on *how* an attack roll came out, so
these pin both halves: that the feature reads the outcome correctly, and that
what it returns joins the attack's own damage roll rather than arriving as a
second hit.

The Troubadour's songs and the Wordsmith's speech are the first content anywhere
gated on the shared "held until the party is in trouble" rule, so these pin the
gate as much as the effect. They are run with a party of two on purpose: both
range bands reach exactly one other PC whatever the area rule's spread roll says,
so nothing here depends on the dice.

Rolls are built by hand or patched - nothing here depends on the dice.
"""

from unittest.mock import patch

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.rest import Rest
from combat.state import FightState
from content import total_extra_damage
from content.damage_types import DamageType
from dice.common import AdvantageState
from dice.damage import DamageRollResult, DiceGroup
from dice.duality import DualityOutcome, DualityRollResult
from features.subclasses import (
    FACE_YOUR_FEAR_DIE,
    ROUSING_SPEECH_STRESS,
    epic_song,
    face_your_fear,
    heartbreaking_song,
    relaxing_song,
    rousing_speech,
)
from items.registry import find_weapon
from items.weapons import attack_with


class FakeTarget:
    """Minimal stand-in for the items.weapons.Target protocol."""

    def __init__(self, difficulty: int = 10):
        self.difficulty = difficulty
        self.damage_taken: list[int] = []
        self.types_taken: list = []
        # Scanned for content that punishes being hit. Empty, so these stay
        # about the extra-damage hook and nothing answers from the target's side.
        self.named_features: list[str] = []

    def take_damage(
        self, amount: int, fight=None, direct: bool = False, damage_type=None
    ) -> int:
        """The full protocol signature, keywords and all.

        `damage_type` is not optional decoration: `attack_with` types every hit
        off the weapon, so a stand-in that didn't accept it would raise on any
        attack that lands rather than on the thing under test.
        """
        self.damage_taken.append(amount)
        self.types_taken.append(damage_type)
        return amount


def _make_wizard(**overrides) -> PlayerCharacter:
    defaults = dict(
        name="Test Wizard",
        level=1,
        character_class="Wizard",
        subclass="School of War",
        # Invented, so an ancestry or community feature can't join the roll and
        # change what these tests are measuring.
        ancestry="Unwritten Ancestry",
        community="Unwritten Community",
        traits={
            "agility": 0, "strength": 0, "finesse": 0,
            "instinct": 0, "presence": 0, "knowledge": 2,
        },
        evasion=10,
        proficiency=1,
        major_threshold=5,
        severe_threshold=11,
        hp_max=6,
        stress_max=6,
        hope_max=6,
        armor_max=3,
        primary_weapon="Greatstaff",
        secondary_weapon=None,
        armor_item="Gambeson Armor",
        domain_cards_loadout=[],
        domain_cards_vault=[],
        experiences=[],
        consumables=[],
    )
    defaults.update(overrides)
    return PlayerCharacter(**defaults)


def _roll(*, hope: int, fear: int, modifier: int = 5, difficulty: int = 10) -> DualityRollResult:
    return DualityRollResult(
        hope_die_result=hope,
        fear_die_result=fear,
        modifier=modifier,
        advantage_state=AdvantageState.NONE,
        advantage_die_result=None,
        help_dice_results=None,
        difficulty=difficulty,
    )


SUCCESS_WITH_FEAR = _roll(hope=3, fear=9)
SUCCESS_WITH_HOPE = _roll(hope=9, fear=3)
CRITICAL = _roll(hope=7, fear=7)
FAILURE_WITH_FEAR = _roll(hope=1, fear=2, modifier=0, difficulty=20)


# --- The feature -------------------------------------------------------------


def test_a_success_with_fear_adds_the_die():
    wizard = _make_wizard()

    assert SUCCESS_WITH_FEAR.outcome is DualityOutcome.FEAR
    assert face_your_fear(wizard, None, SUCCESS_WITH_FEAR) == [
        DiceGroup(count=1, sides=FACE_YOUR_FEAR_DIE, discardable=False, damage_type=DamageType.MAGIC)
    ]


def test_a_success_with_hope_adds_nothing():
    assert face_your_fear(_make_wizard(), None, SUCCESS_WITH_HOPE) == []


def test_a_critical_is_not_a_success_with_fear():
    """The dice matched, so the outcome is its own thing - not Fear."""
    assert CRITICAL.outcome is DualityOutcome.CRIT
    assert face_your_fear(_make_wizard(), None, CRITICAL) == []


def test_a_failed_attack_adds_nothing_however_it_rolled():
    assert FAILURE_WITH_FEAR.outcome is DualityOutcome.FEAR
    assert face_your_fear(_make_wizard(), None, FAILURE_WITH_FEAR) == []


# --- The dispatch ------------------------------------------------------------


def test_the_dispatch_finds_the_feature_by_the_name_on_the_sheet():
    wizard = _make_wizard()

    assert total_extra_damage(wizard, None, SUCCESS_WITH_FEAR) == [
        DiceGroup(count=1, sides=FACE_YOUR_FEAR_DIE, discardable=False, damage_type=DamageType.MAGIC)
    ]


def test_a_character_without_the_subclass_gets_no_extra_dice():
    other = _make_wizard(subclass="Unwritten Subclass")

    assert total_extra_damage(other, None, SUCCESS_WITH_FEAR) == []


# --- The call site -----------------------------------------------------------


def test_the_extra_die_joins_the_weapons_own_damage_roll():
    """One roll, not two: the die is in the pool the weapon asks for.

    That's the whole reason this hook exists rather than using on_hit - dice
    added afterwards would be a second hit, measured against the target's
    thresholds all over again.
    """
    wizard = _make_wizard(proficiency=1)
    target = FakeTarget(difficulty=10)
    damage_roll = DamageRollResult(
        dice_groups=[DiceGroup(count=2, sides=6)], die_results=[[3, 4]], modifier=0
    )

    with (
        patch("items.weapons.roll_duality", return_value=SUCCESS_WITH_FEAR),
        patch("items.weapons.roll_damage", return_value=damage_roll) as mock_roll_damage,
    ):
        attack_with(wizard, find_weapon("Greatstaff"), target)

    kwargs = mock_roll_damage.call_args.kwargs
    # Greatstaff is Powerful, so the weapon's own pool is Proficiency + 1 d6s,
    # and Face Your Fear's d10 sits alongside it in the same roll - marked out
    # of the discard's reach, since Powerful throws away one of the weapon's own
    # dice rather than one the Wizard's subclass added.
    assert kwargs["dice_groups"] == [
        DiceGroup(count=2, sides=6),
        DiceGroup(count=1, sides=FACE_YOUR_FEAR_DIE, discardable=False, damage_type=DamageType.MAGIC),
    ]
    assert kwargs["drop_lowest"] == 1


def test_face_your_fear_adds_magic_to_the_same_physical_damage_instance():
    wizard = _make_wizard(proficiency=1)
    target = Adversary(
        name="Skeleton", tier=1, difficulty=10, major_threshold=7,
        severe_threshold=11, hp_max=8, stress_max=3, attack_modifier=0,
        features=["Only Bones"],
    )
    with (
        patch("items.weapons.roll_duality", return_value=SUCCESS_WITH_FEAR),
        patch("dice.damage.random.randint", side_effect=[5, 6]),
    ):
        result = attack_with(wizard, find_weapon("Broadsword"), target)

    assert result.damage_roll.total == 11
    assert result.hp_marked == 3  # Neither halved nor checked as two minor hits.


def test_no_extra_die_reaches_the_damage_roll_on_a_success_with_hope():
    wizard = _make_wizard(proficiency=1)
    target = FakeTarget(difficulty=10)
    damage_roll = DamageRollResult(
        dice_groups=[DiceGroup(count=2, sides=6)], die_results=[[3, 4]], modifier=0
    )

    with (
        patch("items.weapons.roll_duality", return_value=SUCCESS_WITH_HOPE),
        patch("items.weapons.roll_damage", return_value=damage_roll) as mock_roll_damage,
    ):
        attack_with(wizard, find_weapon("Greatstaff"), target)

    assert mock_roll_damage.call_args.kwargs["dice_groups"] == [DiceGroup(count=2, sides=6)]


# --- The Bard's subclasses ---------------------------------------------------


def _make_bard(subclass: str, **overrides) -> PlayerCharacter:
    return _make_wizard(
        name=f"Test {subclass}", character_class="Bard", subclass=subclass, **overrides
    )


def _make_adversary(difficulty: int = 11) -> Adversary:
    return Adversary(
        name="Bandit",
        tier=1,
        difficulty=difficulty,
        major_threshold=5,
        severe_threshold=10,
        hp_max=8,
        stress_max=3,
        attack_modifier=1,
    )


def _fight(party: list[PlayerCharacter], **overrides) -> FightState:
    return FightState(
        encounter_name="Test",
        party=party,
        adversaries=[_make_adversary()],
        **overrides,
    )


def _in_trouble(pc: PlayerCharacter) -> None:
    """Put this PC on the edge - two unmarked Hit Points of six."""
    pc.mark_hp(4)


# --- Gifted Performer --------------------------------------------------------


def test_a_song_is_held_while_the_party_is_healthy():
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    ally.mark_hp(1)
    fight = _fight([bard, ally])

    assert relaxing_song(bard, fight) is False
    assert ally.hp_marked == 1


def test_the_relaxing_song_clears_a_hit_point_from_everybody_nearby():
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    _in_trouble(bard)
    ally.mark_hp(1)
    fight = _fight([bard, ally])

    assert relaxing_song(bard, fight) is True

    assert bard.hp_marked == 3
    assert ally.hp_marked == 0


def test_the_relaxing_song_is_not_sung_to_a_party_with_nothing_to_clear():
    """In trouble on Stress, but nobody has a Hit Point marked."""
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    bard.mark_stress(bard.stress_max)  # Vulnerable, so the party is in trouble
    fight = _fight([bard, ally])

    assert relaxing_song(bard, fight) is False


def test_each_song_is_once_per_long_rest():
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    _in_trouble(bard)
    ally.mark_hp(2)
    fight = _fight([bard, ally])

    assert relaxing_song(bard, fight) is True
    assert relaxing_song(bard, fight) is False


def test_a_party_that_did_not_long_rest_has_no_songs():
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    _in_trouble(bard)
    ally.mark_hp(2)
    fight = _fight([bard, ally], rest=Rest.NONE)

    assert relaxing_song(bard, fight) is False
    assert bard.hp_marked == 4


def test_the_heartbreaking_song_hands_out_a_hope_each():
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    _in_trouble(bard)
    fight = _fight([bard, ally])

    assert heartbreaking_song(bard, fight) is True

    assert bard.hope_marked == 1
    assert ally.hope_marked == 1


def test_the_heartbreaking_song_is_not_sung_to_a_party_at_its_hope_cap():
    bard, ally = _make_bard("Troubadour"), _make_wizard()
    _in_trouble(bard)
    bard.gain_hope(bard.hope_max)
    ally.gain_hope(ally.hope_max)
    fight = _fight([bard, ally])

    assert heartbreaking_song(bard, fight) is False


def test_the_epic_song_makes_the_focus_target_vulnerable():
    bard = _make_bard("Troubadour")
    _in_trouble(bard)
    fresh, wounded = _make_adversary(), _make_adversary()
    wounded.hp_marked = 3
    fight = FightState(encounter_name="Test", party=[bard], adversaries=[fresh, wounded])

    assert epic_song(bard, fight) is True

    assert fight.is_vulnerable(wounded)
    assert not fight.is_vulnerable(fresh)


def test_the_epic_song_is_not_sung_at_something_already_vulnerable():
    bard = _make_bard("Troubadour")
    _in_trouble(bard)
    adversary = _make_adversary()
    fight = FightState(encounter_name="Test", party=[bard], adversaries=[adversary])

    epic_song(bard, fight)

    assert epic_song(bard, fight) is False


# --- Rousing Speech ----------------------------------------------------------


def test_the_speech_clears_two_stress_from_allies_and_not_the_speaker():
    wordsmith, ally = _make_bard("Wordsmith"), _make_wizard()
    _in_trouble(ally)
    wordsmith.mark_stress(ROUSING_SPEECH_STRESS)
    ally.mark_stress(ROUSING_SPEECH_STRESS)
    fight = _fight([wordsmith, ally])

    assert rousing_speech(wordsmith, fight) is True

    assert ally.stress_marked == 0
    assert wordsmith.stress_marked == ROUSING_SPEECH_STRESS


def test_the_speech_waits_for_both_of_its_stress_to_be_there():
    wordsmith, ally = _make_bard("Wordsmith"), _make_wizard()
    _in_trouble(ally)
    ally.mark_stress(ROUSING_SPEECH_STRESS - 1)
    fight = _fight([wordsmith, ally])

    assert rousing_speech(wordsmith, fight) is False
    assert ally.stress_marked == ROUSING_SPEECH_STRESS - 1


def test_a_wordsmith_with_no_allies_has_nobody_to_rouse():
    wordsmith = _make_bard("Wordsmith")
    _in_trouble(wordsmith)
    wordsmith.mark_stress(ROUSING_SPEECH_STRESS)
    fight = _fight([wordsmith])

    assert rousing_speech(wordsmith, fight) is False
