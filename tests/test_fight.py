"""Deterministic tests for the spotlight loop.

Nothing here averages anything. The fights that are run end up decided by
construction - an adversary that can't be hit, a party that can't be missed -
so the assertions hold on every run rather than most of them. Whether the
crit rate or the win rate looks right is validation/'s job.
"""

import json
from pathlib import Path
import random
from types import SimpleNamespace

import pytest

from adversaries.adversary import Adversary
from characters.player_character import PlayerCharacter
from combat.common import FightOutcome, Side
from combat.fight import run_fight
from combat.policy import choose_adversary_target, choose_pc_target
from combat.report import FightResult
from combat.rest import Rest
from combat.session import Session
from combat.state import MAX_FEAR, FightState
from combat.tag_team import try_tag_team
from content.conditions import BEFORE_AN_ACTION_ROLL, ON_A_GM_TURN, WHEN_THEY_ACT, Condition
from dice.damage import DiceGroup
from encounters.encounter import Encounter, Group

EXAMPLE_CHARACTER_PATH = Path(__file__).parent.parent / "characters" / "example_character.json"


def _make_character(**overrides) -> PlayerCharacter:
    defaults = dict(
        name="Test PC",
        level=1,
        character_class="Guardian",
        subclass="Stalwart",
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
        armor_max=3,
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


def _make_adversary(**overrides) -> Adversary:
    defaults = dict(
        name="Test Adversary",
        tier=1,
        difficulty=12,
        major_threshold=8,
        severe_threshold=14,
        hp_max=5,
        stress_max=3,
        attack_modifier=1,
        damage_dice=[DiceGroup(count=1, sides=8)],
        damage_modifier=1,
    )
    defaults.update(overrides)
    return Adversary(**defaults)


def _make_state(party=None, adversaries=None, **overrides) -> FightState:
    return FightState(
        encounter_name="Test Fight",
        party=party if party is not None else [_make_character()],
        adversaries=adversaries if adversaries is not None else [_make_adversary()],
        **overrides,
    )


def _play_one_spell(monkeypatch, cards, faces, *, proficiency=1, **target_stats):
    caster = _make_character(
        primary_weapon=None, spellcast_trait="agility", hope_marked=1,
        proficiency=proficiency, domain_cards_loadout=cards,
    )
    target = _make_adversary(**target_stats)
    encounter = SimpleNamespace(
        name="Unarmed caster", spawn=lambda: ([caster], [target]),
        starting_spotlight=Side.PCS, starting_fear=0, rest=Rest.LONG,
        session=Session.FRESH,
    )
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)
    faces = iter(faces)

    def die(low, high):
        face = next(faces)
        assert low <= face <= high
        return face

    monkeypatch.setattr(random, "randint", die)
    run_fight(encounter)
    return caster, target


@pytest.mark.parametrize("reckless", [False, True])
def test_reckless_turns_an_unarmed_spell_attack_miss_into_a_hit(monkeypatch, reckless):
    cards = ["Bolt Beacon", "Reckless"] if reckless else ["Bolt Beacon"]
    faces = [8, 4, 3, 5] if reckless else [8, 4]
    caster, target = _play_one_spell(
        monkeypatch, cards, faces, difficulty=13,
    )

    expected = int(reckless)
    assert caster.stress_marked == expected
    assert target.hp_marked == expected


def test_spell_damage_rerolls_before_maximizing_a_die(monkeypatch):
    caster, target = _play_one_spell(
        monkeypatch, ["Bolt Beacon", "Not Good Enough", "Versatile Fighter"],
        [10, 4, 1, 4, 7], proficiency=2,
        major_threshold=10, severe_threshold=16,
    )

    assert caster.stress_marked == 1
    assert target.hp_marked == 3


