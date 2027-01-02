import pytest

from adversaries.registry import find_adversary
from characters.player_character import PlayerCharacter
from combat.policy import take_adversary_turn
from combat.state import FightState
from combat.tag_team import try_tag_team
from content.registry import Status, assess_effects
from domain_cards.arcana import ON_FIRE, cinder_grasp
from domain_cards.blade import whirlwind
from domain_cards.bone import redirect
from domain_cards.codex import fireball
from domain_cards.grace import words_of_discord
from domain_cards.midnight import rain_of_blades
from domain_cards.sage import SPRITES_STANDING, forest_sprites
from items.registry import find_weapon
from items.weapons import attack_with


def _pc(name="PC", **overrides):
    return PlayerCharacter(**(dict(
        name=name, level=2, character_class="", subclass="", ancestry="", community="",
        traits={}, evasion=9, proficiency=1, major_threshold=8, severe_threshold=16,
        hp_max=8, stress_max=4, hope_max=6, armor_max=0, primary_weapon=None,
        secondary_weapon=None, armor_item=None, domain_cards_loadout=[], domain_cards_vault=[],
        experiences=[], consumables=[],
    ) | overrides))


@pytest.mark.parametrize("marked,armor,major,hp,fear", [
    (2, 0, 8, 3, 1), (3, 0, 8, 2, 1), (3, 1, 10, 0, 0),
])
def test_paralyzing_shock_uses_horde_damage_and_pays_per_wounded_target(
    monkeypatch, marked, armor, major, hp, fear,
):
    eels = find_adversary("Electric Eels").spawn()
    eels.hp_marked = marked
    pc = _pc(armor_max=armor, major_threshold=major)
    state = FightState("Shock", [pc], [eels], fear=0)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)
    monkeypatch.setattr("random.shuffle", lambda values: None)

    take_adversary_turn(eels, state)

    assert (pc.hp_marked, eels.stress_marked, state.fear) == (hp, 1, fear)


def test_toss_adds_die_to_critical_standard_attack(monkeypatch):
    elephant = find_adversary("Elephant").spawn()
    pc = _pc()
    state = FightState("Toss", [pc], [elephant], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    monkeypatch.setattr("random.randint", lambda low, high: 20 if high == 20 else 1)

    hit = take_adversary_turn(elephant, state)

    assert hit.damage_roll.total == 39  # Three d12 showing 1, plus their critical maximum.
    assert state.fear == 0


def test_toss_damage_rerolls_the_added_die_without_repaying(monkeypatch):
    elephant = find_adversary("Elephant").spawn()
    wizard = _pc(character_class="Wizard", hp_marked=6, hope_marked=6)
    state = FightState("Toss reroll", [wizard], [elephant], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    rolls = iter((15, 15, 12, 12, 12, 1, 1, 1))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls))

    hit = take_adversary_turn(elephant, state)

    assert hit.damage_roll.total == 3
    assert (wizard.hp_marked, wizard.hope_marked, state.fear) == (7, 0, 0)


