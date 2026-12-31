"""Tests for the Grimoire mapping, rest state, and the Codex books.

A Grimoire is one card holding several spells, so most of these are about the
mapping: a sheet names the book, and the book's spells are reached through it.
The rest-state tests matter because three of these abilities are once per rest,
and whether they're available is encounter setup rather than an assumption.

The later books add two shapes the earlier two didn't have: a spell rolled
against a whole area at once (Wild Flame), and a spell one PC hangs on another
that resolves when *they* attack (Parallela). The second is the reason
`ally_on_hit` exists, so the cases here reach it through dispatch rather than
calling the rider directly wherever they can.

**A Spellcast Roll is patched through `content.spellcast`.** Every domain module
used to carry its own `_spellcast` helper and its own `roll_duality` import; they
now share `content/spellcast.py`, which is where the call lives. This is worth
stating because Splendor is the case where getting it wrong is *quiet*: it still
imports `roll_duality` for Healing Hands, so patching `domain_cards.splendor`
succeeds, reaches nothing, and the test fails on an assertion about real dice
rather than on a missing attribute.
"""

import random
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

import pytest

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.policy import take_pc_turn
from combat.rest import Rest
from combat.results import AttackDamage, AttackResult
from combat.state import FightState
from combat.tag_team import try_tag_team
from content import (
    apply_ally_on_hit,
    apply_fight_start,
    assess,
    assess_effects,
    remake_action_roll,
    take_action,
    total_extra_damage,
    use_free_abilities,
)
from content.conditions import VULNERABLE
from content.damage_types import IMMUNE, DamageType
from content.names import ADVERSARY, qualified
from content.registry import damage_resistance
from dice.common import AdvantageState
from dice.damage import DamageRollResult, DiceGroup
from dice.duality import DualityRollResult
from domain_cards.codex import (
    PARALLELA,
    WALL_OF_FLAME_DIFFICULTY,
    WALL_OF_FLAME_WORTH_IT,
    fireball,
    ice_spike,
    parallela,
    parallela_doubles,
    power_push,
    wall_of_flame,
    wild_flame,
)
from domain_cards.splendor import bolt_beacon
from domain_cards.grace import ENCORE_VAULTED
from features.subclasses import companion
from items.weapons import attack_with

WIZARD_LOADOUT = ["Book of Ava", "Book of Illiat", "Healing Hands"]


