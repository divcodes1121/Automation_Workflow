"""Console output that survives a Windows cp1252 terminal.

YouTube titles are full of emoji. Writing one straight to a default Windows
console raises ``UnicodeEncodeError`` and takes the whole command down -- a
failure this repo has hit before. Everything that echoes dataset-derived text
goes through :func:`echo`, which drops to the terminal's own encoding with
replacement. Log files stay UTF-8, so nothing is actually lost.
"""

from __future__ import annotations

import sys

import typer

__all__ = ["echo", "safe"]


def safe(text: str) -> str:
    """Return ``text`` re-encoded for the current stdout, unsupported chars replaced."""
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        text.encode(encoding)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode(encoding, errors="replace").decode(encoding, errors="replace")


def echo(text: str = "") -> None:
    """``typer.echo`` that cannot die on an emoji."""
    typer.echo(safe(text))
