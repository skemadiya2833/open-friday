"""Whether a user turn is in flight. Desk watch stays quiet during one."""

from __future__ import annotations

import threading

_lock = threading.Lock()
_open = 0


def enter_turn() -> None:
    global _open
    with _lock:
        _open += 1


def leave_turn() -> None:
    global _open
    with _lock:
        _open = max(0, _open - 1)


def assistant_busy() -> bool:
    with _lock:
        return _open > 0
