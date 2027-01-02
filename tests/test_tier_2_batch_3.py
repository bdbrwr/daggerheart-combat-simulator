import pytest

from adversaries.registry import find_adversary
from characters.player_character import PlayerCharacter
from combat.fight import _take_gm_turn
from combat.policy import take_adversary_turn
from combat.state import FightState
from content.conditions import Condition, RESTRAINED
from content.registry import Status, assess_effects
from domain_cards.bone import BONE_TOUCHED
from domain_cards.dread import BLIGHTED, BLIGHTING_STRIKE
from domain_cards.sage import FORCE_OF_NATURE, TRANSFORMED
from features.adversaries import VOICE_OF_THE_FOREST_TOKEN


@pytest.mark.parametrize(
    "name,kind,difficulty,thresholds,hp_stress,attack",
    [
        ("Centaur Warden", "Ranged", 14, (10, 19), (5, 3), (2, "Far", [(2, 8)], 4, "physical")),
        ("Chaos Skull", "Ranged", 15, (8, 16), (5, 4), (2, "Close", [(2, 8)], 3, "magic")),
        ("Chicken-Foot Hut", "Bruiser", 16, (14, 27), (8, 2),
         (2, "Very Close", [(2, 10)], 3, "physical")),
        ("Conscript", "Minion", 12, (9999, 9999), (1, 1), (0, "Very Close", [], 6, "physical")),
    ],
)
def test_batch_three_stat_blocks(name, kind, difficulty, thresholds, hp_stress, attack):
    foe = find_adversary(name)
    assert (foe.tier, foe.type, foe.difficulty) == (2, kind, difficulty)
    assert (foe.major_threshold, foe.severe_threshold) == thresholds
    assert (foe.hp_max, foe.stress_max) == hp_stress
    assert (foe.attack_modifier, foe.range, [(die.count, die.sides) for die in foe.damage_dice],
            foe.damage_modifier, foe.damage_type) == attack


def _pc(name="PC", **overrides):
    return PlayerCharacter(**(dict(
        name=name, level=2, character_class="", subclass="", ancestry="", community="",
        traits={}, evasion=9, proficiency=1, major_threshold=8, severe_threshold=16,
        hp_max=8, stress_max=4, hope_max=6, armor_max=0, primary_weapon=None,
        secondary_weapon=None, armor_item=None, domain_cards_loadout=[], domain_cards_vault=[],
        experiences=[], consumables=[],
    ) | overrides))


def test_warden_volley_keeps_target_and_only_flanked_pc_gets_bonus(monkeypatch):
    warden = find_adversary("Centaur Warden").spawn()
    warden.features = ["Flanking Maneuver", "Quick Volley"]
    ally = find_adversary("Conscript").spawn()
    primary, extra = _pc("Primary", evasion=12), _pc("Extra", evasion=12)
    state = FightState("Volley", [primary, extra], [warden, ally], fear=0)
    # Far reaches both, then the ally's Melee sample reaches one.
    monkeypatch.setattr("random.random", lambda: 0.9)
    monkeypatch.setattr("random.sample", lambda candidates, k: candidates[-k:])
    monkeypatch.setattr("random.randint", lambda low, high: 8 if high == 20 else 2)

    take_adversary_turn(warden, state)

    assert (primary.hp_marked, extra.hp_marked, warden.stress_marked) == (0, 2, 1)


def test_eye_of_the_sage_pays_before_volley_and_crits_on_nineteen(monkeypatch):
    warden = find_adversary("Centaur Warden").spawn()
    warden.features = ["Eye of the Sage", "Quick Volley"]
    warden.hp_marked, warden.stress_marked = 3, 1
    party = [_pc(str(i), evasion=30) for i in range(3)]
    state = FightState("Eye", party, [warden], fear=0)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.random", lambda: 0.9)
    d20s = iter((1, 19))
    monkeypatch.setattr("random.randint", lambda low, high: next(d20s) if high == 20 else 1)

    attack = take_adversary_turn(warden, state)

    assert attack.attack_roll.is_critical
    assert party[0].hp_marked == 3
    assert sorted(pc.hp_marked for pc in party[1:]) == [0, 3]
    assert warden.stress_marked == 3


@pytest.mark.parametrize("vulnerable_primary", [False, True])
def test_warden_volley_checks_vulnerability_per_target(monkeypatch, vulnerable_primary):
    warden = find_adversary("Centaur Warden").spawn()
    warden.features = ["Quick Volley"]
    primary = _pc(stress_marked=4 if vulnerable_primary else 0)
    extra = _pc("Extra", stress_marked=0 if vulnerable_primary else 4)
    state = FightState("Volley", [primary, extra], [warden], fear=0)
    monkeypatch.setattr("random.random", lambda: 0.9)
    d20s = iter((1, 12))
    monkeypatch.setattr("random.randint", lambda low, high: next(d20s) if high == 20 else 2)

    take_adversary_turn(warden, state)

    assert (primary.hp_marked, extra.hp_marked) == ((2, 0) if vulnerable_primary else (0, 2))