def _play_tag_team(monkeypatch, initiator, partner, targets, faces, *, session=Session.FRESH):
    monkeypatch.setattr(random, "choice", lambda options: options[0])
    monkeypatch.setattr(random, "shuffle", lambda options: options.reverse())
    bounds = []
    faces = iter(faces)

    def die(low, high):
        bounds.append(high)
        face = next(faces, low)
        assert low <= face <= high
        return face

    monkeypatch.setattr(random, "randint", die)
    encounter = SimpleNamespace(
        name="Tag Team", spawn=lambda: ([initiator, partner], targets),
        starting_spotlight=Side.PCS, starting_fear=0, rest=Rest.LONG, session=session,
    )
    return run_fight(encounter, logging=True), bounds


def test_tag_team_hits_once_and_both_participants_gain_hope(monkeypatch):
    initiator = _make_character(name="Leader", hope_marked=3)
    partner = _make_character(name="Partner", hope_marked=0)
    target = _make_adversary(hp_max=3, major_threshold=12, severe_threshold=15)
    observed = []
    monkeypatch.setattr("combat.fight.apply_on_party_attack_roll", lambda *args: observed.append(args))
    fight, _ = _play_tag_team(monkeypatch, initiator, partner, [target], [10, 4, 9, 4, 8, 8])

    assert fight.pc_actions == 1
    assert target.hp_marked == 3
    assert initiator.hope_marked == 1
    assert partner.hope_marked == 1
    assert len(observed) == 1


def test_body_basher_in_a_mixed_weapon_tag_team_uses_each_participants_weapon(monkeypatch):
    leader = _make_character(hope_marked=3, domain_cards_loadout=["Body Basher"])
    archer = _make_character(primary_weapon="Shortbow", domain_cards_loadout=["Body Basher"])
    target = _make_adversary(hp_max=3, major_threshold=13, severe_threshold=15)
    state = _make_state([leader, archer], [target])

    # 5 + 5 dice, the Shortbow's +3, and the leader's +2 from Body Basher.
    faces = iter([10, 4, 9, 4, 5, 5])
    monkeypatch.setattr(random, "randint", lambda low, high: next(faces))
    result = try_tag_team(leader, target, state, lambda *_: 0)
    assert result.damage_roll.total == 15
    assert target.hp_marked == 3


def test_tag_team_does_not_project_body_basher_on_a_bow_when_choosing_an_action(monkeypatch):
    leader = _make_character(hope_marked=3, domain_cards_loadout=["Body Basher"])
    archer = _make_character(
        primary_weapon="Shortbow", spellcast_trait="agility", hope_marked=1,
        domain_cards_loadout=["Body Basher", "Bolt Beacon"],
    )
    target = _make_adversary()
    state = _make_state([leader, archer], [target])
    faces = iter([10, 4, 9, 4, 5, 5])
    monkeypatch.setattr(random, "randint", lambda low, high: next(faces))

    result = try_tag_team(leader, target, state, lambda *_: 0)

    assert [(pc.name, roll.is_spellcast) for pc, roll in result.tag_team_rolls] == [
        (leader.name, False), (archer.name, True),
    ]


def test_tag_team_credits_combined_magic_damage_to_the_initiator(monkeypatch):
    initiator = _make_character(hope_marked=3, domain_cards_loadout=["Jump Scare"])
    partner = _make_character(
        primary_weapon="Greatstaff", hope_marked=0, domain_cards_loadout=["Jump Scare"],
    )
    target = _make_adversary(hp_max=5)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)

    _play_tag_team(monkeypatch, initiator, partner, [target], [10, 4, 9, 4, 3, 3])

    assert 0 < target.hp_marked < target.hp_max
    assert initiator.stress_marked == 1
    assert partner.stress_marked == 0


@pytest.mark.parametrize(
    "faces,hope,fear,stress",
    [([4, 8, 7, 1], 0, 2, 1), ([5, 8, 8, 3], 1, 0, 1), ([2, 2, 10, 5], 1, 0, 0)],
)
def test_tag_team_shares_success_outcome_and_critical_benefits(monkeypatch, faces, hope, fear, stress):
    leader = _make_character(hope_marked=3, stress_marked=1)
    partner = _make_character(hope_marked=0, stress_marked=1)
    target = _make_adversary(difficulty=12, hp_max=3, major_threshold=12, severe_threshold=15)
    fight, _ = _play_tag_team(monkeypatch, leader, partner, [target], faces + [8, 8])

    assert fight.pc_actions == 1
    assert leader.hope_spent == 3
    assert leader.hope_marked == partner.hope_marked == hope
    assert fight.fear_gained == fear
    assert leader.stress_marked == partner.stress_marked == stress


