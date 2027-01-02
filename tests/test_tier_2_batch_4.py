import pytest

from adversaries.registry import find_adversary
from characters.player_character import PlayerCharacter
from combat.fight import _take_gm_turn, _take_pc_spotlight
from combat.policy import take_adversary_turn
from combat.state import FightState, Side
from combat.tag_team import try_tag_team
from content.conditions import Condition, HORRIFIED, RESTRAINED, VULNERABLE
from content.damage_types import DamageType
from content.names import ADVERSARY, qualified
from content.registry import Status, assess_effects
from content.spellcast import pc_reaction_roll
from domain_cards.arcana import telekinesis


def _pc(name="PC", **overrides):
    return PlayerCharacter(**(dict(
        name=name, level=2, character_class="", subclass="", ancestry="", community="",
        traits={}, evasion=9, proficiency=1, major_threshold=8, severe_threshold=16,
        hp_max=8, stress_max=4, hope_max=6, armor_max=0, primary_weapon=None,
        secondary_weapon=None, armor_item=None, domain_cards_loadout=[], domain_cards_vault=[],
        experiences=[], consumables=[],
    ) | overrides))


@pytest.mark.parametrize(
    "name,kind,difficulty,thresholds,hp_stress,attack",
    [
        ("Cult Adept", "Support", 14, (9, 18), (4, 6), (2, "Far", [(2, 4)], 3, "magic")),
        ("Cult Fang", "Skulk", 15, (9, 17), (4, 4), (2, "Melee", [(2, 8)], 4, "physical")),
        ("Cult Initiate", "Minion", 13, (9999, 9999), (1, 1), (0, "Melee", [], 5, "physical")),
        ("Demonic Hound Pack", "Horde", 15, (11, 23), (6, 3), (0, "Melee", [(2, 8)], 2, "physical")),
        ("Secret-Keeper", "Leader", 16, (13, 26), (7, 4), (3, "Far", [(2, 12)], 0, "magic")),
    ],
)
def test_batch_four_stat_blocks(name, kind, difficulty, thresholds, hp_stress, attack):
    foe = find_adversary(name)
    assert (foe.tier, foe.type, foe.difficulty) == (2, kind, difficulty)
    assert (foe.major_threshold, foe.severe_threshold) == thresholds
    assert (foe.hp_max, foe.stress_max) == hp_stress
    assert (foe.attack_modifier, foe.range, [(die.count, die.sides) for die in foe.damage_dice],
            foe.damage_modifier, foe.damage_type) == attack
    for feature in foe.features:
        assert {entry.status for entry in assess_effects(qualified(ADVERSARY, feature))} <= {
            Status.MODELLED, Status.MOVEMENT,
        }


@pytest.mark.parametrize("hope,stress", [(1, 0), (0, 2)])
def test_dreadhowl_spends_hope_or_forces_stress_without_a_roll(monkeypatch, hope, stress):
    pack = find_adversary("Demonic Hound Pack").spawn()
    pc = _pc(hope_marked=hope)
    state = FightState("Dreadhowl", [pc], [pack], fear=0)
    monkeypatch.setattr("random.shuffle", lambda values: None)

    result = take_adversary_turn(pack, state)

    assert result.attack_roll is None
    assert (pc.hope_marked, pc.stress_marked, pack.stress_marked) == (0, stress, 1)


@pytest.mark.parametrize("dice,stress,vulnerable", [
    ((12, 4), 1, False), ((1, 2), 2, True), ((3, 3), 0, False),
])
def test_straggler_resolves_its_save_without_an_attack(monkeypatch, dice, stress, vulnerable):
    fang = find_adversary("Cult Fang").spawn()
    pc = _pc()
    state = FightState("Straggler", [pc], [fang], fear=0)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    rolls = iter(dice)
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls))

    result = take_adversary_turn(fang, state)
    fang.mark_hp(fang.hp_max, state)

    assert result.attack_roll is None
    assert pc.stress_marked == stress
    assert state.is_vulnerable(pc) == vulnerable


def test_enervating_blast_forces_stress_on_hit(monkeypatch):
    adept = find_adversary("Cult Adept").spawn()
    pc = _pc()
    state = FightState("Blast", [pc], [adept], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else 3)

    result = take_adversary_turn(adept, state)

    assert result.hit
    assert (pc.hp_marked, pc.stress_marked, state.fear) == (2, 1, 0)


@pytest.mark.parametrize("kind", [DamageType.PHYSICAL, DamageType.MAGIC,
                                 frozenset((DamageType.PHYSICAL, DamageType.MAGIC))])
