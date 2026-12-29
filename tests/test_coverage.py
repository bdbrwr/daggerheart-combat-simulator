"""Tests for the content registry's states and the coverage report.

The point of all of this is one distinction: content assessed as having no
combat effect must never look like content nobody has written yet. So most of
these check that the two stay apart, in the registry and in the printed block.

Declarations are made against throwaway names rather than real cards, so these
don't break every time a card is implemented. The real content is checked only
where the test is about the real content - and **an example of *unimplemented*
must always be a made-up name**, since any real one stops being an example the
moment somebody ports it.
"""

import json
from pathlib import Path

import pytest

from adversaries.registry import all_adversaries, find_adversary
from characters.player_character import PlayerCharacter
from content.registry import (
    Status,
    assess,
    assess_all,
    assess_effects,
    guard,
    no_combat_effect,
    severity_response,
)
from items.registry import all_armor, all_weapons
from simulation.coverage import CoverageDetail, format_coverage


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


def test_coverage_reports_effective_primary_weapon_and_armor_features(tmp_path):
    example = Path(__file__).parent.parent / "characters" / "example_character.json"
    sheet = json.loads(example.read_text())
    sheet["equipment"] = {
        "primary_weapon": {"name": "Broadsword", "overrides": {"features": ["Test Glow"]}},
        "secondary_weapon": {"name": "Broadsword", "overrides": {"features": ["Test Echo"]}},
        "armor": {"name": "Gambeson Armor", "overrides": {"features": ["Test Gleam"]}},
    }
    sheet["domain_cards"]["loadout"] = ["Versatile Fighter"]
    path = tmp_path / "overridden.json"
    path.write_text(json.dumps(sheet))
    report = format_coverage([PlayerCharacter.from_json(path)], detail=CoverageDetail.FULL)

    missing = next(line for line in report.splitlines() if line.lstrip().startswith("unknown title"))
    assert "weapon:Test Glow" in missing
    assert "armor:Test Gleam" in missing
    assert "weapon:Test Echo" in report
    assert "Flexible" not in report
    assert "different character trait" not in report

    sheet["equipment"]["primary_weapon"]["overrides"]["features"] = []
    sheet["equipment"]["armor"]["overrides"]["features"] = []
    path.write_text(json.dumps(sheet))
    cleared = format_coverage([PlayerCharacter.from_json(path)], detail=CoverageDetail.FULL)

    for feature in ("Test Glow", "Test Gleam", "Reliable", "Flexible"):
        assert feature not in cleared


# --- The states --------------------------------------------------------------


def test_unknown_title_has_no_coverage_status():
    assessment = assess("A Card Nobody Has Written")

    assert assessment.status is None
    assert assessment.is_complete is False


def test_an_implemented_card_is_modelled():
    assert assess("Get Back Up").status is Status.MODELLED


def test_a_dismissed_card_is_not_the_same_as_a_missing_one():
    """The whole reason this module exists.

    The missing half is a throwaway name, per this module's own rule: it used to
    be Rune Ward, and broke the day Rune Ward was implemented. A real card can
    only ever illustrate "unimplemented" until somebody implements it.
    """
    dismissed = assess("Floating Eye")
    missing = assess("A Card Nobody Has Written")

    assert dismissed.status is Status.NO_COMBAT_EFFECT
    assert missing.status is None
    assert dismissed.reason  # says why
    assert not missing.reason


def test_a_dismissal_records_where_it_was_declared():
    assert assess("Bare Bones").source == "domain_cards.valor"


def test_declared_gaps_make_a_card_partly_modelled():
    shield = assess("I Am Your Shield")

    assert shield.status is Status.MODELLED
    assert shield.is_partial is True
    assert shield.is_complete is False
    assert len(shield.unmodelled) == 1
    assert "Within Very Close range" in shield.unmodelled[0]


def test_a_card_with_no_gaps_is_complete():
    assert assess("Get Back Up").is_complete is True


def test_assess_all_keeps_the_order_it_was_given():
    names = ["Get Back Up", "Nothing At All", "Bare Bones"]

    assert [a.name for a in assess_all(names)] == names


# --- Declaring ---------------------------------------------------------------


def test_the_same_name_cannot_be_both_modelled_and_dismissed():
    @severity_response("Contradictory Card")
    def _card(character, amount, hp_to_mark, fight=None):
        return hp_to_mark

    with pytest.raises(ValueError, match="can only"):
        no_combat_effect("Contradictory Card", "it cannot be both")


