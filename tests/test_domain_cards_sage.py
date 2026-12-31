"""Tests for the Sage domain cards.

Most of these make or respond to rolls, so the dice are patched and what's under
test is the decision-making around them: when a card fires, what it costs, and
what it drains from the GM.

**The Spellcast Roll is patched through `content.spellcast`**, not through the
Sage module. Every domain module used to carry its own `_spellcast` helper and so
its own `roll_duality` import; they now share `content/spellcast.py`, which is
where the call lives. Patching `domain_cards.sage.roll_duality` raises, which is
the good failure - Splendor kept a `roll_duality` import for Healing Hands, so the
same mistake there patches a name nothing calls and the test fails on an
assertion instead.

Restraining isn't tracked, so Vicious Entangle's Restrains are Fear off the GM's
pool per SIMULATION-RULES.md - which makes the Fear count the thing to assert on.

Two pieces of shared machinery are what the later cards are mostly about:

* **The rolled trait** travels with a duality roll and through `roll_bonus`, which
  is the only way Sage-Touched's "double your Agility or Instinct on a roll that
  uses that trait" can be asked at all. The machinery itself is pinned in
  `test_domain_cards.py`; what is here is the card reading it.
* **`ally_roll_bonus`** and **`ally_extra_armor_slot`**, the party-wide twins of
  two hooks that had only ever been holder-scoped. Forest Sprites gives both of
  its benefits to somebody else and could not be written without them.

The readings pinned down here are the ones the module documents as choices:
Sage-Touched's +2 running in every fight because terrain is not modelled, Wild
Surge climbing 1 through 6 and then charging a forced Stress on the way out, and
Forest Sprites spending Hope down to a floor of 2 and burning one sprite per
benefit.

Level 10 adds two more of the same kind. Force of Nature is entered only above a
Hope floor and drops itself the moment the upkeep cannot be paid, which is what
the `BEFORE_AN_ACTION_ROLL` cases are about; and Tempest keeps all three weathers
on the menu, so the cases pin each one's own rider rather than which gets picked.
"""

import random
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.common import FightOutcome, Side
from combat.fight import run_fight
from combat.policy import choose_adversary_target, take_adversary_turn
from combat.rest import Rest
from combat.results import AttackResult
from combat.session import Session
from combat.state import FightState
from content import (
    Status,
    action_options,
    adversary_attack_is_hobbled,
    all_assessments,
    ally_extra_armor_slots,
    apply_on_hit,
    assess,
    take_action,
    total_ally_roll_bonus,
    total_roll_bonus,
    total_spellcast_bonus,
    use_free_abilities,
)
from content.conditions import (
    BEFORE_AN_ACTION_ROLL,
    ENRAPTURED,
    ON_A_GM_TURN,
    RESTRAINED,
    TRANSFORMED,
    VULNERABLE,
    Condition,
)
from content.damage_types import DamageType
from content.names import ADVERSARY, qualified
from content.registry import action, attack_target_kind, preview_object_attack
from content.spellcast import spellcast
from dice.common import AdvantageState
from dice.d20 import D20RollResult
from dice.damage import DamageRollResult, DiceGroup
from dice.duality import DualityRollResult
from domain_cards.sage import (
    BARRIER_STANDING,
    BEETLES,
    BLIZZARD,
    FANE_OF_THE_WILDS,
    FANE_TOKENS,
    FORCE_OF_NATURE,
    FORCE_OF_NATURE_DAMAGE,
    FORCE_OF_NATURE_HOPE_FLOOR,
    FOREST_SPRITES,
    FOREST_SPRITES_ATTACK_BONUS,
    FOREST_SPRITES_HOPE_FLOOR,
    HURRICANE,
    REJUVENATION_BARRIER,
    SAGE_TOUCHED,
    SANDSTORM,
    SANDSTORM_SHROUD,
    SPRITES_STANDING,
    TEMPEST,
    TEMPESTS,
    WILD_SURGE,
    WILD_SURGE_DIE,
    WILD_SURGE_MAX,
    beetles_take_the_hit,
    fire_flies,
    force_of_nature,
    force_of_nature_strikes,
    sandstorm_blinds,
    tekaira_armored_beetles,
    tempest,
    vicious_entangle,
)

CONJURED_STEEDS = "Conjured Steeds"
FORAGER = "Forager"


def _fortress_fight(*, features=(), damage_modifier=0, exposed=(), caster_cards=()):
    caster = _make_level_7_pc(
        domain_cards_loadout=["Wild Fortress", *caster_cards], hope_marked=2,
    )
    ally = _make_level_7_pc(name="Ally", hp_marked=6)
    adversary = Adversary(
        name="Attacker", tier=1, difficulty=12, major_threshold=6,
        severe_threshold=12, hp_max=5, stress_max=3, attack_modifier=0,
        damage_dice=[DiceGroup(1, 6)], damage_modifier=damage_modifier,
        features=list(features),
    )
    fight = FightState("Fortress", [caster, ally, *exposed], [adversary])
    with (
        patch("random.shuffle"),
        patch("content.spellcast.roll_duality", return_value=_roll(
            hope=12, fear=12, modifier=0, difficulty=13,
        )),
    ):
        assert take_action(caster, adversary, fight) is not None
    return fight, caster, ally, adversary


def test_wild_fortress_gives_a_fully_sheltered_party_one_attack_target():
    fight, caster, ally, adversary = _fortress_fight()
    fight.last_attacker_of[id(adversary)] = ally
    target = choose_adversary_target(adversary, fight)
    assert target is not caster and target is not ally
    assert target is not None
    assert target.hp_max == 3


def test_wild_fortress_draw_ignores_memory_and_only_honors_legal_compulsions():
    exposed = _make_level_7_pc(name="Exposed", domain_cards_loadout=["Enrapture"])
    fight, caster, ally, adversary = _fortress_fight(
        exposed=[exposed], caster_cards=["Enrapture"],
    )
    fight.last_attacker_of[id(adversary)] = exposed
    fight.apply_condition(adversary, Condition(name=ENRAPTURED, source=caster))

    with patch("random.choice", side_effect=lambda candidates: candidates[-1]) as draw:
        dome = choose_adversary_target(adversary, fight)
    draw.assert_called_once()
    candidates = draw.call_args.args[0]
    assert candidates == [dome]
    assert dome.hp_max == 3

    fight.apply_condition(adversary, Condition(name=ENRAPTURED, source=exposed))
    with patch("random.choice") as draw:
        assert choose_adversary_target(adversary, fight) is exposed
    draw.assert_not_called()


def test_wild_fortress_does_not_offer_sheltered_shielder_an_exposed_pcs_attack():
    exposed = _make_level_7_pc(name="Exposed", hp_marked=5, domain_cards_loadout=["Enrapture"])
    fight, caster, _, adversary = _fortress_fight(
        exposed=[exposed], caster_cards=["I Am Your Shield"],
    )
    fight.apply_condition(adversary, Condition(name=ENRAPTURED, source=exposed))
    with (
        patch("adversaries.adversary.roll_d20", return_value=D20RollResult(
            [15], 0, AdvantageState.NONE, exposed.evasion,
        )),
        patch("dice.damage.random.randint", return_value=1),
    ):
        take_adversary_turn(adversary, fight)
    assert exposed.hp_marked == 6
    assert caster.hp_marked == 0
    assert caster.stress_marked == 0


def test_wild_fortress_standard_attack_auto_hits_without_pc_riders():
    fight, caster, ally, adversary = _fortress_fight(
        features=["Momentum"], damage_modifier=14,
    )
    dome = choose_adversary_target(adversary, fight)
    with patch("adversaries.adversary.roll_d20") as attack_roll:
        result = take_adversary_turn(adversary, fight)

    attack_roll.assert_not_called()
    assert result.hit
    assert result.attack_roll is None
    assert dome.hp_marked == 2  # 15–20 damage is Major against the dome.
    assert (caster.hp_marked, ally.hp_marked, fight.fear) == (0, 6, 0)


def _register_test_dome_attack(name, *, fear=0, stress=0, limited=False):
    """Flat 15 (Major) with independently configurable costs and use limits."""
    title = f"Test Dome: {name}"
    damage = {"damage_dice": [], "damage_modifier": 15}

    def eligible(adversary, fight):
        return (
            fight.fear >= fear
            and (not stress or adversary.will_spend_stress(stress))
            and (not limited or fight.can_use_once_per_rest(adversary, title))
        )

    def preview(adversary, target, fight):
        if eligible(adversary, fight):
            return adversary.preview_attack(target, fight, **damage, fear=fear, stress=stress)

    @action(qualified(ADVERSARY, title), attack_target="object_allowed", preview=preview)
    def attack(adversary, target, fight):
        if not eligible(adversary, fight):
            return None
        if limited:
            fight.use_once_per_rest(adversary, title)
        if fear:
            fight.spend_fear(fear)
        if stress:
            adversary.spend_stress(stress)
        fight.note(title)
        return adversary.attack(target, fight=fight, **damage)

    return title


