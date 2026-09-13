"""Where in the session this fight sits, and what that refreshes.

The sibling of `combat/rest.py`, and it exists for the same reason: a great deal
of Daggerheart content is limited per rest, and a smaller but real amount is
limited **once per session**. A session is coarser than a long rest - a party can
take several long rests inside one - so the two are genuinely different limits
and folding one into the other would get a card wrong in one direction or the
other.

The Bard's *Rally* is the case that forced it. Read as once per long rest it
would come back too often for a party that rests between fights; read as once per
fight it would come back on every encounter, which is the shortcut this file
exists to avoid. Neither is what the card says.

Like `Rest`, this is **encounter setup** rather than anything the loop decides:
it describes the condition the party walks in with, so a sequence of encounters
can be written as one fresh fight followed by several continued ones.

SIMULATION RULE - simplification, and the same one `Rest.NONE` makes.
`CONTINUED` is conservative: with no state carried between encounters the
simulator can't know which once-per-session abilities a party already spent, so
it assumes all of them.

Note what is *not* asserted here: a session and a rest are independent knobs. A
party can long-rest in the middle of a session, and a fresh session does not
imply a rest. An encounter states each for itself.
"""

from enum import Enum


class Session(Enum):
    """Whether this fight is the first of its session."""

    FRESH = "fresh"
    CONTINUED = "continued"

    @property
    def refreshes(self) -> bool:
        """Whether once-per-session abilities are available."""
        return self is Session.FRESH
