from unittest.mock import patch

import pytest

from combat.fight import _take_pc_spotlight
from combat.policy import take_pc_turn
from combat.tag_team import try_tag_team
from content.conditions import Condition, HIDDEN, INVISIBLE
from content.damage_types import DamageType
from content.incoming import DamageThreat
from content.registry import apply_final_party_roll, apply_on_roll, offensive_spell_options, take_action
from content.spellcast import spellcast, trait_action_roll
from dice.common import AdvantageState
from dice.damage import DiceGroup
from domain_cards.arcana import COUNTERSPELL_VAULTED, counterspell, telekinesis
from domain_cards.codex import REPUDIATE, fireball
from domain_cards.dread import BLIGHTED
from domain_cards.grace import encore
from domain_cards.midnight import eclipse
from domain_cards.sage import BARRIER_STANDING, FANE_TOKENS, vicious_entangle
from domain_cards.splendor import invigoration
from features.adversaries import HOBBLED, forest_control, hellfire, hobbling_shot, scorched_earth
from features.ancestries import luckbender
from features.classes import RANGERS_FOCUS, reroll_against_focus
from test_reroll_features import _duality, _fight, _make_adversary, _make_pc


def _queen():
    queen = _make_adversary("Darkweave Queen")
    queen.features = ["Terrifying (Miss)"]
    return queen


def _skinners():
    pack = [_make_adversary("Redcap Skinner") for _ in range(3)]
    for skinner in pack:
        skinner.features = ["Shallow Cuts"]
    return pack


def test_failed_counterspell_cuts_once_without_paying_out_a_roll():
    pc = _make_pc("Caster", spellcast_trait="agility", stress_marked=1,
                  domain_cards_loadout=["Counterspell", "Signature Move"],
                  major_threshold=2, hope_marked=2)
    attacker = _make_adversary()
    fight = _fight([pc], [attacker, *_skinners()])
    fight.spotlighted = attacker
    before = fight.spotlight

    with patch("dice.duality.random.randint", side_effect=[1, 2]), \
            patch("content.aoe.random.random", return_value=0.0):
        assert not counterspell(pc, attacker, (DamageThreat.against(pc, 6, DamageType.MAGIC, fight),), fight)

    assert pc.hp_marked == 2  # two Skinners, one Major hit
    assert (pc.hope_marked, fight.fear, fight.spotlight) == (2, 0, before)
    assert fight.can_use_once_per_rest(pc, "Signature Move")
    pc.primary_weapon = None
    pc.domain_cards_loadout.append("Goad Them On")
    with patch("dice.duality.random.randint", side_effect=[18, 2]):
        roll = take_pc_turn(pc, fight).attack_roll
    assert roll.hope_die_sides == 20
    apply_on_roll(pc, roll, fight)
    assert pc.stress_marked == 0


def test_counterspell_stops_hellfire_for_every_target_before_saves():
    caster = _make_pc("Caster", spellcast_trait="agility", major_threshold=5,
                      domain_cards_loadout=["Counterspell"])
    ally = _make_pc("Ally", major_threshold=5)
    demon = _make_adversary("Demon")
    fight = _fight([caster, ally], [demon], fear=1)

    # One shared Damage Roll and one Spellcast Reaction Roll, no defender saves.
    with patch("random.randint", side_effect=[12, 10, 9]):
        hellfire(demon, caster, fight)

    assert (caster.hp_marked, ally.hp_marked) == (0, 0)
    assert fight.fear == 0


def test_repudiate_can_stop_the_same_spell_after_counterspell_fails():
    wizard = _make_pc("Wizard", spellcast_trait="agility", major_threshold=5,
                      domain_cards_loadout=["Counterspell"])
    ally = _make_pc("Ally", spellcast_trait="agility", major_threshold=5,
                    domain_cards_loadout=["Book of Exota"])
    demon = _make_adversary("Demon")
    fight = _fight([wizard, ally], [demon], fear=1)

    with patch("random.shuffle"), patch("random.randint", side_effect=[12, 1, 2, 10, 9]):
        hellfire(demon, wizard, fight)

    assert (wizard.hp_marked, ally.hp_marked) == (0, 0)
    assert fight.token_count(wizard, COUNTERSPELL_VAULTED) == 1
    assert not fight.can_use_once_per_rest(ally, REPUDIATE)