def test_toss_does_not_spend_fear_when_bone_touched_cancels_the_hit(monkeypatch):
    elephant = find_adversary("Elephant").spawn()
    pc = _pc(hope_marked=3, domain_cards_loadout=["Bone-Touched"])
    fight = FightState("Canceled Toss", [pc], [elephant], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    monkeypatch.setattr("random.randint", lambda low, high: high)

    hit = take_adversary_turn(elephant, fight)

    assert not hit.hit
    assert (pc.hp_marked, pc.hope_marked, fight.fear) == (0, 0, 1)


def test_elephant_trample_only_damages_failed_saves(monkeypatch):
    elephant = find_adversary("Elephant").spawn()
    party = [_pc(str(i)) for i in range(4)]
    state = FightState("Trample", party, [elephant], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    results = iter((1, 2, 12, 4, 6, 6))
    monkeypatch.setattr("random.randint", lambda low, high: next(results) if high == 12 else 5)

    take_adversary_turn(elephant, state)

    assert [pc.hp_marked for pc in party] == [2, 0, 0, 0]
    assert (elephant.stress_marked, state.fear) == (1, 1)


@pytest.mark.parametrize("armor,spent,hp,stress", [
    (0, 0, 3, 0), (1, 0, 3, 0), (2, 2, 2, 0), (3, 2, 2, 0), (4, 4, 1, 1),
])
def test_armor_eater_charges_pairs_including_brace(monkeypatch, armor, spent, hp, stress):
    foe = find_adversary("Dire Pangolati").spawn()
    pc = _pc(armor_max=armor, domain_cards_loadout=["Brace"])
    fight = FightState("Armor Eater", [pc], [foe])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    foe.attack(pc, fight=fight)

    assert (pc.armor_marked, pc.hp_marked, pc.stress_marked) == (spent, hp, stress)


def test_armor_eater_also_applies_to_blade_spin(monkeypatch):
    foe = find_adversary("Dire Pangolati").spawn()
    pc = _pc(armor_max=1)
    fight = FightState("Blade Spin", [pc], [foe], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    saves = iter((1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(saves) if high == 12 else high)

    take_adversary_turn(foe, fight)

    assert (pc.armor_marked, pc.hp_marked, fight.fear) == (0, 3, 0)


@pytest.mark.parametrize("armor,spent,hp,sprites", [(3, 2, 2, 1), (4, 4, 1, 0)])
def test_armor_eater_only_offers_a_sprite_when_the_whole_pair_fits(
    monkeypatch, armor, spent, hp, sprites,
):
    foe = find_adversary("Dire Pangolati").spawn()
    defender = _pc("Defender", armor_max=armor)
    caster = _pc("Caster", spellcast_trait="knowledge", traits={"knowledge": 3},
                 domain_cards_loadout=["Forest Sprites"], hope_marked=3)
    fight = FightState("Sprites", [defender, caster], [foe])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    forest_sprites(caster, foe, fight)
    foe.attack(defender, fight=fight)

    assert (defender.armor_marked, defender.hp_marked, fight.token_count(caster, SPRITES_STANDING)) == (
        spent, hp, sprites,
    )


def test_keratin_scales_only_reduces_attack_hp():
    foe = find_adversary("Dire Pangolati").spawn()
    pc = _pc()
    fight = FightState("Keratin Scales", [pc], [foe])

    assert foe.take_damage(5, fight, source=pc, attack=True) == 0
    assert foe.take_damage(5, fight, source=pc) == 1
    assert foe.stress_marked == 1


@pytest.mark.parametrize("armor,spent,hp", [(0, 0, 3), (1, 1, 3), (2, 2, 2)])
def test_leaping_strike_consumes_forced_slot_before_mitigation(monkeypatch, armor, spent, hp):
    foe = find_adversary("Dragon Knight").spawn()
    pc = _pc(armor_max=armor, domain_cards_loadout=["Brace"])
    fight = FightState("Leaping Strike", [pc], [foe])
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: high if high == 12 else 12)

    hit = take_adversary_turn(foe, fight)

    assert hit.damage_roll.total == 39
    assert (pc.armor_marked, pc.hp_marked, pc.stress_marked, foe.stress_marked) == (spent, hp, 0, 1)


def test_comeback_rerolls_a_missed_leaping_strike_with_advantage(monkeypatch):
    foe = find_adversary("Dragon Knight").spawn()
    pc = _pc()
    fight = FightState("Comeback", [pc], [foe], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    d20s = iter((1, 3, 15))
    monkeypatch.setattr("random.randint", lambda low, high: next(d20s) if high == 20 else 6)

    assert take_adversary_turn(foe, fight).hit
    assert (fight.fear, pc.hp_marked) == (0, 3)


def test_comeback_cannot_reroll_the_wizards_replacement(monkeypatch):
    foe = find_adversary("Dragon Knight").spawn()
    wizard = _pc(character_class="Wizard", hope_marked=3)
    fight = FightState("Comeback", [wizard], [foe], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    rolls = iter((20, 1))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 20 else high)

    assert not take_adversary_turn(foe, fight).hit
    assert (wizard.hope_marked, wizard.hp_marked, fight.fear) == (0, 0, 1)


def test_blink_beast_even_on_a_critical_and_restores_only_on_spotlight(monkeypatch):
    foe = find_adversary("Doppelhound").spawn()
    pc = _pc(traits={"agility": 0})
    fight = FightState("Blink Beast", [pc], [foe], fear=1)
    rolls = iter((1, 2, 1))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 6 else high)
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    sword = find_weapon("Broadsword")
    foe.major_threshold, foe.severe_threshold = 100, 200

    assert not attack_with(pc, sword, foe, fight=fight).hit
    assert attack_with(pc, sword, foe, fight=fight).hit
    assert attack_with(pc, sword, foe, fight=fight).hit
    assert (foe.hp_marked, fight.fear) == (2, 1)

    take_adversary_turn(foe, fight)

    assert fight.fear == 0
    assert not attack_with(pc, sword, foe, fight=fight).hit


def test_blink_beast_is_dispelled_by_a_hit_that_marks_no_hp(monkeypatch):
    hound = find_adversary("Doppelhound").spawn()
    hound.features.append("Keratin Scales")
    hound.major_threshold, hound.severe_threshold = 100, 200
    pc = _pc(traits={"agility": 0})
    fight = FightState("Zero HP hit", [pc], [hound])
    d6s = iter((2,))
    monkeypatch.setattr("random.randint", lambda low, high: next(d6s) if high == 6 else 1)

    sword = find_weapon("Broadsword")
    assert attack_with(pc, sword, hound, fight=fight).hit
    assert hound.hp_marked == 0
    assert attack_with(pc, sword, hound, fight=fight).hit
    assert hound.stress_marked == 2  # A second decoy check would exhaust the scripted dice.


def test_blink_beast_checks_a_reused_hit_without_a_new_attack_roll(monkeypatch):
    hound = find_adversary("Doppelhound").spawn()
    others = [find_adversary("Demonic Hound Pack").spawn() for _ in range(5)]
    pc = _pc(traits={"agility": 0}, hope_marked=2)
    fight = FightState("Reused hit", [pc], [hound, *others])
    monkeypatch.setattr("random.randint", lambda low, high: 1 if high == 6 else high)

    hit = attack_with(pc, find_weapon("Broadsword"), others[0], fight=fight)
    whirlwind(pc, others[0], hit, fight)

    assert (hound.hp_marked, pc.hope_marked) == (0, 1)


@pytest.mark.parametrize("reaction", [False, True])
def test_blink_beast_deflects_an_attack_turned_against_it(monkeypatch, reaction):
    hound = find_adversary("Doppelhound").spawn()
    foe = find_adversary("Dragon Knight").spawn()
    pc = _pc(spellcast_trait="knowledge", traits={"knowledge": 3},
             domain_cards_loadout=["Words of Discord", "Redirect"])
    fight = FightState("Turned attack", [pc], [foe, hound])
    d6s = iter((6, 1) if reaction else (1,))
    monkeypatch.setattr("random.randint", lambda low, high: next(d6s) if high == 6 else high)

    if reaction:
        redirect(pc, foe, None, fight)
    else:
        words_of_discord(pc, foe, fight)

    assert hound.hp_marked == 0


def test_blink_beast_checks_tag_team_once_and_keeps_a_secondary_hit(monkeypatch):
    hound = find_adversary("Doppelhound").spawn()
    other = find_adversary("Demonic Hound Pack").spawn()
    caster = _pc(spellcast_trait="strength", traits={"strength": 2},
                 domain_cards_loadout=["Book of Tyfar"], hope_marked=3)
    partner = _pc("Partner", traits={"agility": 0}, primary_weapon="Broadsword")
    fight = FightState("Tag Team", [caster, partner], [hound, other])
    # Wild Flame rolls two d6 for damage only after the one decoy check.
    faces = iter((10, 4, 9, 4, 1, 4, 4))
    monkeypatch.setattr("random.randint", lambda low, high: next(faces))
    monkeypatch.setattr("random.random", lambda: 0.1)

    hit = try_tag_team(caster, hound, fight, lambda *_: 0)

    assert hit.tag_team_rolls and hit.hit
    assert hound.hp_marked == 0 < other.hp_marked == hit.hp_marked


def test_vassals_loyalty_takes_landed_hit_and_its_condition(monkeypatch):
    guard = find_adversary("Elite Soldier").spawn()
    ally = find_adversary("Demonic Hound Pack").spawn()
    caster = _pc(spellcast_trait="knowledge", traits={"knowledge": 3},
                 domain_cards_loadout=["Cinder Grasp"], hope_marked=3)
    fight = FightState("Intercept", [caster], [ally, guard])
    guard.difficulty = 99
    rolled = iter((12, 8))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolled) if high == 12 else 10)

    hit = cinder_grasp(caster, ally, fight)

    assert hit.hit
    assert (ally.hp_marked, guard.hp_marked, guard.stress_marked) == (0, 2, 1)
    assert fight.has_condition(guard, ON_FIRE)
    assert not fight.has_condition(ally, ON_FIRE)


def test_vassals_loyalty_does_not_move_fireballs_splash_center(monkeypatch):
    guard = find_adversary("Elite Soldier").spawn()
    ally = find_adversary("Demonic Hound Pack").spawn()
    caster = _pc(spellcast_trait="knowledge", traits={"knowledge": 3},
                 domain_cards_loadout=["Book of Grynn"])
    bystanders = [find_adversary("Demonic Hound Pack").spawn() for _ in range(2)]
    fight = FightState("Fireball", [caster], [ally, guard, *bystanders])
    guard.hp_max = 10
    guard.stress_max = 1
    monkeypatch.setattr("random.random", lambda: 0.0)
    monkeypatch.setattr("random.sample", lambda candidates, k: candidates[:k])
    monkeypatch.setattr("random.randint", lambda low, high: 1 if high == 20 else high)

    hit = fireball(caster, ally, fight)

    assert hit.hit
    assert ally.hp_marked == 0
    assert (guard.hp_marked, guard.stress_marked) == (6, 1)


def test_reinforce_can_attack_when_the_ally_has_no_stress_to_clear(monkeypatch):
    guard = find_adversary("Elite Soldier").spawn()
    ally = find_adversary("Demonic Hound Pack").spawn()
    pc = _pc()
    fight = FightState("Reinforce", [pc], [guard, ally])
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 15 if high == 20 else high)

    hit = take_adversary_turn(guard, fight)

    assert hit.damage_roll.total == 22
    assert (guard.stress_marked, ally.stress_marked) == (1, 0)


