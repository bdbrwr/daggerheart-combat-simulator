from dataclasses import replace

import pytest

from adversaries.catalogue import NO_THRESHOLD
from adversaries.registry import find_adversary
from characters.player_character import PlayerCharacter
from combat.policy import take_adversary_turn
from combat.state import FightState
from content.conditions import VULNERABLE, Condition
from content.registry import Status, apply_fight_start, apply_final_party_roll, assess_effects, take_action
from content.spellcast import pc_reaction_roll, trait_action_roll
from dice.common import AdvantageState
from dice.duality import DualityRollResult
from domain_cards.codex import magic_immunity, transcendent_union


@pytest.mark.parametrize(
    "name,kind,stats,attack,features",
    [
        ("Archer Squadron", "Horde (2/HP)", (13, 8, 16, 4, 3), (0, "Far", [(2, 6)], 3, "physical"),
         ["Horde (1d6+3)", "Focused Volley", "Suppressing Fire"]),
        ("Apprentice Assassin", "Minion", (13, NO_THRESHOLD, NO_THRESHOLD, 1, 1),
         (-1, "Very Close", [], 4, "physical"), ["Minion (6)", "Group Attack"]),
        ("Assassin Poisoner", "Skulk", (14, 8, 16, 4, 4), (3, "Close", [(2, 8)], 1, "physical"),
         ["Grindletooth Venom", "Out of Nowhere", "Fumigation"]),
        ("Master Assassin", "Leader", (15, 12, 25, 7, 5), (5, "Close", [(2, 10)], 2, "physical"),
         ["Won’t See It Coming", "Strike as One", "The Subtle Blade", "Momentum"]),
        ("Banshee", "Skulk", (14, 9, 18, 5, 3), (2, "Melee", [(2, 6)], 1, "magic"),
         ["Specter", "Terrifying", "Scare Tactic", "Wail of Despair"]),
    ],
)
def test_batch_one_catalogue_matches_printed_srd(name, kind, stats, attack, features):
    foe = find_adversary(name)
    assert foe.tier == 2
    assert foe.type == kind
    assert (foe.difficulty, foe.major_threshold, foe.severe_threshold, foe.hp_max, foe.stress_max) == stats
    assert (foe.attack_modifier, foe.range, [(g.count, g.sides) for g in foe.damage_dice],
            foe.damage_modifier, foe.damage_type) == attack
    assert foe.features == features
    for feature in foe.named_features:
        assert any(effect.status is Status.MODELLED for effect in assess_effects(feature) or ())


def _scene(name, features, **pc_stats):
    foe = replace(find_adversary(name), features=features)
    stats = dict(
        name="PC", level=2, character_class="", subclass="", ancestry="", community="",
        traits={"agility": 0, "presence": 0}, evasion=9, proficiency=1,
        major_threshold=8, severe_threshold=16, hp_max=6, stress_max=4, hope_max=6,
        armor_max=0, primary_weapon=None, secondary_weapon=None, armor_item=None,
        domain_cards_loadout=[], domain_cards_vault=[], experiences=[], consumables=[],
    )
    pc = PlayerCharacter(**(stats | pc_stats))
    return foe, pc, FightState("Batch 1", [pc], [foe])


def test_focused_volley_uses_its_own_damage_and_advantage(monkeypatch):
    foe, pc, fight = _scene("Archer Squadron", ["Focused Volley", "Horde (1d6+3)"])
    fight.fear = 1
    foe.mark_hp(2)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: {20: 17, 10: 10, 6: 4}[high])

    result = take_adversary_turn(foe, fight)

    assert fight.fear == 0
    assert result.attack_roll.advantage_state is AdvantageState.ADVANTAGE
    assert result.damage_roll.total == 14
    assert pc.hp_marked == 2


def test_hidden_poisoner_has_advantage_and_venom_lasts_until_hp_is_cleared(monkeypatch):
    foe, pc, fight = _scene("Assassin Poisoner", ["Grindletooth Venom", "Out of Nowhere"])
    monkeypatch.setattr("random.randint", lambda low, high: {20: 17, 8: 6, 6: 4}[high])
    apply_fight_start(foe, fight)

    assert fight.is_hidden(foe)
    result = take_adversary_turn(foe, fight)

    assert result.attack_roll.advantage_state is AdvantageState.ADVANTAGE
    assert fight.is_vulnerable(pc)
    pc.mark_hp(1)
    pc.clear_hp(1)
    assert not fight.is_vulnerable(pc)


def test_venom_does_not_apply_to_a_hit_absorbed_by_armor(monkeypatch):
    foe, pc, fight = _scene("Assassin Poisoner", ["Grindletooth Venom"], armor_max=1)
    monkeypatch.setattr("random.randint", lambda low, high: 17 if high == 20 else 1)

    assert take_adversary_turn(foe, fight).hit
    assert (pc.armor_marked, pc.hp_marked) == (1, 0)
    assert not fight.is_vulnerable(pc)


