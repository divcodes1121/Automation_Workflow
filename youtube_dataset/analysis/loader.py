"""SQLite -> pandas loading, plus the derived columns everything else uses.

One place decides what "the dataset" means for analysis: hydrated rows only
(an un-hydrated row has no duration and no view count, so it would silently
skew every average), and on-topic by default.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd

from youtube_dataset.analysis.text import title_shape

LOGGER = logging.getLogger(__name__)

_VIDEO_SQL = """
SELECT
    video_id, title, description, tags, channel_id, channel_title,
    published_at, category_id, default_language, default_audio_language,
    live_broadcast_content, thumbnail_url, thumbnail_max_url,
    duration_iso, duration_seconds, definition, dimension, caption,
    licensed_content, view_count, like_count, comment_count,
    topic_categories, url, is_short, short_signal, is_on_topic,
    discovered_via, search_query, is_hydrated,
    first_seen_at, last_updated_at, stats_updated_at
FROM videos
"""

_CHANNEL_SQL = """
SELECT
    channel_id, title, description, custom_url, country, published_at,
    subscriber_count, view_count, video_count, uploads_playlist_id,
    is_seed, is_cr_channel, cr_hits, discovered_via, resolution_confidence,
    crawl_state, crawled_video_count, last_crawled_at
FROM channels
"""


class EmptyDatasetError(RuntimeError):
    """Raised when analysis is asked to run on a dataset with no usable rows."""


def _connect(database_path: Path):
    """Read-only SQLite connection (never mutates the collected data)."""
    import sqlite3  # noqa: PLC0415 - stdlib, kept local to the data layer

    if not database_path.exists():
        raise EmptyDatasetError(
            f"no dataset at {database_path}. Run 'python youtube_dataset/collect.py' "
            "from a command prompt first."
        )
    uri = f"file:{database_path.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _parse_json_column(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def load_videos(
    database_path: Path,
    *,
    hydrated_only: bool = True,
    on_topic_only: bool = True,
    include_shape: bool = True,
) -> pd.DataFrame:
    """Load videos into a DataFrame with derived title/engagement columns."""
    with _connect(database_path) as connection:
        frame = pd.read_sql_query(_VIDEO_SQL, connection)

    if frame.empty:
        raise EmptyDatasetError("the videos table is empty -- nothing to analyse")

    if hydrated_only:
        frame = frame[frame["is_hydrated"] == 1]
    if on_topic_only and "is_on_topic" in frame.columns:
        # Rows collected before topic flagging existed are None; keep them.
        frame = frame[frame["is_on_topic"].isna() | (frame["is_on_topic"] == 1)]

    if frame.empty:
        raise EmptyDatasetError(
            "no hydrated, on-topic rows. Run the collector's hydrate phase "
            "('python youtube_dataset/collect.py --phases hydrate')."
        )

    frame = frame.reset_index(drop=True)
    frame["tags"] = frame["tags"].map(_parse_json_column)
    frame["topic_categories"] = frame["topic_categories"].map(_parse_json_column)
    frame["published_at"] = pd.to_datetime(frame["published_at"], errors="coerce", utc=True)
    frame["title"] = frame["title"].fillna("")

    for column in ("is_short", "caption", "licensed_content", "is_on_topic"):
        if column in frame.columns:
            frame[column] = frame[column].astype("boolean")

    for column in ("view_count", "like_count", "comment_count", "duration_seconds"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")

    # Derived time columns -- upload-trend analysis needs them everywhere.
    frame["published_year"] = frame["published_at"].dt.year
    frame["published_month"] = frame["published_at"].dt.month
    frame["published_weekday"] = frame["published_at"].dt.day_name()
    frame["published_hour"] = frame["published_at"].dt.hour
    frame["tag_count"] = frame["tags"].map(len)

    # Engagement ratios; views can be zero or missing, so guard the division.
    views = frame["view_count"]
    frame["like_rate"] = (frame["like_count"] / views).where(views > 0)
    frame["comment_rate"] = (frame["comment_count"] / views).where(views > 0)

    frame["relative_views"] = _relative_views(frame)

    if include_shape:
        shape = pd.DataFrame([title_shape(value) for value in frame["title"]])
        frame = pd.concat([frame, shape], axis=1)

    LOGGER.info("loaded %d videos for analysis", len(frame))
    return frame


# A peer group must hold at least this many videos before its median is
# trusted; below it the comparison falls back to a wider group.
_MIN_PEER_GROUP = 5


def _relative_views(frame: pd.DataFrame) -> pd.Series:
    """Views relative to the video's own channel in its own year.

    This is the single most important column in the analysis, and the reason
    is visible in the raw data: 2016 uploads average roughly 28x the views of
    2026 uploads, and the largest channel in the set averages over 100x the
    smallest. Measured against a global median, a word's "view index" would
    therefore report *who posted it and when* rather than anything about the
    title -- 2016-era vocabulary ("emotes", "chest", "TV") scores enormously
    simply because 2016 was a bigger year for the game.

    Dividing by the median of the same channel in the same year removes both
    effects at once, and largely removes a third: a non-English channel is now
    compared against itself, so its language stops looking like a handicap.

    A value of 1.0 means "typical for that creator that year"; 2.0 means the
    title did twice its peers. Groups smaller than ``_MIN_PEER_GROUP`` fall
    back to the channel median, then to the global median, so a thin slice
    cannot manufacture an extreme ratio.
    """
    views = frame["view_count"]
    valid = views.where(views > 0)

    by_channel_year = valid.groupby(
        [frame["channel_id"], frame["published_year"]], dropna=False
    )
    group_median = by_channel_year.transform("median")
    group_size = by_channel_year.transform("size")

    by_channel = valid.groupby(frame["channel_id"], dropna=False)
    channel_median = by_channel.transform("median")

    global_median = valid.median()

    baseline = group_median.where(group_size >= _MIN_PEER_GROUP, channel_median)
    baseline = baseline.fillna(global_median)
    baseline = baseline.where(baseline > 0)

    return (valid / baseline).astype("float64")


def load_channels(database_path: Path) -> pd.DataFrame:
    """Load the channels table."""
    with _connect(database_path) as connection:
        frame = pd.read_sql_query(_CHANNEL_SQL, connection)
    if frame.empty:
        return frame
    frame["published_at"] = pd.to_datetime(frame["published_at"], errors="coerce", utc=True)
    for column in ("subscriber_count", "view_count", "video_count", "cr_hits"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame


def dataset_summary(database_path: Path) -> dict[str, Any]:
    """Cheap counts for the CLI status line (no full DataFrame load)."""
    import sqlite3  # noqa: PLC0415

    if not database_path.exists():
        return {"exists": False}
    uri = f"file:{database_path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        cursor = connection.cursor()

        def scalar(sql: str) -> int:
            try:
                return int(cursor.execute(sql).fetchone()[0])
            except sqlite3.Error:
                return 0

        return {
            "exists": True,
            "videos": scalar("SELECT COUNT(*) FROM videos"),
            "hydrated": scalar("SELECT COUNT(*) FROM videos WHERE is_hydrated=1"),
            "shorts": scalar("SELECT COUNT(*) FROM videos WHERE is_short=1"),
            "channels": scalar("SELECT COUNT(*) FROM channels"),
            "thumbnails": scalar("SELECT COUNT(*) FROM thumbnails"),
            "query_slices": scalar("SELECT COUNT(*) FROM search_queries"),
            "query_slices_done": scalar(
                "SELECT COUNT(*) FROM search_queries WHERE exhausted=1"
            ),
        }