def test_tag_team_chooses_an_affordable_damaging_spell_and_keeps_its_rider(monkeypatch):
    leader = _make_character(
        hope_marked=3, stress_marked=4, spellcast_trait="strength",
        domain_cards_loadout=["Corrosive Projectile", "Bolt Beacon"],
    )
    partner = _make_character(hope_marked=0)
    target = _make_adversary(difficulty=12, hp_max=5, severe_threshold=15)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)
    fight, dice = _play_tag_team(monkeypatch, leader, partner, [target], [10, 4, 9, 4, 6, 8])

    assert dice == [12, 12, 12, 12, 6, 8]
    assert target.hp_marked == 3
    assert target.difficulty == 12  # The optional Stress cost would fill the track.
    assert leader.hope_spent == 3
    assert leader.stress_marked == 4
    assert any("corrosive projectile" in event for event in fight.log)


@pytest.mark.parametrize("hope,spell_used", [(3, False), (4, True)])
def test_tag_team_pays_for_offensive_spells_only_after_reserving_initiation(monkeypatch, hope, spell_used):
    leader = _make_character(
        hope_marked=hope, spellcast_trait="agility", domain_cards_loadout=["Bolt Beacon"],
    )
    partner = _make_character(hope_marked=0)
    target = _make_adversary(difficulty=6, hp_max=5)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)
    fight, _ = _play_tag_team(monkeypatch, leader, partner, [target], [10, 4, 9, 4, 6, 8])

    assert leader.hope_spent == 3 + int(spell_used)
    assert any("lights Test Adversary up" in event for event in fight.log) == spell_used


@pytest.mark.parametrize(
    "features,marked", [([], 3), (["Arcane Form"], 3), (["Arcane Form", "Only Bones"], 2)],
)
def test_tag_team_spells_ignore_defenses_when_choosing_and_apply_mixed_damage_once(
    monkeypatch, features, marked,
):
    leader = _make_character(
        hope_marked=3, spellcast_trait="strength", domain_cards_loadout=["Book of Ava"],
    )
    partner = _make_character(hope_marked=0)
    target = _make_adversary(hp_max=5, major_threshold=8, severe_threshold=15, features=features)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)
    fight, dice = _play_tag_team(monkeypatch, leader, partner, [target], [10, 4, 9, 4, 6, 8])

    assert dice == [12, 12, 12, 12, 10, 8]
    assert target.hp_marked == marked
    assert any("casts Power Push" in event for event in fight.log)


def test_tag_team_area_spell_keeps_its_secondary_hits_and_riders(monkeypatch):
    leader = _make_character(
        hope_marked=3, spellcast_trait="strength", domain_cards_loadout=["Book of Tyfar"],
    )
    partner = _make_character(hope_marked=0)
    main = _make_adversary(name="Main", hp_max=5, major_threshold=8, severe_threshold=15)
    extra = _make_adversary(name="Extra", hp_max=5, major_threshold=8, severe_threshold=15)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)
    monkeypatch.setattr(random, "random", lambda: 0.1)
    _, bounds = _play_tag_team(monkeypatch, leader, partner, [main, extra], [10, 4, 9, 4, 4, 4, 8])

    assert bounds == [12, 12, 12, 12, 6, 6, 8]
    assert (main.hp_marked, extra.hp_marked) == (3, 2)
    assert main.stress_marked == extra.stress_marked == 1