@pytest.mark.parametrize("magical", [False, True])
def test_counterspell_uses_effect_classification_not_damage_type(magical):
    caster = _make_pc("Caster", spellcast_trait="agility", major_threshold=5,
                      domain_cards_loadout=["Counterspell"])
    foe = _make_adversary("Enemy")
    foe.damage_type = "magic"
    foe.magical_standard_attack = magical
    fight = _fight([caster], [foe])

    with patch("random.randint", side_effect=[19, 10, 9] if magical else [19]):
        hit = foe.attack(caster, fight=fight, damage_dice=[], damage_modifier=9)

    assert hit.interrupted is magical
    assert fight.token_count(caster, COUNTERSPELL_VAULTED) == int(magical)


def test_fireballs_direct_pc_save_can_trigger_shallow_cuts():
    caster = _make_pc("Caster", spellcast_trait="agility")
    ally = _make_pc("Ally", major_threshold=2, severe_threshold=12)
    foe = _make_adversary()
    fight = _fight([caster, ally], [foe, *_skinners()])
    with patch("random.randint", side_effect=[9, 7, 1, 20, 20, 20, 20, 1, 2]), \
            patch("content.aoe.random.random", return_value=0):
        assert fireball(caster, foe, fight).attack_roll.is_success
    assert ally.hp_marked == 4  # one Major hit from the cuts and one from Fireball
    assert ally.hope_marked == fight.fear == 0


def test_hidden_penalizes_opposed_casts_but_not_incidental_targets():
    pc = _make_pc("Caster", spellcast_trait="agility")
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    fight.apply_condition(foe, Condition(HIDDEN))
    with patch("dice.duality.random.randint", side_effect=[6, 5, 6, 6, 5]):
        assert spellcast(pc, foe, fight).is_success is False
        assert spellcast(pc, foe, fight, difficulty=11).is_success is True


def test_attack_only_protection_does_not_penalize_an_opposed_check():
    pc = _make_pc("Caster")
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    fight.apply_condition(foe, Condition(INVISIBLE))
    with patch("dice.duality.random.randint", side_effect=[6, 5]):
        assert trait_action_roll(pc, foe, fight, trait="agility").is_success


def test_hidden_source_penalizes_a_reaction_but_not_a_fixed_hazard_save():
    pc = _make_pc("Caster", spellcast_trait="agility")
    foe = _make_adversary()
    fight = _fight([pc], [foe], fear=3)
    fight.spotlighted = foe
    fight.apply_condition(foe, Condition(HIDDEN))
    with patch("random.randint", side_effect=[8, 6, 6]):
        assert not counterspell(pc, foe, (DamageThreat.against(pc, 6, DamageType.MAGIC, fight),), fight)
    with patch("random.randint", side_effect=[8, 6]):
        forest_control(foe, pc, fight)
    assert pc.hp_marked == 0


def test_shallow_cuts_ignores_an_unopposed_roll_without_an_outcome():
    pc = _make_pc("Roller")
    fight = _fight([pc], _skinners())
    apply_final_party_roll(pc, _duality(hope=1, fear=2, difficulty=None), fight)
    assert pc.hp_marked == 0


def test_signature_move_does_not_clear_stress_from_another_d20():
    pc = _make_pc("Orderborne", community="Orderborne", stress_marked=1,
                  domain_cards_loadout=["Signature Move"])
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    with patch("content.registry.random.shuffle",
               side_effect=lambda offers: offers.sort(key=lambda pair: pair[0])), \
            patch("random.randint", side_effect=[15, 2]):
        roll = trait_action_roll(pc, foe, fight, trait="agility")
    assert roll.is_success and roll.hope_die_source == "orderborne"
    apply_on_roll(pc, roll, fight)
    assert pc.stress_marked == 1
    assert fight.can_use_once_per_rest(pc, "Signature Move")