def test_two_hooks_on_one_name_merge_their_gaps():
    """Content can do more than one thing; that isn't a name collision."""

    @severity_response("Two Hook Card", unmodelled=["softening gap"])
    def _softens(character, amount, hp_to_mark, fight=None):
        return hp_to_mark

    @guard("Two Hook Card", unmodelled=["guarding gap"])
    def _guards_too(shielder, ally):
        return False

    assert assess("Two Hook Card").unmodelled == ("softening gap", "guarding gap")


def test_hook_returns_the_callback_and_assesses_its_module_at_registration():
    def softens(holder, amount, hp_to_mark, fight, damage_type):
        return hp_to_mark

    softens.__module__ = "example.card_definitions"
    name = "Card With Deferred Gaps"
    gaps = iter(["softening gap", "another gap"])
    register = severity_response(name, unmodelled=gaps)

    assert assess(name).status is None
    assert next(gaps) == "softening gap"
    assert register(softens) is softens

    assessment = assess(name)
    assert assessment.status is Status.MODELLED
    assert assessment.source == "example.card_definitions"
    assert assessment.unmodelled == ("another gap",)
    assert list(gaps) == []


def test_two_different_functions_cannot_claim_one_name():
    @severity_response("Contested Card")
    def _first(character, amount, hp_to_mark, fight=None):
        return hp_to_mark

    before = assess("Contested Card")
    gaps = iter(["a gap from the second callback"])
    with pytest.raises(ValueError, match="Names have to be unique"):

        @severity_response("contested card", unmodelled=gaps)
        def _second(character, amount, hp_to_mark, fight=None):
            return hp_to_mark

    assert list(gaps) == ["a gap from the second callback"]
    assert assess("Contested Card") == before


# --- The report --------------------------------------------------------------


def test_full_coverage_identifies_permanent_equipment_bonus_as_character_sheet():
    character = _make_character(evasion=10)

    block = format_coverage([character], detail=CoverageDetail.FULL)

    assert any(
        "Character Sheet" in line and "Flexible" in line for line in block.splitlines()
    )
    assert character.evasion == 10


def test_coverage_counts_between_fight_setup_as_modelled():
    pc = _make_character(domain_cards_loadout=["Natural Familiar", "A Soldier's Bond"])

    block = format_coverage([pc], detail=CoverageDetail.FULL)

    assert "Summon before combat (out of combat)" in " ".join(block.split())
    assert "A Soldier's Bond" not in block
    assert "unknown title" not in block


def test_full_coverage_lists_only_permanent_effects_that_survive_vaulting():
    pc = _make_character(domain_cards_vault=["Vitality", "Untouchable", "Get Back Up"])

    block = format_coverage([pc], detail=CoverageDetail.FULL)

    assert "Vitality (Character Sheet)" in block
    assert "Untouchable" not in block
    assert "Get Back Up" not in block


def test_unknown_secondary_weapon_is_diagnosed_without_preventing_the_report():
    pc = _make_character(secondary_weapon="Uncatalogued Secondary")

    assert any(
        line.strip().startswith("unknown title") and "Uncatalogued Secondary" in line
        for line in format_coverage([pc]).splitlines()
    )


def test_ranger_report_names_both_modelled_class_features():
    pc = _make_character(character_class="Ranger")

    block = format_coverage([pc], detail=CoverageDetail.FULL)

    assert "modelled        Ranger / Hold Them Off" in block
    assert "modelled        Ranger / Ranger's Focus" in block
    assert "movement        Ranger / Ranger's Focus / Locate the focus" in block


def test_catalogued_adversary_and_gear_feature_titles_have_explicit_coverage_records():
    catalogues = (*all_adversaries().values(), *all_weapons().values(), *all_armor().values())
    missing = {
        feature for entry in catalogues for feature in entry.named_features
        if not assess_effects(feature)
    }

    assert missing == set()


@pytest.mark.parametrize(("title", "expected"), [
    ("Ava", {"Power Push", "Ice Spike", "Tava's Armor"}),
    ("Illiat", {"Slumber", "Arcane Barrage", "Telepathy"}),
    ("Tyfar", {"Wild Flame", "Magic Hand", "Mysterious Mist"}),
    ("Sitil", {"Parallela", "Adjust Appearance", "Illusion"}),
    ("Vagras", {"Runic Lock", "Arcane Door", "Reveal"}),
    ("Korvax", {"Rune Circle", "Levitation", "Recant"}),
    ("Norai", {"Mystic Tether", "Fireball"}),
    ("Grynn", {"Arcane Deflection", "Wall of Flame", "Time Lock"}),
    ("Exota", {"Repudiate", "Create Construct"}),
    ("Homet", {"Pass Through", "Plane Gate"}),
    ("Vyola", {"Memory Delve", "Shared Clarity"}),
    ("Ronin", {"Eternal Enervation", "Transform"}),
    ("Yarrow", {"Magic Immunity", "Timejammer"}),
])
def test_each_grimoire_spell_has_a_coverage_state(title, expected):
    effects = assess_effects(f"Book of {title}")

    assert {effect.effect.split(" / ", 1)[0] for effect in effects} == expected
    assert all(effect.status in Status for effect in effects)


