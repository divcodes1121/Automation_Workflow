"""Runtime offline enforcement.

The dataset exists so that title/metadata intelligence can be produced without
the automated pipeline ever calling an API. To make that a guarantee rather
than a convention, the offline entry points (``analyze``, ``export``) install a
process-wide block on socket creation. Any accidental HTTP call -- a stray
import, an ``nltk.download()``, a library "phoning home" -- fails loudly with
:class:`OfflineViolation` instead of silently going online.

Local, non-network sockets are irrelevant here: SQLite is a file, pandas and
scikit-learn are pure compute. Nothing legitimate in the offline path opens a
socket at all.
"""

from __future__ import annotations

import socket
from typing import Any

__all__ = ["OfflineViolation", "enforce_offline", "is_offline_enforced"]

_ENFORCED = False
_REAL_SOCKET = socket.socket
_REAL_CREATE_CONNECTION = socket.create_connection


class OfflineViolation(RuntimeError):
    """Raised when offline-enforced code attempts to open a network socket."""


class _BlockedSocket(_REAL_SOCKET):  # type: ignore[misc, valid-type]
    """A socket that refuses to be created at all while offline is enforced."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise OfflineViolation(
            "network access is blocked in this command. Collection is a "
            "separate, manual step: run 'python youtube_dataset/collect.py' "
            "(or update.py) from a command prompt when you want fresh data."
        )


def _blocked_create_connection(*args: Any, **kwargs: Any) -> Any:
    raise OfflineViolation(
        "network access is blocked in this command (socket.create_connection)."
    )


def enforce_offline() -> None:
    """Block all network socket creation for the remainder of the process.

    Idempotent, and deliberately irreversible: an offline command must not be
    able to talk itself back online part-way through.
    """
    global _ENFORCED
    if _ENFORCED:
        return
    socket.socket = _BlockedSocket  # type: ignore[assignment, misc]
    socket.create_connection = _blocked_create_connection  # type: ignore[assignment]
    _ENFORCED = True


def is_offline_enforced() -> bool:
    """Return whether :func:`enforce_offline` has been called in this process."""
    return _ENFORCED