def test_tag_team_partners_can_take_the_next_spotlight_and_initiate_reciprocally(monkeypatch):
    leader = _make_character(name="Leader", hope_marked=6)
    partner = _make_character(name="Partner", hope_marked=6)
    target = _make_adversary(hp_max=10, major_threshold=15, severe_threshold=20)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 3)
    fight, _ = _play_tag_team(
        monkeypatch, leader, partner, [target],
        [10, 4, 9, 4, 2, 2, 10, 4, 9, 4, 2, 2, 10, 4, 2],
    )

    assert [event for event in fight.log if "initiate a Tag Team Roll" in event] == [
        "Leader and Partner initiate a Tag Team Roll against Test Adversary",
        "Partner and Leader initiate a Tag Team Roll against Test Adversary",
    ]
    assert leader.hope_spent == partner.hope_spent == 3


def test_tag_team_checks_costs_again_after_the_partners_before_roll_condition(monkeypatch):
    leader = _make_character(hope_marked=3)
    partner = _make_character(
        hope_marked=0, stress_marked=4, spellcast_trait="strength",
        domain_cards_loadout=["Chain Lightning"],
    )
    target = _make_adversary(hp_max=3, major_threshold=12, severe_threshold=15)

    def exhaust(pc, fight, moment):
        if moment == BEFORE_AN_ACTION_ROLL:
            pc.mark_stress(1, fight)

    def setup(pc, fight):
        if pc is partner:
            fight.apply_condition(pc, Condition("Exhausted", effect=exhaust))

    monkeypatch.setattr("combat.fight.apply_fight_start", setup)
    fight, bounds = _play_tag_team(monkeypatch, leader, partner, [target], [10, 4, 9, 4, 8, 8])

    assert fight.pc_actions == 1
    assert leader.hope_spent == 3
    assert partner.stress_marked == 5
    assert bounds == [12, 12, 12, 12, 8, 8]


def test_continued_session_keeps_tactician_off_ordinary_rolls(monkeypatch):
    leader = _make_character(hope_marked=3, domain_cards_loadout=["Tactician"])
    partner = _make_character(hope_marked=0)
    target = _make_adversary(hp_max=1)
    fight, bounds = _play_tag_team(
        monkeypatch, leader, partner, [target], [10, 4, 8], session=Session.CONTINUED,
    )

    assert bounds == [12, 12, 8]
    assert leader.hope_spent == 0
    assert not any("initiate a Tag Team Roll" in event for event in fight.log)


@pytest.mark.parametrize("stress,dice,remaining", [(2, [20, 12, 12, 12], 2), (6, [20, 12, 12, 12], 5)])
def test_tactician_does_not_claim_signature_move_unless_it_can_remove_vulnerable(
    monkeypatch, stress, dice, remaining,
):
    leader = _make_character(
        hope_marked=3, stress_marked=stress, community="Orderborne",
        domain_cards_loadout=["Tactician", "Signature Move"],
    )
    partner = _make_character(hope_marked=0)
    target = _make_adversary(hp_max=3, major_threshold=12, severe_threshold=15)
    fight, bounds = _play_tag_team(monkeypatch, leader, partner, [target], [8, 4, 11, 3, 8, 8])

    assert bounds[:4] == dice
    assert leader.stress_marked == remaining
    assert partner.stress_marked == 0
    assert any("performs their signature move" in event for event in fight.log) == (stress == 6)
    assert not any("is Dedicated" in event for event in fight.log)


@pytest.mark.parametrize("both", [False, True])
def test_tactician_changes_the_partners_own_hope_die(monkeypatch, both):
    leader = _make_character(hope_marked=3, domain_cards_loadout=["Tactician"] if both else [])
    partner = _make_character(hope_marked=0, domain_cards_loadout=["Tactician"])
    target = _make_adversary(hp_max=3, major_threshold=12, severe_threshold=15)
    _, bounds = _play_tag_team(monkeypatch, leader, partner, [target], [10, 4, 15, 3, 8, 8])
    assert bounds[:4] == [20 if both else 12, 12, 20, 12]


def test_signature_move_used_on_a_failed_tag_team_does_not_clear_stress(monkeypatch):
    leader = _make_character(
        hope_marked=3, stress_marked=6,
        domain_cards_loadout=["Tactician", "Signature Move"],
    )
    partner = _make_character(hope_marked=0)
    target = _make_adversary(hp_max=5)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 1)
    fight, _ = _play_tag_team(monkeypatch, leader, partner, [target], [1, 2, 4, 1])

    assert leader.stress_marked == 6
    assert target.hp_marked == 0
    assert any("performs their signature move" in event for event in fight.log)


