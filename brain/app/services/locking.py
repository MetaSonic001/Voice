"""One caller's verification steps run one at a time.

A code check, a resend and a new personal question can arrive for the same session at the same moment (a keypad code
and a spoken question, a retried request). `serialized_session` makes AuthService methods for one session wait for
each other, so two of them never read and write the same auth state at once. Different sessions never wait for each
other.

The lock lives in this process only: enough for the one-brain UAT deployment. More than one brain copy needs a shared
lock (Postgres advisory locks or Redis), pending-work C1 / ADR 0021.
"""

import functools
import threading
from collections.abc import Callable
from typing import TypeVar

F = TypeVar("F", bound=Callable)

_guard = threading.Lock()
_locks: dict[str, threading.RLock] = {}
_MAX_LOCKS = 10_000  # old sessions' locks are dropped beyond this (a lock is only held for one short step)


def _lock_for(session_id: str) -> threading.RLock:
    with _guard:
        lock = _locks.get(session_id)
        if lock is None:
            if len(_locks) >= _MAX_LOCKS:
                for sid in [s for s, lk in _locks.items() if lk.acquire(blocking=False) and not lk.release()][:1000]:
                    _locks.pop(sid, None)
            lock = _locks[session_id] = threading.RLock()  # re-entrant: one guarded method may call another
        return lock


def serialized_session(method: F) -> F:
    """Decorate `def method(self, session_id, ...)`: calls for the same session_id run one at a time."""

    @functools.wraps(method)
    def wrapper(self, session_id, *args, **kwargs):
        if not session_id:
            return method(self, session_id, *args, **kwargs)
        with _lock_for(str(session_id)):
            return method(self, session_id, *args, **kwargs)

    return wrapper  # type: ignore[return-value]
