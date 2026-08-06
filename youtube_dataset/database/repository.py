"""Data-access layer.

All writes go through here so de-duplication, "never overwrite a good value
with a null" merging, and resume bookkeeping live in exactly one place. The
repository owns a session and is used by both the (online) collector and the
(offline) analysis loaders; it imports nothing that touches the network.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from youtube_dataset.database.models import (
    ApiProgress,
    Channel,
    QuotaUsage,
    SearchQuery,
    Thumbnail,
    Video,
)
from youtube_dataset.database.session import session_factory

LOGGER = logging.getLogger(__name__)

# Columns that must never be clobbered by a later, thinner sighting of the same
# video (a search result carries no duration/statistics, for example).
_PRESERVE_IF_NULL = (
    "duration_seconds",
    "duration_iso",
    "view_count",
    "like_count",
    "comment_count",
    "tags",
    "topic_categories",
    "category_id",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DatasetRepository:
    """Session-scoped persistence API for the dataset."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._session: Session = session_factory(engine)()

    # -- lifecycle ------------------------------------------------------------

    @property
    def session(self) -> Session:
        return self._session

    def commit(self) -> None:
        self._session.commit()

    def rollback(self) -> None:
        self._session.rollback()

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "DatasetRepository":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        if exc_type is None:
            self._session.commit()
        else:
            self._session.rollback()
        self._session.close()

    # -- videos ---------------------------------------------------------------

    def existing_video_ids(self, video_ids: Iterable[str]) -> set[str]:
        """Return the subset of ``video_ids`` already present in the database."""
        ids = list(dict.fromkeys(video_ids))
        found: set[str] = set()
        # SQLite caps parameters per statement; chunk generously below the limit.
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            rows = self._session.execute(
                select(Video.video_id).where(Video.video_id.in_(chunk))
            ).scalars()
            found.update(rows)
        return found

    def upsert_video(self, values: dict[str, Any], *, thin: bool = False) -> tuple[Video, bool]:
        """Insert or merge one video row. Returns ``(row, created)``.

        ``thin=True`` marks a payload built from a ``search.list`` result. Those
        carry a description truncated by YouTube to ~160 characters, no
        duration and no statistics, so against an already-hydrated row they may
        only FILL BLANKS -- never overwrite. Without this a search sighting of a
        video we already have would shorten its description and reset it to
        un-hydrated, costing a pointless re-fetch and silently degrading the
        dataset.
        """
        video_id = values["video_id"]
        row = self._session.get(Video, video_id)
        created = row is None
        if row is None:
            row = Video(video_id=video_id)
            self._session.add(row)

        fill_only = thin and not created and bool(row.is_hydrated)

        for key, value in values.items():
            if key == "video_id":
                continue
            if not hasattr(row, key):
                continue
            if value is None and key in _PRESERVE_IF_NULL:
                continue
            if value is None and getattr(row, key) is not None:
                # A thin sighting must not erase a rich one.
                continue
            if fill_only and getattr(row, key) is not None:
                continue
            setattr(row, key, value)

        # Hydration is a one-way latch: nothing may un-hydrate a full record.
        if not created and values.get("is_hydrated") is False and row.is_hydrated:
            row.is_hydrated = True

        row.last_updated_at = _utcnow()
        return row, created

    def mark_stats_updated(self, video_id: str) -> None:
        self._session.execute(
            update(Video)
            .where(Video.video_id == video_id)
            .values(stats_updated_at=_utcnow())
        )

    def unhydrated_video_ids(self, limit: int | None = None) -> list[str]:
        """Ids seen in search results that videos.list has not yet filled in."""
        stmt = select(Video.video_id).where(Video.is_hydrated.is_(False))
        if limit:
            stmt = stmt.limit(limit)
        return list(self._session.execute(stmt).scalars())

    def stale_video_ids(self, older_than_days: int, limit: int | None = None) -> list[str]:
        """Hydrated ids whose statistics are older than ``older_than_days``."""
        cutoff = _utcnow() - timedelta(days=older_than_days)
        stmt = (
            select(Video.video_id)
            .where(Video.is_hydrated.is_(True))
            .where(
                (Video.stats_updated_at.is_(None)) | (Video.stats_updated_at < cutoff)
            )
            .order_by(Video.stats_updated_at.asc().nulls_first())
        )
        if limit:
            stmt = stmt.limit(limit)
        return list(self._session.execute(stmt).scalars())

    def video_count(self) -> int:
        return int(self._session.execute(select(func.count(Video.video_id))).scalar_one())

    def hydrated_count(self) -> int:
        return int(
            self._session.execute(
                select(func.count(Video.video_id)).where(Video.is_hydrated.is_(True))
            ).scalar_one()
        )

    def videos_missing_thumbnail(self, limit: int) -> list[tuple[str, str | None, str | None]]:
        """(video_id, thumbnail_url, thumbnail_max_url) for un-downloaded images."""
        downloaded = select(Thumbnail.video_id)
        stmt = (
            select(Video.video_id, Video.thumbnail_url, Video.thumbnail_max_url)
            .where(Video.video_id.not_in(downloaded))
            .where(Video.thumbnail_url.is_not(None))
            .order_by(Video.view_count.desc().nulls_last())
            .limit(limit)
        )
        return [tuple(row) for row in self._session.execute(stmt).all()]  # type: ignore[misc]

    # -- channels -------------------------------------------------------------

    def get_channel(self, channel_id: str) -> Channel | None:
        return self._session.get(Channel, channel_id)

    def upsert_channel(self, values: dict[str, Any]) -> tuple[Channel, bool]:
        """Insert or merge one channel row. Returns ``(row, created)``."""
        channel_id = values["channel_id"]
        row = self._session.get(Channel, channel_id)
        created = row is None
        if row is None:
            row = Channel(channel_id=channel_id)
            self._session.add(row)

        for key, value in values.items():
            if key == "channel_id":
                continue
            if not hasattr(row, key):
                continue
            if value is None and getattr(row, key) is not None:
                continue
            setattr(row, key, value)

        row.last_updated_at = _utcnow()
        return row, created

    def ensure_channel(self, channel_id: str, channel_title: str | None = None) -> Channel:
        """Create a bare channel row if absent, WITHOUT counting a hit.

        ``videos.channel_id`` is a real foreign key, so a video row cannot be
        written before its channel exists. This is the "just make the parent
        row exist" version, used on paths where the sighting should not also
        count toward the discovery threshold.
        """
        row = self._session.get(Channel, channel_id)
        if row is None:
            row = Channel(
                channel_id=channel_id,
                title=channel_title,
                discovered_via="discovered",
                crawl_state="pending",
                cr_hits=0,
            )
            self._session.add(row)
            self._session.flush()
        elif channel_title and not row.title:
            row.title = channel_title
        return row

    def note_channel_hit(self, channel_id: str, channel_title: str | None) -> Channel:
        """Record that a Clash Royale video was seen from ``channel_id``."""
        row = self._session.get(Channel, channel_id)
        if row is None:
            row = Channel(
                channel_id=channel_id,
                title=channel_title,
                discovered_via="discovered",
                crawl_state="pending",
                cr_hits=0,
            )
            self._session.add(row)
        row.cr_hits = (row.cr_hits or 0) + 1
        if channel_title and not row.title:
            row.title = channel_title
        return row

    def channels_to_crawl(self, threshold: int, limit: int | None = None) -> list[Channel]:
        """Channels awaiting (or mid-) crawl, seeds first, then most CR hits."""
        stmt = (
            select(Channel)
            .where(Channel.crawl_state.in_(("pending", "in_progress")))
            .where((Channel.is_seed.is_(True)) | (Channel.cr_hits >= threshold))
            .order_by(Channel.is_seed.desc(), Channel.cr_hits.desc())
        )
        if limit:
            stmt = stmt.limit(limit)
        return list(self._session.execute(stmt).scalars())

    def channels_for_update(self, limit: int | None = None) -> list[Channel]:
        """Fully crawled channels, least recently checked first.

        These are re-walked from the top of the uploads playlist by the update
        command, which stops as soon as it reaches ids it already has.
        """
        stmt = (
            select(Channel)
            .where(Channel.crawl_state == "complete")
            .where(Channel.uploads_playlist_id.is_not(None))
            .order_by(Channel.last_crawled_at.asc().nulls_first())
        )
        if limit:
            stmt = stmt.limit(limit)
        return list(self._session.execute(stmt).scalars())

    def channels_needing_details(self, limit: int | None = None) -> list[Channel]:
        """Channels with no uploads playlist id yet (never hit channels.list)."""
        stmt = select(Channel).where(Channel.uploads_playlist_id.is_(None))
        if limit:
            stmt = stmt.limit(limit)
        return list(self._session.execute(stmt).scalars())

    def channel_count(self) -> int:
        return int(self._session.execute(select(func.count(Channel.channel_id))).scalar_one())

    # -- search queries -------------------------------------------------------

    def get_or_create_query(
        self,
        query: str,
        *,
        published_after: datetime | None,
        published_before: datetime | None,
        is_generated: bool = False,
        priority: int = 100,
    ) -> SearchQuery:
        stmt = (
            select(SearchQuery)
            .where(SearchQuery.query == query)
            .where(SearchQuery.published_after == published_after)
            .where(SearchQuery.published_before == published_before)
        )
        row = self._session.execute(stmt).scalars().first()
        if row is None:
            row = SearchQuery(
                query=query,
                published_after=published_after,
                published_before=published_before,
                is_generated=is_generated,
                priority=priority,
            )
            self._session.add(row)
            self._session.flush()
        return row

    def pending_queries(self, limit: int | None = None) -> list[SearchQuery]:
        """Unexhausted query slices, highest priority (lowest number) first."""
        stmt = (
            select(SearchQuery)
            .where(SearchQuery.exhausted.is_(False))
            .order_by(
                SearchQuery.priority.asc(),
                SearchQuery.pages_fetched.asc(),
                SearchQuery.published_after.desc().nulls_last(),
            )
        )
        if limit:
            stmt = stmt.limit(limit)
        return list(self._session.execute(stmt).scalars())

    def query_count(self) -> tuple[int, int]:
        """Return ``(total slices, exhausted slices)``."""
        total = int(self._session.execute(select(func.count(SearchQuery.id))).scalar_one())
        done = int(
            self._session.execute(
                select(func.count(SearchQuery.id)).where(SearchQuery.exhausted.is_(True))
            ).scalar_one()
        )
        return total, done

    # -- thumbnails -----------------------------------------------------------

    def upsert_thumbnail(self, values: dict[str, Any]) -> Thumbnail:
        row = self._session.get(Thumbnail, values["video_id"])
        if row is None:
            row = Thumbnail(video_id=values["video_id"], path=values["path"])
            self._session.add(row)
        for key, value in values.items():
            if key == "video_id" or not hasattr(row, key):
                continue
            setattr(row, key, value)
        return row

    def thumbnail_count(self) -> int:
        return int(self._session.execute(select(func.count(Thumbnail.video_id))).scalar_one())

    # -- generic progress -----------------------------------------------------

    def get_progress(self, key: str) -> ApiProgress | None:
        return self._session.get(ApiProgress, key)

    def set_progress(
        self, key: str, value: str | None = None, payload: dict[str, Any] | None = None
    ) -> ApiProgress:
        row = self._session.get(ApiProgress, key)
        if row is None:
            row = ApiProgress(key=key)
            self._session.add(row)
        row.value = value
        row.payload = payload
        row.updated_at = _utcnow()
        return row

    # -- quota ledger ---------------------------------------------------------

    def quota_for_day(self, day: str) -> QuotaUsage:
        row = self._session.get(QuotaUsage, day)
        if row is None:
            row = QuotaUsage(day=day, units=0, calls=0, by_endpoint={})
            self._session.add(row)
            self._session.flush()
        return row

    def record_quota(self, day: str, endpoint: str, units: int) -> int:
        """Add ``units`` to ``day``'s ledger; return the new day total."""
        row = self.quota_for_day(day)
        row.units = (row.units or 0) + units
        row.calls = (row.calls or 0) + 1
        by_endpoint = dict(row.by_endpoint or {})
        by_endpoint[endpoint] = by_endpoint.get(endpoint, 0) + units
        row.by_endpoint = by_endpoint
        row.updated_at = _utcnow()
        return int(row.units)

    def recent_quota(self, days: int = 7) -> Sequence[QuotaUsage]:
        stmt = select(QuotaUsage).order_by(QuotaUsage.day.desc()).limit(days)
        return list(self._session.execute(stmt).scalars())