def test_venom_does_not_apply_when_transcendent_union_moves_the_hp_mark(monkeypatch):
    foe, pc, fight = _scene("Assassin Poisoner", ["Grindletooth Venom"])
    bearer = replace(
        pc, name="Bearer", hp_max=8, hope_marked=6, domain_cards_loadout=["Transcendent Union"],
    )
    fight.party.append(bearer)
    assert transcendent_union(bearer, fight)
    monkeypatch.setattr("random.randint", lambda low, high: 17 if high == 20 else 1)

    assert take_adversary_turn(foe, fight).hit
    assert (pc.hp_marked, bearer.hp_marked) == (0, 1)
    assert not fight.is_vulnerable(pc)
    assert not fight.is_vulnerable(bearer)


@pytest.mark.parametrize("critical,hidden,damage,armor", [(False, False, 16, 1),
                                                         (False, True, 16, 0),
                                                         (True, True, 24, 0)])
def test_subtle_blade_replaces_noncritical_damage_and_momentum_can_pay(
    monkeypatch, critical, hidden, damage, armor,
):
    foe, pc, fight = _scene(
        "Master Assassin", ["Won’t See It Coming", "The Subtle Blade", "Momentum"],
        armor_max=2,
    )
    fight.apply_condition(pc, Condition(VULNERABLE))
    if hidden:
        apply_fight_start(foe, fight)
    monkeypatch.setattr("random.randint", lambda low, high: (20 if critical else 17) if high == 20 else 1)

    result = take_adversary_turn(foe, fight)

    assert result.damage_roll.total == damage
    assert pc.armor_marked == armor
    assert fight.fear_gained == 1
    assert fight.fear_spent == int(not critical)


def test_subtle_blade_and_momentum_do_not_fire_if_a_defense_turns_the_hit_into_a_miss(monkeypatch):
    foe, pc, fight = _scene(
        "Master Assassin", ["The Subtle Blade", "Momentum"],
        hope_marked=3, domain_cards_loadout=["Bone-Touched"],
    )
    fight.apply_condition(pc, Condition(VULNERABLE))
    monkeypatch.setattr("random.randint", lambda low, high: 17 if high == 20 else 1)

    assert not take_adversary_turn(foe, fight).hit
    assert (pc.hope_marked, pc.hp_marked) == (0, 0)
    assert (fight.fear_spent, fight.fear_gained) == (0, 0)


def test_subtle_blade_is_physical_even_if_the_base_attack_has_a_magic_override(monkeypatch):
    foe, pc, fight = _scene(
        "Master Assassin", ["The Subtle Blade", "Momentum"],
        hope_marked=6, domain_cards_loadout=["Book of Yarrow"],
    )
    foe.damage_type = "magic"
    assert magic_immunity(pc, fight)
    fight.apply_condition(pc, Condition(VULNERABLE))
    monkeypatch.setattr("random.randint", lambda low, high: 17 if high == 20 else 1)

    assert take_adversary_turn(foe, fight).hit
    assert pc.hp_marked == 3


def test_scare_tactic_checks_overflow_and_caps_uses_per_fight(monkeypatch):
    foe, pc, fight = _scene("Banshee", ["Scare Tactic"], hope_marked=4)
    fight.fear = 4
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: {4: 4, 20: 1}[high])

    assert not take_adversary_turn(foe, fight).made_an_attack
    assert (pc.stress_marked, pc.hp_marked, pc.hope_marked) == (4, 0, 4)
    for _ in range(2):
        assert not take_adversary_turn(foe, fight).made_an_attack
    assert (pc.hp_marked, pc.hope_marked) == (2, 2)
    assert take_adversary_turn(foe, fight).made_an_attack
    assert fight.fear == 1


@pytest.mark.parametrize("hope,fear,hp", [(2, 3, 3), (10, 5, 2), (5, 5, 0)])
def test_wail_of_despair_compares_presence_and_deals_magic(monkeypatch, hope, fear, hp):
    foe, pc, fight = _scene("Banshee", ["Wail of Despair", "Terrifying"], hope_marked=2)
    dice = iter((8, hope, fear))
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: next(dice))

    assert not take_adversary_turn(foe, fight).made_an_attack
    assert (foe.stress_marked, pc.hp_marked, pc.hope_marked, fight.fear) == (1, hp, 2, 0)


def test_fumigation_affects_only_the_next_action_roll(monkeypatch):
    foe, pc, fight = _scene("Assassin Poisoner", ["Fumigation"])
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 5)

    assert not take_adversary_turn(foe, fight).made_an_attack
    assert pc_reaction_roll(pc, "agility", 13, fight).advantage_state is AdvantageState.NONE
    first = trait_action_roll(pc, foe, fight, trait="agility", difficulty=13)
    second = trait_action_roll(pc, foe, fight, trait="agility", difficulty=13)
    assert first.advantage_state is AdvantageState.DISADVANTAGE
    assert second.advantage_state is AdvantageState.NONE