_FREE_ATTACK = _register_test_dome_attack("Free")
_LIMITED_ATTACK = _register_test_dome_attack("Limited", limited=True)
_FEAR_ATTACK = _register_test_dome_attack("One Fear", fear=1)
_MORE_FEAR_ATTACK = _register_test_dome_attack("Two Fear", fear=2)
_STRESS_ATTACK = _register_test_dome_attack("One Stress", stress=1)
_BOTH_COSTS_ATTACK = _register_test_dome_attack("Both Costs", fear=1, stress=1)
_MORE_STRESS_ATTACK = _register_test_dome_attack("Two Stress", stress=2)


@pytest.mark.parametrize("dome_damage", [0, 2])
def test_wild_fortress_chooses_d30_over_flat_15(dome_damage):
    fight, _, _, adversary = _fortress_fight(features=[_FREE_ATTACK])
    dome, = fight.intact_attack_objects
    dome.hp_marked = dome_damage
    adversary.damage_dice = [DiceGroup(1, 30)]

    # 1d30 marks 47/30 expected HP on an intact dome, below the flat 15's 2 HP.
    # Its higher mean still wins, even with just one unmarked HP left.
    with patch("dice.damage.random.randint", return_value=1):
        result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == 1


@pytest.mark.parametrize(("features", "winner", "fear_spent", "stress_spent"), [
    ([_STRESS_ATTACK, _FEAR_ATTACK, _FREE_ATTACK], _FREE_ATTACK, 0, 0),
    ([_STRESS_ATTACK, _FEAR_ATTACK], _FEAR_ATTACK, 1, 0),
    ([_MORE_FEAR_ATTACK, _FEAR_ATTACK], _FEAR_ATTACK, 1, 0),
    ([_MORE_STRESS_ATTACK, _BOTH_COSTS_ATTACK], _BOTH_COSTS_ATTACK, 1, 1),
    ([_BOTH_COSTS_ATTACK, _STRESS_ATTACK], _STRESS_ATTACK, 0, 1),
])
def test_wild_fortress_equal_damage_prefers_lower_resource_tier_then_cost(
    features, winner, fear_spent, stress_spent,
):
    fight, _, _, adversary = _fortress_fight(features=features)
    fight.logging = True
    fight.fear = 2
    result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == 15
    assert winner in fight.log
    assert (fight.fear_spent, adversary.stress_marked) == (fear_spent, stress_spent)


def test_wild_fortress_randomizes_equal_cost_ties_without_penalizing_limited_use():
    fight, _, _, adversary = _fortress_fight(features=[_FREE_ATTACK, _LIMITED_ATTACK])
    fight.logging = True
    dome, = fight.intact_attack_objects

    # Each tied attack can be selected. The limited one is not offered again
    # after its use, even though its damage and cost are still just as good.
    with patch("random.choice", side_effect=lambda candidates: candidates[-1]) as draw:
        take_adversary_turn(adversary, fight)
    assert [len(call.args[0]) for call in draw.call_args_list] == [1, 2]
    assert fight.log[-2] == _LIMITED_ATTACK
    assert not fight.can_use_once_per_rest(adversary, _LIMITED_ATTACK)
    dome.hp_marked = 0

    with patch("random.choice", side_effect=lambda candidates: candidates[0]) as draw:
        take_adversary_turn(adversary, fight)
    assert [len(call.args[0]) for call in draw.call_args_list] == [1]
    assert fight.log[-2] == _FREE_ATTACK


@pytest.mark.parametrize("fear", [0, 1])
def test_wild_fortress_only_offers_affordable_fear_attacks_and_charges_on_hit(fear):
    fight, _, _, adversary = _fortress_fight(features=["Grab and Drag"])
    fight.fear = fear

    with patch("dice.damage.random.randint", return_value=1):
        result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == (3 if fear else 1)
    assert fight.fear == 0 and fight.fear_spent == fear


@pytest.mark.parametrize(("hp", "stress_marked", "bite"), [
    (6, 0, False), (5, 0, True), (3, 1, False), (2, 1, True), (1, 2, False),
])
def test_wild_fortress_preserves_stress_desperation_including_last_slot(hp, stress_marked, bite):
    fight, _, _, adversary = _fortress_fight(features=["Bite"])
    adversary.hp_max = 7
    adversary.hp_marked = 7 - hp
    adversary.stress_max = 2
    adversary.stress_marked = stress_marked

    with patch("dice.damage.random.randint", return_value=1):
        result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == (13 if bite else 1)
    assert adversary.stress_marked == stress_marked + int(bite)


def test_wild_fortress_uses_standard_attack_when_ranked_grapple_declines():
    fight, _, _, adversary = _fortress_fight(features=["Grapple"])
    fight.logging = True
    with (
        patch("random.choice", side_effect=lambda candidates: candidates[-1]),
        patch("random.random", return_value=0.9) as reach,
        patch("dice.damage.random.randint", return_value=1),
    ):
        result = take_adversary_turn(adversary, fight)

    reach.assert_called_once()  # Grapple rolled only after it was selected.
    assert result.automatic_hit and result.damage_roll.total == 1
    assert not any("Grapple" in line for line in fight.log)


def test_wild_fortress_excludes_mixed_non_attacks_and_creature_only_actions():
    fight, _, _, adversary = _fortress_fight(features=["Broken Magic", "Curse", "Heel Turn"])
    with (
        patch("random.shuffle") as shuffle,
        patch("dice.damage.random.randint", return_value=1) as damage_die,
    ):
        result = take_adversary_turn(adversary, fight)

    shuffle.assert_not_called()
    damage_die.assert_called_once_with(1, 6)
    assert result.automatic_hit and result.damage_roll.total == 1
    assert adversary.stress_marked == 0


def test_all_modelled_object_attack_previews_are_eligible_and_read_only():
    fight, _, _, adversary = _fortress_fight()
    fight.logging = True
    fight.fear = 12
    for _ in range(5):  # Enough living kin for Group Attack and Pack Tactics.
        fight.summon(adversary.spawn())
    prefix = f"{ADVERSARY}:"
    adversary.features = [
        title.removeprefix(prefix) for title, effects in all_assessments().items()
        if title.startswith(prefix) and any(e.source == "features.adversaries" for e in effects)
    ]
    options = [
        option for option in action_options(adversary, shuffled=False)
        if attack_target_kind(option) == "object_allowed"
    ]
    assert options
    dome, = fight.intact_attack_objects
    # Exercise each preview alone so unrelated features cannot mask its formula.
    for feature in list(adversary.features):
        adversary.features = [feature, "Pack Tactics (1d6+5, Fear)", "Headbutt", "Overload"]
        for option in action_options(adversary, shuffled=False):
            if option not in options:
                continue
            state = asdict(fight)
            rng = random.getstate()
            assert preview_object_attack(option, adversary, dome, fight) is not None, feature
            assert random.getstate() == rng, feature
            assert asdict(fight) == state, feature


def test_wild_fortress_uses_live_replacement_to_rank_standard_attack():
    fight, _, _, adversary = _fortress_fight(
        features=["Bite", "Horde (1d6+20)"], damage_modifier=0,
    )
    adversary.hp_marked = 3

    with patch("dice.damage.random.randint", return_value=1):
        result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == 21
    assert adversary.stress_marked == 0


@pytest.mark.parametrize(("pack_size", "damage", "fear"), [(2, 15, 0), (6, 20, 1)])
def test_wild_fortress_weights_pack_tactics_and_only_grants_fear_if_it_resolves(
    pack_size, damage, fear,
):
    fight, _, _, adversary = _fortress_fight(
        features=[_FREE_ATTACK, "Pack Tactics (20, Fear)"],
    )
    for _ in range(pack_size - 1):
        fight.summon(adversary.spawn())

    with patch("random.random", return_value=0.1) as spread:
        result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == damage
    assert fight.fear_gained == fear
    assert spread.call_count == fear


def test_wild_fortress_headbutt_preview_does_not_change_last_target():
    fight, _, _, adversary = _fortress_fight(features=["Headbutt", "Spit Acid"])
    with patch("dice.damage.random.randint", return_value=1):
        first = take_adversary_turn(adversary, fight)
        second = take_adversary_turn(adversary, fight)

    assert first.damage_roll.total == 3  # Charge (1d12+2) outranks Spit Acid.
    assert second.damage_roll.total == 2  # Same target: Spit Acid beats the printed attack.


