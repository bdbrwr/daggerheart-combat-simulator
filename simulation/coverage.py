"""Render effect coverage for the party and opposition.

The default lists deliberate omissions and unknown titles. Full coverage also
names the Modelled effects and how they are represented. Unknown titles and
notes about separate implementation work do not count as effect states.
"""

from enum import Enum

from content.registry import Status, assess_effects

WIDTH = 78

# The narrowest the combatant-name column gets. It widens to fit the longest name
# actually in the block - "Jagged Knife Bandit" is 19 characters and a fixed 18
# left it touching the counts with no gap at all. Names come from stat blocks and
# character sheets, so nothing here can assume a bound on them.
NAME_WIDTH = 18
NAME_GUTTER = 2

LABEL_WIDTH = 16
INDENT = " " * 6


class CoverageDetail(Enum):
    """How much of the coverage block to print."""

    NONE = "none"
    SUMMARY = "summary"
    FULL = "full"


def format_coverage(party, adversaries=(), detail: CoverageDetail = CoverageDetail.SUMMARY) -> str:
    """The coverage block for one fight, as printed under a report.

    `adversaries` is optional so a caller with only a party - a test, or any
    report that predates the GM side existing - still gets the block it had.

    Returns an empty string at NONE, so a caller can print whatever comes back
    without asking which level it requested.
    """
    if detail is CoverageDetail.NONE:
        return ""
    if not party and not adversaries:
        return "COVERAGE\n  (nobody in the fight)"

    # `assessed_features`, not `named_features`: coverage asks how much of a
    # character the simulator runs, which includes their weapon's features even
    # though those are scoped to the weapon rather than dispatched holder-wide.
    assessed = []
    for pc in party:
        effects, unknown = _find_effects(pc.assessed_features, vault=pc.domain_cards_vault)
        excluded = dict(pc.not_modelled)
        for name in pc.secondary_weapon_features:
            secondary = assess_effects(name)
            if secondary is None:
                unknown.append(name)
            else:
                effects.extend(
                    effect for effect in secondary if effect.character_sheet and effect not in effects
                )
                if any(not effect.character_sheet for effect in secondary):
                    excluded[name] = "Secondary weapon effects do not run; see the coverage audit."
        assessed.append((pc.name, (effects, unknown), excluded))
    opposition = _distinct(adversaries)

    heading = (
        "COVERAGE  (how much of each combatant the simulator runs)"
        if detail is CoverageDetail.FULL
        else "COVERAGE  (omissions and unknown titles; --full-coverage for the rest)"
    )
    lines = [heading]

    # One column width for the whole block, so the party's counts and the
    # opposition's line up with each other rather than each side being tidy on
    # its own.
    width = _name_column([name for name, _, _ in assessed] + [name for name, _ in opposition])

    if party:
        lines.append("  party")
        for name, assessments, excluded in assessed:
            lines.extend(_for_combatant(name, assessments, excluded, detail, width))
    else:
        lines.append("  party            (nobody)")

    if opposition:
        lines.append("  opposition")
        for name, assessments in opposition:
            lines.extend(_for_combatant(name, assessments, {}, detail, width))

    everything = [a for _, a, _ in assessed] + [a for _, a in opposition]
    if any(unknown for _, unknown in everything):
        lines += [
            "",
            "  Unknown titles have no matching declaration. Check the spelling and",
            "  the content catalogue before drawing conclusions from the results.",
        ]
    return "\n".join(lines)


def _find_effects(names, *, vault=()):
    effects, unknown = [], []
    for name in names:
        found = assess_effects(name)
        if found is None:
            unknown.append(name)
        else:
            effects.extend(found)
    for name in vault:
        for assessment in assess_effects(name) or ():
            if assessment.applies_in_vault and assessment not in effects:
                effects.append(assessment)
    return effects, unknown