def test_wizard_can_reroll_attack_and_lethal_damage_separately():
    pc = _make_pc("Wizard", character_class="Wizard", hp_marked=4, hope_marked=6)
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    with patch("random.randint", side_effect=[20, 15, 6, 1]):
        hit = foe.attack(pc, fight=fight, damage_dice=[DiceGroup(1, 6)], damage_modifier=0)
    assert hit.damage_roll.total == 1
    assert pc.hp_marked == 5
    assert pc.hope_marked == 0


def test_wizard_keeps_damage_reroll_when_the_hit_is_not_lethal():
    pc = _make_pc("Wizard", character_class="Wizard", hope_marked=6)
    victim = _make_pc("Victim", hp_marked=4)
    foe = _make_adversary()
    fight = _fight([pc, victim], [foe])
    with patch("random.randint", side_effect=[15, 15, 5]):
        hit = foe.attack(victim, fight=fight, damage_dice=[DiceGroup(1, 6)], damage_modifier=0)
    assert hit.damage_roll.total == 5
    assert pc.hope_marked == 3  # only the attack reroll


def test_not_this_time_does_not_reroll_fixed_lethal_damage():
    pc = _make_pc("Wizard", character_class="Wizard", hp_marked=4, hope_marked=6)
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    with patch("random.randint", side_effect=[15, 15, 12]):
        result = foe.attack(pc, fight=fight, damage_dice=[], damage_modifier=6)
    assert result.damage_roll.total == 6 and pc.hp_unmarked == 0
    assert pc.hope_marked == 3  # only the attack reroll


def test_not_this_time_accounts_for_passive_severity_changes_before_armor():
    wizard = _make_pc("Wizard", character_class="Wizard", hope_marked=6)
    guardian = _make_pc("Guardian", character_class="Guardian", hp_marked=4, armor_max=0)
    foe = _make_adversary()
    fight = _fight([wizard, guardian], [foe])
    fight.set_token(guardian, "Unstoppable", 1)
    with patch("random.randint", side_effect=[15, 15, 6]):
        foe.attack(guardian, fight=fight, damage_dice=[DiceGroup(1, 6)], damage_modifier=0,
                   damage_type=DamageType.PHYSICAL)
    assert wizard.hope_marked == 3  # damage marked only one HP
    assert guardian.hp_unmarked == 1


def test_not_this_time_accounts_for_the_casters_existing_rejuvenation_barrier():
    pc = _make_pc("Wizard", character_class="Wizard", hope_marked=6, hp_marked=4,
                  domain_cards_loadout=["Rejuvenation Barrier"])
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    fight.set_token(pc, BARRIER_STANDING, 1)
    with patch("random.randint", side_effect=[15, 15, 8]):
        foe.attack(pc, fight=fight, damage_dice=[DiceGroup(1, 8)], damage_modifier=0,
                   damage_type=DamageType.PHYSICAL)
    assert pc.hope_marked == 3 and pc.hp_unmarked == 1


def test_not_this_time_respects_blight_on_every_recipient_of_a_sweep():
    wizard = _make_pc("Wizard", character_class="Wizard", hope_marked=6,
                      domain_cards_loadout=["Blighting Strike"])
    first = _make_pc("First", hp_marked=4, major_threshold=6, severe_threshold=12)
    second = _make_pc("Second", hp_marked=4, major_threshold=6, severe_threshold=12)
    foe = _make_adversary()
    fight = _fight([wizard, first, second, *(_make_pc(f"Ally {i}") for i in range(3))], [foe])
    fight.spotlighted = foe
    fight.set_token(foe, BLIGHTED, 1)
    # Full damage of 8 would mark the last 2 HP on either target.
    with patch("random.randint", side_effect=[19, 19, 8]):
        foe.area_attack(
            [first, second], fight=fight, damage_dice=[DiceGroup(1, 8)], damage_modifier=0,
        )
    assert wizard.hope_marked == 3  # the attack was rerolled, but not the damage
    assert first.hp_unmarked == second.hp_unmarked == 1
    assert fight.token_count(foe, BLIGHTED) == 0


