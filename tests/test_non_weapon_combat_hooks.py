"""Ordinary attack and damage triggers, with dice fixed at their source."""

import random

import pytest

from combat.state import FightState
from content.conditions import WHEN_THEY_ACT
from domain_cards.arcana import chain_lightning, cinder_grasp, preservation_blast, telekinesis, unleash_chaos
from domain_cards.blade import battle_cry, frenzy
from domain_cards.codex import arcane_barrage, mystic_tether, rune_circle
from domain_cards.midnight import rain_of_blades
from domain_cards.sage import force_of_nature
from domain_cards.splendor import bolt_beacon, stunning_sunlight
from items.weapons import attack_with_holder_preparation
from test_fight import _make_adversary, _make_character


def _caster(*cards, **stats):
    return _make_character(**{
        "primary_weapon": None, "spellcast_trait": "agility", "hope_marked": 2,
        "domain_cards_loadout": list(cards), **stats,
    })


def _fight(party, *foes):
    return FightState("Combat hooks", party, list(foes), logging=True)


def _dice(monkeypatch, *faces):
    faces = iter(faces)

    def die(low, high):
        face = next(faces)
        assert low <= face <= high
        return face

    monkeypatch.setattr(random, "randint", die)


def test_battle_cry_helps_a_spell_attack_but_not_a_non_attack_cast(monkeypatch):
    ally = _caster("Battle Cry")
    pc = _caster("Reckless")
    foe = _make_adversary(difficulty=13)
    state = _fight([ally, pc], foe)
    assert battle_cry(ally, state)

    _dice(monkeypatch, 8, 4)
    assert not mystic_tether(pc, foe, state).hit
    assert pc.stress_marked == 0

    pc.domain_cards_loadout = []
    _dice(monkeypatch, 8, 4, 3, 5)
    assert bolt_beacon(pc, foe, state).hit
    assert foe.hp_marked == 1


def test_rage_up_commits_on_a_missed_attack_but_not_on_rolled_damage_without_attack(monkeypatch):
    pc = _caster("Rage Up")
    foe = _make_adversary(difficulty=30)
    state = _fight([pc], foe)
    _dice(monkeypatch, 8, 4)
    assert not bolt_beacon(pc, foe, state).hit
    assert pc.stress_marked == 2

    pc.hope_marked = 3
    _dice(monkeypatch, 2)
    assert arcane_barrage(pc, state)
    assert pc.stress_marked == 2
    assert foe.hp_marked == 1


def test_damage_only_bonuses_and_rerolls_apply_to_ongoing_damage(monkeypatch):
    pc = _caster("Not Good Enough", "Frenzy", "Rage Up", "Midnight-Touched", armor_max=0)
    foe = _make_adversary(hp_max=10, major_threshold=17, severe_threshold=20)
    state = _fight([pc], foe)
    _dice(monkeypatch, 10, 4, 5)
    assert cinder_grasp(pc, foe, state).hit
    assert frenzy(pc, state)
    paid = pc.stress_marked
    before = foe.hp_marked

    _dice(monkeypatch, 1, 3, 6)
    state.apply_condition_effects(foe, WHEN_THEY_ACT)
    assert foe.hp_marked - before == 2  # 6 + 3 + Frenzy's 10
    assert pc.stress_marked == paid


def test_force_of_nature_bonus_requires_a_successful_attack_or_cast(monkeypatch):
    pc = _caster("Force of Nature", hope_marked=5)
    foe = _make_adversary(major_threshold=12, severe_threshold=16)
    state = _fight([pc], foe)
    assert force_of_nature(pc, state)

    _dice(monkeypatch, 1, 1, 1)
    assert arcane_barrage(pc, state)
    assert foe.hp_marked == 1

    _dice(monkeypatch, 9, 5, 4)
    assert bolt_beacon(pc, foe, state).damage_roll.total == 16


def test_never_upstaged_ignores_non_attack_damage():
    pc = _caster("Never Upstaged", armor_max=0)
    foe = _make_adversary()
    state = _fight([pc], foe)
    state.spotlighted = foe

    pc.take_damage(5, state)

    assert pc.hp_marked > 0
    assert pc.stress_marked == 0