def test_shroud_survives_removal_but_not_its_casters_last_hp(monkeypatch, kind):
    adept = find_adversary("Cult Adept").spawn()
    adept.features = ["Come Back Worse", "Shroud of the Fallen"]
    ally = find_adversary("Demonic Hound Pack").spawn()
    state = FightState("Shroud", [_pc()], [adept, ally], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)

    take_adversary_turn(adept, state)
    assert adept.stress_marked == 1
    state.remove(adept)
    assert ally.take_damage(11, state, damage_type=kind) == 1
    state.summon(adept)
    adept.mark_hp(3, state)
    adept.stress_marked = adept.stress_max
    adept.mark_stress(1, state)  # Overflow marks the last HP and Come Back Worse fires.
    assert (adept.hp_marked, state.fear) == (0, 0)
    assert ally.take_damage(11, state, damage_type=kind) == 2


def test_actual_defeating_marks_can_resolve_both_summons(monkeypatch):
    keeper = find_adversary("Secret-Keeper").spawn()
    pc = _pc(primary_weapon="Broadsword", traits={"agility": 2}, proficiency=2)
    state = FightState("Ritual", [pc], [keeper], fear=0)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: low)
    take_adversary_turn(keeper, state)

    keeper.mark_hp(1, state)
    keeper.mark_hp(1, state)
    keeper.mark_hp(1, state)
    keeper.mark_hp(1, state)
    keeper.mark_hp(1, state)
    rolls = iter((12, 8))
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls) if high == 12 else
                        1 if high == 20 else high)

    _take_pc_spotlight(state)

    assert keeper.is_defeated
    assert {foe.name for foe in state.living_adversaries} == {"Minor Demon", "Demonic Hound Pack"}
    assert (state.gm_turns, state.adversary_activations, state.fear_spent) == (0, 1, 0)
    assert state.spotlight is Side.PCS


def test_summoning_ritual_ticks_on_stress_overflow(monkeypatch):
    keeper = find_adversary("Secret-Keeper").spawn()
    state = FightState("Overflow", [_pc()], [keeper], fear=0)
    monkeypatch.setattr("random.randint", lambda low, high: low)
    take_adversary_turn(keeper, state)
    for _ in range(5):
        keeper.mark_hp(1, state)
    assert [foe.name for foe in state.living_adversaries] == ["Secret-Keeper"]
    keeper.stress_marked = keeper.stress_max

    keeper.mark_stress(2, state)

    assert keeper.hp_marked == 6
    assert [foe.name for foe in state.living_adversaries] == ["Secret-Keeper", "Minor Demon"]


def test_fear_is_fuel_counts_failed_actions_not_saves(monkeypatch):
    adept = find_adversary("Cult Adept").spawn()
    adept.stress_marked = 3
    pc = _pc(primary_weapon="Broadsword", traits={"agility": 0})
    state = FightState("Fear Is Fuel", [pc], [adept], fear=12)
    rolls = iter((1, 2) * 4)
    monkeypatch.setattr("random.randint", lambda low, high: next(rolls))

    pc_reaction_roll(pc, "strength", 20, state)
    assert adept.stress_marked == 3
    for _ in range(3):
        state.spotlight = Side.PCS
        _take_pc_spotlight(state)
    assert adept.stress_marked == 1


def test_seize_halves_only_the_granted_activation_and_refunds_on_ally_spotlights(monkeypatch):
    keeper = find_adversary("Secret-Keeper").spawn()
    ally = find_adversary("Demonic Hound Pack").spawn()
    ally.features = []
    pc = _pc()
    state = FightState("Seize", [pc], [keeper, ally], fear=2)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.random", lambda: 0.1)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    _take_gm_turn(state)

    assert state.adversary_activations == 3
    assert pc.hp_marked == 5  # Half of 18 is Major; full 18 is Severe.
    assert (state.fear_spent, keeper.stress_marked) == (3, 2)


def test_seize_without_allies_keeps_fear_and_makes_the_standard_attack(monkeypatch):
    keeper = find_adversary("Secret-Keeper").spawn()
    pc = _pc()
    state = FightState("Seize alone", [pc], [keeper], fear=2)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)

    result = take_adversary_turn(keeper, state)

    assert result.standard and result.hit
    assert (state.fear, pc.hp_marked) == (2, 3)