@pytest.mark.parametrize("spell_trait, disadvantaged", [("agility", True), ("strength", False)])
def test_hobble_affects_casts_and_reactions_until_the_pc_heals(spell_trait, disadvantaged):
    pc = _make_pc("Caster", spellcast_trait=spell_trait, major_threshold=8)
    archer = _make_adversary("Archer")
    archer.hp_max = 3
    fight = _fight([pc], [archer])
    fight.spotlighted = archer
    with patch("random.randint", side_effect=[16, 1]):
        assert hobbling_shot(archer, pc, fight).hp_marked == 1
    assert fight.has_condition(pc, HOBBLED)
    faces = [6, 5, 6] if disadvantaged else [6, 5]
    with patch("random.randint", side_effect=faces):
        assert spellcast(pc, archer, fight).is_success is not disadvantaged
    with patch("random.randint", side_effect=faces):
        threat = DamageThreat.against(pc, 8, DamageType.MAGIC, fight)
        assert counterspell(pc, archer, (threat,), fight) is not disadvantaged

    pc.mark_hp(2)
    pc.clear_hp(1)
    assert not fight.disadvantaged_on(pc, "agility")


def test_terrifying_reads_the_attack_not_a_non_attack_or_a_defenders_save():
    pc = _make_pc("Caster", spellcast_trait="agility")
    queen = _queen()
    fight = _fight([pc], [queen])
    with patch("random.randint", side_effect=[1, 2, 1, 2, 9, 8, 8, 20]):
        assert trait_action_roll(pc, queen, fight, trait="agility").is_success is False
        assert fight.fear == 0
        assert fireball(pc, queen, fight).attack_roll.is_success is False
        assert fight.fear == 1
        assert fireball(pc, queen, fight).attack_roll.is_success is True
    assert queen.hp_marked == 0  # critical save, not a miss against the Queen
    assert fight.fear == 1


def test_hidden_queen_misses_the_shared_sweep_but_the_action_succeeds():
    pc = _make_pc("Caster", spellcast_trait="agility", primary_weapon=None,
                  domain_cards_loadout=["Book of Tyfar"])
    queen, visible = _queen(), _make_adversary("Visible")
    fight = _fight([pc], [queen, visible, *_skinners()])
    fight.apply_condition(queen, Condition(HIDDEN))
    with patch("combat.policy.random.shuffle"), \
            patch("content.aoe.random.random", return_value=0), \
            patch("random.randint", side_effect=[7, 5, 6, 6, 6]):
        _take_pc_spotlight(fight)
    assert queen.hp_marked == 0
    assert visible.hp_marked > 0
    assert fight.fear == 1  # only Terrifying
    assert pc.hp_marked == 0  # the area action succeeded, so no Shallow Cuts


def test_telekinesis_failure_on_the_throw_counts_but_not_its_successful_lift():
    pc = _make_pc("Caster", spellcast_trait="agility")
    queen = _queen()
    fight = _fight([pc], [queen, *_skinners()])
    with patch("random.randint", side_effect=[8, 6, 1, 2]), \
            patch("content.aoe.random.random", return_value=0):
        result = telekinesis(pc, queen, fight)
    assert result.attack_roll.is_success is True  # only the lift moves Spotlight
    assert result.damage_roll is None
    assert fight.fear == 1
    assert pc.hp_marked == 1


def test_custom_adversary_attack_checks_hidden():
    pc = _make_pc("Target")
    archer = _make_adversary("Archer")
    archer.hp_max = 3
    fight = _fight([pc], [archer])
    fight.apply_condition(pc, Condition(HIDDEN))
    with patch("random.randint", side_effect=[16, 2]):
        assert hobbling_shot(archer, pc, fight).attack_roll.is_success is False
    assert archer.stress_marked == 0