def _make_caster(**overrides) -> PlayerCharacter:
    defaults = dict(
        name="Aeloria",
        level=2,
        character_class="Wizard",
        subclass="School of Knowledge",
        ancestry="Fairy",
        community="Seaborne",
        traits={"agility": 0, "strength": 0, "finesse": 0, "instinct": 1, "presence": 1, "knowledge": 3},
        evasion=11,
        proficiency=2,
        spellcast_trait="knowledge",
        major_threshold=9,
        severe_threshold=18,
        hp_max=7,
        stress_max=6,
        hope_max=6,
        hope_marked=6,
        armor_max=4,
        primary_weapon="Greatstaff",
        secondary_weapon=None,
        armor_item="Devouring Robes",
        domain_cards_loadout=list(WIZARD_LOADOUT),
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
        difficulty=0,  # every spell lands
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


# --- The mapping -------------------------------------------------------------


def test_a_book_is_reached_by_the_name_the_sheet_writes():
    """The sheet says "Book of Ava", never "Power Push"."""
    assert assess("Book of Ava").status.value == "modelled"
    assert assess("Book of Illiat").status.value == "modelled"


def test_a_books_spells_are_declared_against_the_book():
    gaps = " ".join(assess("Book of Ava").unmodelled)

    assert "Power Push" in gaps
    assert "Ice Spike" in gaps
    assert "Tava's Armor" in gaps


def test_a_spell_that_is_never_run_is_a_gap_not_a_dismissal():
    """Telepathy can't matter; Ice Spike can, and only loses to a simplification."""
    assert "Telepathy" in " ".join(assess("Book of Illiat").unmodelled)
    assert assess("Book of Ava").is_partial is True


def test_casting_a_book_reaches_one_of_its_spells():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Book of Ava"])
    target = _make_adversary()

    result = take_action(caster, target, _state([caster], [target]))

    assert result is not None
    assert target.hp_marked > 0  # Power Push or Ice Spike landed


def test_both_of_a_books_damage_spells_get_cast():
    """Which one is random - the order they were written in means nothing."""
    random.seed(11)
    seen = set()

    for _ in range(60):
        caster = _make_caster(domain_cards_loadout=["Book of Ava"])
        target = _make_adversary()
        result = take_action(caster, target, _state([caster], [target]))
        group = result.damage_roll.dice_groups[0]
        seen.add((group.count, group.sides))

    assert (2, 10) in seen  # Power Push
    assert (2, 6) in seen  # Ice Spike


def test_the_weapon_competes_with_a_card_that_always_accepts():
    """Power Push never declines, and must not make the Greatstaff unreachable."""
    random.seed(11)
    seen = set()

    for _ in range(60):
        caster = _make_caster(domain_cards_loadout=["Book of Ava"])
        target = _make_adversary()
        result = take_pc_turn(caster, _state([caster], [target]))
        if result is not None and result.damage_roll is not None:
            group = result.damage_roll.dice_groups[0]
            seen.add((group.count, group.sides))

    assert (3, 6) in seen  # the Greatstaff, rolling Proficiency + 1 and dropping one
    assert (2, 10) in seen  # Power Push


def test_a_caster_with_no_spellcast_trait_declines_rather_than_guessing():
    random.seed(2)
    caster = _make_caster(spellcast_trait="", domain_cards_loadout=["Book of Ava"])
    target = _make_adversary()

    assert take_action(caster, target, _state([caster], [target])) is None
    assert target.hp_marked == 0


# --- Rest state --------------------------------------------------------------


def test_a_rested_party_has_its_once_per_rest_abilities():
    caster = _make_caster()
    state = _state([caster], [], rest=Rest.LONG)

    assert state.can_use_once_per_rest(caster, "Arcane Barrage") is True


def test_a_party_that_did_not_rest_has_none_of_them():
    caster = _make_caster()
    state = _state([caster], [], rest=Rest.NONE)

    assert state.can_use_once_per_rest(caster, "Arcane Barrage") is False


def test_a_short_rest_does_not_refresh_a_long_rest_ability():
    caster = _make_caster()
    state = _state([caster], [], rest=Rest.SHORT)

    assert state.can_use_once_per_rest(caster, "Something", long=False) is True
    assert state.can_use_once_per_rest(caster, "Something", long=True) is False


def test_an_ability_can_only_be_spent_once():
    caster = _make_caster()
    state = _state([caster], [], rest=Rest.LONG)

    assert state.use_once_per_rest(caster, "Arcane Barrage") is True
    assert state.use_once_per_rest(caster, "Arcane Barrage") is False


def test_two_pcs_spend_their_own_uses():
    first, second = _make_caster(name="One"), _make_caster(name="Two")
    state = _state([first, second], [], rest=Rest.LONG)

    state.use_once_per_rest(first, "Arcane Barrage")

    assert state.can_use_once_per_rest(second, "Arcane Barrage") is True


# --- Arcane Barrage ----------------------------------------------------------


def test_arcane_barrage_deals_damage_without_any_roll():
    """No action roll means it can never pass the spotlight - that's the point."""
    random.seed(5)
    caster = _make_caster(domain_cards_loadout=["Book of Illiat"], hope_marked=6)
    target = _make_adversary()
    state = _state([caster], [target], rest=Rest.LONG)

    assert use_free_abilities(caster, state, limit=1) == ["Book of Illiat"]
    assert target.hp_marked > 0
    assert caster.hope_marked == 2  # spent down to the floor


def test_arcane_barrage_holds_its_hope_at_the_floor():
    caster = _make_caster(domain_cards_loadout=["Book of Illiat"], hope_marked=2)
    target = _make_adversary()
    state = _state([caster], [target], rest=Rest.LONG)

    assert use_free_abilities(caster, state, limit=1) == []
    assert target.hp_marked == 0


def test_arcane_barrage_is_unavailable_without_a_rest():
    caster = _make_caster(domain_cards_loadout=["Book of Illiat"], hope_marked=6)
    target = _make_adversary()
    state = _state([caster], [target], rest=Rest.NONE)

    assert use_free_abilities(caster, state, limit=1) == []
    assert caster.hope_marked == 6


# --- Slumber -----------------------------------------------------------------


def test_slumber_waits_until_the_gm_has_fear_worth_draining():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Book of Illiat"])
    target = _make_adversary()

    assert take_action(caster, target, _state([caster], [target], fear=0)) is None


def test_slumber_drains_a_fear_when_it_lands():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Book of Illiat"])
    target = _make_adversary()
    state = _state([caster], [target], fear=5)

    result = take_action(caster, target, state)

    assert result is not None
    assert result.damage_roll is None  # it deals no damage
    assert state.fear == 4


# --- Tava's Armor ------------------------------------------------------------


def test_tavas_armor_waits_until_somebody_has_run_out_of_slots():
    caster = _make_caster(domain_cards_loadout=["Book of Ava"])
    state = _state([caster], [], rest=Rest.LONG)

    assert use_free_abilities(caster, state, limit=1) == []
    assert caster.hope_marked == 6


def test_tavas_armor_wards_a_pc_with_nothing_left():
    caster = _make_caster(domain_cards_loadout=["Book of Ava"])
    caster.armor_marked = caster.armor_max
    state = _state([caster], [], rest=Rest.LONG)

    assert use_free_abilities(caster, state, limit=1) == ["Book of Ava"]
    assert caster.armor_max == 5
    assert caster.hope_marked == 5


def test_a_declined_ward_is_still_available_later():
    """Declining mustn't burn the once-per-fight use."""
    caster = _make_caster(domain_cards_loadout=["Book of Ava"])
    state = _state([caster], [], rest=Rest.LONG)

    use_free_abilities(caster, state, limit=1)  # declines: nobody is out of slots
    caster.armor_marked = caster.armor_max

    assert use_free_abilities(caster, state, limit=1) == ["Book of Ava"]


# --- Healing Hands -----------------------------------------------------------


def test_healing_hands_ignores_a_party_that_is_fine():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Healing Hands"])
    ally = _make_caster(name="Artorias")
    target = _make_adversary()

    assert take_action(caster, target, _state([caster, ally], [target])) is None


def test_healing_hands_clears_hp_on_the_worst_off_ally():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Healing Hands"])
    ally = _make_caster(name="Artorias", hp_max=7)
    ally.mark_hp(6)  # one unmarked HP left
    target = _make_adversary()
    state = _state([caster, ally], [target], rest=Rest.LONG)

    result = take_action(caster, target, state)

    assert result is not None
    assert ally.hp_marked < 6
    assert caster.stress_marked == 1


def test_healing_hands_will_not_heal_the_same_ally_twice():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Healing Hands"])
    ally = _make_caster(name="Artorias", hp_max=7)
    ally.mark_hp(6)
    target = _make_adversary()
    state = _state([caster, ally], [target], rest=Rest.LONG)

    take_action(caster, target, state)
    ally.mark_hp(6)

    assert take_action(caster, target, state) is None


def test_healing_hands_never_targets_the_caster():
    random.seed(2)
    caster = _make_caster(domain_cards_loadout=["Healing Hands"])
    caster.mark_hp(6)
    target = _make_adversary()

    assert take_action(caster, target, _state([caster], [target])) is None


# --- Book of Tyfar: Wild Flame -----------------------------------------------


@contextmanager
def _bunched():
    """Every band at its best reach, so a case is about the card and not the roll.

    The area rule draws one `random.random()` per call and walks the outcomes in
    order, so 0.0 always takes the first - the clustered one.
    """
    with patch("content.aoe.random.random", return_value=0.0):
        yield


def test_wild_flame_catches_several_and_marks_a_stress_on_each():
    random.seed(4)
    caster = _make_caster(domain_cards_loadout=["Book of Tyfar"])
    mob = [_make_adversary(name=f"Zombie {n}") for n in range(6)]
    state = _state([caster], mob)

    with _bunched():
        result = wild_flame(caster, mob[0], state)

    caught = [adversary for adversary in mob if adversary.hp_marked > 0]
    assert len(caught) > 1
    assert all(adversary.stress_marked == 1 for adversary in caught)
    assert result.damage_roll.dice_groups[0] == DiceGroup(count=2, sides=6)


def test_wild_flame_never_reaches_more_than_three():
    """The card's own cap, on top of whatever the Melee band would allow."""
    random.seed(4)
    caster = _make_caster(domain_cards_loadout=["Book of Tyfar"])
    mob = [_make_adversary(name=f"Zombie {n}") for n in range(12)]
    state = _state([caster], mob)

    with _bunched():
        wild_flame(caster, mob[0], state)

    assert len([a for a in mob if a.hp_marked > 0]) <= 3


def test_wild_flame_declines_with_nothing_left_to_burn():
    caster = _make_caster(domain_cards_loadout=["Book of Tyfar"])
    state = _state([caster], [])

    assert wild_flame(caster, None, state) is None


def test_wild_flame_takes_the_roll_when_the_book_is_cast():
    """Tyfar has one action spell, so casting the book always reaches it."""
    random.seed(4)
    caster = _make_caster(domain_cards_loadout=["Book of Tyfar"])
    mob = [_make_adversary(name="A"), _make_adversary(name="B")]
    state = _state([caster], mob)

    with _bunched():
        result = take_action(caster, mob[0], state)

    assert result is not None
    assert result.damage_roll.dice_groups[0] == DiceGroup(count=2, sides=6)


def test_tyfars_two_utility_spells_are_declared_against_the_book():
    gaps = " ".join(assess("Book of Tyfar").unmodelled)

    assert "Magic Hand" in gaps
    assert "Mysterious Mist" in gaps
    assert assess("Magic Hand").status.value == "no effect"


# --- Book of Sitil: Parallela ------------------------------------------------


def _damage_of(total: int) -> DamageRollResult:
    return DamageRollResult(
        dice_groups=[DiceGroup(count=1, sides=12)],
        die_results=[[total]],
        modifier=0,
    )


def _landed(damage: int = 6) -> AttackResult:
    """An attack that hit, rolling a fixed 14 for the second target to be checked against.

    Constructed rather than rolled: what the rider does with a landed attack is
    the point, and which adversaries a 14 reaches is then a property of their own
    Difficulties rather than of the dice.
    """
    roll = DualityRollResult(
        hope_die_result=10,
        fear_die_result=4,
        modifier=0,
        advantage_state=AdvantageState.NONE,
        advantage_die_result=None,
        help_dice_results=None,
        difficulty=0,
    )
    return AttackResult(
        attack_roll=roll,
        damage_roll=_damage_of(damage),
        hp_marked=1,
        attack_damage=AttackDamage(roll, damage, None, got_through=True),
    )


def test_parallela_hangs_on_an_ally_and_costs_two_hope():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"], hope_marked=6)
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    mob = [_make_adversary(name="A"), _make_adversary(name="B")]
    state = _state([caster, ally], mob)

    assert parallela(caster, state) is True
    assert caster.hope_marked == 4
    assert state.token_count(ally, PARALLELA) == 1


def test_parallela_is_never_cast_on_the_caster():
    """Ruled: it goes on somebody else, so a lone PC can't use it at all."""
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"], hope_marked=6)
    mob = [_make_adversary(name="A"), _make_adversary(name="B")]
    state = _state([caster], mob)

    assert parallela(caster, state) is False
    assert caster.hope_marked == 6


def test_parallela_declines_against_a_single_adversary():
    """With nothing else standing there is no additional target to find."""
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"], hope_marked=6)
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    state = _state([caster, ally], [_make_adversary()])

    assert parallela(caster, state) is False
    assert caster.hope_marked == 6


def test_parallela_is_not_recast_while_it_is_already_held():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"], hope_marked=6)
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    mob = [_make_adversary(name="A"), _make_adversary(name="B")]
    state = _state([caster, ally], mob)

    parallela(caster, state)

    assert parallela(caster, state) is False
    assert caster.hope_marked == 4


def test_parallela_cannot_be_cast_without_the_hope():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"], hope_marked=1)
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    mob = [_make_adversary(name="A"), _make_adversary(name="B")]
    state = _state([caster, ally], mob)

    assert parallela(caster, state) is False


def test_the_rider_carries_the_attack_into_a_second_adversary():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    struck, second = _make_adversary(name="A"), _make_adversary(name="B")
    state = _state([caster, ally], [struck, second])
    state.add_token(ally, PARALLELA, cap=1)

    parallela_doubles(caster, ally, struck, _landed(damage=6), state)

    assert second.hp_marked > 0  # the full damage roll, not half of it
    assert state.token_count(ally, PARALLELA) == 0


def test_parallela_copies_the_spell_roll_not_the_weapon_type_or_mitigated_damage():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Ally", primary_weapon="Broadsword", proficiency=1, domain_cards_loadout=[])
    first = _make_adversary(name="First", major_threshold=7, features=["Arcane Form"])
    second = _make_adversary(name="Second", major_threshold=7, features=["Only Bones"])
    fight = _state([caster, ally], [first, second])
    assert parallela(caster, fight)

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=9),
    ):
        result = power_push(ally, first, fight)
        apply_ally_on_hit(ally, first, result, fight)

    assert first.hp_marked == 1
    assert second.hp_marked == 2
    assert fight.token_count(ally, PARALLELA) == 0


