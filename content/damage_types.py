"""The two damage types, and what resistance and immunity do to a hit.

Daggerheart damage can be physical, magic, or both. The SRD specifies:

  * "There are two damage types: **physical damage (phy)** and **magic damage
    (mag)**."
  * "If a target has **resistance** to a damage type, they reduce incoming damage
    of that type by half **before comparing it to their Hit Point Thresholds**."
  * "If a target has **immunity** to a damage type, they ignore incoming damage
    of that type."
  * "The effects of multiple resistances to the same damage type **do not
    stack**."

Two of those decide the whole shape of this module. Halving happens *before*
thresholds, so resistance changes how many HP a hit marks rather than only the
number printed - the same place `I've Got 'Em`'s doubling already applies. And
resistances don't stack, so several answers are folded by taking the **strongest
single** one rather than by multiplying: two resistances are still a half, and a
resistance beside an immunity is nothing at all.

## A damage instance can be both types at once

The Spellblade's Arcane Steel and combined physical and magic damage both use
`BOTH`. Resistance and immunity protect against the whole instance only if
every type is defended. Non-defense restrictions still match either type.

## Untyped damage is not an error, and it matches nothing

Damage should always have a type, and after the typing sweep everything in this
simulator states one bar the Beastbound companion, whose sheet leaves the choice
to the player and which nobody has ruled on.

Where a type is nevertheless missing, the rule is that **it matches nothing**. It
is resolved unreduced rather than raising, and it satisfies no type restriction
either - a physical-only feature declines on it exactly as a magic resistance
does. So a gap in the authoring can only ever *fail* to apply an effect, never
wrongly apply one, and it shows up as nothing happening rather than as the wrong
thing happening.

What *does* raise is a type somebody wrote down and spelled wrong, because that
is the one case where the failure would be invisible: it would quietly resolve as
untyped, and a resistance that silently never fires looks identical to a
resistance nobody implemented. See `damage_type_named`.
"""

from dataclasses import dataclass
from enum import Enum
from math import ceil

from content.names import canonical


class DamageType(Enum):
    """The SRD's two damage types, spelled as the book spells them."""

    PHYSICAL = "physical"
    MAGIC = "magic"


# A hit that is **both** types at once, which the SRD prints as "1d8+4 phy/mag"
# on the Spellblade and describes as "considered both physical and magic".
#
# A set lets non-defense effects ask whether either type is present.
BOTH = frozenset({DamageType.PHYSICAL, DamageType.MAGIC})

# What a stat block prints beside its damage - "Warp Blast: Close, 1d12+6 mag".
# Accepted so a catalogue entry can be typed the way the page reads, rather than
# the author translating as they go.
_ABBREVIATIONS = {
    "phy": DamageType.PHYSICAL,
    "mag": DamageType.MAGIC,
}

# The dual type, spelled the several ways a page or an author might write it.
_PAIRED = frozenset({"phy/mag", "mag/phy", "physical/magic", "magic/physical"})

# What each of the three answers does to a damage total. Named rather than left
# as bare numbers because "0.5" at a call site says nothing about which SRD rule
# put it there.
UNREDUCED = 1.0
RESISTED = 0.5
IMMUNE = 0.0


@dataclass(frozen=True)
class DamageDefense:
    resistance: float = UNREDUCED
    immune: bool = False

    @property
    def factor(self) -> float:
        return IMMUNE if self.immune else self.resistance


def damage_type_named(name) -> "DamageType | frozenset | None":
    """The type a printed damage type names, matched canonically.

    Returns None for nothing at all - an empty string or None - which is how
    untyped damage travels; see the module docstring for why that isn't an error.

    Returns **`BOTH`** for a page that prints the pair ("phy/mag"), and passes an
    already-resolved `DamageType` or a set of them straight through, so a feature
    that hands a type in directly and a catalogue entry that spells one out reach
    the same place.

    Raises on anything else. A type somebody wrote and misspelled is exactly the
    failure the canonical matching everywhere else exists to prevent: it would
    quietly resolve as untyped, and a resistance that silently never fires looks
    identical to a resistance nobody implemented.
    """
    if name is None:
        return None
    if isinstance(name, DamageType):
        return name
    if isinstance(name, (frozenset, set)):
        return frozenset(name) or None

    written = str(name).strip()
    if not written:
        return None

    if canonical(written) in {canonical(pair) for pair in _PAIRED}:
        return BOTH

    for damage_type in DamageType:
        if canonical(damage_type.value) == canonical(written):
            return damage_type
    abbreviated = _ABBREVIATIONS.get(canonical(written))
    if abbreviated is not None:
        return abbreviated

    raise ValueError(
        f"{name!r} is not a damage type. Expected "
        + " or ".join(f"{kind.value!r}" for kind in DamageType)
        + " (the book's 'phy' and 'mag' are accepted too, and 'phy/mag' for a hit "
        "that is both)."
    )


def types_in(damage_type) -> frozenset:
    """Every `DamageType` a hit counts as, as a set.

    One place to normalise the three shapes a hit's type can arrive in - a single
    `DamageType`, the `BOTH` pair, or None for untyped - so nothing else has to
    care which it was handed. Untyped comes back empty, which is what makes it
    match nothing without any caller special-casing it.
    """
    if damage_type is None:
        return frozenset()
    if isinstance(damage_type, DamageType):
        return frozenset({damage_type})
    return frozenset(damage_type)


def includes(damage_type, kind: DamageType) -> bool:
    """Whether a hit of this type counts as `kind`.

    The replacement for `damage_type is DamageType.PHYSICAL` at every site that
    used to ask it, and the reason the dual type is a set: the Spellblade's swing
    is physical *and* magic, so a physical-only trigger such as Weak Structure
    still fires.

    Untyped damage counts as nothing, which is the standing rule - a hit nobody
    typed can only ever fail to satisfy a restriction, never wrongly satisfy one.
    """
    return kind in types_in(damage_type)


def rolled_damage_type(base, roll):
    """Combine the attack's base type and types added by its dice groups."""
    added = {group.damage_type for group in roll.dice_groups if group.count and group.damage_type}
    if not added:
        return damage_type_named(base)
    kinds = types_in(damage_type_named(base)) | added
    return next(iter(kinds)) if len(kinds) == 1 else kinds


def strongest(factors) -> float:
    """The one factor that applies, out of everything that answered.

    The **smallest**, because resistances don't stack: two of them are still a
    half, and an immunity beside a resistance is an immunity. Multiplying would
    have made a second resistance quarter the damage, which the SRD rules out in
    so many words.

    Nothing answering is `UNREDUCED`, so a caller can use the result without
    checking whether anything did.
    """
    return min(factors, default=UNREDUCED)


def reduced(amount: int, factor: float, *, round_up=False) -> int:
    """Apply a damage defense, rounding the result in the PCs' favor."""
    if factor >= UNREDUCED:
        return amount
    return ceil(amount * factor) if round_up else int(amount * factor)
