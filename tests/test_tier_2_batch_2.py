from dataclasses import replace
from types import SimpleNamespace

import pytest

from adversaries.registry import find_adversary
from characters.player_character import PlayerCharacter
from combat.common import FightOutcome, Side
from combat.fight import run_fight
from combat.policy import take_adversary_turn, take_pc_turn
from combat.rest import Rest
from combat.session import Session
from combat.state import FightState
from content.attack_targets import AttackObject
from content.conditions import AFTER_PC_ACTION, Condition
from content.registry import Status, apply_final_party_roll, assess_effects
from dice.common import AdvantageState
from dice.duality import DualityRollResult
from domain_cards.splendor import life_ward, restoration
from features.adversaries import randomized_tactics


@pytest.mark.parametrize(
    "name,kind,stats,attack,features",
    [
        ("Basilisk", "Standard", (14, 8, 19, 4, 4), (1, 2, 6, 4),
         ["Petrify", "CRONCH!"]),
        ("Battle Box", "Solo", (15, 10, 20, 8, 6), (2, 2, 6, 3),
         ["Relentless (2)", "Randomized Tactics", "Overcharge", "Death Quake (Battle Box)"]),
        ("Berserker Alpha", "Leader", (14, 13, 26, 6, 4), (3, 2, 10, 2),
         ["Pack Fury", "Bark at the Moon", "Berserker Rage (6)"]),
        ("Berserker Initiate", "Standard", (13, 9, 18, 4, 3), (1, 2, 10, 0),
         ["Pack Fury", "Berserker Rage (4)"]),
    ],
)
def test_batch_two_catalogue_matches_printed_srd(name, kind, stats, attack, features):
    foe = find_adversary(name)
    assert (foe.tier, foe.type, foe.range, foe.damage_type) == (2, kind, "Melee", "physical")
    assert (foe.difficulty, foe.major_threshold, foe.severe_threshold, foe.hp_max, foe.stress_max) == stats
    (dice,) = foe.damage_dice
    assert (foe.attack_modifier, dice.count, dice.sides, foe.damage_modifier) == attack
    assert foe.features == features
    for feature in foe.named_features:
        assert any(effect.status is Status.MODELLED for effect in assess_effects(feature) or ())


def _pc(name="PC", **overrides):
    return PlayerCharacter(**(dict(
        name=name, level=2, character_class="", subclass="", ancestry="", community="",
        traits={}, evasion=9, proficiency=1, major_threshold=8, severe_threshold=16,
        hp_max=6, stress_max=4, hope_max=6, armor_max=0, primary_weapon=None,
        secondary_weapon=None, armor_item=None, domain_cards_loadout=[], domain_cards_vault=[],
        experiences=[], consumables=[],
    ) | overrides))


def _fail_two_reaction_rolls(monkeypatch):
    rolls = iter((1, 2, 1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else high)


def test_petrify_escalates_across_basilisks_and_outlasts_its_source(monkeypatch):
    first = replace(find_adversary("Basilisk"), features=["Petrify"])
    second = replace(first)
    pc, ally = _pc(), _pc("Ally")
    fight = FightState("Petrify", [pc, ally], [first, second], fear=2)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.random", lambda: 0.9)
    _fail_two_reaction_rolls(monkeypatch)

    take_adversary_turn(first, fight)
    assert fight.has_condition(pc, "Stiff")
    assert not fight.cannot_act(pc)
    fight.apply_condition_effects(pc, AFTER_PC_ACTION)
    assert pc.stress_marked == 1

    take_adversary_turn(second, fight)
    assert not fight.has_condition(pc, "Stiff")
    assert fight.cannot_act(pc)
    assert pc.is_conscious
    assert fight.fear == 0
    second.mark_hp(second.hp_max, fight)
    assert fight.cannot_act(pc)


def _basilisk_encounter(party, foes, fear):
    return SimpleNamespace(
        name="Basilisk fight", spawn=lambda: (party, foes), starting_spotlight=Side.GM,
        starting_fear=fear, rest=Rest.LONG, session=Session.FRESH,
    )


def test_petrified_and_unconscious_pcs_lose_without_additional_death_moves(monkeypatch):
    first = replace(find_adversary("Basilisk"), features=["Petrify"])
    pc, down = _pc(), _pc("Unconscious", unconscious=True)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    _fail_two_reaction_rolls(monkeypatch)

    fight = run_fight(_basilisk_encounter([pc, down], [first, replace(first), replace(first)], 4))

    assert fight.outcome is FightOutcome.PARTY_DEFEAT
    assert fight.adversary_activations == 2  # No third activation after the loss.
    assert fight.unconscious_pcs == 1
    assert fight.death_moves == 0
    assert pc.is_conscious
    assert fight.party_state[0].persistent_conditions == ("Petrified",)


def test_victorious_ally_applies_saliva_after_the_source_is_defeated(monkeypatch):
    foe = replace(find_adversary("Basilisk"), features=["Petrify"], hp_max=1)
    prey = _pc()
    ally = _pc("Rescuer", primary_weapon="Greatsword", traits={"strength": 20})
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.random", lambda: 0.9)
    rolls = iter((1, 2, 1, 2, 12, 1, 12, 1))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else high)

    fight = run_fight(_basilisk_encounter([prey, ally], [foe, replace(foe)], 3), logging=True)

    assert fight.outcome is FightOutcome.PARTY_VICTORY
    assert fight.party_state[0].persistent_conditions == ()
    assert any("treats PC with Basilisk saliva" in line for line in fight.log)


