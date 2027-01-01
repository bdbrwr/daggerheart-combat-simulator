"""What was true of the action roll currently being made.

This module tracks Experience use, Tag Team roll context, and whether a move can
still be taken back before its miss effects or final roll are published.

Experience use is recorded as a per-fight token on the roller rather than threaded through
every attack signature, because a parameter on shared machinery that exists for
one named feature is the coupling the content registry is here to prevent -
`items/weapons.py` gaining a `used_experience` flag would be the same mistake as
its old `attack_bonus=1`.

The token is generic: it says an Experience was utilised, not which feature
cares. Whoever pays for an Experience sets it - `combat/policy.py` spending the
Hope, School of Knowledge's *Adept* marking the Stress instead - and the policy
clears it at the start of each spotlight's roll.

Rolling itself is not here. Every action roll is still made by
`dice/duality.py`'s `roll_duality`, called at the site that knows what to roll,
which then offers the result to `content/registry.py`'s `remake_action_roll`.
There is no second way to roll dice in this codebase and there should never be
one.

**One kind of roll does have a shared site**: `content/spellcast.py` is the whole
of what a Spellcast Roll is made of, because every domain module was carrying its
own copy of it. That is still `roll_duality` called from the site that knows what
to roll - there is now one such site for spells instead of six.
"""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

_tag_team_participants = ContextVar("tag_team_participants", default=frozenset())
_tag_team_roller = ContextVar("tag_team_roller", default=None)
_tag_team_stress_reserved = ContextVar("tag_team_stress_reserved", default=0)
_tag_team_main = ContextVar("tag_team_main", default=None)
_pending_move = ContextVar("pending_move", default=None)


@dataclass
class _PendingMove:
    holder: object
    fight: object
    offer: Callable
    decided: bool = False
    acceptance: Callable | None = None
    deferred: list[Callable] = field(default_factory=list)

    def rescind_for(self, roll):
        if not self.decided:
            self.decided = True
            self.acceptance = self.offer(roll)
        return self.acceptance

    def publish(self):
        for notify in self.deferred:
            notify()


@contextmanager
def resolving_rescindable_move(holder, fight, offer):
    """Keep weapon misses and final-roll notices inside the same move boundary."""
    move = _PendingMove(holder, fight, offer)
    token = _pending_move.set(move)
    try:
        yield move
    finally:
        _pending_move.reset(token)


def _move_for(holder, fight):
    move = _pending_move.get()
    if move is not None and move.holder is holder and move.fight is fight:
        return move
    return None


def rescinds_weapon_miss(holder, roll, fight) -> bool:
    move = _move_for(holder, fight)
    return move is not None and move.rescind_for(roll) is not None


def defer_failed_spellcast(holder, roll, fight, notify) -> bool:
    move = _move_for(holder, fight)
    if move is None or move.decided or roll.is_success is not False or is_tag_team_participant(holder):
        return False
    move.deferred.append(notify)
    return True


def commit_move_before_followup(holder, fight) -> None:
    """A subsequent roll cannot erase a successful move already resolved."""
    move = _move_for(holder, fight)
    if move is not None:
        move.decided = True


@contextmanager
def participating_in_tag_team(main_target, *participants):
    token = _tag_team_participants.set(frozenset(map(id, participants)))
    target_token = _tag_team_main.set(main_target)
    try:
        yield
    finally:
        _tag_team_main.reset(target_token)
        _tag_team_participants.reset(token)


def is_tag_team_participant(holder) -> bool:
    return id(holder) in _tag_team_participants.get()


@contextmanager
def rolling_tag_team_component(holder, stress_reserved=0):
    token = _tag_team_roller.set(holder)
    stress_token = _tag_team_stress_reserved.set(stress_reserved)
    try:
        yield
    finally:
        _tag_team_stress_reserved.reset(stress_token)
        _tag_team_roller.reset(token)


def is_tag_team_roll(holder) -> bool:
    return holder is _tag_team_roller.get()


def reserved_tag_team_stress(holder) -> int:
    return _tag_team_stress_reserved.get() if is_tag_team_roll(holder) else 0


def is_tag_team_main_target(target) -> bool:
    return target is _tag_team_main.get()

__all__ = [
    "EXPERIENCE_HOPE_FLOOR",
    "EXPERIENCE_UTILISED",
    "clear_experience_utilised",
    "experience_was_utilised",
    "note_experience_utilised",
]

# The token name. Not a feature name - several things in the SRD key off having
# used an Experience, and this says only that one was.
EXPERIENCE_UTILISED = "Experience Utilised"

# How much banked Hope counts as **plenty** - the point past which a PC will
# spend one on something that only improves a roll.
#
# SIMULATION RULE - policy, ruled. It started life in `combat/policy.py` as the
# floor for spending Hope on an Experience, set high enough that doing so never
# starves the cards that want Hope. The user's ruling on **Help an Ally** was
# that helping reads the same number - "one constant read in two places rather
# than two that could drift" - and helping is a move `content/` has to be able to
# make, which is why the constant lives here rather than in the turn policy.
#
# It keeps the name of its first user. Both readers are asking one question, and
# renaming it would only make the second look like a different rule.
EXPERIENCE_HOPE_FLOOR = 5


def note_experience_utilised(roller, fight=None) -> None:
    """Record that the roll now being made utilises one of `roller`'s Experiences."""
    if fight is not None:
        fight.set_token(roller, EXPERIENCE_UTILISED, 1)


def clear_experience_utilised(roller, fight=None) -> None:
    """Forget any Experience from a previous roll, before a new one is made."""
    if fight is not None:
        fight.set_token(roller, EXPERIENCE_UTILISED, 0)


def experience_was_utilised(roller, fight=None) -> bool:
    """Whether the roll just made utilised one of `roller`'s Experiences."""
    if fight is None:
        return False
    return bool(fight.token_count(roller, EXPERIENCE_UTILISED))
