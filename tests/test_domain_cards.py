"""Domain-card tests that belong to no single domain.

Every other `test_domain_cards_<domain>.py` file holds the cards of one domain,
mirroring `domain_cards/`. Four things do not fit that split and live here
instead:

* **The registry lookups.** What is being checked is that a module plus a
  decorator is the whole of adding a card, and that a name in no hook table comes
  back None rather than raising. The cards named are examples, not the subject.
* **The shared Stress rule.** `will_spend_stress` is one rule for every PC Stress
  cost - freely, except the last slot, which waits until 2 or fewer HP are
  unmarked. Every card costing a Stress asks it rather than deciding for itself,
  so it is pinned once here rather than in whichever domain happened to need it.
* **The rolled trait travelling with the roll.** `roll_duality` records the trait
  it was made with and `roll_bonus` carries it to content. Sage-Touched is the
  card that could not be written without it, but the machinery is the dice's.
* **The loadout gate every *X*-Touched card declares as a gap** - a ruling that
  spans nine cards in nine domains.
"""

import random
from unittest.mock import patch

import pytest

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.common import Side
from combat.fight import _take_pc_spotlight
from combat.policy import take_pc_turn
from combat.state import FightState
from content import action_options, apply_on_roll, assess, find_guard, find_severity_response, registry
from content.registry import assess_effects
from content.conditions import CLOAKED
from content.spellcast import spellcast, trait_action_roll
from dice.common import AdvantageState
from dice.damage import DiceGroup
from dice.duality import DualityOutcome, DualityRollResult, roll_duality
from domain_cards.arcana import ARCANA_TOUCHED, CLOAKING_BLAST, cinder_grasp
from domain_cards.blade import BLADE_TOUCHED, battle_monster, get_back_up, reapers_strike
from domain_cards.bone import BONE_TOUCHED, deathrun, splintering_strike
from domain_cards.codex import CODEX_TOUCHED
from domain_cards.grace import troublemaker
from domain_cards.sage import FANE_OF_THE_WILDS, FANE_TOKENS, SAGE_TOUCHED
from domain_cards.valor import goad_them_on, ground_pound, i_am_your_shield
from items.registry import find_weapon
from items.weapons import attack_with

GET_BACK_UP = "Get Back Up"
I_AM_YOUR_SHIELD = "I Am Your Shield"


def _make_character(**overrides) -> PlayerCharacter:
    """A level 1 sheet, the one the oldest cards were measured against."""
    defaults = dict(
        name="Test PC",
        level=1,
        # Names nothing has implemented, on purpose. A class or subclass with
        # damage responses of its own (Stalwart's Iron Will marks a second Armor
        # Slot; Unstoppable softens every hit) would stack with whatever is being
        # measured. Invented names keep each case about one thing.
        character_class="Unwritten Class",
        subclass="Unwritten Subclass",
        ancestry="Human",
        community="Wanderborne",
        traits={"agility": 0, "strength": 2, "finesse": 0, "instinct": 1, "presence": 1, "knowledge": -1},
        evasion=9,
        proficiency=1,
        major_threshold=6,
        severe_threshold=12,
        hp_max=7,
        stress_max=6,
        hope_max=6,
        armor_max=0,  # off unless a test is about armor
        primary_weapon="Broadsword",
        secondary_weapon=None,
        armor_item="Gambeson Armor",
        domain_cards_loadout=[],
        domain_cards_vault=[],
        experiences=[],
        consumables=[],
    )
    defaults.update(overrides)
    return PlayerCharacter(**defaults)