def test_parallela_keeps_the_ally_as_source_without_copying_target_only_dice():
    from domain_cards.bone import BREAKING_BLOW_CHARGE

    wizard = _make_caster(domain_cards_loadout=["Book of Sitil", "Breaking Blow", "Jump Scare"])
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=["Jump Scare"])
    first, second = [
        _make_adversary(name=name, major_threshold=9, severe_threshold=13, hp_max=8)
        for name in ("First", "Second")
    ]
    fight = _state([wizard, ally], [first, second])
    assert parallela(wizard, fight)
    fight.set_token(first, BREAKING_BLOW_CHARGE, 1)

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = power_push(ally, first, fight)
        apply_ally_on_hit(ally, first, result, fight)

    assert (first.hp_marked, second.hp_marked) == (3, 1)
    assert ally.stress_marked == 2
    assert wizard.stress_marked == 0


def test_encore_repeats_spell_damage_before_defenses_with_its_actual_type():
    holder = _make_caster(domain_cards_loadout=["Encore"])
    ally = _make_caster(name="Ally", primary_weapon="Broadsword", proficiency=1, domain_cards_loadout=[])
    target = _make_adversary(major_threshold=6, severe_threshold=11, hp_max=8, features=["Arcane Form"])
    fight = _state([holder, ally], [target])

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=9),
    ):
        result = power_push(ally, target, fight)
        assert target.hp_marked == 2
        apply_ally_on_hit(ally, target, result, fight)

    assert target.hp_marked == 4  # Full 11 resisted to 6 on each hit, not 11 or 3.
    assert not fight.token_count(holder, ENCORE_VAULTED)