def test_group_attack_notifies_our_masters_will_for_each_participant(monkeypatch):
    initiates = [find_adversary("Cult Initiate").spawn() for _ in range(3)]
    keeper = find_adversary("Secret-Keeper").spawn()
    keeper.features = ["Our Master’s Will"]
    pc = _pc()
    state = FightState("Group Attack", [pc], [*initiates, keeper], fear=1)
    monkeypatch.setattr("random.shuffle", lambda choices: None)
    monkeypatch.setattr("random.random", lambda: 0.1)
    monkeypatch.setattr("random.choice", lambda choices: keeper if keeper in choices and
                        state.adversary_activations == 1 else choices[0])
    d20s = iter((12, 1))
    monkeypatch.setattr("random.randint", lambda low, high: next(d20s))

    _take_gm_turn(state)

    assert (state.adversary_activations, state.fear_gained, keeper.stress_marked) == (2, 2, 2)
    assert pc.hp_marked == 2  # Two Initiates combine 5 each into one Major hit.


def test_two_group_attacks_cannot_consume_a_seize_grant(monkeypatch):
    initiates = [find_adversary("Cult Initiate").spawn() for _ in range(4)]
    keeper = find_adversary("Secret-Keeper").spawn()
    keeper.features = ["Seize Your Moment"]
    state = FightState("Group Attack", [_pc(), _pc("Second")], [*initiates, keeper],
                       fear=10, logging=True)
    monkeypatch.setattr("random.shuffle", lambda choices: None)
    monkeypatch.setattr("random.random", lambda: 0.1)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.sample", lambda choices, count: choices[1:1 + count])
    monkeypatch.setattr("random.randint", lambda low, high: low)

    _take_gm_turn(state)

    assert sum("(Group Attack:" in line for line in state.log) == 3
    assert state.adversary_activations == 4  # Two paid Groups, Seize, then the granted Group.


def test_seize_and_voice_halve_their_own_grants_without_stacking(monkeypatch):
    dryad = find_adversary("Young Dryad").spawn()
    dryad.features = ["Voice of the Forest"]
    dryad.mark_hp(1)
    keeper = find_adversary("Secret-Keeper").spawn()
    keeper.features = ["Seize Your Moment"]
    ally = find_adversary("Demonic Hound Pack").spawn()
    ally.features = []
    pc = _pc()
    state = FightState("Two grants", [pc], [dryad, keeper, ally], fear=3)
    monkeypatch.setattr("random.shuffle", lambda choices: None)
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    monkeypatch.setattr("random.sample", lambda choices, count: [ally])
    monkeypatch.setattr("random.randint", lambda low, high: {4: 1, 8: 8, 20: 12}[high])

    _take_gm_turn(state)

    assert (state.adversary_activations, pc.hp_marked) == (4, 4)


@pytest.mark.parametrize("damage,spread", [(5, 0), (6, 1), (12, 2)])
def test_minion_spread_uses_six_damage_and_stays_with_cult_initiates(damage, spread):
    original, *kin = [find_adversary("Cult Initiate").spawn() for _ in range(3)]
    conscript = find_adversary("Conscript").spawn()
    pc = _pc()
    state = FightState("Minion spread", [pc], [original, conscript, *kin])

    original.take_damage(damage, state, source=pc, attack=True, damage_type=DamageType.PHYSICAL)

    assert original.is_defeated
    assert sum(foe.is_defeated for foe in kin) == spread
    assert not conscript.is_defeated