def test_coverage_has_only_four_states():
    assert set(Status) == {
        Status.MODELLED, Status.NO_COMBAT_EFFECT, Status.MOVEMENT,
        Status.INSIGNIFICANT_COMBAT_EFFECT,
    }


# Counts are pinned against made-up ancestries and classes rather than real
# ones. A real name's state changes the moment somebody implements it, and a
# test that has to be re-counted every time content lands is a test that will
# eventually just be edited until it passes.
NOWHERE = dict(
    ancestry="Unwritten Ancestry",
    community="Wildborne",  # really ruled out, and permanently so
    character_class="Unwritten Class",
    subclass="Unwritten Subclass",
)


def test_the_block_counts_each_state_for_each_character():
    """Counts include equipped gear: the default sheet carries a Broadsword
    (Reliable, modelled) and Gambeson Armor (Flexible, ruled sheet-resolved)."""
    party = [_make_character(name="Kael", domain_cards_loadout=["Get Back Up"], **NOWHERE)]

    block = format_coverage(party, detail=CoverageDetail.FULL)

    assert "Kael" in block
    assert "3 modelled" in block  # Get Back Up, Reliable, and Flexible
    assert "1 no effect" in block  # Wildborne; Flexible is already on the sheet
    assert "unknown title" in block  # the three invented names


def test_the_block_names_what_is_unimplemented():
    party = [_make_character(name="Kael", domain_cards_loadout=[], **NOWHERE)]

    block = format_coverage(party)

    assert "unknown title" in block
    assert "Unwritten Class" in block
    assert "Unwritten Subclass" in block


def test_the_block_reports_movement_separately_from_no_effect():
    party = [
        _make_character(
            name="Kael", domain_cards_loadout=["Wall Walk", "Floating Eye"], **NOWHERE
        )
    ]

    block = format_coverage(party)

    assert "1 movement" in _counts_for(block, "Kael")
    assert "2 no effect" in _counts_for(block, "Kael")  # Floating Eye, community
    assert any("movement" in line and "Wall Walk" in line for line in block.splitlines())
    assert any("no effect" in line and "Floating Eye" in line for line in block.splitlines())


def test_grimoire_spells_report_separate_assessments():
    party = [_make_character(name="Kael", domain_cards_loadout=["Book of Vagras", "Book of Illiat"])]

    block = format_coverage(party, detail=CoverageDetail.FULL)

    assert "1 movement" in _counts_for(block, "Kael")
    assert any("movement" in line and "Arcane Door" in line for line in block.splitlines())
    assert any("no effect" in line and "Runic Lock" in line for line in block.splitlines())
    assert any("modelled" in line and "Arcane Barrage" in line for line in block.splitlines())
    assert not any("no effect" in line and line.rstrip().endswith("Book of Vagras") for line in block.splitlines())


# --- How much of it prints ---------------------------------------------------


def _detailed(detail: CoverageDetail) -> str:
    party = [_make_character(name="Kael", domain_cards_loadout=["I Am Your Shield"], **NOWHERE)]
    return format_coverage(party, detail=detail)


def _tally_rows(block: str, name: str) -> list[str]:
    """Every tally line for `name` - never the detail lines underneath one.

    Matched on the counts themselves rather than on the name appearing in a
    line, because a reason is free to mention anything: `adversary:From Above`
    opens its reason with "Jagged Knife Bandit:", so counting the name across
    the whole block finds the row *and* the prose under it.
    """
    return [
        line
        for line in block.splitlines()
        if line.strip().startswith(name) and "insignificant" in line
    ]


def _counts_for(block: str, name: str) -> str:
    """The one tally line for `name`.

    Assertions about which *counts* appear have to be made against this rather
    than the whole block, since the detail lines carry prose reasons and a
    reason is free to contain any word a count is named after.
    """
    return _tally_rows(block, name)[0]


def test_nothing_is_printed_at_all_when_coverage_is_turned_off():
    """Empty rather than a stub heading, so the caller can print what it gets."""
    assert _detailed(CoverageDetail.NONE) == ""