def test_encore_does_not_consume_a_mark_that_requires_an_attack():
    from domain_cards.valor import LEAD_BY_EXAMPLE_MARK

    holder = _make_caster(domain_cards_loadout=["Encore"], stress_marked=1)
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=["Lead by Example"])
    target = _make_adversary(hp_max=10)
    fight = _state([holder, ally], [target])

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = power_push(ally, target, fight)
        before_encore = target.hp_marked
        apply_ally_on_hit(ally, target, result, fight)

    assert target.hp_marked > before_encore
    assert holder.stress_marked == 1
    assert fight.token_count(target, LEAD_BY_EXAMPLE_MARK) == 1


def test_face_your_fear_adds_magic_to_ice_spike():
    caster = _make_caster(subclass="School of War", proficiency=1, domain_cards_loadout=[])
    target = _make_adversary(major_threshold=7, severe_threshold=11, features=["Only Bones"])
    fight = _state([caster], [target])
    fear = replace(_landed().attack_roll, hope_die_result=4, fear_die_result=10)

    with (
        patch("content.spellcast.roll_duality", return_value=fear),
        patch("dice.damage.random.randint", side_effect=[5, 6]),
    ):
        ice_spike(caster, target, fight)

    assert target.hp_marked == 3


@pytest.mark.parametrize("first_refuses", [False, True])
def test_parallela_applies_each_targets_critical_defense_independently(first_refuses):
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=[])
    first, second = [
        _make_adversary(
            name=name, major_threshold=9, severe_threshold=13,
            features=["No Vital Organs"] if refuses else [],
        )
        for name, refuses in [("First", first_refuses), ("Second", not first_refuses)]
    ]
    fight = _state([caster, ally], [first, second])
    assert parallela(caster, fight)
    crit = replace(_landed().attack_roll, fear_die_result=10)

    with (
        patch("content.spellcast.roll_duality", return_value=crit),
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = power_push(ally, first, fight)
        apply_ally_on_hit(ally, first, result, fight)

    assert (first.hp_marked, second.hp_marked) == ((1, 3) if first_refuses else (3, 1))


def test_encore_qualifies_when_the_wound_marks_stress_instead_of_hp():
    holder = _make_caster(domain_cards_loadout=["Encore"])
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=["Grace-Touched"])
    target = _make_adversary(stress_max=1)
    fight = _state([holder, ally], [target])

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = power_push(ally, target, fight)
        assert target.hp_marked == 0
        assert target.stress_marked == 1
        apply_ally_on_hit(ally, target, result, fight)

    assert target.hp_marked == 1


