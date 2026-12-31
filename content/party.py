"""Readings of the party's state that usage policies turn on.

A lot of party-side content is a **once-per-rest restorative aimed at everybody**
- the Bard's songs, a Druid's or Seraph's healing - and every one of them poses
the same question: a player holding one use of something that helps the whole
party does not spend it on the first scratch, so when do they spend it?

The user's ruling is one general rule rather than a threshold per card: **hold it
until the party is in trouble**. This module is where that rule lives, so the
cards that follow it read it rather than each restating a number, and so moving
the line moves it everywhere at once. It sits in `content/` for the reason
`help.py` and `spellcast.py` do - it is shared by content without belonging to
any one card.

It is deliberately *not* a hook. Nothing dispatches through it and no content
registers against it; it is a question about the fight that several unrelated
pieces of content ask.
"""

__all__ = ["in_trouble", "is_party_pc"]


def is_party_pc(combatant, fight) -> bool:
    """Whether this combatant is a PC, not an adversary or summoned ally."""
    return (
        id(combatant) not in fight.temporary_allies
        and any(combatant is pc for pc in fight.party)
    )


def in_trouble(fight) -> bool:
    """Whether the party is in bad enough shape to spend a once-per-rest buff.

    SIMULATION RULE - policy, ruled by the user. True as soon as **any** party
    member is on the edge, in any of the three ways a fight puts them there:

      * somebody is **down** - the plainest trouble there is, and the only one of
        the three that cannot get better on its own;
      * somebody is **near death**, at `NEAR_DEATH_HP_UNMARKED` unmarked HP or
        fewer - the same line the report's near-death rate is drawn at, and the
        one every other "is this worth paying for?" question in the project uses;
      * somebody is **Vulnerable**, which a PC becomes by marking their last
        Stress and which content can also apply. That hands every adversary
        Advantage on every roll against them, and it is asked of the fight rather
        than of the PC so both routes into it count.

    Any one PC is enough rather than a fraction of the party. A once-per-rest
    party buff spent to pull one person back from the floor is spent well, and
    waiting for a second to join them there is waiting for the fight to be half
    lost.

    `fight` may be None - content can be exercised without one - in which case
    there is no party to read and the answer is False, so such content declines
    rather than firing into nothing.
    """
    if fight is None:
        return False

    if any(not member.is_conscious for member in fight.party):
        return True

    return any(
        member.is_near_death or fight.is_vulnerable(member)
        for member in fight.conscious_party
    )