def test_hidden_target_can_take_an_ordinary_hit_from_a_shared_critical():
    visible = _make_pc("Visible")
    hidden = _make_pc("Hidden")
    foe = _make_adversary()
    fight = _fight([visible, hidden], [foe])
    fight.apply_condition(hidden, Condition(HIDDEN))
    with patch("random.randint", side_effect=[20, 15, 5]):
        result, struck = foe.area_attack(
            [visible, hidden], fight=fight, damage_dice=[DiceGroup(1, 8)], damage_modifier=0,
        )
    assert result.attack_roll.is_critical
    assert struck == [visible, hidden]
    assert (visible.hp_marked, hidden.hp_marked) == (3, 1)


def test_eclipse_protects_the_caster_and_ally_against_attacks_only():
    caster = _make_pc("Caster", spellcast_trait="agility")
    ally = _make_pc("Ally", spellcast_trait="agility")
    foe = _make_adversary()
    fight = _fight([caster, ally], [foe])
    with patch("random.randint", side_effect=[10, 8]):
        assert eclipse(caster, foe, fight).attack_roll.is_success
    for pc in (caster, ally):
        assert fight.is_hidden(pc, attack=True)
        assert not fight.is_hidden(pc, attack=False)


def test_failed_encore_triggers_shallow_cuts_without_spotlight_payout():
    caster = _make_pc("Caster", spellcast_trait="agility")
    ally = _make_pc("Ally", spellcast_trait="agility")
    foe = _make_adversary()
    fight = _fight([caster, ally], [foe, *_skinners()])
    with patch("random.randint", side_effect=[8, 7, 5, 1, 2]), \
            patch("content.aoe.random.random", return_value=0):
        hit = vicious_entangle(ally, foe, fight)
        encore(caster, ally, foe, hit, fight)
    assert caster.hp_marked == 1
    assert fight.fear == 0 and caster.hope_marked == 0


def test_fane_earns_on_a_rerolled_sage_critical_without_shallow_cuts():
    pc = _make_pc("Caster", spellcast_trait="agility", ancestry="Faerie",
                  hope_marked=6, primary_weapon=None,
                  domain_cards_loadout=["Fane of the Wilds", "Vicious Entangle"])
    foe = _make_adversary()
    fight = _fight([pc], [foe, *_skinners()])
    with patch("random.randint", side_effect=[1, 2, 8, 8, 6]), \
            patch("content.aoe.random.random", return_value=0):
        _take_pc_spotlight(fight)
    assert fight.token_count(pc, FANE_TOKENS) == 3
    assert pc.hp_marked == 0
    assert pc.hope_spent == 3


@pytest.mark.parametrize("domain", [None, "domain_cards.codex"])
def test_fane_does_not_earn_on_a_critical_without_sage_origin(domain):
    pc = _make_pc("Caster", spellcast_trait="agility", domain_cards_loadout=["Fane of the Wilds"])
    foe = _make_adversary()
    fight = _fight([pc], [foe])
    with patch("random.randint", side_effect=[8, 8]):
        assert spellcast(pc, foe, fight, domain=domain).is_critical
    assert fight.token_count(pc, FANE_TOKENS) == 1


@pytest.mark.parametrize("card,faces", [("Healing Hands", [7, 4]), ("Invisibility", [5, 3])])
def test_fane_can_rescue_existing_limited_spellcast_paths(card, faces):
    pc = _make_pc("Caster", spellcast_trait="agility",
                  domain_cards_loadout=["Fane of the Wilds", "Cloaking Blast", card],
                  hope_marked=1)
    ally = _make_pc("Wounded", hp_marked=4)
    foe = _make_adversary()
    fight = _fight([pc, ally], [foe])
    with patch("random.randint", side_effect=faces):
        roll = take_action(pc, foe, fight).attack_roll
    assert roll.is_success
    assert fight.token_count(pc, FANE_TOKENS) == 0
    apply_on_roll(pc, roll, fight)
    assert pc.hope_marked == 1  # no Cloaking Blast


def test_fane_earns_on_the_final_tag_team_critical_from_the_other_pc():
    leader = _make_pc("Sage", spellcast_trait="agility", hope_marked=3, primary_weapon=None,
                      domain_cards_loadout=["Fane of the Wilds", "Vicious Entangle"])
    partner = _make_pc("Partner")
    foe = _make_adversary()
    fight = _fight([leader, partner], [foe])
    with patch("random.randint", side_effect=[8, 6, 2, 2, 4, 4]):
        result = try_tag_team(leader, foe, fight, lambda *_: 0)
    assert result.attack_roll.is_critical
    assert fight.token_count(leader, FANE_TOKENS) == 3