@pytest.mark.parametrize(("evasion", "second_damage"), [(12, 3), (30, 2)])
def test_wild_fortress_area_preview_considers_the_first_pc_hit_for_headbutt(evasion, second_damage):
    fight, _, _, adversary = _fortress_fight(features=["Ramp Up", "Headbutt", "Spit Acid"])
    adversary.range = "Very Far"
    adversary.attack_modifier = 15
    with patch("dice.damage.random.randint", return_value=1):
        first = take_adversary_turn(adversary, fight)
        # Now another target can provide the shared roll's damage context.
        fight.party.append(_make_level_7_pc(name="Exposed", evasion=evasion))
        second = take_adversary_turn(adversary, fight)

    assert first.damage_roll.total == 3  # Charge aimed at the dome.
    # At high Evasion, only six faces let the shared roll use a new target.
    # That chance isn't enough to beat Spit Acid's mean of 7.
    assert second.damage_roll.total == second_damage


def test_wild_fortress_surprise_does_not_count_after_paying_an_upfront_stress():
    fight, _, _, adversary = _fortress_fight(
        features=["Surprise!", "Spinning Serpent"], damage_modifier=4,
    )
    with patch("dice.damage.random.randint", return_value=1):
        first = take_adversary_turn(adversary, fight)
        second = take_adversary_turn(adversary, fight)

    assert first.damage_roll.total == 6
    assert second.damage_roll.total == 5
    assert adversary.stress_marked == 0


def test_wild_fortress_preview_does_not_shuffle_or_initialize_multiple_ally_bonuses():
    fight, _, _, adversary = _fortress_fight()
    adversary.name = "Redcap Blade"
    for _ in range(2):
        ally = adversary.spawn(name="Redcap Candlemaker", features=["Torchbearer"])
        fight.summon(ally)
    dome, = fight.intact_attack_objects

    state, rng = asdict(fight), random.getstate()
    preview = adversary.preview_attack(dome, fight)

    assert preview.expected_damage == 4.5  # 1d6 plus two 50% chances of +1.
    assert random.getstate() == rng
    assert asdict(fight) == state


def test_wild_fortress_accounts_for_stress_already_needed_by_the_attack():
    fight, _, _, adversary = _fortress_fight(features=["Bite", "Overload"], damage_modifier=5)
    adversary.stress_max = 1
    adversary.hp_marked = 3  # Last slot is available for either Bite or Overload, not both.

    with patch("dice.damage.random.randint", return_value=1):
        result = take_adversary_turn(adversary, fight)

    assert result.damage_roll.total == 16  # 1d6+5+10 averages 18.5 versus Bite's 17.5.
    assert adversary.stress_marked == 1


def test_wild_fortress_second_dome_does_not_take_an_already_sheltered_ally():
    second_caster = _make_level_7_pc(
        name="Second caster", domain_cards_loadout=["Wild Fortress"], hope_marked=2,
    )
    second_ally = _make_level_7_pc(name="Second ally", hp_marked=6)
    fight, caster, ally, adversary = _fortress_fight(exposed=[second_caster, second_ally])
    first_dome, = fight.intact_attack_objects

    with (
        patch("random.shuffle"),
        patch("content.spellcast.roll_duality", return_value=_roll(
            hope=12, fear=12, modifier=0, difficulty=13,
        )),
    ):
        take_action(second_caster, adversary, fight)

    with patch("random.choice", side_effect=lambda candidates: candidates[-1]) as draw:
        second_dome = choose_adversary_target(adversary, fight)
    assert draw.call_args.args[0] == [first_dome, second_dome]
    assert second_dome.occupants == (second_caster, second_ally)

    second_dome.take_damage(30)
    assert choose_adversary_target(adversary, fight) is first_dome
    assert fight.cannot_act(caster) and fight.cannot_act(ally)
    assert not fight.cannot_act(second_caster) and not fight.cannot_act(second_ally)
    first_dome.take_damage(30)
    fight.last_attacker_of[id(adversary)] = ally
    with patch("random.choice") as draw:
        assert choose_adversary_target(adversary, fight) is ally
    draw.assert_not_called()


def test_wild_fortress_keeps_surprise_damage_but_not_creature_only_opportunist():
    fight, _, _, adversary = _fortress_fight(
        features=["Surprise!", "Opportunist"], damage_modifier=10,
    )
    for _ in range(5):
        fight.summon(Adversary(
            name="Dredge", tier=1, difficulty=12, major_threshold=6, severe_threshold=12,
            hp_max=3, stress_max=2, attack_modifier=0, damage_dice=[], damage_modifier=1,
        ))
    dome = choose_adversary_target(adversary, fight)
    with (
        patch("random.randint", side_effect=[4, 1]),
        patch("adversaries.adversary.roll_d20") as attack_roll,
    ):
        result = take_adversary_turn(adversary, fight)

    attack_roll.assert_not_called()
    assert result.damage_roll.total == 15
    assert dome.hp_marked == 2  # Without Surprise! it marks 1; with Opportunist it breaks.


def test_wild_fortress_skips_pc_only_attacks_but_allows_blend_in():
    fight, _, _, adversary = _fortress_fight(
        features=["Heel Turn", "Blend In"], damage_modifier=0,
    )
    with (
        patch("random.shuffle"),
        patch("adversaries.adversary.roll_d20") as attack_roll,
    ):
        result = take_adversary_turn(adversary, fight)

    attack_roll.assert_not_called()
    assert result.automatic_hit
    assert adversary.stress_marked == 1  # Blend In, not Heel Turn.
    assert fight.is_hidden(adversary)


def test_wild_fortress_allows_a_rider_that_directly_marks_target_hp():
    fight, caster, ally, adversary = _fortress_fight(
        features=["Bloodsucker"], damage_modifier=14,
    )
    dome, = fight.intact_attack_objects
    with patch("dice.damage.random.randint", return_value=1):
        result = take_adversary_turn(adversary, fight)

    assert result.hp_marked == 2  # Major damage, then Bloodsucker marks the last HP.
    assert dome.hp_marked == 3 and adversary.stress_marked == 1
    assert not fight.cannot_act(caster) and not fight.cannot_act(ally)
    assert (caster.hp_marked, ally.hp_marked) == (0, 6)


def test_wild_fortress_bite_spends_stress_but_does_not_restrain_occupants():
    fight, caster, ally, adversary = _fortress_fight(features=["Bite", "Momentum"])
    dome = choose_adversary_target(adversary, fight)
    with (
        patch("random.shuffle"),
        patch("adversaries.adversary.roll_d20") as attack_roll,
        patch("dice.damage.random.randint", return_value=2),
    ):
        result = take_adversary_turn(adversary, fight)

    attack_roll.assert_not_called()
    assert result.damage_roll.total == 16
    assert dome.hp_marked == 2
    assert adversary.stress_marked == 1
    assert not any(fight.has_condition(pc, RESTRAINED) for pc in (caster, ally))
    assert (caster.hp_marked, ally.hp_marked, fight.fear) == (0, 6, 0)


@pytest.mark.parametrize("dome_damage", [0, 2])
def test_wild_fortress_area_attack_counts_dome_once_and_crits_only_exposed_pc(dome_damage):
    exposed = _make_level_7_pc(name="Exposed", severe_threshold=15)
    fight, caster, ally, adversary = _fortress_fight(
        features=["Hail of Boulders"], exposed=[exposed],
    )
    dome, = fight.intact_attack_objects
    if dome_damage:
        dome.take_damage(15)

    critical = D20RollResult([20], 0, AdvantageState.NONE, exposed.evasion)
    with (
        patch("random.random", return_value=0.9),
        patch("adversaries.adversary.roll_d20", return_value=critical) as roll,
        patch("dice.damage.random.randint", return_value=8) as damage_die,
    ):
        take_adversary_turn(adversary, fight)

    roll.assert_called_once()
    damage_die.assert_called_once_with(1, 10)
    assert dome.hp_marked == dome_damage + 1
    assert exposed.hp_marked == 3  # Ordinary damage 10, critical damage 20.
    assert (caster.hp_marked, ally.hp_marked) == (0, 6)
    assert fight.fear == 1  # Hail of Boulders hit two targets.
    assert fight.cannot_act(caster) == fight.cannot_act(ally) == (dome_damage == 0)