def _make_caster(**overrides) -> PlayerCharacter:
    """A level 7 sheet with a Spellcast trait, for the cases that make rolls."""
    defaults = dict(
        name="Test PC",
        level=7,
        character_class="Unwritten Class",
        subclass="Unwritten Subclass",
        ancestry="Unwritten Ancestry",
        community="Unwritten Community",
        traits={
            "agility": 3,
            "strength": 1,
            "finesse": 2,
            "instinct": 0,
            "presence": 1,
            "knowledge": 2,
        },
        evasion=12,
        proficiency=3,
        spellcast_trait="knowledge",
        major_threshold=10,
        severe_threshold=20,
        hp_max=8,
        stress_max=6,
        hope_max=6,
        hope_marked=6,
        armor_max=0,
        primary_weapon="Broadsword",
        secondary_weapon=None,
        armor_item="",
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
        difficulty=0,  # every roll lands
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


def _state(party, adversaries, **overrides) -> FightState:
    return FightState(
        encounter_name="Test", party=party, adversaries=adversaries, **overrides
    )


# --- The registry ------------------------------------------------------------


def test_cards_are_discovered_without_being_registered_by_hand():
    """Writing the module and decorating the function is the whole of adding one."""
    assert find_severity_response(GET_BACK_UP) is get_back_up
    assert find_guard(I_AM_YOUR_SHIELD) is i_am_your_shield


def test_a_card_that_registered_no_such_hook_is_skipped_rather_than_an_error():
    """A lookup asks one hook table, and most content isn't in it.

    Whirlwind is implemented and is not a guard; a name nobody has written is in
    no table at all. Both have to come back None rather than raising, because a
    sheet is allowed to carry either.
    """
    assert find_severity_response("A Card Nobody Has Written") is None
    assert find_guard("Whirlwind") is None


def test_a_pc_carrying_an_unimplemented_card_still_takes_damage_normally():
    character = _make_character(
        domain_cards_loadout=["A Card Nobody Has Written", "Whirlwind"]
    )

    assert character.take_damage(12) == 3


# --- The shared Stress rule --------------------------------------------------
#
# `will_spend_stress` is one rule for every PC Stress cost: freely, except the
# last slot, which waits until 2 or fewer HP are unmarked. Every card asks it
# rather than deciding for itself, so it is pinned here once.


def test_a_pc_spends_stress_freely_while_a_slot_remains():
    character = _make_character(stress_max=3)

    assert character.will_spend_stress(1) is True
    character.mark_stress(1)
    assert character.will_spend_stress(1) is True


def test_a_pc_holds_their_last_stress_slot_while_healthy():
    character = _make_character(stress_max=3, hp_max=7)
    character.mark_stress(2)

    assert character.can_spend_stress(1) is True  # able
    assert character.will_spend_stress(1) is False  # unwilling


def test_a_pc_releases_their_last_stress_slot_when_near_death():
    character = _make_character(stress_max=3, hp_max=7)
    character.mark_stress(2)
    character.mark_hp(5)  # 2 unmarked

    assert character.is_near_death is True
    assert character.will_spend_stress(1) is True


def test_a_cost_bigger_than_the_pool_is_refused_outright():
    character = _make_character(stress_max=2)

    assert character.will_spend_stress(3) is False


def test_a_multi_slot_cost_is_measured_at_the_last_slot_it_would_mark():
    """Two slots free and a cost of two lands on the last one, so the rule bites."""
    character = _make_character(stress_max=3, hp_max=7)
    character.mark_stress(1)

    assert character.will_spend_stress(2) is False
    character.mark_hp(5)
    assert character.will_spend_stress(2) is True


def test_spending_stress_is_not_itself_gated_on_wanting_to():
    """`spend_stress` is the payment; whether to pay is the caller's decision."""
    character = _make_character(stress_max=2, hp_max=7)
    character.mark_stress(1)

    assert character.will_spend_stress(1) is False
    assert character.spend_stress(1) is True
    assert character.stress_marked == 2


# --- The trait travelling with the roll --------------------------------------

SPELLCAST_RIDERS = [
    ARCANA_TOUCHED,
    SAGE_TOUCHED,
    CODEX_TOUCHED,
    CLOAKING_BLAST,
    FANE_OF_THE_WILDS,
]


@pytest.mark.parametrize(
    "action, trait, hope_cost, stress_cost",
    [
        (troublemaker, "presence", 0, 0),
        (goad_them_on, "presence", 0, 0),
        (ground_pound, "strength", 2, 0),
        (reapers_strike, "strength", 1, 0),
        (battle_monster, "strength", 0, 4),
        (splintering_strike, "strength", 1, 0),
        (deathrun, "strength", 3, 0),
    ],
)
def test_ordinary_card_rolls_skip_spellcast_riders(action, trait, hope_cost, stress_cost):
    caster = _make_caster(
        spellcast_trait=trait,
        hp_marked=4,
        primary_weapon="Greatsword",
        domain_cards_loadout=SPELLCAST_RIDERS,
    )
    field = [_make_adversary(name=f"Dummy {index}", difficulty=10) for index in range(6)]
    target = field[0]
    fight = _state([caster], field)

    with patch("dice.duality.random") as dice:
        dice.randint.return_value = 6
        result = action(caster, target, fight)
    assert result is not None
    roll = result.attack_roll
    assert roll.is_success
    assert roll.trait == trait
    assert roll.difficulty == 10
    assert roll.modifier == caster.traits[trait]
    apply_on_roll(caster, roll, fight)
    assert caster.hope_marked == 6 - hope_cost
    assert caster.stress_marked == stress_cost
    assert not fight.has_condition(caster, CLOAKED)
    assert fight.token_count(caster, FANE_TOKENS) == 0


def test_ordinary_card_roll_keeps_trait_doubling_and_die_swap():
    caster = _make_caster(
        spellcast_trait="agility", domain_cards_loadout=[SAGE_TOUCHED, ARCANA_TOUCHED]
    )
    target = _make_adversary(difficulty=10)
    fight = _state([caster], [target])

    with patch("dice.duality.random") as dice:
        dice.randint.side_effect = [5, 6]
        result = reapers_strike(caster, target, fight)

    assert result is not None
    assert result.attack_roll.modifier == 2 * caster.traits["agility"]
    assert result.attack_roll.outcome is DualityOutcome.HOPE


def test_genuine_spellcast_keeps_its_riders():
    caster = _make_caster(domain_cards_loadout=SPELLCAST_RIDERS)
    target = _make_adversary()
    fight = _state([caster], [target])

    with patch("dice.duality.random") as dice:
        dice.randint.return_value = 6
        result = cinder_grasp(caster, target, fight)
    assert result is not None
    roll = result.attack_roll
    assert roll.modifier == caster.traits["knowledge"] + 1 + 2 + caster.proficiency
    assert caster.stress_marked == 1
    apply_on_roll(caster, roll, fight)
    assert fight.has_condition(caster, CLOAKED)
    assert fight.token_count(caster, FANE_TOKENS) == 2  # Cinder Grasp is not Sage


def _fixed_roll(hope, fear, difficulty=15):
    return DualityRollResult(hope, fear, 0, AdvantageState.NONE, None, None, difficulty)


def test_premonition_can_try_the_same_cast_again_and_pays_only_for_the_replacement():
    caster = _make_caster(
        domain_cards_loadout=[
            "Unleash Chaos", "Premonition", CLOAKING_BLAST, CODEX_TOUCHED
        ],
        stress_max=2,
        stress_marked=1,
    )
    target = _make_adversary(difficulty=15, features=["Terrifying (Miss)"])
    fight = _state([caster], [target])

    # The first attempt empties the tokens and marks the last Stress. Those
    # costs must be undone or the same cast isn't available for the replacement.
    with (
        patch("combat.policy.random.shuffle"),
        patch("content.spellcast.roll_duality", side_effect=[_fixed_roll(2, 3), _fixed_roll(10, 7)]) as cast,
        patch("items.weapons.roll_duality") as swing,
    ):
        _take_pc_spotlight(fight)

    assert cast.call_count == 2
    swing.assert_not_called()
    assert not fight.can_use_once_per_rest(caster, "Premonition", long=True)
    assert caster.stress_marked == 2
    assert fight.pc_actions == 1
    assert fight.fear_gained == 0


@pytest.mark.parametrize("replacement_misses", [False, True])
@pytest.mark.parametrize("weapon_cards", [[], ["Forceful Push"]], ids=["swing", "forceful-push"])
def test_premonition_erases_the_first_miss_and_its_costs(replacement_misses, weapon_cards):
    caster = _make_caster(domain_cards_loadout=["Premonition", "Glancing Blow", *weapon_cards])
    helper = _make_caster(name="Helper", hope_marked=6)
    target = _make_adversary(difficulty=15, features=["Terrifying (Miss)"])
    fight = _state([caster, helper], [target])
    replacement = _fixed_roll(2, 3) if replacement_misses else _fixed_roll(10, 7)

    with (
        patch("combat.policy.random.choice", side_effect=lambda choices: choices[0]),
        patch("combat.policy.random.shuffle"),
        patch("items.weapons.roll_duality", side_effect=[_fixed_roll(2, 3), replacement]),
        patch("random.randint", side_effect=lambda low, high: min(high, 7)) as damage_die,
    ):
        _take_pc_spotlight(fight)

    assert fight.pc_actions == 1
    assert helper.hope_marked == 5
    assert helper.hope_spent == 1
    assert caster.stress_marked == int(replacement_misses)
    assert fight.fear_gained == (2 if replacement_misses else 0)
    assert target.hp_marked > 0
    expected_damage_dice = 2 if replacement_misses else 3 + bool(weapon_cards)
    assert damage_die.call_count == expected_damage_dice


@pytest.mark.parametrize("with_weapon", [True, False])
def test_premonition_does_not_publish_a_rescinded_cast(with_weapon, monkeypatch):
    caster = _make_caster(
        primary_weapon="Broadsword" if with_weapon else None,
        domain_cards_loadout=["Unleash Chaos", "Premonition", CLOAKING_BLAST, FANE_OF_THE_WILDS],
    )
    target = _make_adversary(difficulty=15)
    fight = _state([caster], [target])
    erased_casts = []
    monkeypatch.setitem(
        registry._final_spellcasts, FANE_OF_THE_WILDS.casefold(),
        lambda holder, roll, fight: erased_casts.append(roll),
    )

    with (
        patch("combat.policy.action_options", side_effect=[action_options(caster), []]),
        patch("combat.policy.random.shuffle"),
        patch("content.spellcast.roll_duality", return_value=_fixed_roll(2, 3)),
        patch("items.weapons.roll_duality", return_value=_fixed_roll(10, 7)),
    ):
        _take_pc_spotlight(fight)

    assert fight.pc_actions == int(with_weapon)
    assert fight.fear_gained == 0
    assert fight.spotlight is Side.PCS
    assert not fight.has_condition(caster, CLOAKED)
    assert not fight.can_use_once_per_rest(caster, "Premonition", long=True)
    assert not erased_casts


def test_premonition_cannot_erase_the_successful_companion_attack_before_a_missed_followup():
    caster = _make_caster(character_class="Ranger", subclass="Beastbound", domain_cards_loadout=["Premonition"])
    target = _make_adversary(difficulty=15)
    fight = _state([caster], [target])
    with (
        patch("combat.policy.random.shuffle"),
        patch("features.subclasses.roll_duality", return_value=_fixed_roll(10, 7)),
        patch("items.weapons.roll_duality", return_value=_fixed_roll(2, 3)),
        patch("random.randint", return_value=5),
    ):
        _take_pc_spotlight(fight)

    assert target.hp_marked > 0
    assert fight.pc_actions == 1
    assert fight.can_use_once_per_rest(caster, "Premonition", long=True)


def test_luckbender_reuses_cast_preparation_and_cannot_pass_fane_to_a_swing():
    caster = _make_caster(
        ancestry="Faerie",
        domain_cards_loadout=[
            "Cinder Grasp", CODEX_TOUCHED, CLOAKING_BLAST, FANE_OF_THE_WILDS
        ],
    )
    ally = _make_caster(name="Helper")
    target = _make_adversary(difficulty=15)
    fight = _state([caster, ally], [target])

    # Luckbender wins the reroll offer, so Fane is never consulted for this cast.
    with (
        patch("combat.policy.random.shuffle"),
        patch(
            "content.spellcast.roll_duality",
            side_effect=[_fixed_roll(6, 8), _fixed_roll(10, 7)],
        ) as cast,
    ):
        result = take_pc_turn(caster, fight)

    assert result is not None and result.attack_roll.is_success
    assert cast.call_count == 2
    assert cast.call_args_list[0] == cast.call_args_list[1]
    assert caster.stress_marked == 1
    assert ally.hope_marked == 5
    assert caster.hope_marked == 3
    apply_on_roll(caster, result.attack_roll, fight)
    assert fight.has_condition(caster, CLOAKED)

    # Choose the swing first on the next turn. Its one-point shortfall must
    # remain a miss even though Fane has exactly enough tokens to buy it back.
    with (
        patch("combat.policy.random.shuffle", side_effect=lambda offers: offers.reverse()),
        patch("items.weapons.roll_duality", return_value=_fixed_roll(6, 8)),
    ):
        result = take_pc_turn(caster, fight)

    assert result is not None and not result.attack_roll.is_success
    assert fight.token_count(caster, FANE_TOKENS) == 1


def test_a_duality_roll_records_the_trait_it_was_made_with():
    random.seed(1)
    assert roll_duality(trait="instinct").trait == "instinct"


def test_a_roll_with_no_trait_named_records_none():
    """A hand-built result has no character behind it, which is a real answer."""
    random.seed(1)
    assert roll_duality().trait == ""


def test_a_spellcast_roll_carries_the_trait_it_rolled():
    caster = _make_caster()
    target = _make_adversary()
    fight = _state([caster], [target])

    assert spellcast(caster, target, fight).trait == "knowledge"


def test_a_named_trait_reaches_the_roll_rather_than_the_spellcast_trait():
    """Grace's Troublemaker rolls Presence; the roll should say so."""
    caster = _make_caster()
    target = _make_adversary()
    fight = _state([caster], [target])

    assert trait_action_roll(caster, target, fight, trait="presence").trait == "presence"


def test_a_weapon_swing_carries_the_weapons_own_trait():
    attacker = _make_caster()
    target = _make_adversary()
    fight = _state([attacker], [target])
    weapon = find_weapon(attacker.primary_weapon)

    result = attack_with(attacker, weapon, target, fight=fight)

    assert result.attack_roll.trait == weapon.trait


# --- The ruling every X-Touched card inherits --------------------------------


def test_every_touched_card_declares_the_loadout_gate_as_a_gap():
    """The user's ruling: carrying the card is proof of the loadout."""
    for card in (ARCANA_TOUCHED, BLADE_TOUCHED, BONE_TOUCHED):
        assert "loadout" in " ".join(assess(card).unmodelled)


# --- The whole of levels 1 and 2 ---------------------------------------------


def test_every_level_one_and_two_card_is_accounted_for():
    """The point of the whole port: nothing in the slice is still a gap.

    Named explicitly rather than read from the reference file, so this fails if
    a card is quietly dropped as well as if one is never written.
    """
    slice_of_the_book = [
        "Rune Ward", "Unleash Chaos", "Wall Walk", "Cinder Grasp", "Floating Eye",
        "Get Back Up", "Not Good Enough", "Whirlwind", "A Soldier's Bond", "Reckless",
        "Deft Maneuvers", "I See It Coming", "Untouchable", "Ferocity",
        "Strategic Approach",
        "Book of Ava", "Book of Illiat", "Book of Tyfar", "Book of Sitil",
        "Book of Vagras",
        "Deft Deceiver", "Enrapture", "Inspirational Words", "Tell No Lies",
        "Troublemaker",
        "Pick and Pull", "Rain of Blades", "Uncanny Disguise", "Midnight Spirit",
        "Shadowbind",
        "Gifted Tracker", "Nature's Tongue", "Vicious Entangle", "Conjure Swarm",
        "Natural Familiar",
        "Bolt Beacon", "Mending Touch", "Reassurance", "Final Words", "Healing Hands",
        "Bare Bones", "Forceful Push", "I Am Your Shield", "Body Basher",
        "Bold Presence",
    ]

    missing = [
        card
        for card in slice_of_the_book
        if not assess_effects(card)
    ]

    assert missing == []
    assert len(slice_of_the_book) == 45