@pytest.mark.parametrize("reason", ["already spent", "independent Vulnerable"])
def test_tactician_is_the_fallback_if_signature_move_cannot_remove_vulnerable(monkeypatch, reason):
    leader = _make_character(
        hope_marked=3, stress_marked=6,
        domain_cards_loadout=["Tactician", "Signature Move"],
    )
    partner = _make_character(hope_marked=0)
    target = _make_adversary(hp_max=3, major_threshold=12, severe_threshold=15)

    def setup(pc, fight):
        if pc is leader:
            if reason == "already spent":
                fight.use_once_per_rest(pc, "Signature Move")
            else:
                fight.apply_condition(pc, Condition("Vulnerable"))

    monkeypatch.setattr("combat.fight.apply_fight_start", setup)
    fight, bounds = _play_tag_team(monkeypatch, leader, partner, [target], [10, 4, 9, 4, 8, 8])

    assert bounds[:4] == [20, 12, 12, 12]
    assert leader.stress_marked == 6
    assert not any("performs their signature move" in event for event in fight.log)


def test_saved_signature_move_works_on_the_later_ordinary_roll(monkeypatch):
    leader = _make_character(
        name="Leader", hope_marked=3, stress_marked=2,
        domain_cards_loadout=["Tactician", "Signature Move"],
    )
    partner = _make_character(name="Partner", hope_marked=0)
    target = _make_adversary(hp_max=10, major_threshold=15, severe_threshold=20)
    monkeypatch.setattr("combat.fight.MAX_PC_ACTIONS", 3)
    fight, bounds = _play_tag_team(
        monkeypatch, leader, partner, [target],
        [10, 4, 9, 4, 2, 2, 10, 4, 2, 10, 4, 2],
    )

    assert bounds == [20, 12, 12, 12, 8, 8, 12, 12, 8, 20, 12, 8]
    assert leader.stress_marked == 1
    assert sum("performs their signature move" in event for event in fight.log) == 1


# --- Fear pool ---------------------------------------------------------------


def test_fear_stops_at_the_cap():
    state = _make_state(fear=MAX_FEAR - 1)
    assert state.gain_fear() == 1
    assert state.fear == MAX_FEAR
    assert state.fear_gained == 1
    assert state.gain_fear() == 0
    assert state.fear == MAX_FEAR
    assert state.fear_gained == 1


def test_fear_can_only_be_spent_if_it_is_there():
    state = _make_state(fear=1)
    assert state.spend_fear(1) is True
    assert state.spend_fear(1) is False
    assert state.fear == 0
    assert state.fear_spent == 1


def test_activation_cap_is_party_size_plus_one():
    state = _make_state(party=[_make_character(), _make_character()])
    assert state.max_activations_per_gm_turn == 3


# --- Conditions --------------------------------------------------------------


@pytest.mark.parametrize(
    "expiry_kwargs", [{}, {"narrate": True}], ids=["default", "narrated"]
)
def test_condition_expiry_runs_callbacks_before_optional_notes(expiry_kwargs):
    state = _make_state(logging=True)
    holder = state.party[0]

    def temporary(name):
        def ends(holder, fight, moment):
            if moment != WHEN_THEY_ACT:
                return False
            fight.note(f"Checked {name}")
            return True

        def on_end(holder, fight):
            fight.note(f"Cleared {name}")

        return Condition(name, end=ends, on_end=on_end)

    state.apply_condition(holder, temporary("Vulnerable"))
    state.apply_condition(holder, temporary("Restrained"))
    state.apply_condition(holder, Condition("Hidden"))

    assert state.expire_conditions(holder, ON_A_GM_TURN, **expiry_kwargs) == []
    assert state.expire_conditions(holder, WHEN_THEY_ACT, **expiry_kwargs) == [
        "Vulnerable",
        "Restrained",
    ]
    assert state.expire_conditions(holder, WHEN_THEY_ACT, **expiry_kwargs) == []
    assert [condition.name for condition in state.conditions_on(holder)] == ["Hidden"]

    expected = [
        "Checked Vulnerable",
        "Cleared Vulnerable",
        "Checked Restrained",
        "Cleared Restrained",
    ]
    if expiry_kwargs.get("narrate", False):
        expected += ["Test PC is no longer Vulnerable", "Test PC is no longer Restrained"]
    assert state.log == expected