@pytest.mark.parametrize("intact", [True, False])
def test_wild_fortress_preserves_adversary_action_shuffle_when_aimed_at_a_pc(intact):
    exposed = _make_level_7_pc(name="Exposed", domain_cards_loadout=["Enrapture"])
    fight, caster, ally, adversary = _fortress_fight(
        features=["Hail of Boulders"], exposed=[exposed], damage_modifier=20,
    )
    dome, = fight.intact_attack_objects
    if intact:
        fight.apply_condition(adversary, Condition(name=ENRAPTURED, source=exposed))
    else:
        dome.take_damage(30)
        fight.last_attacker_of[id(adversary)] = exposed
    with (
        patch("random.shuffle"),
        patch("random.random", return_value=0.9),
        patch("adversaries.adversary.roll_d20", return_value=D20RollResult(
            [20], 0, AdvantageState.NONE, exposed.evasion,
        )),
        patch("dice.damage.random.randint", return_value=8),
    ):
        take_adversary_turn(adversary, fight)
    assert dome.hp_marked == (0 if intact else 3)
    assert exposed.hp_marked == 3
    if intact:
        assert (caster.hp_marked, ally.hp_marked, fight.fear) == (0, 6, 0)


def test_wild_fortress_preserves_non_attack_redirection():
    guard = _make_level_7_pc(name="Exposed guard", domain_cards_loadout=["I Am Your Shield"])
    exposed = _make_level_7_pc(name="Exposed", hp_marked=5, domain_cards_loadout=["Enrapture"])
    fight, _, ally, adversary = _fortress_fight(
        features=["Broken Magic"], exposed=[guard, exposed],
    )
    fight.apply_condition(adversary, Condition(name=ENRAPTURED, source=exposed))
    dome, = fight.intact_attack_objects

    with (
        patch("random.shuffle"),
        patch("random.randint", return_value=1),
    ):
        result = take_adversary_turn(adversary, fight)

    assert not result.made_an_attack
    assert guard.stress_marked == 1
    assert guard.hp_marked == 1
    assert exposed.hp_marked == 5
    assert ally.hp_marked == 6 and dome.hp_marked == 0


def test_wild_fortress_breaks_after_caster_falls_to_non_attack_damage():
    fight, caster, ally, adversary = _fortress_fight(
        features=["Feel My Pain"], damage_modifier=30,
    )
    caster.hp_marked = 7
    adversary.stress_marked = 1
    dome, = fight.intact_attack_objects
    with patch("random.randint", return_value=1):
        adversary.take_damage(1, fight)  # Feel My Pain reaches the sheltered caster.

    assert not caster.is_conscious
    assert dome.hp_marked == 0
    assert fight.cannot_act(ally)

    take_adversary_turn(adversary, fight)

    assert not dome.intact
    assert ally.hp_marked == 6 and not fight.cannot_act(ally)


def test_wild_fortress_released_ally_can_win_after_caster_falls_in_fight_loop():
    caster = _make_level_7_pc(
        name="Caster", domain_cards_loadout=["Wild Fortress"], hope_marked=2, hp_marked=7,
    )
    ally = _make_level_7_pc(name="Sheltered ally", hp_marked=6)
    exposed = _make_level_7_pc(name="Exposed ally")
    adversary = Adversary(
        name="Mage", tier=1, difficulty=12, major_threshold=30, severe_threshold=40,
        hp_max=2, stress_max=1, attack_modifier=0, damage_dice=[], damage_modifier=30,
        features=["Feel My Pain"], stress_marked=1,
    )
    encounter = SimpleNamespace(
        name="Fortress", spawn=lambda: ([caster, ally, exposed], [adversary]),
        starting_spotlight=Side.PCS, starting_fear=0, rest=Rest.LONG, session=Session.FRESH,
    )

    with (
        patch("random.choice", side_effect=lambda candidates: candidates[0]),
        patch("random.shuffle"),
        patch("random.randint", return_value=1),
        patch("content.spellcast.roll_duality", return_value=_roll(
            hope=12, fear=4, modifier=0, difficulty=13,
        )),
        patch("items.weapons.roll_duality", side_effect=[
            _roll(hope=8, fear=10, modifier=0, difficulty=12),
            _roll(hope=12, fear=12, modifier=0, difficulty=12),
        ]),
    ):
        result = run_fight(encounter, logging=True)

    assert result.outcome is FightOutcome.PARTY_VICTORY
    assert not caster.is_conscious
    assert result.pc_actions == 3 and result.adversary_activations == 1
    pain, collapse, finishing_attack = (
        next(index for index, line in enumerate(result.log) if text in line)
        for text in ("shares the pain", "dome falls", "Sheltered ally hits")
    )
    assert pain < collapse < finishing_attack


def _make_ranger(**overrides) -> PlayerCharacter:
    defaults = dict(
        name="Luma",
        level=2,
        character_class="Ranger",
        subclass="Beastbound",
        # Invented, so nothing else can join the roll or soften the damage.
        ancestry="Unwritten Ancestry",
        community="Unwritten Community",
        traits={
            "agility": 2, "strength": 0, "finesse": 1,
            "instinct": 1, "presence": 0, "knowledge": 0,
        },
        evasion=11,
        proficiency=1,
        major_threshold=6,
        severe_threshold=12,
        hp_max=6,
        stress_max=6,
        hope_max=6,
        armor_max=0,  # off unless a test is about armor
        primary_weapon="Shortbow",
        secondary_weapon=None,
        armor_item="Gambeson Armor",
        domain_cards_loadout=["Vicious Entangle", "Conjure Swarm"],
        domain_cards_vault=[],
        experiences=[],
        consumables=[],
        spellcast_trait="agility",
    )
    defaults.update(overrides)
    return PlayerCharacter(**defaults)


def _make_level_7_pc(**overrides) -> PlayerCharacter:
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
        armor_max=0,  # off unless a case is about armor
        primary_weapon="Broadsword",
        secondary_weapon=None,
        # No armor, deliberately: an armor feature registered on a damage hook
        # would sit in the middle of what is being measured.
        armor_item="",
        domain_cards_loadout=[],
        domain_cards_vault=[],
        experiences=[],
        consumables=[],
    )
    defaults.update(overrides)
    return PlayerCharacter(**defaults)


def _make_level_8_pc(**overrides) -> PlayerCharacter:
    defaults = dict(
        name="Test PC",
        level=8,
        character_class="Unwritten Class",
        subclass="Unwritten Subclass",
        ancestry="Unwritten Ancestry",
        community="Unwritten Community",
        traits={
            "agility": 1,
            "strength": 2,
            "finesse": 1,
            "instinct": 1,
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
        armor_max=0,  # off unless a case is about armor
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


def _make_bandit(name: str = "Bandit", difficulty: int = 11) -> Adversary:
    """The level 1-2 cards' target, with a Difficulty a roll can actually miss."""
    return Adversary(
        name=name,
        tier=1,
        difficulty=difficulty,
        major_threshold=5,
        severe_threshold=10,
        hp_max=5,
        stress_max=3,
        attack_modifier=1,
    )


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


def _fight(ranger: PlayerCharacter, adversaries: list[Adversary], fear: int = 3) -> FightState:
    return FightState(
        encounter_name="Test",
        party=[ranger],
        adversaries=adversaries,
        fear=fear,
    )


def _rested_state(party, adversaries, **overrides) -> FightState:
    """A fight the party walked into off a long rest, for the per-rest cards."""
    overrides.setdefault("rest", Rest.LONG)
    return FightState(
        encounter_name="Test", party=party, adversaries=adversaries, **overrides
    )


def _roll(*, hope: int, fear: int, modifier: int, difficulty: int) -> DualityRollResult:
    return DualityRollResult(
        hope_die_result=hope,
        fear_die_result=fear,
        modifier=modifier,
        advantage_state=AdvantageState.NONE,
        advantage_die_result=None,
        help_dice_results=None,
        difficulty=difficulty,
    )


HIT = _roll(hope=9, fear=6, modifier=2, difficulty=11)  # total 17
MISS = _roll(hope=2, fear=1, modifier=2, difficulty=11)  # total 5


def _damage(total: int) -> DamageRollResult:
    return DamageRollResult(
        dice_groups=[DiceGroup(count=1, sides=8)], die_results=[[total - 1]], modifier=1
    )


def _succeeding(difficulty: int):
    """Patch the shared cast so a printed-Difficulty spell definitely lands."""
    return patch(
        "content.spellcast.roll_duality",
        return_value=_roll(hope=12, fear=11, modifier=0, difficulty=difficulty),
    )


# --- Vicious Entangle --------------------------------------------------------


def test_entangle_deals_damage_and_drains_a_fear_for_the_restrain():
    ranger = _make_ranger(hope_marked=0)
    adversary = _make_bandit()
    fight = _fight(ranger, [adversary], fear=3)

    with (
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(6)),
    ):
        result = vicious_entangle(ranger, adversary, fight)

    assert result.hit is True
    assert adversary.hp_marked == 2  # 6 is at the Major threshold of 5
    assert fight.fear == 2


def test_a_missed_entangle_costs_the_gm_nothing():
    ranger = _make_ranger()
    adversary = _make_bandit()
    fight = _fight(ranger, [adversary], fear=3)

    with (
        patch("content.spellcast.roll_duality", return_value=MISS),
        patch("content.pc_attacks.roll_damage") as mock_roll_damage,
    ):
        result = vicious_entangle(ranger, adversary, fight)

    assert result.hit is False
    assert result.damage_roll is None
    assert fight.fear == 3
    mock_roll_damage.assert_not_called()


def test_a_hope_buys_a_second_restrain_and_a_second_fear():
    ranger = _make_ranger(hope_marked=2)
    first, second = _make_bandit("First"), _make_bandit("Second")
    fight = _fight(ranger, [first, second], fear=3)

    with (
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(6)),
    ):
        vicious_entangle(ranger, first, fight)

    assert ranger.hope_marked == 1
    assert fight.fear == 1  # one Fear per Restrain