def test_encore_skips_a_target_removed_without_being_defeated():
    holder = _make_caster(domain_cards_loadout=["Encore"])
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=[])
    target, other = _make_adversary(name="First"), _make_adversary(name="Second")
    fight = _state([holder, ally], [target, other])

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll) as cast,
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = power_push(ally, target, fight)
        fight.remove(target)
        apply_ally_on_hit(ally, target, result, fight)

    assert target.hp_marked == 1 and not target.is_defeated
    assert cast.call_count == 1


def test_a_companion_command_that_lands_can_be_copied():
    holder = _make_caster(domain_cards_loadout=["Book of Sitil", "Encore"])
    ally = _make_caster(name="Ranger", subclass="Beastbound", proficiency=1, domain_cards_loadout=[])
    first, second = _make_adversary(name="First"), _make_adversary(name="Second")
    fight = _state([holder, ally], [first, second])
    assert parallela(holder, fight)
    fear = replace(_landed().attack_roll, hope_die_result=4, fear_die_result=10)

    with (
        patch("features.subclasses.roll_duality", return_value=fear),
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = companion(ally, first, fight)
        apply_ally_on_hit(ally, first, result, fight)

    assert first.hp_marked == 2
    assert second.hp_marked == 1
    assert fight.token_count(ally, PARALLELA) == 0


def test_parallela_copies_the_bite_before_the_beastbound_followup_can_miss():
    holder = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Ranger", subclass="Beastbound", proficiency=1, domain_cards_loadout=[])
    first, second = _make_adversary(name="First"), _make_adversary(name="Second")
    fight = _state([holder, ally], [first, second])
    assert parallela(holder, fight)
    hit = _landed().attack_roll

    with (
        patch("features.subclasses.roll_duality", return_value=hit),
        patch("items.weapons.roll_duality", return_value=replace(hit, difficulty=99)),
        patch("dice.damage.random.randint", return_value=4),
    ):
        result = companion(ally, first, fight)

    assert not result.attack_roll.is_success
    assert second.hp_marked == 1
    assert fight.token_count(ally, PARALLELA) == 0


def test_encore_repeats_the_amount_offered_with_onslaughts_damage_floor():
    holder = _make_caster(domain_cards_loadout=["Encore"])
    ally = _make_caster(
        name="Ally", proficiency=1, primary_weapon="Broadsword",
        domain_cards_loadout=["Onslaught"],
    )
    target = _make_adversary(major_threshold=11)
    fight = _state([holder, ally], [target])

    with (
        patch("items.weapons.roll_duality", return_value=_landed().attack_roll),
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=3),
    ):
        result = attack_with(ally, ally.equipped_primary_weapon, target, fight=fight)
        assert result.damage_roll.total == 3
        assert target.hp_marked == 2
        apply_ally_on_hit(ally, target, result, fight)

    assert target.hp_marked == 4