def test_the_default_leaves_out_the_modelled_half():
    """The block answers "what isn't running?"; modelled content answers the opposite."""
    block = _detailed(CoverageDetail.SUMMARY)

    assert "modelled" not in _counts_for(block, "Kael")
    assert "I Am Your Shield" not in block  # modelled, so neither it nor its gaps


def test_the_default_still_carries_every_state_that_means_something_is_missing():
    block = _detailed(CoverageDetail.SUMMARY)

    assert "no effect" in block
    assert "insignificant" in block
    assert "unknown title" in block
    assert "Unwritten Class" in block  # named, not just counted


def test_the_full_block_adds_the_modelled_count_and_the_declared_gaps():
    block = _detailed(CoverageDetail.FULL)

    assert "modelled" in _counts_for(block, "Kael")
    assert "gap" not in block
    assert "I Am Your Shield" in block


def test_a_gap_line_only_appears_for_content_that_declared_one():
    """A fully modelled feature has no gaps, so it prints no gap line even at FULL."""
    party = [_make_character(name="Kael", domain_cards_loadout=["Get Back Up"], **NOWHERE)]

    block = format_coverage(party, detail=CoverageDetail.FULL)

    assert "3 modelled" in block  # Get Back Up, Reliable, and Flexible
    assert "gap" not in block


# --- Naming what was dismissed, and why --------------------------------------


def test_a_dismissal_is_named_and_carries_its_reason():
    """A count alone asks the reader to take the judgement on trust."""
    party = [_make_character(name="Kael", domain_cards_loadout=[], **NOWHERE)]

    block = format_coverage(party)

    assert "no effect" in block
    assert "Wildborne" in block  # named, not just counted
    assert "Ruled as having no effect" in block  # and why


def test_both_dismissals_are_named_not_only_the_insignificant_one():
    """They were reported differently once: insignificant named, no effect counted."""
    block = format_coverage(
        [_make_character(name="Kael", domain_cards_loadout=[], **NOWHERE)],
        [find_adversary("Jagged Knife Bandit")],
    )

    assert "Wildborne" in block  # a no-effect dismissal
    assert "adversary:From Above" in block  # an insignificant one


def test_only_the_opening_sentence_of_a_reason_is_printed():
    """Reasons run to a paragraph; the block would be unreadable carrying all of it."""
    party = [_make_character(name="Kael", domain_cards_loadout=[], **NOWHERE)]

    block = format_coverage(party, detail=CoverageDetail.FULL)

    assert "+1 to Evasion." in block  # armor:Flexible's opening sentence
    assert "count it twice" not in block  # the rest of its argument


def test_an_unimplemented_name_carries_no_note():
    """There is nothing to say about it - that's what unimplemented means."""
    party = [_make_character(name="Kael", domain_cards_loadout=[], **NOWHERE)]

    block = format_coverage(party)
    unimplemented = next(
        line for line in block.splitlines() if line.lstrip().startswith("unknown title")
    )

    assert "Unwritten Class" in unimplemented
    assert " - " not in unimplemented


# --- Laying it out -----------------------------------------------------------


def test_a_long_name_keeps_a_gap_before_its_counts():
    """"Jagged Knife Bandit" is 19 characters and used to run into the tally."""
    block = format_coverage([], [find_adversary("Jagged Knife Bandit")])
    row = _counts_for(block, "Jagged Knife Bandit")

    assert "Jagged Knife Bandit " in row
    assert "Bandit0" not in row and "Bandit1" not in row


def _counts_start(line: str) -> int:
    """Where the tally begins - the first digit, none of these names having one."""
    return next(index for index, char in enumerate(line) if char.isdigit())


def test_both_sides_share_one_name_column():
    """Party and opposition line up with each other, not each within itself."""
    block = format_coverage(
        [_make_character(name="Kael", **NOWHERE)],
        [find_adversary("Jagged Knife Bandit")],
    )

    assert _counts_start(_counts_for(block, "Kael")) == _counts_start(
        _counts_for(block, "Jagged Knife Bandit")
    )


def test_the_block_warns_that_unimplemented_is_not_harmless():
    """Named against the invented sheet, so implementing real content can't silence it."""
    party = [_make_character(name="Kael", **NOWHERE)]

    assert "no matching declaration" in format_coverage(party)


def test_a_fully_covered_party_carries_no_warning():
    """Nothing named at all means nothing missing."""
    bare = _make_character(
        name="Nobody", ancestry="Floating Eye", community="Floating Eye",
        character_class="Floating Eye", subclass="Floating Eye", domain_cards_loadout=[],
    )

    block = format_coverage([bare])

    assert "no matching declaration" not in block
    assert "4 no effect" in block  # The four uses of Floating Eye.