def test_no_hope_is_spent_with_nobody_else_to_restrain():
    ranger = _make_ranger(hope_marked=2)
    adversary = _make_bandit()
    fight = _fight(ranger, [adversary], fear=3)

    with (
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(6)),
    ):
        vicious_entangle(ranger, adversary, fight)

    assert ranger.hope_marked == 2


def test_no_hope_is_spent_when_the_gm_has_no_fear_left_to_take():
    """At 0 Fear a temporary condition is free to the GM, so the Hope buys nothing."""
    ranger = _make_ranger(hope_marked=2)
    first, second = _make_bandit("First"), _make_bandit("Second")
    fight = _fight(ranger, [first, second], fear=0)

    with (
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(6)),
    ):
        vicious_entangle(ranger, first, fight)

    assert ranger.hope_marked == 2
    assert fight.fear == 0


def test_a_caster_with_no_spellcast_trait_declines():
    """Declining is how unusable content shows up, rather than a wrong guess."""
    ranger = _make_ranger(spellcast_trait="")
    adversary = _make_bandit()
    fight = _fight(ranger, [adversary])

    assert vicious_entangle(ranger, adversary, fight) is None


# --- Conjure Swarm: the beetles ----------------------------------------------


def test_the_beetles_cost_a_stress_to_conjure():
    ranger = _make_ranger()
    fight = _fight(ranger, [_make_bandit()])

    assert tekaira_armored_beetles(ranger, fight) is True
    assert ranger.stress_marked == 1
    assert fight.token_count(ranger, BEETLES) == 1


def test_the_beetles_are_not_conjured_twice():
    ranger = _make_ranger()
    fight = _fight(ranger, [_make_bandit()])
    tekaira_armored_beetles(ranger, fight)

    assert tekaira_armored_beetles(ranger, fight) is False
    assert ranger.stress_marked == 1


def test_the_beetles_keep_the_last_stress_slot_free():
    ranger = _make_ranger(stress_max=2)
    ranger.mark_stress(1)
    fight = _fight(ranger, [_make_bandit()])

    assert tekaira_armored_beetles(ranger, fight) is False
    assert ranger.stress_marked == 1


def test_the_beetles_take_one_threshold_off_the_next_hit():
    ranger = _make_ranger(hope_marked=0)
    fight = _fight(ranger, [_make_bandit()])
    tekaira_armored_beetles(ranger, fight)

    assert beetles_take_the_hit(ranger, 12, 3, fight) == 2


def test_the_beetles_are_spent_unless_a_hope_keeps_them_up():
    ranger = _make_ranger(hope_marked=0)
    fight = _fight(ranger, [_make_bandit()])
    tekaira_armored_beetles(ranger, fight)

    beetles_take_the_hit(ranger, 12, 3, fight)

    assert fight.token_count(ranger, BEETLES) == 0
    assert beetles_take_the_hit(ranger, 12, 3, fight) == 3  # gone


def test_a_hope_keeps_the_beetles_up_for_the_next_hit():
    ranger = _make_ranger(hope_marked=4)
    fight = _fight(ranger, [_make_bandit()])
    tekaira_armored_beetles(ranger, fight)

    assert beetles_take_the_hit(ranger, 12, 3, fight) == 2
    assert ranger.hope_marked == 3
    assert fight.token_count(ranger, BEETLES) == 1


def test_the_beetles_are_not_spent_on_a_hit_armor_already_absorbed():
    ranger = _make_ranger(hope_marked=0)
    fight = _fight(ranger, [_make_bandit()])
    tekaira_armored_beetles(ranger, fight)

    assert beetles_take_the_hit(ranger, 4, 0, fight) == 0
    assert fight.token_count(ranger, BEETLES) == 1


def test_the_beetles_do_nothing_without_a_fight_to_read_state_from():
    assert beetles_take_the_hit(_make_ranger(), 12, 3, None) == 3


# --- Conjure Swarm: the fire flies -------------------------------------------


def test_fire_flies_declines_against_a_single_adversary():
    """A Hope for less than a bow shot; the card wants a crowd."""
    ranger = _make_ranger(hope_marked=3)
    adversary = _make_bandit()
    fight = _fight(ranger, [adversary])

    assert fire_flies(ranger, adversary, fight) is None
    assert ranger.hope_marked == 3


def test_fire_flies_declines_without_a_hope_to_spend():
    ranger = _make_ranger(hope_marked=0)
    crowd = [_make_bandit(f"Bandit {n}") for n in range(3)]
    fight = _fight(ranger, crowd)

    assert fire_flies(ranger, crowd[0], fight) is None


def test_fire_flies_hits_everything_it_reaches_and_costs_one_hope():
    """One roll and one damage roll, applied to each adversary it beat."""
    ranger = _make_ranger(hope_marked=3)
    crowd = [_make_bandit(f"Bandit {n}") for n in range(3)]
    fight = _fight(ranger, crowd)
    damage = DamageRollResult(
        dice_groups=[DiceGroup(count=2, sides=8)], die_results=[[4, 4]], modifier=3
    )

    with (
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=damage) as mock_roll_damage,
    ):
        result = fire_flies(ranger, crowd[0], fight)

    assert ranger.hope_marked == 2
    assert mock_roll_damage.call_count == 1
    # Close range reaches 2 of 3, and 11 damage is Severe against a 10 threshold.
    assert sum(1 for adversary in crowd if adversary.hp_marked) == 2
    assert result.hp_marked == 6


def test_fire_flies_is_rolled_against_the_area_and_resolved_per_target():
    """The roll faces the whole area, not the one adversary the policy picked.

    This is the difference from Whirlwind, which rolls against a single target
    and reuses that roll: here every adversary in the area is checked against
    its own Difficulty, and the roll counts as a success if it beat any of them.
    """
    ranger = _make_ranger(hope_marked=3)
    easy = _make_bandit("Easy", difficulty=11)
    hard = _make_bandit("Hard", difficulty=20)
    spare = _make_bandit("Spare", difficulty=11)
    fight = _fight(ranger, [easy, hard, spare])
    damage = DamageRollResult(
        dice_groups=[DiceGroup(count=2, sides=8)], die_results=[[4, 4]], modifier=3
    )

    with (
        patch("content.spellcast.roll_duality", return_value=HIT) as mock_roll_duality,
        patch("content.pc_attacks.roll_damage", return_value=damage),
    ):
        result = fire_flies(ranger, hard, fight)

    # Rolled against the lowest Difficulty in the area, not the picked target's.
    assert mock_roll_duality.call_args.kwargs["difficulty"] == 11
    assert easy.hp_marked == 3  # 11 damage is Severe against a 10 threshold
    assert hard.hp_marked == 0  # a total of 17 didn't beat its Difficulty of 20
    assert result.hit is True


def test_fire_flies_spends_no_hope_when_the_roll_beat_nobody():
    ranger = _make_ranger(hope_marked=3)
    crowd = [_make_bandit(f"Bandit {n}", difficulty=20) for n in range(3)]
    fight = _fight(ranger, crowd)

    with (
        patch("content.spellcast.roll_duality", return_value=MISS),
        patch("content.pc_attacks.roll_damage") as mock_roll_damage,
    ):
        result = fire_flies(ranger, crowd[0], fight)

    assert result.damage_roll is None
    assert ranger.hope_marked == 3
    mock_roll_damage.assert_not_called()


# --- Sage-Touched ------------------------------------------------------------


def test_the_spellcast_bonus_is_simply_on():
    """Ruled: every fight counts as a natural environment."""
    caster = _make_level_7_pc(domain_cards_loadout=[SAGE_TOUCHED])
    target = _make_adversary()
    fight = _rested_state([caster], [target])

    assert total_spellcast_bonus(caster, target, fight) == 2