# --- Targeting ---------------------------------------------------------------


def test_adversary_hits_back_at_whoever_hit_it():
    attacker, bystander = _make_character(name="Attacker"), _make_character(name="Bystander")
    adversary = _make_adversary()
    state = _make_state(party=[bystander, attacker], adversaries=[adversary])
    state.last_attacker_of[id(adversary)] = attacker

    assert choose_adversary_target(adversary, state) is attacker


def test_adversary_falls_back_to_the_last_pc_to_attack_anything():
    recent, other = _make_character(name="Recent"), _make_character(name="Other")
    adversary = _make_adversary()
    state = _make_state(party=[other, recent], adversaries=[adversary])
    state.last_pc_to_attack = recent

    assert choose_adversary_target(adversary, state) is recent


def test_an_unconscious_pc_is_never_targeted():
    downed, standing = _make_character(name="Downed"), _make_character(name="Standing")
    downed.unconscious = True
    adversary = _make_adversary()
    state = _make_state(party=[downed, standing], adversaries=[adversary])
    state.last_attacker_of[id(adversary)] = downed
    state.last_pc_to_attack = downed

    assert choose_adversary_target(adversary, state) is standing


def test_no_target_when_the_whole_party_is_down():
    downed = _make_character()
    downed.unconscious = True
    state = _make_state(party=[downed])

    assert choose_adversary_target(state.adversaries[0], state) is None


def test_the_party_focuses_on_most_marked_hp_not_least_unmarked_hp():
    frail = _make_adversary(name="Frail", hp_max=3)
    sturdy = _make_adversary(name="Sturdy", hp_max=8)
    frail.mark_hp(2)
    sturdy.mark_hp(3)
    state = _make_state(adversaries=[frail, sturdy])

    assert choose_pc_target(state) is sturdy


def test_the_party_breaks_marked_hp_ties_in_list_order():
    sturdy = _make_adversary(name="Sturdy", hp_max=8)
    frail = _make_adversary(name="Frail", hp_max=3)
    sturdy.mark_hp(2)
    frail.mark_hp(2)

    assert choose_pc_target(_make_state(adversaries=[sturdy, frail])) is sturdy
    assert choose_pc_target(_make_state(adversaries=[frail, sturdy])) is frail


def test_defeated_adversaries_are_not_targeted():
    defeated, alive = _make_adversary(name="Defeated"), _make_adversary(name="Alive")
    defeated.mark_hp(defeated.hp_max)
    state = _make_state(adversaries=[defeated, alive])

    assert choose_pc_target(state) is alive


# --- Fight outcomes ----------------------------------------------------------


def _one_on_one(adversary_overrides: dict | None = None, **encounter_overrides) -> Encounter:
    return Encounter(
        name="Test Fight",
        party=[EXAMPLE_CHARACTER_PATH],
        groups=[Group("Jagged Knife Bandit", count=1, **(adversary_overrides or {}))],
        **encounter_overrides,
    )


# Rigging a fight takes a little care, because both crit rules cut through the
# obvious levers: a duality critical succeeds whatever the Difficulty, and a
# natural 20 hits whatever the Evasion. So a side is made harmless by taking
# away its damage, and unkillable by giving it more HP than the action cap
# could ever chew through - not by setting a number nobody can roll against.
HARMLESS = {"damage_dice": [], "damage_modifier": 0}
UNKILLABLE = {"hp_max": 1000}
FRAGILE = {"difficulty": 0, "hp_max": 1}