@pytest.mark.parametrize("hidden", [False, True])
def test_tag_team_spell_profiles_and_actual_rolls_agree_on_disadvantage(hidden):
    leader = _make_pc("Sage", spellcast_trait="agility", hope_marked=3, primary_weapon=None,
                      domain_cards_loadout=["Vicious Entangle"])
    partner = _make_pc("Partner")
    foe = _make_adversary()
    fight = _fight([leader, partner], [foe])
    if hidden:
        fight.apply_condition(foe, Condition(HIDDEN))
    else:
        fight.apply_condition(leader, Condition(HOBBLED, disadvantage_on=("agility",)))
    option, = offensive_spell_options(leader, foe, fight, hope=0)
    assert option.advantage is AdvantageState.DISADVANTAGE
    faces = [7, 5, 6, 8, 1, 6] if hidden else [7, 5, 6, 6, 1]
    with patch("random.randint", side_effect=faces):
        result = try_tag_team(leader, foe, fight, lambda *_: 0)
    assert result.attack_roll.is_success is False
    assert foe.hp_marked == 0


def test_fane_cannot_spend_on_telekinesis_second_roll():
    pc = _make_pc("Caster", spellcast_trait="agility", domain_cards_loadout=["Fane of the Wilds"])
    queen = _queen()
    fight = _fight([pc], [queen, _make_adversary()])
    with patch("random.randint", side_effect=[9, 6, 5, 4]):
        result = telekinesis(pc, queen, fight)
    assert result.damage_roll is None
    assert fight.token_count(pc, FANE_TOKENS) == 1
    assert fight.fear == 1


def test_invigoration_refreshes_rest_uses_but_not_luckbender():
    faerie = _make_pc("Faerie", ancestry="Faerie", hope_marked=6)
    healer = _make_pc("Healer", hope_marked=3)
    foe = _make_adversary()
    fight = _fight([faerie, healer], [foe])
    with patch("random.randint", side_effect=[1, 2, 9, 8]):
        assert trait_action_roll(faerie, foe, fight, trait="agility").is_success
    assert not invigoration(healer, fight)  # only a session use has been spent
    fight.use_once_per_rest(faerie, "Signature Move")
    with patch("random.randint", return_value=6):
        assert invigoration(healer, fight)
    assert fight.can_use_once_per_rest(faerie, "Signature Move")
    assert not fight.can_use_once_per_session(faerie, "Luckbender")


@pytest.mark.parametrize("rerolled_hit", [True, False])
def test_focus_rescues_a_spell_attack_without_its_old_or_new_rider(rerolled_hit):
    ranger = _make_pc("Ranger", character_class="Ranger", spellcast_trait="agility",
                      primary_weapon=None, hope_marked=2,
                      domain_cards_loadout=["Vicious Entangle"])
    foe = _make_adversary()
    fight = _fight([ranger], [foe])
    fight.set_token(ranger, RANGERS_FOCUS, id(foe))
    faces = [1, 2, 8, 7, 6] if rerolled_hit else [1, 2, 2, 3]
    with patch("random.randint", side_effect=faces):
        action = take_pc_turn(ranger, fight)
    assert action.attack_roll.is_success is rerolled_hit
    assert foe.stress_marked == 0
    assert fight.token_count(ranger, RANGERS_FOCUS) == 0
    assert ranger.hope_marked == 2