def test_the_spellcast_bonus_does_not_reach_a_weapon_swing():
    caster = _make_level_7_pc(domain_cards_loadout=[SAGE_TOUCHED])
    target = _make_adversary()
    fight = _rested_state([caster], [target])

    assert total_roll_bonus(caster, target, fight, trait="strength") == 0


def test_the_doubling_fires_on_a_roll_that_uses_the_trait():
    holder = _make_level_7_pc(domain_cards_loadout=[SAGE_TOUCHED])
    target = _make_adversary()
    fight = _rested_state([holder], [target])

    # Agility 3, doubled - so the roll gets the trait a second time.
    assert total_roll_bonus(holder, target, fight, trait="agility") == 3


def test_the_doubling_declines_on_a_trait_the_card_does_not_name():
    holder = _make_level_7_pc(domain_cards_loadout=[SAGE_TOUCHED])
    target = _make_adversary()
    fight = _rested_state([holder], [target])

    assert total_roll_bonus(holder, target, fight, trait="finesse") == 0
    # And the use is still there for an Agility roll afterwards.
    assert total_roll_bonus(holder, target, fight, trait="agility") == 3


def test_the_doubling_declines_at_a_trait_of_zero():
    """Instinct is 0 on the test sheet - the standing zero-benefit rule."""
    holder = _make_level_7_pc(domain_cards_loadout=[SAGE_TOUCHED])
    target = _make_adversary()
    fight = _rested_state([holder], [target])

    assert total_roll_bonus(holder, target, fight, trait="instinct") == 0
    assert fight.can_use_once_per_rest(holder, SAGE_TOUCHED) is True


def test_the_doubling_is_once_per_rest():
    holder = _make_level_7_pc(domain_cards_loadout=[SAGE_TOUCHED])
    target = _make_adversary()
    fight = _rested_state([holder], [target])

    assert total_roll_bonus(holder, target, fight, trait="agility") == 3
    assert total_roll_bonus(holder, target, fight, trait="agility") == 0


def test_the_doubling_lands_in_a_spellcast_roll_made_on_that_trait():
    """A Sage whose Spellcast trait is Instinct or Agility gets both clauses."""
    caster = _make_level_7_pc(
        domain_cards_loadout=[SAGE_TOUCHED], spellcast_trait="agility"
    )
    target = _make_adversary()
    fight = _rested_state([caster], [target])

    roll = spellcast(caster, target, fight)

    # Agility 3, the card's +2 to Spellcast Rolls, and Agility doubled again.
    assert roll.modifier == 8
    assert roll.trait == "agility"


# --- Wild Surge --------------------------------------------------------------


def test_the_surge_costs_a_stress_and_places_the_die_at_one():
    holder = _make_level_7_pc(domain_cards_loadout=[WILD_SURGE])
    fight = _rested_state([holder], [])

    assert use_free_abilities(holder, fight, limit=1) == [WILD_SURGE]
    assert holder.stress_marked == 1
    assert fight.token_count(holder, WILD_SURGE_DIE) == 1


def test_the_surge_is_not_raised_twice():
    holder = _make_level_7_pc(domain_cards_loadout=[WILD_SURGE])
    fight = _rested_state([holder], [])

    use_free_abilities(holder, fight, limit=1)
    assert use_free_abilities(holder, fight, limit=1) == []


def test_the_die_adds_its_value_and_then_climbs():
    holder = _make_level_7_pc(domain_cards_loadout=[WILD_SURGE])
    target = _make_adversary()
    fight = _rested_state([holder], [target])
    fight.set_token(holder, WILD_SURGE_DIE, 1)

    assert total_roll_bonus(holder, target, fight, trait="agility") == 1
    assert fight.token_count(holder, WILD_SURGE_DIE) == 2
    assert total_roll_bonus(holder, target, fight, trait="agility") == 2
    assert fight.token_count(holder, WILD_SURGE_DIE) == 3


def test_the_form_drops_after_the_die_pays_out_at_six():
    holder = _make_level_7_pc(domain_cards_loadout=[WILD_SURGE])
    target = _make_adversary()
    fight = _rested_state([holder], [target])
    fight.set_token(holder, WILD_SURGE_DIE, WILD_SURGE_MAX)

    # The sixth payout still gets its +6; the seventh would need a 7.
    assert total_roll_bonus(holder, target, fight, trait="agility") == WILD_SURGE_MAX
    assert fight.token_count(holder, WILD_SURGE_DIE) == 0
    assert holder.stress_marked == 1
    assert total_roll_bonus(holder, target, fight, trait="agility") == 0


def test_the_stress_the_form_costs_is_forced_and_can_reach_hp():
    """A full Stress track means the surge ending marks an HP instead."""
    holder = _make_level_7_pc(domain_cards_loadout=[WILD_SURGE], stress_max=1)
    target = _make_adversary()
    fight = _rested_state([holder], [target])
    holder.stress_marked = 1
    fight.set_token(holder, WILD_SURGE_DIE, WILD_SURGE_MAX)

    total_roll_bonus(holder, target, fight, trait="agility")

    assert holder.hp_marked == 1


# --- Forest Sprites ----------------------------------------------------------


def _conjuring(**overrides):
    caster = _make_level_8_pc(
        name="Druid", domain_cards_loadout=[FOREST_SPRITES], **overrides
    )
    ally = _make_level_8_pc(name="Ally")
    target = _make_adversary()
    return caster, ally, target, _rested_state([caster, ally], [target])


def test_forest_sprites_spends_hope_down_to_the_floor():
    caster, _, target, fight = _conjuring()

    with _succeeding(13):
        assert take_action(caster, target, fight) is not None

    assert caster.hope_marked == FOREST_SPRITES_HOPE_FLOOR
    assert fight.token_count(caster, SPRITES_STANDING) == 6 - FOREST_SPRITES_HOPE_FLOOR


def test_forest_sprites_declines_at_the_floor():
    caster, _, target, fight = _conjuring(hope_marked=FOREST_SPRITES_HOPE_FLOOR)

    with _succeeding(13):
        assert take_action(caster, target, fight) is None


def test_forest_sprites_declines_while_sprites_still_stand():
    caster, _, target, fight = _conjuring()
    fight.set_token(caster, SPRITES_STANDING, 1)

    with _succeeding(13):
        assert take_action(caster, target, fight) is None


def test_a_failed_conjuring_spends_no_hope():
    caster, _, target, fight = _conjuring()

    with patch(
        "content.spellcast.roll_duality",
        return_value=_roll(hope=1, fear=2, modifier=0, difficulty=13),
    ):
        result = take_action(caster, target, fight)

    assert result is not None and not result.attack_roll.is_success
    assert caster.hope_marked == 6
    assert fight.token_count(caster, SPRITES_STANDING) == 0


def test_a_sprite_guides_an_allys_swing_and_vanishes():
    caster, ally, target, fight = _conjuring()
    fight.set_token(caster, SPRITES_STANDING, 2)

    bonus = total_ally_roll_bonus(ally, target, fight, "agility")

    assert bonus == FOREST_SPRITES_ATTACK_BONUS
    assert fight.token_count(caster, SPRITES_STANDING) == 1


def test_a_sprite_never_guides_the_druid_who_conjured_it():
    """'Your allies' - both benefits are scoped away from the caster."""
    caster, _, target, fight = _conjuring()
    fight.set_token(caster, SPRITES_STANDING, 2)

    assert total_ally_roll_bonus(caster, target, fight, "agility") == 0
    assert fight.token_count(caster, SPRITES_STANDING) == 2


def test_no_sprites_left_adds_nothing():
    caster, ally, target, fight = _conjuring()

    assert total_ally_roll_bonus(ally, target, fight, "agility") == 0


def test_a_sprite_buys_an_ally_a_second_armor_slot():
    caster, ally, _, fight = _conjuring()
    fight.set_token(caster, SPRITES_STANDING, 1)

    slots = ally_extra_armor_slots(ally, 12, 1, fight, DamageType.PHYSICAL)

    assert slots == 1
    assert fight.token_count(caster, SPRITES_STANDING) == 0


def test_a_sprite_is_not_spent_where_the_slot_would_save_nothing():
    """Brace's rule - the free slot already took the hit to nothing."""
    caster, ally, _, fight = _conjuring()
    fight.set_token(caster, SPRITES_STANDING, 1)

    assert ally_extra_armor_slots(ally, 12, 0, fight, DamageType.PHYSICAL) == 0
    assert fight.token_count(caster, SPRITES_STANDING) == 1


def test_a_sprite_does_not_shield_the_druid_who_conjured_it():
    caster, _, _, fight = _conjuring()
    fight.set_token(caster, SPRITES_STANDING, 1)

    assert ally_extra_armor_slots(caster, 12, 1, fight, DamageType.PHYSICAL) == 0