@pytest.mark.parametrize("name,stats,attack", [
    ("Dire Pangolati", ("Bruiser", 14, 14, 28, 7, 4), (2, "Very Close", 12, 3)),
    ("Doppelhound", ("Skulk", 14, 9, 17, 4, 5), (3, "Very Close", 8, 2)),
    ("Dragon Knight", ("Bruiser", 15, 15, 30, 5, 3), (2, "Very Close", 12, 3)),
    ("Electric Eels", ("Horde (2/HP)", 14, 10, 20, 5, 3), (0, "Melee", 6, 4)),
    ("Elephant", ("Bruiser", 15, 14, 28, 6, 3), (3, "Very Close", 12, 0)),
    ("Elite Soldier", ("Standard", 15, 9, 18, 4, 3), (1, "Very Close", 8, 4)),
])
def test_batch_five_stat_blocks_and_coverage(name, stats, attack):
    foe = find_adversary(name)
    modifier, band, sides, flat = attack
    assert (foe.type, foe.difficulty, foe.major_threshold, foe.severe_threshold,
            foe.hp_max, foe.stress_max) == stats
    assert (foe.tier, foe.attack_modifier, foe.range, foe.damage_modifier, foe.damage_type) == (
        2, modifier, band, flat, "physical",
    )
    assert [(group.count, group.sides) for group in foe.damage_dice] == [(2, sides)]
    for feature in foe.named_features:
        expected = Status.MOVEMENT if feature.endswith("High Ground") else Status.MODELLED
        assert any(effect.status is expected for effect in assess_effects(feature) or ()), feature