def test_never_upstaged_only_banks_for_the_actual_hp_bearer(monkeypatch):
    from domain_cards.codex import transcendent_union

    target = _caster("Never Upstaged", armor_max=0, hp_max=5)
    bearer = _caster("Transcendent Union", "Never Upstaged", armor_max=0, hp_max=8, hope_marked=6)
    foe = _make_adversary()
    state = _fight([target, bearer], foe)
    assert transcendent_union(bearer, state)

    _dice(monkeypatch, 19, 2)
    foe.attack(target, fight=state)

    assert (target.hp_marked, bearer.hp_marked) == (0, 1)
    assert (target.stress_marked, bearer.stress_marked) == (0, 1)


def test_never_upstaged_saves_wound_tokens_for_an_attack_that_lands(monkeypatch):
    pc = _caster("Never Upstaged", "Midnight-Touched", armor_max=0)
    foe = _make_adversary(hp_max=10, difficulty=15)
    state = _fight([pc], foe)

    _dice(monkeypatch, 14, 2)
    wounded = foe.attack(pc, fight=state).hp_marked
    assert wounded == 1
    assert pc.stress_marked == 1

    _dice(monkeypatch, 2, 2)
    assert rune_circle(pc, state)
    assert pc.stress_marked == 2

    _dice(monkeypatch, 8, 4)
    assert not bolt_beacon(pc, foe, state).hit
    assert pc.stress_marked == 2

    _dice(monkeypatch, 12, 4, 5)
    report = bolt_beacon(pc, foe, state)
    assert report.damage_roll.total == 16  # 5 + 2 + 5 banked + 4 Fear
    assert pc.stress_marked == 3


def test_focus_and_voice_add_proficiency_but_do_not_change_fixed_pools(monkeypatch):
    pc = _caster("Deadly Focus", "Voice of Reason", stress_marked=6, traits={"agility": 1})
    foe = _make_adversary(hp_max=10)
    state = _fight([pc], foe)

    _dice(monkeypatch, 10, 4, 5)
    assert cinder_grasp(pc, foe, state).damage_roll.die_results == [[5]]

    _dice(monkeypatch, 10, 4, 6)
    assert unleash_chaos(pc, foe, state).damage_roll.die_results == [[6]]

    _dice(monkeypatch, 10, 4, 3, 4, 5)
    assert bolt_beacon(pc, foe, state).damage_roll.die_results == [[3, 4, 5]]
    assert pc.proficiency == 1


def test_focus_ignores_a_miss_but_breaks_on_a_mixed_sweep_before_damage(monkeypatch):
    pc = _caster("Deadly Focus", proficiency=1, hope_marked=6)
    first = _make_adversary(name="First", hp_max=20)
    other = _make_adversary(name="Other", hp_max=20, difficulty=15)
    state = _fight([pc], first, other, *[_make_adversary() for _ in range(4)])
    monkeypatch.setattr(random, "random", lambda: 0.1)

    _dice(monkeypatch, 8, 4)
    assert not bolt_beacon(pc, other, state).hit
    _dice(monkeypatch, 10, 4, 3, 4)
    assert bolt_beacon(pc, first, state).damage_roll.die_results == [[3, 4]]
    _dice(monkeypatch, 8, 4)
    assert not bolt_beacon(pc, other, state).hit

    state.clear_condition(first, "Vulnerable")
    _dice(monkeypatch, 12, 4, 6)
    assert rain_of_blades(pc, first, state).damage_roll.die_results == [[6]]

    _dice(monkeypatch, 10, 4, 5)
    assert bolt_beacon(pc, first, state).damage_roll.die_results == [[5]]


def test_wind_lord_and_hive_mind_are_comparisons_not_global_roll_penalties(monkeypatch):
    pc = _caster("Rage Up", traits={"agility": 1, "strength": 2})
    wind = _make_adversary(name="Wind", features=["Wind Lord"], difficulty=13)
    hive = _make_adversary(name="Orb", features=["Hive Mind"], difficulty=13)
    plain = _make_adversary(name="Orb", difficulty=13)
    state = _fight([pc], wind, hive, plain, *[_make_adversary() for _ in range(3)])
    proximity_draws = []

    def spread():
        proximity_draws.append(1)
        return 0.1

    monkeypatch.setattr(random, "random", spread)
    _dice(monkeypatch, 8, 4, 3, 5)
    result = preservation_blast(pc, wind, state)

    assert result.hit
    assert (wind.hp_marked, hive.hp_marked, plain.hp_marked) == (0, 0, 3)
    assert len(proximity_draws) == 2  # one area draw, one Hive Mind draw
    assert pc.stress_marked == 2