def test_restoration_cannot_clear_petrified(monkeypatch):
    first = replace(find_adversary("Basilisk"), features=["Petrify"])
    second = replace(first)
    prey, caster = _pc(), _pc("Seraph", character_class="Seraph", subclass="Winged Sentinel",
                             traits={"strength": 2}, spellcast_trait="strength")
    fight = FightState("Restoration", [prey, caster], [first, second], fear=2)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.random", lambda: 0.9)
    _fail_two_reaction_rolls(monkeypatch)
    take_adversary_turn(first, fight)
    take_adversary_turn(second, fight)

    assert caster.spellcast_trait == "strength"
    assert not restoration(caster, fight)
    assert fight.cannot_act(prey)


@pytest.mark.parametrize(
    "card,unconscious,hp,hope",
    [("Unbreakable", True, 2, 1), ("Battle-Hardened", False, 1, 0), (None, True, 2, 1)],
)
def test_cronch_forces_a_death_move_without_marking_hp(
    monkeypatch, card, unconscious, hp, hope,
):
    foe = replace(find_adversary("Basilisk"), features=["CRONCH!"])
    prey = _pc("Prey", hp_marked=2, hope_marked=1, domain_cards_loadout=[card] if card else [])
    other = _pc()
    fight = FightState("CRONCH!", [other, prey], [foe])
    fight.apply_condition(prey, Condition("Petrified", prevents_action=True))
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.sample", lambda values, count: values[:count])
    monkeypatch.setattr("random.random", lambda: 0.0)
    monkeypatch.setattr("random.randint", lambda low, high: high)

    action = take_adversary_turn(foe, fight)

    assert not action.made_an_attack
    assert foe.stress_marked == 1
    assert (prey.unconscious, prey.hp_marked, prey.hope_marked) == (unconscious, hp, hope)
    assert prey.death_moves == int(unconscious)
    assert fight.has_condition(prey, "Petrified")
    assert other.hp_marked == 0


def test_life_ward_clears_a_mark_without_curing_petrified(monkeypatch):
    foe = replace(find_adversary("Basilisk"), features=["CRONCH!"])
    prey = _pc("Prey", hp_marked=4)
    warder = _pc("Warder", hope_marked=3, domain_cards_loadout=["Life Ward"])
    fight = FightState("Warded prey", [warder, prey], [foe])
    fight.apply_condition(prey, Condition("Petrified", prevents_action=True))
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.random", lambda: 0.0)
    assert life_ward(warder, fight)

    take_adversary_turn(foe, fight)

    assert (prey.hp_marked, prey.death_moves, prey.is_conscious) == (3, 0, True)
    assert fight.has_condition(prey, "Petrified")