def test_shared_rolled_damage_rerolls_once_after_full_and_half_saves():
    wizard = _make_pc("Wizard", character_class="Wizard", hope_marked=6)
    exposed = _make_pc("Exposed", hp_marked=4, major_threshold=6)
    shielded = _make_pc("Shielded", hp_marked=4, major_threshold=6)
    foe = _make_adversary()
    foe.hp_max = 3
    fight = _fight([exposed, shielded, wizard, *(_make_pc(f"Ally {i}") for i in range(3))], [foe])
    # 2d8: 7 first (only the failed save is lethal), then 13.
    with patch("content.aoe.random.random", return_value=0), \
            patch("random.randint", side_effect=[3, 4, 1, 2, 8, 7, 7, 6, 12, 12]):
        scorched_earth(foe, exposed, fight)
    assert wizard.hope_marked == 3
    assert exposed.hp_unmarked == 0
    assert shielded.hp_unmarked == 0  # the worse replacement still stands


@pytest.mark.parametrize("focus_missed", [True, False])
def test_focus_uses_its_own_area_comparison_and_replaces_the_whole_hit_set(focus_missed):
    ranger = _make_pc("Ranger", character_class="Ranger", spellcast_trait="agility",
                      primary_weapon=None, domain_cards_loadout=["Book of Tyfar"])
    focus, other = _make_adversary("Focus"), _make_adversary("Other")
    focus.difficulty, other.difficulty = (13, 9) if focus_missed else (9, 13)
    fight = _fight([ranger], [focus, other])
    fight.set_token(ranger, RANGERS_FOCUS, id(focus))
    # 11 hits one foe; if it misses the Focus, the new result (4) hits nobody.
    faces = [6, 4, 1, 2] if focus_missed else [6, 4, 3, 3]
    with patch("random.randint", side_effect=faces), \
            patch("content.aoe.random.random", return_value=0):
        attack = take_pc_turn(ranger, fight)
    assert attack.attack_roll.is_success is not focus_missed
    assert other.hp_marked == 0
    assert fight.token_count(ranger, RANGERS_FOCUS) == (0 if focus_missed else id(focus))


@pytest.mark.parametrize("focus_first", [True, False])
def test_focus_competes_in_the_existing_first_accepted_offer_order(focus_first):
    ranger = _make_pc("Ranger", character_class="Ranger", spellcast_trait="agility",
                      ancestry="Faerie", hope_marked=6)
    foe = _make_adversary()
    fight = _fight([ranger], [foe])
    fight.set_token(ranger, RANGERS_FOCUS, id(foe))
    def order(offers):
        preferred = reroll_against_focus if focus_first else luckbender
        offers.sort(key=lambda pair: pair[1] is not preferred)

    with patch("content.registry.random.shuffle", side_effect=order), \
            patch("random.randint", side_effect=[1, 2, 9, 8, 2]):
        assert vicious_entangle(ranger, foe, fight).attack_roll.is_success
    assert ranger.hope_marked == (6 if focus_first else 3)
    assert fight.token_count(ranger, RANGERS_FOCUS) == (0 if focus_first else id(foe))


def test_focus_can_rescue_a_beastbound_command():
    ranger = _make_pc("Ranger", character_class="Ranger", subclass="Beastbound",
                      spellcast_trait="agility", primary_weapon=None, hope_marked=1)
    foe = _make_adversary()
    fight = _fight([ranger], [foe])
    fight.set_token(ranger, RANGERS_FOCUS, id(foe))
    with patch("random.randint", side_effect=[1, 2, 6, 8, 5]):
        action = take_pc_turn(ranger, fight)
    assert action.attack_roll.is_success
    assert foe.hp_marked > 0 and foe.stress_marked == 0
    assert fight.token_count(ranger, RANGERS_FOCUS) == 0
    assert ranger.hope_marked == 1


def test_fane_rescued_beastbound_command_can_establish_focus():
    ranger = _make_pc("Ranger", character_class="Ranger", subclass="Beastbound",
                      spellcast_trait="agility", primary_weapon=None, hope_marked=1,
                      domain_cards_loadout=["Fane of the Wilds"])
    foe = _make_adversary()
    fight = _fight([ranger], [foe])
    with patch("random.randint", side_effect=[4, 5, 6]):
        assert take_pc_turn(ranger, fight).attack_roll.is_success
    assert fight.token_count(ranger, RANGERS_FOCUS) == id(foe)
    assert fight.token_count(ranger, FANE_TOKENS) == 0