def test_fumigation_affects_the_beastbound_command_roll(monkeypatch):
    foe, pc, fight = _scene(
        "Assassin Poisoner", ["Fumigation"], subclass="Beastbound", spellcast_trait="presence",
    )
    monkeypatch.setattr("random.shuffle", lambda values: None)
    assert not take_adversary_turn(foe, fight).made_an_attack
    dice = iter((1, 2, 4))
    monkeypatch.setattr("random.randint", lambda low, high: next(dice))

    assert take_action(pc, foe, fight).attack_roll.advantage_state is AdvantageState.DISADVANTAGE


def test_suppressing_fire_uses_spotlights_until_the_next_action_roll_with_fear(monkeypatch):
    foe, pc, fight = _scene("Archer Squadron", ["Suppressing Fire"])
    ally = replace(find_adversary("Master Assassin"))
    nearby = replace(pc, name="Second PC")
    far = replace(pc, name="Third PC")
    fight.adversaries.append(ally)
    fight.party.extend((nearby, far))
    # A Close sweep of four catches three; focus the most wounded first.
    ally.mark_hp(1)
    monkeypatch.setattr("random.shuffle", lambda values: None)

    assert not take_adversary_turn(foe, fight).made_an_attack
    assert foe.stress_marked == 1
    assert (ally.hp_marked, pc.hp_marked) == (1, 0)
    fight.gain_fear()
    # A Reaction Roll with a higher Fear Die does not end the zone. The
    # adversary fails its own d20 save, then our PC succeeds for half damage.
    dice = iter((1, 2, 1, 6, 6, 8, 6, 6, 6))
    monkeypatch.setattr("random.randint", lambda low, high: next(dice))
    pc_reaction_roll(pc, "presence", 13, fight)
    fight.enter_spotlight_hazards(ally)
    fight.enter_spotlight_hazards(pc)
    fight.enter_spotlight_hazards(pc)
    assert (ally.hp_marked, pc.hp_marked) == (3, 1)

    fear_roll = DualityRollResult(3, 7, 0, AdvantageState.NONE, None, None)
    apply_final_party_roll(pc, fear_roll, fight)
    fight.enter_spotlight_hazards(nearby)
    assert nearby.hp_marked == 0


def test_suppressing_fire_resolves_before_swept_minions_contribute_to_group_attack(monkeypatch):
    foe, pc, fight = _scene("Archer Squadron", ["Suppressing Fire"])
    minions = [replace(find_adversary("Apprentice Assassin")) for _ in range(4)]
    fight.adversaries.extend(minions)
    fight.fear = 1
    monkeypatch.setattr("random.shuffle", lambda values: None)

    assert not take_adversary_turn(foe, fight).made_an_attack
    faces = iter((2, 2, 17))
    monkeypatch.setattr("random.randint", lambda low, high: next(faces) if high == 20 else 6)
    result = take_adversary_turn(minions[-1], fight)

    assert [minion.is_defeated for minion in minions] == [True, True, False, False]
    assert result.damage_roll.total == 4
    assert fight.fear == 0


def test_strike_as_one_counts_stress_after_payment_and_grants_only_paid_assassins(monkeypatch):
    foe, pc, fight = _scene("Master Assassin", ["Strike as One"])
    foe.stress_marked = 2
    poisoners = [replace(find_adversary("Assassin Poisoner")) for _ in range(3)]
    banshee = replace(find_adversary("Banshee"))
    fight.adversaries.extend([*poisoners, banshee])
    fight.fear = 2
    fight.paid_activations_this_turn = 1
    monkeypatch.setattr("random.shuffle", lambda values: None)

    assert not take_adversary_turn(foe, fight).made_an_attack
    assert foe.stress_marked == 3
    assert sum(fight.granted_activations(ally) for ally in poisoners) == 2
    assert not any(fight.free_activations(ally) for ally in poisoners)
    assert fight.granted_activations(banshee) == 0
    assert fight.granted_activations(foe) == 0
    assert fight.fear == 2

    foe.mark_hp(2)
    fight.paid_activations_closed = True
    monkeypatch.setattr("random.randint", lambda low, high: 1)
    assert take_adversary_turn(foe, fight).made_an_attack
    assert foe.stress_marked == 3


def test_banshee_records_both_its_damage_and_movement_effects():
    for title in ("Specter", "Scare Tactic", "Wail of Despair"):
        assert {effect.status for effect in assess_effects(f"adversary:{title}")} == {
            Status.MODELLED, Status.MOVEMENT,
        }