# --- Rejuvenation Barrier ----------------------------------------------------


def _barrier(**overrides):
    caster = _make_level_8_pc(
        name="Druid", domain_cards_loadout=[REJUVENATION_BARRIER], **overrides
    )
    target = _make_adversary()
    return caster, target, _rested_state([caster], [target])


def test_the_barrier_goes_up_and_clears_hit_points():
    caster, target, fight = _barrier(hp_marked=4)

    with _succeeding(15):
        assert take_action(caster, target, fight) is not None

    assert fight.token_count(caster, BARRIER_STANDING)
    assert caster.hp_marked < 4


def test_the_barrier_is_once_per_rest_on_a_success():
    caster, target, fight = _barrier()

    with patch(
        "content.spellcast.roll_duality",
        return_value=_roll(hope=1, fear=2, modifier=0, difficulty=15),
    ):
        take_action(caster, target, fight)

    assert fight.can_use_once_per_rest(caster, REJUVENATION_BARRIER)
    assert fight.token_count(caster, BARRIER_STANDING) == 0


def test_the_barrier_halves_physical_damage_for_the_caster():
    caster, _, fight = _barrier()
    fight.set_token(caster, BARRIER_STANDING, 1)

    caster.major_threshold = 6
    assert caster.take_damage(11, fight, direct=True, damage_type="phy") == 1


def test_the_barrier_does_nothing_against_magic():
    caster, _, fight = _barrier()
    fight.set_token(caster, BARRIER_STANDING, 1)

    caster.major_threshold = 6
    caster.severe_threshold = 12
    assert caster.take_damage(11, fight, direct=True, damage_type="mag") == 2


def test_no_barrier_reduces_nothing():
    caster, _, fight = _barrier()

    caster.major_threshold = 6
    caster.severe_threshold = 12
    assert caster.take_damage(11, fight, direct=True, damage_type="phy") == 2


def test_two_barriers_and_personal_resistance_only_halve_once(monkeypatch):
    from content.damage_types import RESISTED
    from content.registry import damage_resistance

    @damage_resistance("Test Barrier Resistance")
    def resist(holder, kind, fight):
        return RESISTED if kind is DamageType.PHYSICAL else None

    caster, target, _ = _barrier()
    ally = _make_level_8_pc(
        name="Ally", major_threshold=5, severe_threshold=11,
        domain_cards_loadout=[REJUVENATION_BARRIER, "Test Barrier Resistance"],
    )
    fight = _rested_state([caster, ally], [target])
    fight.set_token(caster, BARRIER_STANDING, 1)
    fight.set_token(ally, BARRIER_STANDING, 1)
    monkeypatch.setattr("domain_cards.sage.random.random", lambda: 0)

    assert ally.take_damage(11, fight, direct=True, damage_type="phy") == 2
    assert ally.take_damage(11, fight, direct=True, damage_type="phy/mag") == 3


def test_mixed_hit_with_resistance_and_immunity_then_two_immunities():
    from content.conditions import Condition, SPECTRAL
    from domain_cards.codex import MAGIC_IMMUNE

    caster, target, _ = _barrier()
    caster.domain_cards_loadout.extend(["Book of Yarrow", "Specter of the Dark"])
    caster.major_threshold = 6
    caster.severe_threshold = 11
    fight = _rested_state([caster], [target])
    fight.set_token(caster, MAGIC_IMMUNE, 1)

    assert caster.take_damage(11, fight, direct=True, damage_type="phy/mag") == 3

    fight.set_token(caster, BARRIER_STANDING, 1)
    assert caster.take_damage(11, fight, direct=True, damage_type="phy/mag") == 1

    fight.apply_condition(caster, Condition(name=SPECTRAL))
    assert caster.take_damage(11, fight, direct=True, damage_type="phy/mag") == 0


# --- Fane of the Wilds -------------------------------------------------------


def _faning(*carried: str, vault: tuple = (), **overrides):
    caster = _make_level_8_pc(
        level=9,
        domain_cards_loadout=[FANE_OF_THE_WILDS, *carried],
        domain_cards_vault=list(vault),
        **overrides,
    )
    target = _make_adversary()
    return caster, target, _rested_state([caster], [target])


def _cast_coming_up(short: int):
    """A cast that lands `short` points below the Difficulty it was rolled against."""
    return patch(
        "content.spellcast.roll_duality",
        return_value=_roll(hope=2, fear=3, modifier=0, difficulty=5 + short),
    )


def test_the_pool_counts_sage_cards_in_loadout_and_vault():
    """The card itself, one more in the loadout, one in the vault."""
    caster, target, fight = _faning("Vicious Entangle", vault=("Wild Surge",))

    with _cast_coming_up(10):
        spellcast(caster, target, fight)

    assert fight.token_count(caster, FANE_TOKENS) == 3


def test_a_card_from_another_domain_does_not_count():
    caster, target, fight = _faning("Get Back Up")

    with _cast_coming_up(10):
        spellcast(caster, target, fight)

    assert fight.token_count(caster, FANE_TOKENS) == 1


def test_a_dismissed_sage_card_still_counts():
    """The card counts what is carried, not what this simulator runs."""
    caster, target, fight = _faning("Plant Dominion")

    with _cast_coming_up(10):
        spellcast(caster, target, fight)

    assert fight.token_count(caster, FANE_TOKENS) == 2


def test_a_failed_cast_is_bought_back_by_the_fewest_tokens():
    caster, target, fight = _faning("Vicious Entangle", vault=("Wild Surge",))

    with _cast_coming_up(2):
        roll = spellcast(caster, target, fight)

    assert roll.modifier == 2
    assert roll.is_success is True
    assert fight.token_count(caster, FANE_TOKENS) == 1


def test_a_cast_that_already_succeeded_spends_nothing():
    caster, target, fight = _faning("Vicious Entangle", vault=("Wild Surge",))

    with patch(
        "content.spellcast.roll_duality",
        return_value=_roll(hope=9, fear=8, modifier=0, difficulty=5),
    ):
        roll = spellcast(caster, target, fight)

    assert roll.modifier == 0
    assert fight.token_count(caster, FANE_TOKENS) == 3


def test_a_shortfall_no_pool_could_cover_spends_nothing():
    """Three tokens cannot reach a roll ten short, so they are kept."""
    caster, target, fight = _faning("Vicious Entangle", vault=("Wild Surge",))

    with _cast_coming_up(10):
        roll = spellcast(caster, target, fight)

    assert roll.is_success is False
    assert fight.token_count(caster, FANE_TOKENS) == 3


def test_a_critical_cast_puts_a_token_back():
    caster, target, fight = _faning("Vicious Entangle", vault=("Wild Surge",))

    with patch(
        "content.spellcast.roll_duality",
        return_value=_roll(hope=7, fear=7, modifier=0, difficulty=20),
    ):
        from domain_cards.sage import vicious_entangle

        vicious_entangle(caster, target, fight)

    assert fight.token_count(caster, FANE_TOKENS) == 4


def test_a_party_that_did_not_long_rest_walks_in_with_an_empty_fane():
    caster = _make_level_8_pc(
        level=9,
        domain_cards_loadout=[FANE_OF_THE_WILDS, "Vicious Entangle"],
    )
    target = _make_adversary()
    fight = FightState(
        encounter_name="Test", party=[caster], adversaries=[target], rest=Rest.NONE
    )

    with _cast_coming_up(10):
        spellcast(caster, target, fight)

    assert fight.token_count(caster, FANE_TOKENS) == 0


# --- Force of Nature ---------------------------------------------------------


def _a_hit() -> AttackResult:
    """A landed blow for the on-hit riders to read."""
    return AttackResult(attack_roll=HIT, damage_roll=_damage(6), hp_marked=1)


def _transforming(**overrides):
    holder = _make_level_8_pc(
        level=10, domain_cards_loadout=[FORCE_OF_NATURE], **overrides
    )
    target = _make_adversary()
    return holder, target, _rested_state([holder], [target])


def test_the_form_costs_a_stress_and_lands_as_a_condition():
    holder, _, fight = _transforming()

    assert force_of_nature(holder, fight) is True
    assert holder.stress_marked == 1
    assert fight.has_condition(holder, TRANSFORMED) is True


def test_the_form_is_not_taken_on_a_pool_that_cannot_keep_it_up():
    holder, _, fight = _transforming(hope_marked=FORCE_OF_NATURE_HOPE_FLOOR - 1)

    assert force_of_nature(holder, fight) is False
    assert holder.stress_marked == 0


def test_the_form_is_taken_once():
    holder, _, fight = _transforming()

    assert force_of_nature(holder, fight) is True
    assert force_of_nature(holder, fight) is False
    assert holder.stress_marked == 1


