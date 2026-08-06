"""Shorts detection and topic filtering.

Both are pure functions over already-fetched metadata: no network, no database.
They are imported by the collector when writing rows and by the analysis half
when re-classifying an existing dataset after a rule change.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

__all__ = ["classify_short", "is_on_topic", "parse_iso8601_duration"]

_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)

_SHORTS_HASHTAG_RE = re.compile(r"#shorts?\b", re.IGNORECASE)
_SHORTS_URL_RE = re.compile(r"youtube\.com/shorts/", re.IGNORECASE)


def parse_iso8601_duration(value: str | None) -> int | None:
    """Convert an ISO-8601 duration (``PT1M30S``) to whole seconds.

    Returns ``None`` for missing or unparseable values -- notably live streams,
    whose ``contentDetails.duration`` is ``P0D``.
    """
    if not value:
        return None
    match = _DURATION_RE.match(value.strip())
    if not match:
        return None
    parts = match.groupdict()
    total = 0.0
    total += int(parts["days"] or 0) * 86400
    total += int(parts["hours"] or 0) * 3600
    total += int(parts["minutes"] or 0) * 60
    total += float(parts["seconds"] or 0)
    return int(round(total))


def classify_short(
    *,
    duration_seconds: int | None,
    title: str | None,
    description: str | None,
    tags: Sequence[str] | None,
    max_seconds: int = 60,
) -> tuple[bool, str]:
    """Return ``(is_short, signal)`` for one video.

    Three independent signals, each of which alone is enough:

    * duration at or under ``max_seconds`` (the historical Shorts ceiling; the
      modern limit is 180s, configurable via ``YTD_SHORTS_MAX_SECONDS``),
    * a ``#short``/``#shorts`` hashtag in the title, description, or tags,
    * a ``youtube.com/shorts/`` URL in the description.

    A zero-second duration is treated as unknown, not as a Short: live streams
    and still-processing uploads report ``P0D``.
    """
    signals: list[str] = []

    if duration_seconds is not None and 0 < duration_seconds <= max_seconds:
        signals.append("duration")

    haystack_parts: list[str] = [title or "", description or ""]
    if tags:
        haystack_parts.extend(tags)
    haystack = " ".join(haystack_parts)

    if _SHORTS_HASHTAG_RE.search(haystack):
        signals.append("hashtag")
    if _SHORTS_URL_RE.search(haystack):
        signals.append("url")

    # A long video that merely mentions #shorts (cross-promotion in the
    # description) is not a Short. Duration, when known, is authoritative.
    if duration_seconds is not None and duration_seconds > max_seconds:
        return False, "duration"

    return bool(signals), "+".join(signals) if signals else "none"


def is_on_topic(
    *,
    title: str | None,
    description: str | None,
    tags: Sequence[str] | None,
    channel_title: str | None = None,
    terms: Sequence[str] = ("clash royale", "clashroyale"),
) -> bool:
    """Whether any Clash Royale term appears in the video's metadata.

    Off-topic rows are kept (a search for "Clash Royale Meme" legitimately
    surfaces adjacent content, and knowing what leaks in is itself a signal)
    but flagged, so analysis can exclude them with one filter.
    """
    parts = [title or "", description or "", channel_title or ""]
    if tags:
        parts.extend(tags)
    haystack = " ".join(parts).lower()
    return any(term.lower() in haystack for term in terms)
