"""Pure API-dictionary to database-row translation.

Separated from :mod:`youtube_dataset.collector.api` so the mapping can be
tested against captured fixtures with no key, no network and no quota.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from youtube_dataset.collector.shorts import classify_short, is_on_topic, parse_iso8601_duration

__all__ = [
    "parse_channel",
    "parse_search_item",
    "parse_video",
    "pick_thumbnail",
]

# Descending preference: fall back until a size actually exists on the item.
_THUMBNAIL_ORDER = ("maxres", "standard", "high", "medium", "default")


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse an RFC-3339 timestamp into an aware UTC datetime."""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _to_int(value: Any) -> int | None:
    """API counters arrive as strings, and are absent when the owner hides them."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def pick_thumbnail(thumbnails: dict[str, Any] | None, preferred: str = "high") -> str | None:
    """Best available thumbnail URL, preferring ``preferred`` then descending."""
    if not thumbnails:
        return None
    order = [preferred, *(name for name in _THUMBNAIL_ORDER if name != preferred)]
    for name in order:
        entry = thumbnails.get(name)
        if isinstance(entry, dict) and entry.get("url"):
            return str(entry["url"])
    return None


def parse_search_item(item: dict[str, Any], *, query: str) -> dict[str, Any] | None:
    """Map one ``search.list`` result to a thin (un-hydrated) video row.

    Search results carry no duration and no statistics, so the row is marked
    ``is_hydrated=False`` and completed later by a 1-unit ``videos.list`` batch.
    """
    video_id = (item.get("id") or {}).get("videoId")
    if not video_id:
        return None
    snippet = item.get("snippet") or {}
    return {
        "video_id": video_id,
        "title": snippet.get("title"),
        "description": snippet.get("description"),
        "channel_id": snippet.get("channelId"),
        "channel_title": snippet.get("channelTitle"),
        "published_at": _parse_timestamp(snippet.get("publishedAt")),
        "live_broadcast_content": snippet.get("liveBroadcastContent"),
        "thumbnail_url": pick_thumbnail(snippet.get("thumbnails")),
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "discovered_via": "search",
        "search_query": query,
        "is_hydrated": False,
    }


def parse_video(
    item: dict[str, Any],
    *,
    shorts_max_seconds: int = 60,
    topic_terms: Sequence[str] = ("clash royale", "clashroyale"),
    search_query: str | None = None,
    discovered_via: str | None = None,
) -> dict[str, Any] | None:
    """Map one fully hydrated ``videos.list`` item to a video row."""
    video_id = item.get("id")
    if not video_id:
        return None

    snippet = item.get("snippet") or {}
    content = item.get("contentDetails") or {}
    stats = item.get("statistics") or {}
    status = item.get("status") or {}
    topics = item.get("topicDetails") or {}

    tags = snippet.get("tags") or None
    duration_iso = content.get("duration")
    duration_seconds = parse_iso8601_duration(duration_iso)

    is_short, short_signal = classify_short(
        duration_seconds=duration_seconds,
        title=snippet.get("title"),
        description=snippet.get("description"),
        tags=tags,
        max_seconds=shorts_max_seconds,
    )

    row: dict[str, Any] = {
        "video_id": video_id,
        "title": snippet.get("title"),
        "description": snippet.get("description"),
        "tags": tags,
        "channel_id": snippet.get("channelId"),
        "channel_title": snippet.get("channelTitle"),
        "published_at": _parse_timestamp(snippet.get("publishedAt")),
        "category_id": snippet.get("categoryId"),
        "default_language": snippet.get("defaultLanguage"),
        "default_audio_language": snippet.get("defaultAudioLanguage"),
        "live_broadcast_content": snippet.get("liveBroadcastContent"),
        "thumbnail_url": pick_thumbnail(snippet.get("thumbnails")),
        "thumbnail_max_url": pick_thumbnail(snippet.get("thumbnails"), preferred="maxres"),
        "duration_iso": duration_iso,
        "duration_seconds": duration_seconds,
        "definition": content.get("definition"),
        "dimension": content.get("dimension"),
        "caption": _parse_bool(content.get("caption")),
        "licensed_content": content.get("licensedContent"),
        "view_count": _to_int(stats.get("viewCount")),
        "like_count": _to_int(stats.get("likeCount")),
        "comment_count": _to_int(stats.get("commentCount")),
        "topic_categories": topics.get("topicCategories") or None,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "is_short": is_short,
        "short_signal": short_signal,
        "is_on_topic": is_on_topic(
            title=snippet.get("title"),
            description=snippet.get("description"),
            tags=tags,
            channel_title=snippet.get("channelTitle"),
            terms=topic_terms,
        ),
        "is_hydrated": True,
        "stats_updated_at": datetime.now(timezone.utc),
    }
    if search_query:
        row["search_query"] = search_query
    if discovered_via:
        row["discovered_via"] = discovered_via
    # Privacy status is not stored (public-only data), but an unlisted result
    # would be an anomaly worth noticing in the log.
    row["_privacy_status"] = status.get("privacyStatus")
    return row


def parse_channel(item: dict[str, Any]) -> dict[str, Any] | None:
    """Map one ``channels.list`` item to a channel row."""
    channel_id = item.get("id")
    if not channel_id:
        return None
    snippet = item.get("snippet") or {}
    stats = item.get("statistics") or {}
    content = item.get("contentDetails") or {}
    related = content.get("relatedPlaylists") or {}

    return {
        "channel_id": channel_id,
        "title": snippet.get("title"),
        "description": snippet.get("description"),
        "custom_url": snippet.get("customUrl"),
        "country": snippet.get("country"),
        "published_at": _parse_timestamp(snippet.get("publishedAt")),
        "thumbnail_url": pick_thumbnail(snippet.get("thumbnails")),
        "subscriber_count": _to_int(stats.get("subscriberCount")),
        "view_count": _to_int(stats.get("viewCount")),
        "video_count": _to_int(stats.get("videoCount")),
        "uploads_playlist_id": related.get("uploads"),
    }


def _parse_bool(value: Any) -> bool | None:
    """``contentDetails.caption`` is the string "true"/"false"."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "false"}:
            return lowered == "true"
    return None
