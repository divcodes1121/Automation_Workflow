"""SQLAlchemy 2.0 ORM models for the Clash Royale YouTube dataset.

Five tables, exactly the shape the collection loop needs:

``videos``          one row per YouTube video (the dataset itself)
``channels``        one row per channel, plus its crawl state
``search_queries``  one row per (query, time window) with its resume cursor
``api_progress``    generic key/value cursors + schema stamp
``quota_usage``     per-Pacific-day ledger of units spent

``thumbnails`` is a sixth, optional table: it only has rows once thumbnails
have been downloaded, and it is kept separate so the (large) image metadata
never bloats a videos query.

Everything JSON-ish (tags, topic categories) is stored as a JSON column rather
than a joined table: these are read whole, never queried by element, and
keeping them inline makes the pandas export trivial.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for every dataset table."""


class Channel(Base):
    """A YouTube channel plus the state of our crawl through its uploads."""

    __tablename__ = "channels"

    channel_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str | None] = mapped_column(String(256))
    description: Mapped[str | None] = mapped_column(Text)
    custom_url: Mapped[str | None] = mapped_column(String(128))
    country: Mapped[str | None] = mapped_column(String(8))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    thumbnail_url: Mapped[str | None] = mapped_column(Text)

    subscriber_count: Mapped[int | None] = mapped_column(Integer)
    view_count: Mapped[int | None] = mapped_column(Integer)
    video_count: Mapped[int | None] = mapped_column(Integer)
    uploads_playlist_id: Mapped[str | None] = mapped_column(String(64))

    # Curation / discovery state.
    is_seed: Mapped[bool] = mapped_column(Boolean, default=False)
    # True once the channel is judged to be primarily Clash Royale content.
    is_cr_channel: Mapped[bool] = mapped_column(Boolean, default=False)
    # How many of this channel's videos we have seen in Clash Royale results;
    # this is what promotes a discovered channel to a full uploads crawl.
    cr_hits: Mapped[int] = mapped_column(Integer, default=0)
    # How the channel entered the dataset: "seed" | "discovered" | "manual".
    discovered_via: Mapped[str | None] = mapped_column(String(32))
    # Name-match confidence when a seed name had to be resolved by search.
    resolution_confidence: Mapped[float | None] = mapped_column(Float)

    # Crawl cursor: "pending" | "in_progress" | "complete" | "skipped".
    crawl_state: Mapped[str] = mapped_column(String(16), default="pending")
    crawl_page_token: Mapped[str | None] = mapped_column(Text)
    crawled_video_count: Mapped[int] = mapped_column(Integer, default=0)
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Newest upload timestamp we have already ingested; update() crawls back
    # only as far as this instead of re-walking the whole playlist.
    newest_upload_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    videos: Mapped[list["Video"]] = relationship(back_populates="channel")

    __table_args__ = (
        Index("ix_channels_crawl_state", "crawl_state"),
        Index("ix_channels_is_cr", "is_cr_channel"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Channel {self.channel_id} {self.title!r}>"


class Video(Base):
    """One YouTube video. The unit of the dataset."""

    __tablename__ = "videos"

    video_id: Mapped[str] = mapped_column(String(32), primary_key=True)

    # -- Snippet ---------------------------------------------------------------
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str] | None] = mapped_column(JSON)
    channel_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("channels.channel_id"), index=True
    )
    channel_title: Mapped[str | None] = mapped_column(String(256))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    category_id: Mapped[str | None] = mapped_column(String(8))
    default_language: Mapped[str | None] = mapped_column(String(16))
    default_audio_language: Mapped[str | None] = mapped_column(String(16))
    live_broadcast_content: Mapped[str | None] = mapped_column(String(16))
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    thumbnail_max_url: Mapped[str | None] = mapped_column(Text)

    # -- Content details -------------------------------------------------------
    duration_iso: Mapped[str | None] = mapped_column(String(32))
    duration_seconds: Mapped[int | None] = mapped_column(Integer, index=True)
    definition: Mapped[str | None] = mapped_column(String(8))
    dimension: Mapped[str | None] = mapped_column(String(8))
    caption: Mapped[bool | None] = mapped_column(Boolean)
    licensed_content: Mapped[bool | None] = mapped_column(Boolean)

    # -- Statistics ------------------------------------------------------------
    view_count: Mapped[int | None] = mapped_column(Integer, index=True)
    like_count: Mapped[int | None] = mapped_column(Integer)
    comment_count: Mapped[int | None] = mapped_column(Integer)

    # -- Topic / classification ------------------------------------------------
    topic_categories: Mapped[list[str] | None] = mapped_column(JSON)
    url: Mapped[str | None] = mapped_column(Text)
    is_short: Mapped[bool | None] = mapped_column(Boolean, index=True)
    # Which rule fired: "duration" | "hashtag" | "url" | "duration+hashtag" ...
    short_signal: Mapped[str | None] = mapped_column(String(32))
    # False when no Clash Royale term appears anywhere in the metadata.
    is_on_topic: Mapped[bool | None] = mapped_column(Boolean, index=True)

    # -- Provenance ------------------------------------------------------------
    # "search" | "channel" | "manual" -- how the id first reached us.
    discovered_via: Mapped[str | None] = mapped_column(String(16))
    search_query: Mapped[str | None] = mapped_column(String(256))
    # False until videos.list has filled in duration/statistics for this id.
    is_hydrated: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    stats_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    channel: Mapped["Channel | None"] = relationship(back_populates="videos")

    __table_args__ = (
        Index("ix_videos_short_views", "is_short", "view_count"),
        Index("ix_videos_channel_published", "channel_id", "published_at"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Video {self.video_id} {self.title!r}>"


class SearchQuery(Base):
    """A search term, optionally scoped to a published-at window.

    Windowing exists because ``search.list`` never returns more than roughly
    500 results for a query however many pages you request. Slicing the query
    by date multiplies the reachable ceiling, and each slice keeps its own
    resume cursor.
    """

    __tablename__ = "search_queries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query: Mapped[str] = mapped_column(String(256), index=True)
    published_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    next_page_token: Mapped[str | None] = mapped_column(Text)
    pages_fetched: Mapped[int] = mapped_column(Integer, default=0)
    results_seen: Mapped[int] = mapped_column(Integer, default=0)
    new_videos: Mapped[int] = mapped_column(Integer, default=0)
    quota_spent: Mapped[int] = mapped_column(Integer, default=0)
    # True once the API stops handing back a page token (or the slice is dry).
    exhausted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # Generated combination vs. one of the curated seed terms.
    is_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[int] = mapped_column(Integer, default=100)

    first_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint(
            "query", "published_after", "published_before", name="uq_query_window"
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<SearchQuery {self.query!r} {self.published_after}..{self.published_before}>"


class ApiProgress(Base):
    """Generic resumable key/value cursor store (also holds the schema stamp)."""

    __tablename__ = "api_progress"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class QuotaUsage(Base):
    """Units spent per quota day (Pacific), so a resumed run knows its budget."""

    __tablename__ = "quota_usage"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD (Pacific)
    units: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)
    by_endpoint: Mapped[dict[str, int] | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Thumbnail(Base):
    """A downloaded thumbnail image, with hooks reserved for future CV work."""

    __tablename__ = "thumbnails"

    video_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("videos.video_id"), primary_key=True
    )
    path: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    quality: Mapped[str | None] = mapped_column(String(16))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    bytes: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    downloaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    # Reserved for the future computer-vision slice; written by nothing today.
    dominant_colors: Mapped[list[str] | None] = mapped_column(JSON)
    face_count: Mapped[int | None] = mapped_column(Integer)
    text_area_ratio: Mapped[float | None] = mapped_column(Float)
    brightness: Mapped[float | None] = mapped_column(Float)
    cv_analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