def test_a_fully_mitigated_hit_spends_parallela_but_does_not_trigger_encore():
    @damage_resistance(qualified(ADVERSARY, "Test Power Push Immunity"))
    def resist(holder, kind, fight):
        return IMMUNE if kind is DamageType.MAGIC else None

    holder = _make_caster(domain_cards_loadout=["Book of Sitil", "Encore"])
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=[])
    first = _make_adversary(name="Immune", features=["Test Power Push Immunity"])
    second = _make_adversary(name="Second")
    fight = _state([holder, ally], [first, second])
    assert parallela(holder, fight)

    with (
        patch("content.spellcast.roll_duality", return_value=_landed().attack_roll) as cast,
        patch("dice.damage.random.randint", return_value=9),
    ):
        result = power_push(ally, first, fight)
        apply_ally_on_hit(ally, first, result, fight)

    assert cast.call_count == 1
    assert first.hp_marked == 0
    assert second.hp_marked == 1
    assert fight.token_count(ally, PARALLELA) == 0


@pytest.mark.parametrize("kind", ["area with one hit", "damage without a roll", "miss"])
def test_ineligible_actions_neither_spend_parallela_nor_trigger_encore(kind):
    holder = _make_caster(domain_cards_loadout=["Book of Sitil", "Encore"])
    ally = _make_caster(name="Ally", proficiency=1, domain_cards_loadout=[])
    first = _make_adversary(name="First")
    second = _make_adversary(name="Second")
    fight = _state([holder, ally], [first, second])
    assert parallela(holder, fight)
    landed = _landed()

    with (
        patch("content.spellcast.roll_duality", return_value=landed.attack_roll) as cast,
        patch("dice.damage.random.randint", return_value=9),
        patch("domain_cards.codex.random.random", return_value=1),
    ):
        if kind == "area with one hit":
            result = fireball(ally, first, fight)
            assert first.hp_marked > 0
            cast.reset_mock()
        elif kind == "damage without a roll":
            result = AttackResult(None, landed.damage_roll, hp_marked=1, automatic_hit=True)
        else:
            result = AttackResult(replace(landed.attack_roll, difficulty=99), None)

        apply_ally_on_hit(ally, first, result, fight)

    cast.assert_not_called()
    assert second.hp_marked == 0
    assert fight.token_count(ally, PARALLELA) == 1


def test_a_mixed_tag_team_checks_thresholds_once_without_triggering_copies():
    holder = _make_caster(
        primary_weapon=None, domain_cards_loadout=["Book of Sitil", "Encore"],
    )
    ally = _make_caster(name="Ally", proficiency=1, primary_weapon="Broadsword", domain_cards_loadout=[])
    partner = _make_caster(name="Partner", proficiency=1, primary_weapon="Greatstaff", domain_cards_loadout=[])
    first = _make_adversary(name="First", major_threshold=7, severe_threshold=10, features=["Only Bones"])
    second = _make_adversary(name="Second")
    fight = _state([holder, ally, partner], [first, second])
    fight.set_token(ally, PARALLELA, 1)

    with (
        patch("items.weapons.roll_duality", return_value=_landed().attack_roll),
        patch("dice.damage.random.randint", return_value=5),
        patch("content.spellcast.roll_duality") as cast,
    ):
        result = try_tag_team(ally, first, fight, lambda *_: 0)

    assert result.tag_team_rolls
    assert first.hp_marked == 3  # One Severe hit, not a resistance or two Minor hits.
    assert second.hp_marked == 0
    assert fight.token_count(ally, PARALLELA) == 1
    cast.assert_not_called()


def test_the_rider_reaches_an_allys_attack_through_dispatch():
    """Nothing in combat/policy.py knows this card; it asks the party-wide hook."""
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    struck, second = _make_adversary(name="A"), _make_adversary(name="B")
    state = _state([caster, ally], [struck, second])
    state.add_token(ally, PARALLELA, cap=1)

    apply_ally_on_hit(ally, struck, _landed(damage=6), state)

    assert second.hp_marked > 0


def test_an_attack_by_somebody_without_the_spell_carries_nowhere():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    struck, second = _make_adversary(name="A"), _make_adversary(name="B")
    state = _state([caster, ally], [struck, second])

    apply_ally_on_hit(ally, struck, _landed(damage=6), state)

    assert second.hp_marked == 0


def test_the_spell_is_spent_even_when_no_second_target_was_beaten():
    """It resolves on the attack, whether or not the roll reached anybody else."""
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    struck = _make_adversary(name="A")
    untouchable = _make_adversary(name="B", difficulty=99)
    state = _state([caster, ally], [struck, untouchable])
    state.add_token(ally, PARALLELA, cap=1)

    parallela_doubles(caster, ally, struck, _landed(damage=6), state)

    assert untouchable.hp_marked == 0
    assert state.token_count(ally, PARALLELA) == 0