@pytest.mark.parametrize("full_stress", [True, False])
def test_fang_does_not_add_vulnerable_to_a_target_already_vulnerable(monkeypatch, full_stress):
    fang = find_adversary("Cult Fang").spawn()
    pc = _pc(stress_marked=4 if full_stress else 0)
    state = FightState("Vulnerable", [pc], [fang])
    if not full_stress:
        state.apply_condition(pc, Condition(HORRIFIED))
    monkeypatch.setattr("random.shuffle", lambda values: None)
    dice = iter((1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(dice))

    take_adversary_turn(fang, state)

    assert not state.has_condition(pc, VULNERABLE)
    assert pc.stress_marked == (4 if full_stress else 2)


def test_horde_changes_to_its_weaker_damage_at_half_hp(monkeypatch):
    pack = find_adversary("Demonic Hound Pack").spawn()
    pack.features = ["Horde (2d4+1)", "Momentum"]
    pc = _pc()
    state = FightState("Horde", [pc], [pack], fear=0)
    monkeypatch.setattr("random.randint", lambda low, high: 12 if high == 20 else high)
    pack.mark_hp(2, state)
    assert take_adversary_turn(pack, state).damage_roll.total == 18
    pack.mark_hp(1, state)
    assert take_adversary_turn(pack, state).damage_roll.total == 9
    assert state.fear == 2


@pytest.mark.parametrize("hope,escape", [(0, False), (0, True), (1, False)])
def test_shackles_toll_and_free_escape_do_not_remove_another_hold(monkeypatch, hope, escape):
    adept = find_adversary("Cult Adept").spawn()
    adept.features = ["Shadow Shackles"]
    pc = _pc(primary_weapon="Broadsword", traits={"agility": 0, "instinct": 10},
             hope_marked=hope)
    state = FightState("Shackles", [pc], [adept], fear=1)
    state.apply_condition(pc, Condition(RESTRAINED))
    monkeypatch.setattr("random.shuffle", lambda values: None)
    take_adversary_turn(adept, state)
    assert state.fear == 0
    adept.mark_hp(1, state)
    faces = iter(((9, 6) if hope else ()) + ((9, 6) if escape else (1, 2)))
    monkeypatch.setattr("random.randint", lambda low, high: next(faces) if high == 12 else low)

    _take_pc_spotlight(state)

    assert state.has_condition(pc, RESTRAINED)
    assert len(state.conditions_on(pc)) == (1 if escape else 2)
    assert state.pc_actions == hope
    assert pc.hope_marked == hope  # A committed swing spent its Hope before earning one.
    assert state.spotlight is Side.PCS


@pytest.mark.parametrize("initiator_hope,partner_hope,allowed", [
    (3, 1, False), (4, 0, False), (4, 1, True),
])
def test_tag_team_reserves_hope_for_each_shackled_participant(
    monkeypatch, initiator_hope, partner_hope, allowed,
):
    adept = find_adversary("Cult Adept").spawn()
    adept.features = ["Shadow Shackles"]
    initiator, partner, other = [
        _pc(str(i), primary_weapon="Broadsword", traits={"agility": 0}, hope_marked=hope)
        for i, hope in enumerate((initiator_hope, partner_hope, 0))
    ]
    state = FightState("Tag Team", [initiator, partner, other], [adept], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    monkeypatch.setattr("random.sample", lambda candidates, k: candidates[:k])
    monkeypatch.setattr("random.choice", lambda choices: choices[0])
    take_adversary_turn(adept, state)
    other.unconscious = True
    monkeypatch.setattr("random.randint", lambda low, high: low)

    result = try_tag_team(initiator, adept, state, lambda *_: 0)

    assert (result is not None) == allowed
    assert (initiator.hope_marked, partner.hope_marked) == (
        (0, 0) if allowed else (initiator_hope, partner_hope)
    )


def test_premonition_refunds_the_erased_rolls_shackles_toll(monkeypatch):
    adept = find_adversary("Cult Adept").spawn()
    adept.features = ["Shadow Shackles", "Fear Is Fuel"]
    adept.stress_marked = 1
    pc = _pc(primary_weapon="Broadsword", traits={"agility": 0}, hope_marked=1,
             domain_cards_loadout=["Premonition"])
    state = FightState("Premonition", [pc], [adept], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    take_adversary_turn(adept, state)
    faces = iter((1, 2, 12, 8, 1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(faces) if high == 12 else low)

    _take_pc_spotlight(state)

    assert (pc.hope_spent, pc.hope_gained, pc.hope_marked) == (1, 1, 1)
    assert adept.stress_marked == 1
    assert state.fear_gained == 0
    assert not state.can_use_once_per_rest(pc, "Premonition", long=True)


@pytest.mark.parametrize("hope", [1, 2])
def test_telekinesis_cannot_throw_without_hope_for_its_second_roll(monkeypatch, hope):
    adept = find_adversary("Cult Adept").spawn()
    fang = find_adversary("Cult Fang").spawn()
    adept.features = ["Shadow Shackles"]
    pc = _pc(traits={"agility": 0}, spellcast_trait="agility", hope_marked=hope)
    state = FightState("Telekinesis", [pc], [adept, fang], fear=1)
    monkeypatch.setattr("random.shuffle", lambda values: None)
    take_adversary_turn(adept, state)
    faces = iter((12, 8, 1, 2))
    monkeypatch.setattr("random.randint", lambda low, high: next(faces))

    result = telekinesis(pc, fang, state)

    assert result.attack_roll.is_success
    assert pc.hope_spent == hope
    assert pc.hope_marked == 0