def test_the_upkeep_is_charged_before_every_action_roll():
    holder, _, fight = _transforming()
    force_of_nature(holder, fight)

    fight.apply_condition_effects(holder, BEFORE_AN_ACTION_ROLL)
    fight.apply_condition_effects(holder, BEFORE_AN_ACTION_ROLL)

    assert holder.hope_marked == 4
    assert fight.has_condition(holder, TRANSFORMED) is True


def test_nothing_is_owed_at_any_other_moment():
    """The cost is per action roll, which is the one moment announced that often."""
    holder, _, fight = _transforming()
    force_of_nature(holder, fight)

    fight.apply_condition_effects(holder, ON_A_GM_TURN)

    assert holder.hope_marked == 6


def test_an_empty_pool_drops_the_form():
    holder, _, fight = _transforming()
    force_of_nature(holder, fight)
    holder.spend_hope(holder.hope_marked)

    fight.apply_condition_effects(holder, BEFORE_AN_ACTION_ROLL)

    assert fight.has_condition(holder, TRANSFORMED) is False


def test_a_transformed_sage_hits_ten_harder():
    holder, target, fight = _transforming()

    assert force_of_nature_strikes(holder, target, fight) == 0

    force_of_nature(holder, fight)

    assert force_of_nature_strikes(holder, target, fight) == FORCE_OF_NATURE_DAMAGE


def test_absorbing_a_defeated_creature_mends_a_slot():
    holder, target, fight = _transforming(armor_max=2)
    holder.armor_marked = 2
    force_of_nature(holder, fight)
    target.hp_marked = target.hp_max

    apply_on_hit(holder, target, _a_hit(), fight)

    assert holder.armor_marked == 1


def test_a_creature_left_standing_mends_nothing():
    holder, target, fight = _transforming(armor_max=2)
    holder.armor_marked = 2
    force_of_nature(holder, fight)

    apply_on_hit(holder, target, _a_hit(), fight)

    assert holder.armor_marked == 2


def test_the_form_cannot_be_restrained():
    holder, _, fight = _transforming()
    force_of_nature(holder, fight)

    fight.apply_condition(holder, Condition(name=RESTRAINED))

    assert fight.has_condition(holder, RESTRAINED) is False


def test_an_untransformed_sage_is_held_like_anybody_else():
    """The refusal is a fact about the form, not about the card being carried."""
    holder, _, fight = _transforming()

    fight.apply_condition(holder, Condition(name=RESTRAINED))

    assert fight.has_condition(holder, RESTRAINED) is True


# --- Tempest -----------------------------------------------------------------


def _the_whole_field():
    """Every band at full reach. Far falls one short on a **low** draw, so 0.99."""
    return patch("content.aoe.random.random", return_value=0.99)


def _blowing(weather: str):
    """Pin which of the three the shuffle picks."""
    return patch("domain_cards.sage.random.choice", return_value=weather)


def _calling(adversaries: int = 1, fear: int = 3, **overrides):
    caster = _make_level_8_pc(level=10, domain_cards_loadout=[TEMPEST], **overrides)
    field = [_make_adversary(name=f"Dummy {index}") for index in range(adversaries)]
    return caster, field, _rested_state([caster], field, fear=fear)


def test_the_three_tempests_are_all_on_the_menu():
    """Hurricane stays a candidate although its own rider is unrepresented."""
    assert set(TEMPESTS) == {BLIZZARD, HURRICANE, SANDSTORM}
    assert TEMPESTS[BLIZZARD] == (2, 20, 8)
    assert TEMPESTS[HURRICANE] == (3, 10, 10)
    assert TEMPESTS[SANDSTORM] == (5, 6, 9)


def test_a_blizzard_leaves_what_it_catches_vulnerable():
    caster, field, fight = _calling()

    with (
        _blowing(BLIZZARD),
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(30)),
    ):
        result = tempest(caster, field[0], fight)

    assert result.damage_roll.total == 30
    assert field[0].hp_marked == 1
    assert fight.has_condition(field[0], VULNERABLE) is True


def test_the_gm_pays_a_fear_to_clear_the_blizzard():
    caster, field, fight = _calling()

    with (
        _blowing(BLIZZARD),
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(30)),
    ):
        tempest(caster, field[0], fight)

    assert fight.expire_conditions(field[0], ON_A_GM_TURN) == [VULNERABLE]
    assert fight.fear == 2


def test_a_hurricane_leaves_nothing_behind_but_the_damage():
    caster, field, fight = _calling()

    with (
        _blowing(HURRICANE),
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(30)),
    ):
        tempest(caster, field[0], fight)

    assert field[0].hp_marked == 1
    assert fight.conditions_on(field[0]) == []
    assert fight.conditions_on(caster) == []


def test_a_sandstorm_hangs_over_the_caster_until_the_gm_pays():
    caster, field, fight = _calling()

    with (
        _blowing(SANDSTORM),
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(30)),
    ):
        tempest(caster, field[0], fight)

    assert fight.has_condition(caster, SANDSTORM_SHROUD) is True
    assert fight.expire_conditions(caster, ON_A_GM_TURN) == [SANDSTORM_SHROUD]
    assert fight.fear == 2


def test_the_sandstorm_blinds_anything_shooting_through_it():
    """Read off the printed band, so a Melee adversary is correctly unaffected.

    Asked through the dispatch rather than of the card, so the registration is
    pinned alongside the answer.
    """
    caster, field, fight = _calling()
    archer = _make_adversary(name="Archer", range="Far")
    brawler = _make_adversary(name="Brawler", range="Melee")
    fight.apply_condition(caster, Condition(name=SANDSTORM_SHROUD, source=caster))

    assert adversary_attack_is_hobbled(archer, caster, fight) is True
    assert adversary_attack_is_hobbled(brawler, caster, fight) is False


def test_no_sandstorm_hobbles_nobody():
    caster, field, fight = _calling()
    archer = _make_adversary(name="Archer", range="Far")

    assert adversary_attack_is_hobbled(archer, caster, fight) is False
    assert sandstorm_blinds(caster, archer, caster, fight) is False


def test_the_tempest_catches_the_whole_far_band():
    caster, field, fight = _calling(adversaries=4)

    with (
        _the_whole_field(),
        _blowing(HURRICANE),
        patch("content.spellcast.roll_duality", return_value=HIT),
        patch("content.pc_attacks.roll_damage", return_value=_damage(30)),
    ):
        tempest(caster, field[0], fight)

    assert all(adversary.hp_marked == 1 for adversary in field)


def test_a_missed_tempest_rolls_no_damage():
    caster = _make_level_8_pc(level=10, domain_cards_loadout=[TEMPEST])
    adversary = _make_bandit()
    fight = _rested_state([caster], [adversary], fear=3)

    with (
        _blowing(BLIZZARD),
        patch("content.spellcast.roll_duality", return_value=MISS),
        patch("content.pc_attacks.roll_damage") as rolled,
    ):
        result = tempest(caster, adversary, fight)

    assert result.damage_roll is None
    assert fight.has_condition(adversary, VULNERABLE) is False
    rolled.assert_not_called()


def test_the_tempest_declines_over_an_empty_field():
    caster, _, fight = _calling(adversaries=0)

    assert tempest(caster, None, fight) is None


# --- Assessed rather than built ----------------------------------------------


def test_natures_tongue_is_assessed_rather_than_left_missing():
    """The ruling is the user's; what matters here is that it's recorded."""
    assessment = assess("Nature's Tongue")

    assert assessment.status is Status.NO_COMBAT_EFFECT
    assert assessment.reason


def test_the_level_six_cards_are_out_of_combat_rather_than_dismissed():
    """The state matters: a dismissal would drop both off the sequenced list."""
    assert assess(CONJURED_STEEDS).out_of_combat
    assert assess(FORAGER).out_of_combat
    assert assess(CONJURED_STEEDS).status is None
    assert assess(FORAGER).status is None


def test_the_out_of_combat_declarations_say_why():
    """An assessment with no reason is indistinguishable from a shrug."""
    assert assess(CONJURED_STEEDS).reason
    assert assess(FORAGER).reason


def test_the_later_cards_are_modelled():
    for card in (SAGE_TOUCHED, WILD_SURGE, FOREST_SPRITES, REJUVENATION_BARRIER):
        assert assess(card).status is Status.MODELLED


def test_the_level_nine_pair_are_assessed():
    assert assess(FANE_OF_THE_WILDS).status is Status.MODELLED
    assert assess("Plant Dominion").status is Status.MOVEMENT
    assert assess("Plant Dominion").reason


def test_the_level_ten_pair_are_modelled():
    assert assess(FORCE_OF_NATURE).status is Status.MODELLED
    assert assess(TEMPEST).status is Status.MODELLED