@pytest.mark.parametrize("rest", list(Rest))
@pytest.mark.parametrize("spotlight", list(Side))
def test_natural_familiar_holders_start_each_fight_with_their_own_familiar(
    tmp_path, rest, spotlight
):
    baseline = json.loads(EXAMPLE_CHARACTER_PATH.read_text())
    paths = []
    for name, hope, in_loadout in [
        ("Rowan", 0, True),
        ("Ash", 3, True),
        ("Hazel", 0, False),
    ]:
        path = tmp_path / f"{name}.json"
        card = ["Natural Familiar"]
        path.write_text(
            json.dumps({
                **baseline,
                "name": name,
                "hope": {"max": 6, "marked": hope},
                "domain_cards": {
                    "loadout": card if in_loadout else [],
                    "vault": [] if in_loadout else card,
                },
            })
        )
        paths.append(path)
    encounter = Encounter(
        name="Familiar setup",
        party=paths,
        groups=[Group("Jagged Knife Bandit", count=1, **FRAGILE, **HARMLESS)],
        rest=rest,
        starting_spotlight=spotlight,
        session=Session.CONTINUED,
    )

    for _ in range(2):
        result = run_fight(encounter, logging=True)

        opening = next(
            i for i, line in enumerate(result.log) if "hold the spotlight" in line
        )
        assert sorted(
            line for line in result.log[:opening] if "with a familiar" in line
        ) == [
            "Ash starts with a familiar",
            "Rowan starts with a familiar",
        ]
        assert result.pc_actions == 1
        assert result.adversary_activations == (1 if spotlight is Side.GM else 0)
        assert len(result.party) == 3
        assert [pc.hope_spent for pc in result.party] == [0, 0, 0]
        assert [pc.hope_marked - pc.hope_gained for pc in result.party] == [0, 3, 0]


def test_party_wins_against_a_fragile_adversary():
    """Difficulty 0, 1 HP: the first PC swing lands and finishes it."""
    result = run_fight(_one_on_one({**FRAGILE, **HARMLESS}))

    assert result.outcome is FightOutcome.PARTY_VICTORY
    assert result.party_won is True
    assert result.surviving_adversaries == 0
    assert result.surviving_pcs == 1
    assert result.pc_actions == 1


def test_party_loses_to_an_adversary_that_never_misses_and_cannot_be_killed():
    result = run_fight(
        _one_on_one(
            {
                **UNKILLABLE,
                "difficulty": 100,
                "attack_modifier": 100,
                "damage_dice": [DiceGroup(count=1, sides=1)],
                "damage_modifier": 100,
            }
        )
    )

    assert result.outcome is FightOutcome.PARTY_DEFEAT
    assert result.surviving_pcs == 0
    assert result.unconscious_pcs == 1


def test_a_fight_neither_side_can_finish_is_reported_not_hung():
    """Neither side can land a finishing blow, so the loop gives up and says so."""
    result = run_fight(_one_on_one({**UNKILLABLE, **HARMLESS, "difficulty": 100}))

    assert result.outcome is FightOutcome.UNRESOLVED
    assert result.surviving_pcs == 1
    assert result.surviving_adversaries == 1


def test_a_lone_adversary_acts_once_per_gm_turn():
    """With nothing else to spotlight there's nothing for Fear to buy."""
    result = run_fight(_one_on_one({**UNKILLABLE, **HARMLESS, "difficulty": 100}))

    assert result.adversary_activations == result.gm_turns
    # Every GM turn is handed over by a PC action, so it can't outnumber them.
    assert result.gm_turns <= result.pc_actions


def test_the_gm_buys_extra_activations_with_fear_up_to_the_cap():
    """Three adversaries, one PC: the GM can spotlight two per turn, not three."""
    encounter = Encounter(
        name="Outnumbered",
        party=[EXAMPLE_CHARACTER_PATH],
        groups=[
            Group("Jagged Knife Bandit", count=3, **{**UNKILLABLE, **HARMLESS, "difficulty": 100})
        ],
        starting_fear=5,
        starting_spotlight=Side.GM,
    )
    result = run_fight(encounter)

    assert result.fear_spent >= 1  # the opening turn bought a second activation
    assert result.adversary_activations <= 2 * result.gm_turns  # party size + 1