def test_warden_volley_keeps_interception_armor_on_the_original_target(monkeypatch):
    warden = find_adversary("Centaur Warden").spawn()
    warden.features = ["Quick Volley"]
    prey = _pc(hp_marked=3)
    shielder = _pc("Shielder", armor_max=4, domain_cards_loadout=["I Am Your Shield"])
    state = FightState("Volley", [prey, shielder], [warden], fear=0)
    monkeypatch.setattr("random.random", lambda: 0.9)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    take_adversary_turn(warden, state)

    assert (shielder.hp_marked, shielder.armor_marked) == (0, 3)
    assert prey.hp_marked == 6  # Added target receives no interception benefit.


def test_warden_trample_resolves_one_damage_roll_against_three_saves(monkeypatch):
    warden = find_adversary("Centaur Warden").spawn()
    warden.features = ["Trample (Centaur Warden)"]
    party = [_pc(str(i)) for i in range(4)]
    ally = find_adversary("Conscript").spawn()
    state = FightState("Trample", party, [warden, ally], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    rolls = iter((1, 2, 12, 3, 5, 5))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else 5)

    take_adversary_turn(warden, state)

    assert [pc.hp_marked for pc in party] == [2, 1, 0, 0]
    assert [pc.stress_marked for pc in party] == [1, 0, 0, 0]
    assert ally.hp_marked == state.fear == 0


@pytest.mark.parametrize("fear,activations,remaining", [(1, 1, 0), (3, 2, 0), (7, 2, 4)])
def test_siphon_followup_is_immediate_paid_and_capped(monkeypatch, fear, activations, remaining):
    skull = find_adversary("Chaos Skull").spawn()
    skull.features = ["Siphon Magic"]
    skull.stress_marked = 4
    caster = _pc(spellcast_trait="knowledge", traits={"knowledge": 0}, hp_max=20, stress_marked=3)
    foe = find_adversary("Conscript").spawn()
    state = FightState("Siphon", [caster], [skull, foe], fear=fear)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    _take_gm_turn(state)

    assert (state.adversary_activations, state.fear) == (activations, remaining)
    assert (caster.stress_marked, skull.stress_marked) == (4, 3)
    assert caster.hp_marked == 4 * activations  # Severe + one overflow HP each time.


def test_siphon_does_not_spend_fear_without_a_spellcast_trait(monkeypatch):
    skull = find_adversary("Chaos Skull").spawn()
    skull.features = ["Siphon Magic"]
    pc = _pc()
    state = FightState("No spellcaster", [pc], [skull], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)

    take_adversary_turn(skull, state)

    assert (pc.hp_marked, pc.stress_marked, state.fear) == (1, 0, 1)