def _distinct(adversaries) -> list:
    """One row per stat block, not per body on the field.

    Three Jagged Knife Bandits are three copies of one definition, and printing
    the same missing feature three times would say nothing the first line
    didn't. Keyed by name, which is what the registry keys on too.
    """
    seen = {}
    for adversary in adversaries:
        key = (adversary.name, tuple(adversary.named_features))
        if key not in seen:
            seen[key] = (adversary.name, _find_effects(adversary.named_features))
    return list(seen.values())


def _name_column(names) -> int:
    """How wide the name column has to be for every name to keep its gutter."""
    longest = max((len(name) for name in names), default=0)
    return max(NAME_WIDTH, longest + NAME_GUTTER)


def _for_combatant(name, coverage, excluded, detail, width) -> list[str]:
    """One combatant's tally, then the detail worth naming."""
    assessments, unknown = coverage
    modelled = _with_status(assessments, Status.MODELLED)
    dismissed = _with_status(assessments, Status.NO_COMBAT_EFFECT)
    movement = _with_status(assessments, Status.MOVEMENT)
    minor = _with_status(assessments, Status.INSIGNIFICANT_COMBAT_EFFECT)
    # The modelled count is the one figure that says what *is* running, so it
    # only appears at FULL. The rest are the point of the summary.
    counted = f"{len(modelled)} modelled  " if detail is CoverageDetail.FULL else ""

    lines = [
        f"    {name:<{width}}{counted}"
        f"{len(dismissed)} no effect  {len(minor)} insignificant  {len(movement)} movement"
    ]

    if unknown:
        lines.append(_detail("unknown title", ", ".join(dict.fromkeys(unknown))))

    # Both dismissals are named *and* carry why, one line each. A count on its
    # own asks the reader to take it on trust, which is the opposite of what this
    # block is for: the whole claim of a dismissal is the reasoning behind it, so
    # a reader has to be able to see it and go and argue with it.
    for assessment in assessments:
        if assessment.status is None:
            continue
        if assessment.status is Status.MODELLED and detail is not CoverageDetail.FULL:
            continue
        lines.append(_detail(assessment.status.value, _described(assessment)))

    # Per-character exclusions declared on the sheet itself - homebrew gear,
    # mostly. Shown alongside the registry's verdicts so a reader sees
    # everything left out of this character in one place.
    for excluded_name, reason in excluded.items():
        lines.append(_detail("note", f"{excluded_name}: {reason}"))

    return lines


def _with_status(assessments, status: Status) -> list:
    return [assessment for assessment in assessments if assessment.status is status]


def _described(assessment) -> str:
    """The content title, effect, and any reason or representation metadata."""
    description = assessment.name
    if assessment.effect:
        description += f" / {assessment.effect}"
    if assessment.character_sheet:
        description += " (Character Sheet)"
    if assessment.out_of_combat:
        description += " (out of combat)"
    summary = _summarise(assessment.reason)
    return f"{description} - {summary}" if summary else description


def _summarise(reason: str) -> str:
    """The opening sentence of a recorded reason.

    Reasons are written to be argued with, so several run to a paragraph -
    Wings' is six lines on why spending Stress blind is worth nothing. Printing
    all of it for every dismissed name would bury the report it sits under, and
    printing none of it leaves a bare count nobody can check.

    The first sentence is the compromise, and it's a fair one because the
    convention in the content modules is to lead with what the thing does and
    follow with the argument. The full text stays where it was declared, which is
    where somebody disagreeing with a dismissal needs to go anyway.
    """
    collapsed = " ".join(reason.split())
    if not collapsed:
        return ""
    opening, ended, _ = collapsed.partition(". ")
    return opening + "." if ended else opening


def _detail(label: str, text: str) -> str:
    """A wrapped detail line, hanging-indented under the combatant it belongs to."""
    prefix = f"{INDENT}{label:<{LABEL_WIDTH}}"
    hang = INDENT + " " * LABEL_WIDTH
    room = max(WIDTH - len(prefix), 20)

    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if len(candidate) > room and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    lines.append(current)

    return "\n".join(
        (prefix if index == 0 else hang) + line for index, line in enumerate(lines)
    )
