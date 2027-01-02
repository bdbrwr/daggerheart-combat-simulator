"""Reserve condition-imposed Hope before choosing how to make an Action Roll."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class _Reservation:
    actor: object
    fight: object
    settle: Callable
    committed: bool = False


_reservations = ContextVar("action_roll_reservations", default=())


def _pending(actor, fight):
    return next((entry for entry in reversed(_reservations.get())
                 if entry.actor is actor and entry.fight is fight and not entry.committed), None)


def action_roll_hope_cost(actor, fight):
    """Unreserved Hope needed before choosing an Action Roll."""
    if fight is None or _pending(actor, fight) is not None:
        return 0
    return sum(condition.action_roll_hope_cost for condition in fight.conditions_on(actor))


@contextmanager
def reserve_action_roll(actor, fight):
    """Make the cost unavailable to options; refund it if no roll commits."""
    cost = action_roll_hope_cost(actor, fight)
    if not cost:
        yield True
        return
    settle = actor.reserve_hope(cost)
    if settle is None:
        yield False
        return
    entry = _Reservation(actor, fight, settle)
    token = _reservations.set((*_reservations.get(), entry))
    try:
        yield True
    finally:
        _reservations.reset(token)
        if not entry.committed:
            entry.settle(spent=False)


def commit_action_roll(actor, fight):
    """Commit before the first throw, never from inside a reroll callback."""
    with reserve_action_roll(actor, fight) as allowed:
        if not allowed:
            return False
        entry = _pending(actor, fight)
        if entry is not None:
            entry.committed = True
            entry.settle(spent=True)
        return True