def _rain_fight(*leading_foes):
    caster = _pc(
        spellcast_trait="knowledge", traits={"knowledge": 3},
        domain_cards_loadout=["Rain of Blades"], hope_marked=3,
    )
    reserve = [find_adversary("Demonic Hound Pack").spawn() for _ in range(6 - len(leading_foes))]
    return caster, FightState("Rain of Blades", [caster], [*leading_foes, *reserve])


def test_blink_beast_only_cancels_its_part_of_a_critical_sweep(monkeypatch):
    hound = find_adversary("Doppelhound").spawn()
    ally = find_adversary("Demonic Hound Pack").spawn()
    caster, fight = _rain_fight(hound, ally)
    monkeypatch.setattr("random.random", lambda: 0.9)
    monkeypatch.setattr("random.randint", lambda low, high: 1 if high == 6 else high)

    hit = rain_of_blades(caster, hound, fight)

    assert hit.attack_roll.successful_targets == (ally,)
    assert hound.hp_marked == 0 < ally.hp_marked


@pytest.mark.parametrize("backup", [False, True])
def test_vassal_resolves_its_own_sweep_hit_and_redirected_hit_separately(monkeypatch, backup):
    ally = find_adversary("Demonic Hound Pack").spawn()
    soldier = find_adversary("Elite Soldier").spawn()
    other_soldier = find_adversary("Elite Soldier").spawn()
    caster, fight = _rain_fight(ally, soldier, *([other_soldier] if backup else []))
    monkeypatch.setattr("random.random", lambda: 0.9)
    monkeypatch.setattr("random.sample", lambda candidates, k: sorted(
        candidates, key=lambda foe: foe is not soldier,
    )[:k])
    monkeypatch.setattr("random.shuffle", lambda values: None)
    rolls = iter((12, 8))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else 1)

    hit = rain_of_blades(caster, ally, fight)

    # The second Soldier can take the first Soldier's own hit, but cannot take
    # the hit that the first Soldier has already intercepted.
    assert hit.attack_roll.successful_targets == (soldier, other_soldier if backup else soldier)
    assert (ally.hp_marked, soldier.hp_marked, other_soldier.hp_marked) == (
        (0, 1, 1) if backup else (0, 2, 0)
    )
    assert (soldier.stress_marked, other_soldier.stress_marked) == (1, int(backup))


def test_vassal_can_take_damage_from_a_save_but_not_direct_hp_marks(monkeypatch):
    ally = find_adversary("Demonic Hound Pack").spawn()
    soldier = find_adversary("Elite Soldier").spawn()
    other = find_adversary("Elite Soldier").spawn()
    fight = FightState("Non-attack damage", [_pc()], [ally, soldier, other])
    monkeypatch.setattr("random.sample", lambda candidates, k: candidates[:k])
    monkeypatch.setattr("random.shuffle", lambda values: None)

    ally.mark_hp(1, fight)
    ally.take_damage(15, fight, damage_type="physical")

    assert (ally.hp_marked, soldier.hp_marked, other.hp_marked) == (1, 2, 0)
    assert (soldier.stress_marked, other.stress_marked) == (1, 0)