def test_the_block_repeats_what_a_sheet_asked_to_ignore():
    """Per-character exclusions sit next to the registry's verdicts."""
    party = [
        _make_character(
            name="Kael",
            not_modelled={"Wyrmscale Halfplate": "Homebrew; thresholds already resolved."},
        )
    ]

    block = format_coverage(party)

    assert "note" in block
    assert "Wyrmscale Halfplate" in block


def test_a_fight_with_nobody_in_it_is_not_an_error():
    assert "nobody in the fight" in format_coverage([])


# --- The other side ----------------------------------------------------------
#
# An unimplemented domain card makes the party weaker than it is at a table, so
# the encounter reads as harder. An unimplemented adversary feature makes the
# opposition weaker, so it reads as easier. The two errors point in opposite
# directions and a reader who can only see one can't tell which way a number is
# wrong - which is why both sides are printed.


def test_the_block_covers_the_opposition_too():
    bandit = find_adversary("Jagged Knife Bandit")

    block = format_coverage([_make_character(name="Kael")], [bandit])

    assert "opposition" in block
    assert "Jagged Knife Bandit" in block


def test_a_dismissal_that_is_too_small_to_model_is_not_the_same_as_one_that_cannot_matter():
    """The fourth state. Both run no code; the claim recorded differs.

    Climber cannot reach a fight at all. From Above genuinely swaps in a bigger
    damage die and was measured as too small to bother with. Reporting them
    identically would hide which of those two things was decided.
    """
    climber = assess("adversary:Climber")
    from_above = assess("adversary:From Above")

    assert climber.status is Status.MOVEMENT
    assert from_above.status is Status.INSIGNIFICANT_COMBAT_EFFECT
    assert climber.status is not from_above.status
    assert from_above.reason  # says how big the effect actually is


def test_both_kinds_of_dismissal_count_as_assessed():
    assert Status.NO_COMBAT_EFFECT.is_dismissed is True
    assert Status.INSIGNIFICANT_COMBAT_EFFECT.is_dismissed is True
    assert Status.MODELLED.is_dismissed is False


def test_the_block_names_what_was_dismissed_as_insignificant():
    """A dismissal is only worth anything if a reader can go and check it."""
    block = format_coverage([], [find_adversary("Jagged Knife Bandit")])

    assert "insignificant" in block
    assert "adversary:From Above" in block


def test_an_assessed_adversary_raises_no_unimplemented_warning():
    """All three Jagged Knife passives are decided, so nothing is outstanding."""
    block = format_coverage([], [find_adversary("Jagged Knife Bandit")])

    assert "no matching declaration" not in block


def test_copies_of_one_stat_block_are_reported_once():
    """Three bandits are three copies of one definition, not three findings."""
    bandit = find_adversary("Jagged Knife Bandit")

    block = format_coverage([], [bandit.spawn(), bandit.spawn(), bandit.spawn()])

    assert len(_tally_rows(block, "Jagged Knife Bandit")) == 1


def test_an_opposition_only_fight_still_reports():
    block = format_coverage([], [find_adversary("Jagged Knife Sniper")])

    assert "Jagged Knife Sniper" in block
    assert "(nobody)" in block


def test_a_party_only_fight_is_unchanged():
    """Callers that never had an opposition to pass still get their block."""
    assert "Kael" in format_coverage([_make_character(name="Kael")])


def test_named_features_are_what_applies_to_the_character():
    """Dispatch scans this: content the PC carries, which now includes their
    armor's features, because those apply to anything that happens to them."""
    character = _make_character(domain_cards_loadout=["Get Back Up", "I Am Your Shield"])

    assert character.named_features == [
        "Human",
        "Wanderborne",
        "Guardian",
        "Stalwart",
        "Get Back Up",
        "I Am Your Shield",
        "armor:Flexible",
    ]


def test_a_weapons_features_are_assessed_but_not_dispatched_holder_wide():
    """The distinction the two properties exist for. Reliable is the
    Broadsword's, so it must not join everything its holder does - but it is
    still part of how much of this character the simulator runs."""
    character = _make_character(domain_cards_loadout=[])

    assert "weapon:Reliable" not in character.named_features
    assert "weapon:Reliable" in character.assessed_features
    assert "armor:Flexible" in character.assessed_features


def test_an_uncatalogued_armor_reports_under_its_own_name():
    """Never silently absent: unknown gear shows as unimplemented rather than
    contributing nothing quietly."""
    character = _make_character(armor_item="Wyrmscale Halfplate")

    assert "Wyrmscale Halfplate" in character.named_features
    assert "Wyrmscale Halfplate" in format_coverage([character])