def test_the_gm_can_start_with_fear_and_the_spotlight():
    encounter = _one_on_one({**FRAGILE, **HARMLESS}, starting_fear=5, starting_spotlight=Side.GM)
    result = run_fight(encounter)

    # The GM opened, so an adversary acted before any PC did.
    assert result.gm_turns >= 1
    assert result.outcome is FightOutcome.PARTY_VICTORY


def test_the_same_seed_replays_the_same_fight():
    import random

    encounter = Encounter(
        name="Roadside", party=[EXAMPLE_CHARACTER_PATH], groups=[Group("Jagged Knife Bandit", count=2)]
    )

    random.seed(11)
    first = run_fight(encounter)
    random.seed(11)
    second = run_fight(encounter)

    assert first.outcome is second.outcome
    assert first.pc_actions == second.pc_actions
    assert first.adversary_activations == second.adversary_activations
    assert first.fear_gained == second.fear_gained


def test_a_fresh_fight_does_not_inherit_the_last_one():
    import random

    encounter = _one_on_one({**FRAGILE, **HARMLESS})

    random.seed(3)
    first = run_fight(encounter)
    random.seed(3)
    second = run_fight(encounter)

    assert first.party[0] is not second.party[0]
    assert first.adversaries[0] is not second.adversaries[0]
    assert first.pc_actions == second.pc_actions


def test_logging_is_off_unless_asked_for():
    encounter = _one_on_one({**FRAGILE, **HARMLESS})

    assert run_fight(encounter).log == []
    assert run_fight(encounter, logging=True).log != []


# --- Report ------------------------------------------------------------------


def _make_result(**overrides) -> FightResult:
    defaults = dict(
        encounter_name="Test Fight",
        outcome=FightOutcome.PARTY_VICTORY,
        party=[_make_character(), _make_character()],
        adversaries=[_make_adversary()],
        pc_actions=8,
        adversary_activations=6,
        gm_turns=4,
        fear_gained=5,
        fear_spent=2,
        fear_remaining=3,
        unconscious_pcs=0,
        scars_gained=0,
    )
    defaults.update(overrides)
    return FightResult(**defaults)


def test_round_metrics_are_per_party_member():
    result = _make_result(pc_actions=8, adversary_activations=6)

    assert result.party_size == 2
    assert result.pc_rounds == 4.0
    assert result.gm_rounds == 3.0


def test_round_metrics_survive_an_empty_party():
    """A party of nobody is a broken encounter, not a divide-by-zero."""
    result = _make_result(party=[])

    assert result.pc_rounds == 0.0
    assert result.gm_rounds == 0.0


def test_party_hp_unmarked_totals_the_party():
    hurt = _make_character(hp_max=7)
    hurt.mark_hp(4)
    result = _make_result(party=[hurt, _make_character(hp_max=7)])

    assert result.party_hp_unmarked == 10


# --- Item registry -----------------------------------------------------------


def test_gear_is_found_by_the_name_a_character_sheet_uses():
    from items.registry import find_armor, find_consumable, find_weapon

    assert find_weapon("Broadsword").name == "Broadsword"
    assert find_armor("Gambeson Armor").name == "Gambeson Armor"
    assert find_consumable("Minor Healing Potion").__name__ == "minor_healing_potion"


def test_an_unimplemented_weapon_fails_loudly_with_a_suggestion():
    """A PC whose weapon doesn't resolve can't attack, so this raises."""
    from items.registry import find_weapon

    with pytest.raises(KeyError, match="Broadsword"):
        find_weapon("Broadswrod")


def test_an_uncatalogued_armor_is_a_miss_rather_than_an_error():
    """A sheet carries its Armor Score and thresholds resolved, so unknown armor
    costs a fight nothing - the PC surfaces it in coverage instead."""
    from items.registry import find_armor

    assert find_armor("Nobody's Breastplate") is None


def test_the_gear_catalogues_all_load():
    from items.registry import load_errors

    assert load_errors() == {}