def test_siphon_samples_very_close_before_filtering_for_spellcasters(monkeypatch):
    skull = find_adversary("Chaos Skull").spawn()
    skull.features = ["Siphon Magic"]
    pc, caster = _pc(), _pc("Caster", spellcast_trait="knowledge")
    state = FightState("Caster out of reach", [pc, caster], [skull], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.sample", lambda candidates, k: candidates[:k])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)

    take_adversary_turn(skull, state)

    assert (pc.hp_marked, caster.hp_marked, state.fear) == (1, 0, 1)


def test_second_successful_siphon_unlocks_a_third_paid_spotlight(monkeypatch):
    skull = find_adversary("Chaos Skull").spawn()
    skull.features = ["Siphon Magic"]
    caster = _pc(spellcast_trait="knowledge", hp_max=20)
    pc = _pc("Other PC")
    foe = find_adversary("Conscript").spawn()
    state = FightState("Siphon chain", [caster, pc], [skull, foe], fear=7)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.sample", lambda candidates, k: candidates[:k])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    _take_gm_turn(state)

    assert (state.adversary_activations, state.fear, caster.hp_marked) == (3, 2, 11)


@pytest.mark.parametrize(
    "swings,bone_touched,blight,marks,pin",
    [((12, 1), False, False, 1, True),
     ((20, 12), False, False, 2, True),
     ((20, 12), False, True, 1, True),
     ((20, 12), True, False, 1, True),
     ((1, 2), False, False, 0, False)],
)
def test_hut_combines_only_surviving_hits(monkeypatch, swings, bone_touched, blight, marks, pin):
    hut = find_adversary("Chicken-Foot Hut").spawn()
    hut.features = ["Double Strike (Chicken-Foot Hut)", "Pin"]
    hut.hp_marked = 3
    cards = [BONE_TOUCHED] if bone_touched else [BLIGHTING_STRIKE] if blight else []
    pc = _pc(major_threshold=21, severe_threshold=40, hope_marked=3, domain_cards_loadout=cards)
    state = FightState("Clawed feet", [pc], [hut], fear=0)
    if blight:
        state.set_token(hut, BLIGHTED, 1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    attacks = iter(swings)
    monkeypatch.setattr("random.randint", lambda low, high: next(attacks) if high == 20 else 2)

    take_adversary_turn(hut, state)

    assert pc.hp_marked == marks
    assert state.has_condition(pc, RESTRAINED) is pin
    assert hut.stress_marked == 1 + pin
    if bone_touched:
        assert pc.hope_marked == 0


def test_pin_skips_other_holds_and_releases_only_its_own(monkeypatch):
    hut = find_adversary("Chicken-Foot Hut").spawn()
    other = find_adversary("Chicken-Foot Hut").spawn()
    hut.features = ["Pin"]
    pc, ally = _pc(), _pc("Ally")
    state = FightState("Pin", [pc, ally], [hut, other], fear=0)
    state.apply_condition(pc, Condition(RESTRAINED, source=other))
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)

    take_adversary_turn(hut, state)
    assert hut.stress_marked == 0
    state.last_pc_to_attack = ally
    take_adversary_turn(hut, state)
    assert hut.stress_marked == 1
    assert state.has_condition(ally, RESTRAINED)

    hut.mark_hp(hut.hp_max, state)
    assert state.has_condition(pc, RESTRAINED)
    assert not state.has_condition(ally, RESTRAINED)


def test_hut_applies_incoming_multiplier_once_to_combined_damage(monkeypatch):
    hut = find_adversary("Chicken-Foot Hut").spawn()
    hut.features = ["Double Strike (Chicken-Foot Hut)"]
    hut.hp_marked = 3
    dryad = find_adversary("Young Dryad").spawn()
    pc = _pc(major_threshold=7)
    state = FightState("Dryad-rallied Hut", [pc], [hut, dryad], fear=0)
    state.acting_free = hut
    state.set_token(hut, VOICE_OF_THE_FOREST_TOKEN, state.gm_turns + 1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 2)

    take_adversary_turn(hut, state)

    assert pc.hp_marked == 2  # Each swing rolls 7; (7 + 7) / 2 reaches Major.


def test_pin_does_not_spend_stress_against_force_of_nature(monkeypatch):
    hut = find_adversary("Chicken-Foot Hut").spawn()
    hut.features = ["Pin"]
    pc = _pc(domain_cards_loadout=[FORCE_OF_NATURE])
    state = FightState("Immune to Pin", [pc], [hut], fear=0)
    state.apply_condition(pc, Condition(TRANSFORMED))
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 1)

    take_adversary_turn(hut, state)

    assert not state.has_condition(pc, RESTRAINED)
    assert hut.stress_marked == 0


def test_conscript_group_attack_uses_flat_damage_for_each_participant(monkeypatch):
    foes = [find_adversary("Conscript").spawn() for _ in range(3)]
    pc = _pc(major_threshold=12)
    state = FightState("Conscripts", [pc], foes, fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    d20s = iter((12,))
    monkeypatch.setattr("random.randint", lambda low, high: next(d20s))

    _take_gm_turn(state)

    assert (pc.hp_marked, state.adversary_activations, state.fear) == (2, 1, 0)
    assert sum(state.consumed_activations(foe) for foe in foes) == 1


def test_conscript_minion_spillover_defeats_one_more_per_six_damage():
    foes = [find_adversary("Conscript").spawn() for _ in range(4)]
    pc = _pc()
    state = FightState("Conscripts", [pc], foes, fear=0)

    foes[0].take_damage(12, state, damage_type="physical", source=pc, attack=True)

    assert len(state.living_adversaries) == 1


def test_chaos_skull_ward_and_levitation():
    skull = find_adversary("Chaos Skull").spawn()
    state = FightState("Wards", [_pc()], [skull], fear=0)

    state.apply_condition(skull, Condition(RESTRAINED))

    assert not state.has_condition(skull, RESTRAINED)
    assert skull.take_damage(12, state, damage_type="magic") == 1
    assert skull.take_damage(12, state, damage_type="physical") == 2


def test_magic_burst_is_available_against_one_pc(monkeypatch):
    skull = find_adversary("Chaos Skull").spawn()
    skull.features = ["Magic Burst"]
    pc = _pc()
    state = FightState("Magic burst", [pc], [skull], fear=0)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 6)

    take_adversary_turn(skull, state)

    assert (pc.hp_marked, skull.stress_marked) == (3, 1)


@pytest.mark.parametrize(
    "name,movement_only,mixed",
    [("Centaur Warden", set(), {"Trample (Centaur Warden)"}),
     ("Chaos Skull", set(), {"Levitation"}),
     ("Chicken-Foot Hut", {"Fast"}, {"Pin"}),
     ("Conscript", set(), {"Group Attack"})],
)
def test_batch_three_printed_features_have_coverage(name, movement_only, mixed):
    foe = find_adversary(name)
    for printed, qualified in zip(foe.features, foe.named_features, strict=True):
        assessments = assess_effects(qualified)
        statuses = {effect.status for effect in assessments or ()}
        if printed in movement_only:
            assert statuses == {Status.MOVEMENT}
        else:
            assert Status.MODELLED in statuses
            if printed in mixed:
                assert Status.MOVEMENT in statuses