def test_the_spell_only_fires_once():
    caster = _make_caster(domain_cards_loadout=["Book of Sitil"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    struck, second = _make_adversary(name="A"), _make_adversary(name="B")
    state = _state([caster, ally], [struck, second])
    state.add_token(ally, PARALLELA, cap=1)

    parallela_doubles(caster, ally, struck, _landed(damage=6), state)
    marked = second.hp_marked
    parallela_doubles(caster, ally, struck, _landed(damage=6), state)

    assert second.hp_marked == marked


# --- Book of Vagras ----------------------------------------------------------


def test_a_book_with_nothing_to_run_is_dismissed_rather_than_missing():
    effects = assess_effects("Book of Vagras")
    assert {effect.effect: effect.status.value for effect in effects} == {
        "Runic Lock": "no effect",
        "Arcane Door": "movement",
        "Reveal": "no effect",
    }


def test_reveal_was_ruled_not_to_find_hidden_creatures():
    assert assess("Reveal").status.value == "no effect"
    assert "Cloaked" in assess("Reveal").reason


# --- Bolt Beacon -------------------------------------------------------------


def _roll_that(succeeds: bool) -> DualityRollResult:
    """A duality roll with a settled outcome, so a case isn't about the dice."""
    return DualityRollResult(
        hope_die_result=10,
        fear_die_result=4,
        modifier=0,
        advantage_state=AdvantageState.NONE,
        advantage_die_result=None,
        help_dice_results=None,
        difficulty=0 if succeeds else 99,
    )


def test_bolt_beacon_burns_a_hope_and_leaves_the_target_vulnerable():
    random.seed(6)
    caster = _make_caster(domain_cards_loadout=["Bolt Beacon"], hope_marked=6)
    target = _make_adversary()
    state = _state([caster], [target])

    result = bolt_beacon(caster, target, state)

    assert result.damage_roll.dice_groups[0] == DiceGroup(count=2, sides=8)
    assert target.hp_marked > 0
    assert caster.hope_marked == 5
    assert state.has_condition(target, VULNERABLE) is True


def test_bolt_beacon_is_not_cast_at_all_without_a_hope():
    """The Hope is what sends the bolt, so with none there is nothing to cast."""
    caster = _make_caster(domain_cards_loadout=["Bolt Beacon"], hope_marked=0)
    target = _make_adversary()
    state = _state([caster], [target])

    assert bolt_beacon(caster, target, state) is None
    assert target.hp_marked == 0


def test_a_missed_bolt_beacon_keeps_its_hope():
    caster = _make_caster(domain_cards_loadout=["Bolt Beacon"], hope_marked=6)
    target = _make_adversary(difficulty=99)
    state = _state([caster], [target])

    # Patched through `content.spellcast`, which is where a Spellcast Roll is now
    # made. Splendor still imports `roll_duality` for Healing Hands, so patching
    # it *there* would succeed and reach nothing - see the module docstring.
    with patch("content.spellcast.roll_duality", return_value=_roll_that(False)):
        result = bolt_beacon(caster, target, state)

    assert result.damage_roll is None
    assert caster.hope_marked == 6
    assert state.has_condition(target, VULNERABLE) is False


# --- Reassurance -------------------------------------------------------------


def test_reassurance_rerolls_an_allys_failure():
    holder = _make_caster(name="Seraph", domain_cards_loadout=["Reassurance"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    state = _state([holder, ally], [], rest=Rest.LONG)
    replacement = _roll_that(True)

    made = remake_action_roll(ally, _roll_that(False), lambda: replacement, state)

    assert made is replacement
    assert state.can_use_once_per_rest(holder, "Reassurance") is False


def test_reassurance_leaves_a_successful_roll_alone():
    holder = _make_caster(name="Seraph", domain_cards_loadout=["Reassurance"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    state = _state([holder, ally], [], rest=Rest.LONG)
    succeeded = _roll_that(True)

    assert remake_action_roll(ally, succeeded, lambda: _roll_that(True), state) is succeeded
    assert state.can_use_once_per_rest(holder, "Reassurance") is True


def test_reassurance_is_for_an_ally_and_not_for_yourself():
    """The card says "an ally", where Luckbender says "yours or an ally's"."""
    holder = _make_caster(name="Seraph", domain_cards_loadout=["Reassurance"])
    state = _state([holder], [], rest=Rest.LONG)
    failed = _roll_that(False)

    assert remake_action_roll(holder, failed, lambda: _roll_that(True), state) is failed
    assert state.can_use_once_per_rest(holder, "Reassurance") is True


def test_reassurance_is_spent_after_one_use():
    holder = _make_caster(name="Seraph", domain_cards_loadout=["Reassurance"])
    ally = _make_caster(name="Artorias", domain_cards_loadout=[])
    state = _state([holder, ally], [], rest=Rest.LONG)

    remake_action_roll(ally, _roll_that(False), lambda: _roll_that(True), state)
    second = _roll_that(False)

    assert remake_action_roll(ally, second, lambda: _roll_that(True), state) is second


# --- Natural Familiar --------------------------------------------------------


def test_natural_familiar_cannot_be_summoned_as_a_free_ability():
    caster = _make_caster(domain_cards_loadout=["Natural Familiar"], hope_marked=6)
    state = _state([caster], [_make_adversary()])

    assert use_free_abilities(caster, state, limit=1) == []
    assert caster.hope_marked == 6
    assert caster.hope_spent == 0


def test_starting_with_a_familiar_leaves_the_free_ability_available():
    caster = _make_caster(domain_cards_loadout=["Natural Familiar", "Conjure Swarm"])
    state = _state([caster], [_make_adversary()])
    apply_fight_start(caster, state)

    assert use_free_abilities(caster, state, limit=1) == ["Conjure Swarm"]


def test_the_familiars_die_checks_melee_range_on_each_damage_roll():
    caster = _make_caster(domain_cards_loadout=["Natural Familiar"])
    mob = [_make_adversary(name=f"A{n}") for n in range(12)]
    state = _state([caster], mob)
    apply_fight_start(caster, state)

    with patch("domain_cards.sage.random.random", side_effect=[0.0, 0.999]):
        assert total_extra_damage(caster, mob[0], None, state) == [
            DiceGroup(count=1, sides=6, discardable=False)
        ]
        assert total_extra_damage(caster, mob[0], None, state) == []


def test_another_pcs_familiar_does_not_add_a_damage_die():
    caster = _make_caster(domain_cards_loadout=["Natural Familiar"])
    ally = _make_caster(domain_cards_loadout=["Natural Familiar"])
    target = _make_adversary()
    state = _state([caster, ally], [target])
    apply_fight_start(ally, state)

    with patch("domain_cards.sage.random.random", return_value=0.0):
        assert total_extra_damage(ally, target, None, state)
        assert total_extra_damage(caster, target, None, state) == []


# --- Wall of Flame -----------------------------------------------------------
#
# The Book of Grynn's area spell, and until now the one ported card in the project
# with **no test at all**. That went unnoticed because nothing else reaches it: it
# is a Grimoire spell, so `test_domain_cards_codex.py` correctly does not cover it,
# and this file simply never gained a section for it. It surfaced when its band was
# re-ruled from Far to Close and the suite stayed green.


def _walling(adversaries: int, **overrides):
    caster = _make_caster(domain_cards_loadout=["Book of Grynn"], **overrides)
    field = [_make_adversary(name=f"Dummy {index}") for index in range(adversaries)]
    return caster, field, _state([caster], field)


def _wall_cast(hope: int, fear: int):
    """The printed Difficulty of 15, beaten or missed as the case needs."""
    return patch(
        "content.spellcast.roll_duality",
        return_value=DualityRollResult(
            hope_die_result=hope,
            fear_die_result=fear,
            modifier=0,
            advantage_state=AdvantageState.NONE,
            advantage_die_result=None,
            help_dice_results=None,
            difficulty=WALL_OF_FLAME_DIFFICULTY,
        ),
    )


def test_the_wall_of_flame_catches_the_close_band_and_not_the_far_one():
    """The case that pins the band, and the one whose absence let a re-ruling pass.

    Over a field of four, Close reaches exactly three every time; Far reaches all
    four three times in four. So the count is what tells the two rulings apart, and
    no spread roll has to be patched to make it deterministic.
    """
    caster, field, fight = _walling(4)

    with _wall_cast(hope=12, fear=11):
        assert wall_of_flame(caster, field[0], fight) is not None

    assert len([a for a in field if a.hp_marked]) == 3


def test_the_wall_of_flame_declines_below_two_in_the_band():
    """Close reaches one of a field of two, which is under the floor."""
    caster, field, fight = _walling(2)

    assert len(field) >= WALL_OF_FLAME_WORTH_IT
    assert wall_of_flame(caster, field[0], fight) is None
    assert all(a.hp_marked == 0 for a in field)


def test_a_failed_wall_of_flame_burns_nobody():
    caster, field, fight = _walling(4)

    with _wall_cast(hope=2, fear=3):
        result = wall_of_flame(caster, field[0], fight)

    assert result is not None and not result.attack_roll.is_success
    assert all(a.hp_marked == 0 for a in field)


def test_the_wall_of_flame_deals_one_roll_to_everything_it_caught():
    """One roll rolled once and reused, the standing reading for an area effect."""
    caster, field, fight = _walling(4)

    with _wall_cast(hope=12, fear=11):
        result = wall_of_flame(caster, field[0], fight)

    burnt = [a for a in field if a.hp_marked]
    assert result.damage_roll is not None
    assert burnt and all(a.hp_marked == burnt[0].hp_marked for a in burnt)


# --- Assessed rather than built ----------------------------------------------


def test_gifted_tracker_was_dismissed_on_its_trigger_not_its_size():
    assessment = assess("Gifted Tracker")

    assert assessment.status.value == "no effect"
    assert "tracked" in assessment.reason


def test_mending_touch_waits_for_sequenced_encounters():
    assert assess("Mending Touch").out_of_combat
    assert assess("Mending Touch").status is None


def test_final_words_cannot_change_a_fight():
    assert assess("Final Words").status.value == "no effect"