def test_critical_damage_is_removed_only_for_the_holder(monkeypatch):
    pc = _caster("Versatile Fighter", traits={"agility": 1})
    wax = _make_adversary(features=["No Vital Organs"], difficulty=99,
                          major_threshold=10, severe_threshold=18)
    plain = _make_adversary(difficulty=99, major_threshold=10, severe_threshold=18)
    state = _fight([pc], wax, plain)
    monkeypatch.setattr(random, "random", lambda: 0.1)
    _dice(monkeypatch, 2, 2, 3)
    result = preservation_blast(pc, wax, state)

    assert result.attack_roll.is_critical
    assert (wax.hp_marked, plain.hp_marked) == (2, 3)
    assert pc.stress_marked == 1


def test_chain_lightning_save_dc_does_not_inherit_wind_lords_disadvantage(monkeypatch):
    pc = _caster()
    wind = _make_adversary(name="Wind", features=["Wind Lord"], difficulty=4)
    plain = _make_adversary(name="Plain", difficulty=12)
    spare = _make_adversary(name="Spare", difficulty=99)
    state = _fight([pc], wind, plain, spare)
    monkeypatch.setattr(random, "random", lambda: 0.1)
    # Wind Lord still beats its Difficulty at 9. Both saves face the shared
    # total of 12, not the comparison total of the easiest target.
    _dice(monkeypatch, 8, 4, 3, 5, 5, 11, 11, 20)
    assert chain_lightning(pc, wind, state).hit
    assert (wind.hp_marked, plain.hp_marked, spare.hp_marked) == (3, 3, 0)


def test_sunlight_maximizes_one_shared_die_when_no_target_saves(monkeypatch):
    pc = _caster("Versatile Fighter")
    foes = [_make_adversary(major_threshold=38, severe_threshold=60) for _ in range(2)]
    state = _fight([pc], *foes)
    monkeypatch.setattr(random, "random", lambda: 0.9)
    _dice(monkeypatch, 10, 4, 1, 1, 3, 7, 4, 5)

    result = stunning_sunlight(pc, foes[0], state)
    assert result.damage_roll.total == 41
    assert [foe.hp_marked for foe in foes] == [2, 2]
    assert pc.stress_marked == 1


@pytest.mark.parametrize("weapon", ["Broadsword", "Shortbow"])
def test_spell_does_not_inherit_the_reach_of_equipped_weapons(monkeypatch, weapon):
    pc = _caster(primary_weapon=weapon)
    features = ["Armor-Shredding Shards", "Magical Reflection", "Burning", "Swashbuckler",
                "Fall Back", "Overwhelm", "Archer's Bane", "Splutch!"]
    foe = _make_adversary(features=features, difficulty=12)
    swarm = _make_adversary(features=["In Your Face"])
    state = _fight([pc], foe, swarm)
    state.fear = 2
    _dice(monkeypatch, 8, 4, 3)

    assert cinder_grasp(pc, foe, state).hit  # Melee spell reach is not proximity.
    assert (pc.hp_marked, pc.armor_marked, pc.stress_marked, foe.stress_marked, state.fear) == (
        0, 0, 0, 0, 2,
    )


@pytest.mark.parametrize("weapon,armor", [("Broadsword", 1), ("Shortbow", 0)])
def test_weapon_range_still_controls_armor_shredding(monkeypatch, weapon, armor):
    pc = _caster(primary_weapon=weapon)
    foe = _make_adversary(features=["Armor-Shredding Shards"])
    _dice(monkeypatch, 10, 4, 3)
    assert attack_with_holder_preparation(
        pc, pc.equipped_primary_weapon, foe, fight=_fight([pc], foe),
    ).hit
    assert pc.armor_marked == armor


def test_telekinesis_charges_attack_hooks_on_the_throw_not_the_lift(monkeypatch):
    pc = _caster("Reckless", "Midnight-Touched", "Deadly Focus")
    helper = _caster(hope_marked=6)
    lifted = _make_adversary(difficulty=12)
    target = _make_adversary(difficulty=15)
    state = _fight([pc, helper], lifted, target)
    _dice(monkeypatch, 8, 4, 1, 8, 4, 3, 5, 6)

    result = telekinesis(pc, target, state)
    assert result.attack_roll.total == 13  # The lift, with Help but without Reckless.
    assert result.damage_roll.total == 19  # Two d12s, +4 printed, +4 Fear on the throw.
    assert helper.hope_spent == 1
    assert pc.stress_marked == 2