def test_stiff_charges_for_a_no_roll_action_and_a_weapon_attack(monkeypatch):
    foe = replace(find_adversary("Basilisk"), features=["Petrify"])
    warder = _pc(hope_marked=3, traits={"agility": 0}, primary_weapon="Broadsword",
                 domain_cards_loadout=["Life Ward"])
    ally = _pc("Ally", hp_marked=4)
    fight = FightState("Stiff warder", [warder, ally], [foe], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.random", lambda: 0.9)
    rolls = iter((1, 2, 1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else high)
    take_adversary_turn(foe, fight)

    assert take_pc_turn(warder, fight).made_an_attack
    assert warder.hope_marked == 0  # Life Ward was used.
    assert warder.stress_marked == 2


def test_stiff_and_trample_account_for_both_beastbound_actions(monkeypatch):
    basilisk = replace(find_adversary("Basilisk"), features=["Petrify"], hp_max=20)
    box = replace(find_adversary("Battle Box"), features=["Randomized Tactics"])
    ranger = _pc(
        character_class="Ranger", subclass="Beastbound", primary_weapon="Broadsword",
        traits={"agility": 6}, spellcast_trait="agility",
    )
    fight = FightState("Beastbound follow-up", [ranger], [basilisk, box], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    rolls = iter((1, 2, 12, 4, 2, 10))
    moves = iter((3,))
    monkeypatch.setattr("random.randint", lambda low, high: (
        next(rolls) if high == 12 else 15 if high == 20 else next(moves, 2) if high == 6 else 2
    ))
    take_adversary_turn(basilisk, fight)
    take_adversary_turn(box, fight)
    assert fight.is_vulnerable(ranger)

    swing = take_pc_turn(ranger, fight)

    assert swing.attack_roll.advantage_state is AdvantageState.ADVANTAGE
    assert ranger.stress_marked == 2
    assert not fight.is_vulnerable(ranger)  # The companion rolled with Hope before the swing.


def test_overcharge_adds_one_shared_die_including_critical_damage(monkeypatch):
    foe = find_adversary("Battle Box").spawn()
    party = [_pc(), _pc("Second")]
    fight = FightState("Battle Box", party, [foe])
    monkeypatch.setattr("random.randint", lambda low, high: 20 if high == 20 else 2)

    hit, struck = foe.area_attack(party, AdvantageState.NONE, fight)

    assert struck == party
    assert hit.damage_roll.die_results == [[2, 2], [2]]
    assert hit.damage_roll.critical_bonus == 18
    assert hit.damage_roll.total == 27
    assert (foe.stress_marked, fight.fear_gained) == (1, 1)

    monkeypatch.setattr("random.randint", lambda low, high: 1)
    miss = foe.attack(party[0], fight=fight)
    assert not miss.hit
    assert (foe.stress_marked, fight.fear_gained) == (1, 1)


@pytest.mark.parametrize(
    "face,damage,hp,stress,vulnerable",
    [(1, 6, 1, 0, False), (2, 4, 1, 0, False), (3, 7, 1, 0, True),
     (4, None, 0, 3, False), (5, None, 0, 0, True), (6, 13, 2, 0, False)],
)
def test_randomized_tactics_resolves_the_printed_face(monkeypatch, face, damage, hp, stress, vulnerable):
    foe = replace(find_adversary("Battle Box"), features=["Randomized Tactics"])
    pc = _pc(armor_max=int(face == 6))
    fight = FightState("Randomized Tactics", [pc], [foe])
    monkeypatch.setattr("random.shuffle", lambda values: None)
    rolls = iter((1, 2))
    first = iter((face,))
    monkeypatch.setattr("random.randint", lambda low, high: (
        15 if high == 20 else next(rolls) if high == 12 else next(first, 2) if high == 6 else 2
    ))

    action = take_adversary_turn(foe, fight)

    assert (action.damage_roll.total if action.damage_roll else None) == damage
    assert action.made_an_attack is (face <= 3)
    assert (pc.hp_marked, pc.stress_marked, pc.armor_marked) == (hp, stress, 0)
    assert fight.is_vulnerable(pc) is vulnerable
    assert (foe.stress_marked, fight.fear) == (1, 0)


@pytest.mark.parametrize("faces", [(3, 5), (5, 3)])
@pytest.mark.parametrize("hope_first", [False, True])
def test_battle_box_vulnerability_has_two_independent_endings(monkeypatch, faces, hope_first):
    foe = replace(find_adversary("Battle Box"), features=["Randomized Tactics"])
    pc = _pc()
    fight = FightState("Overlapping Vulnerable", [pc], [foe])
    monkeypatch.setattr("random.shuffle", lambda values: None)
    saves = iter((1, 2))
    for face in faces:
        move = iter((face,))
        monkeypatch.setattr("random.randint", lambda low, high: (
            15 if high == 20 else next(saves) if high == 12 else next(move, 2)
        ))
        take_adversary_turn(foe, fight)
    assert fight.is_vulnerable(pc)
    hope = DualityRollResult(10, 2, 0, AdvantageState.NONE, None, None)
    expire_hope = lambda: apply_final_party_roll(pc, hope, fight)
    defeat_box = lambda: foe.mark_hp(foe.hp_max, fight)
    first, second = (expire_hope, defeat_box) if hope_first else (defeat_box, expire_hope)

    first()
    assert fight.is_vulnerable(pc)
    second()
    assert not fight.is_vulnerable(pc)


def test_battle_box_death_quake_is_a_save_not_an_attack(monkeypatch):
    box = find_adversary("Battle Box").spawn()
    pc = _pc()
    fight = FightState("Death Quake", [pc], [box])
    rolls = iter((1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else high)

    box.mark_hp(box.hp_max, fight)

    assert pc.hp_marked == 3  # 2d8+1 magic, with no critical attack or Overcharge.
    assert (box.stress_marked, fight.fear) == (0, 0)


def test_death_quake_offers_counterspell_before_saves_even_through_shelter(monkeypatch):
    box = find_adversary("Battle Box").spawn()
    caster = _pc(spellcast_trait="knowledge", traits={"knowledge": 8},
                 domain_cards_loadout=["Counterspell"])
    fight = FightState("Death Quake", [caster], [box])
    fight.attack_objects.append(AttackObject("Dome", 15, 30, 3, lambda: None, (caster,)))
    # Announced damage and one counterspell roll; no dice left for an Instinct save.
    rolls = iter((8, 8, 10, 4))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls))

    box.mark_hp(box.hp_max, fight)

    assert caster.hp_marked == 0
    assert next(rolls, None) is None


def test_psionic_whine_reaches_sheltered_pcs_without_offering_counterspell(monkeypatch):
    box = find_adversary("Battle Box").spawn()
    caster = _pc(spellcast_trait="knowledge", traits={"knowledge": 20},
                 domain_cards_loadout=["Counterspell"])
    sheltered = _pc("Sheltered", hp_marked=1, armor_max=1)
    fight = FightState("Psionic Whine", [caster, sheltered], [box])
    dome = AttackObject("Dome", 15, 30, 3, lambda: None, (sheltered,))
    fight.attack_objects.append(dome)
    rolls = iter((6, 4, 4, 1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls))

    randomized_tactics(box, caster, fight)

    assert (sheltered.hp_marked, sheltered.armor_marked, dome.hp_marked) == (4, 0, 0)


@pytest.mark.parametrize("allies,bonus", [(1, 0), (5, 1)])
def test_pack_fury_counts_nearby_allies_but_not_the_attacker(monkeypatch, allies, bonus):
    alpha = find_adversary("Berserker Alpha").spawn()
    pc = _pc()
    foes = [alpha, find_adversary("Berserker Initiate").spawn()]
    foes.extend(find_adversary("Basilisk").spawn() for _ in range(allies - 1))
    fight = FightState("Pack Fury", [pc], foes)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)

    hit = alpha.attack(pc, fight=fight)

    assert hit.attack_roll.modifier == 3 + bonus


def test_bark_at_the_moon_requires_one_reached_ally_who_can_clear_both(monkeypatch):
    alpha = find_adversary("Berserker Alpha").spawn()
    full_clear = find_adversary("Berserker Initiate").spawn()
    partial = find_adversary("Basilisk").spawn()
    not_reached = find_adversary("Battle Box").spawn()
    fight = FightState("Bark at the Moon", [_pc()], [alpha, full_clear, partial, not_reached], fear=3)
    for ally in (alpha, full_clear, partial, not_reached):
        ally.mark_hp(1)
    not_reached.mark_stress(1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.sample", lambda values, count: values[:count])
    monkeypatch.setattr("random.randint", lambda low, high: 1)

    take_adversary_turn(alpha, fight)
    assert fight.fear == 3  # An eligible but unreached ally doesn't justify the use.
    full_clear.mark_stress(1)
    take_adversary_turn(alpha, fight)
    assert fight.fear == 2
    assert (full_clear.hp_marked, full_clear.stress_marked, partial.hp_marked) == (0, 0, 0)
    assert (alpha.hp_marked, not_reached.hp_marked, not_reached.stress_marked) == (1, 1, 1)

    full_clear.mark_hp(1)
    full_clear.mark_stress(1)
    take_adversary_turn(alpha, fight)
    assert (fight.fear, full_clear.hp_marked, full_clear.stress_marked) == (2, 1, 1)


@pytest.mark.parametrize("name,base,bonus", [
    ("Berserker Alpha", 4, 6), ("Berserker Initiate", 2, 4),
])
@pytest.mark.parametrize("forced", [False, True])
def test_berserker_rage_triggers_on_the_last_slot_and_outlasts_a_clear(
    monkeypatch, name, base, bonus, forced,
):
    foe = find_adversary(name).spawn()
    target = _pc(hp_max=20)
    fight = FightState("Berserker Rage", [target], [foe])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)

    foe.mark_stress(foe.stress_max - 1, fight)
    assert foe.attack(target, fight=fight).damage_roll.total == base
    if forced:
        foe.mark_stress(1, fight)
    else:
        assert foe.spend_stress()
    assert foe.attack(target, fight=fight).damage_roll.total == base + bonus
    foe.clear_stress(1)
    assert foe.attack(target, fight=fight).damage_roll.total == base + bonus
    foe.mark_stress(2, fight)
    assert foe.attack(target, fight=fight).damage_roll.total == base + bonus


def test_stunned_berserker_cannot_begin_rage_when_the_track_first_fills(monkeypatch):
    foe = find_adversary("Berserker Initiate").spawn()
    target = _pc()
    fight = FightState("Stunned Berserker", [target], [foe])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)
    fight.apply_condition(foe, Condition("Stunned", prevents_action=True, prevents_reaction=True))

    foe.mark_stress(3, fight)
    fight.clear_condition(foe, "Stunned")
    foe.clear_stress(1)
    foe.mark_stress(1, fight)

    assert foe.attack(target, fight=fight).damage_roll.total == 2
