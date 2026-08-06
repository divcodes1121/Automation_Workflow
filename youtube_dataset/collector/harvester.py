"""The collection orchestrator.

Strategy, in one paragraph: ``search.list`` costs 100 units per 50 results
while ``playlistItems.list`` costs 1 unit per 50, so search is used purely as a
*discovery* instrument -- to find the channels that make Clash Royale content --
and the bulk of the dataset is then pulled from those channels' uploads
playlists at a hundredth of the price. Hydration (``videos.list``) is also 1
unit per 50, so a full record with duration and statistics costs essentially
nothing once the ids are known.

Every phase is resumable. Search slices keep their page token, channels keep
their playlist cursor, and un-hydrated ids simply stay flagged until a later
run fills them in. Running out of quota is an ordinary outcome, not an error:
the run stops cleanly, the cursors are committed, and the next run continues.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from youtube_dataset.collector.api import ApiError, YouTubeApi
from youtube_dataset.collector.parsers import parse_channel, parse_search_item, parse_video
from youtube_dataset.collector.queries import build_catalogue, expand_windows
from youtube_dataset.collector.quota import QuotaExceeded, QuotaTracker
from youtube_dataset.collector.seed_channels import resolve_seed_channels
from youtube_dataset.config.settings import DatasetSettings
from youtube_dataset.database.repository import DatasetRepository

LOGGER = logging.getLogger(__name__)


@dataclass
class CollectionReport:
    """What one collection run actually did."""

    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None
    phases_run: list[str] = field(default_factory=list)
    new_videos: int = 0
    updated_videos: int = 0
    hydrated_videos: int = 0
    new_channels: int = 0
    channels_crawled: int = 0
    search_pages: int = 0
    quota_spent: int = 0
    quota_remaining: int = 0
    stopped_on_quota: bool = False
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(),
            "finished_at": (self.finished_at or datetime.now(timezone.utc)).isoformat(),
            "phases_run": self.phases_run,
            "new_videos": self.new_videos,
            "updated_videos": self.updated_videos,
            "hydrated_videos": self.hydrated_videos,
            "new_channels": self.new_channels,
            "channels_crawled": self.channels_crawled,
            "search_pages": self.search_pages,
            "quota_spent": self.quota_spent,
            "quota_remaining": self.quota_remaining,
            "stopped_on_quota": self.stopped_on_quota,
            "warnings": self.warnings,
        }


class Collector:
    """Runs the collection phases against one database."""

    def __init__(
        self,
        settings: DatasetSettings,
        repository: DatasetRepository,
        quota: QuotaTracker,
        api: YouTubeApi,
    ) -> None:
        self._settings = settings
        self._repo = repository
        self._quota = quota
        self._api = api
        self._report = CollectionReport()

    # -- public API -----------------------------------------------------------

    def run(
        self,
        *,
        phases: Sequence[str] = ("seeds", "channels", "search", "hydrate"),
        max_channels: int | None = None,
        max_search_pages: int | None = None,
        include_generated_queries: bool = True,
    ) -> CollectionReport:
        """Execute ``phases`` in order until they finish or quota runs out."""
        try:
            for phase in phases:
                self._report.phases_run.append(phase)
                LOGGER.info("--- phase: %s (quota left %d) ---", phase, self._quota.remaining())
                if phase == "seeds":
                    self._phase_seeds()
                elif phase == "queries":
                    self._phase_queries(include_generated_queries)
                elif phase == "channels":
                    self._phase_channels(max_channels)
                elif phase == "search":
                    self._phase_search(max_search_pages, include_generated_queries)
                elif phase == "new_uploads":
                    self._phase_new_uploads(max_channels)
                elif phase == "hydrate":
                    self._phase_hydrate()
                elif phase == "refresh":
                    self._phase_refresh()
                else:
                    raise ValueError(f"unknown phase '{phase}'")
        except QuotaExceeded as exc:
            LOGGER.warning("stopping: %s", exc)
            self._report.stopped_on_quota = True
            self._report.warnings.append(str(exc))
        finally:
            # A failed flush leaves the session unusable until it is rolled
            # back, so a bare commit() here would mask the real exception with
            # PendingRollbackError and lose the run report as well.
            try:
                self._repo.commit()
            except Exception as exc:  # noqa: BLE001 - reported, never raised
                LOGGER.warning("final commit failed (%s); rolling back", exc)
                self._repo.rollback()
                self._report.warnings.append(f"final commit failed: {exc}")
            self._report.finished_at = datetime.now(timezone.utc)
            self._report.quota_spent = self._quota.spent_this_run
            self._report.quota_remaining = self._quota.remaining()

        return self._report

    # -- phases ---------------------------------------------------------------

    def _phase_seeds(self) -> None:
        """Resolve curated channel names to ids and queue them for crawling."""
        before = self._repo.channel_count()
        resolved = resolve_seed_channels(self._api, self._repo)
        missing = [name for name, value in resolved.items() if value is None]
        if missing:
            self._report.warnings.append(
                "unresolved seed channels: " + ", ".join(sorted(missing))
            )
        self._report.new_channels += max(0, self._repo.channel_count() - before)

    def _phase_queries(self, include_generated: bool) -> None:
        """Materialise the (query x time window) work list into the database."""
        catalogue = build_catalogue(
            include_generated=include_generated,
            card_dirs=(
                self._settings.project_root / "assets" / "cards",
                self._settings.project_root / "assets" / "Evolutions",
            ),
        )
        windows = expand_windows(
            start_year=self._settings.search_start_year,
            window_days=self._settings.search_window_days,
        )
        created = 0
        for query, priority, generated in catalogue:
            for after, before in windows:
                row = self._repo.get_or_create_query(
                    query,
                    published_after=after,
                    published_before=before,
                    is_generated=generated,
                    priority=priority,
                )
                if row.pages_fetched == 0 and row.first_run_at is None:
                    created += 1
        self._repo.commit()
        LOGGER.info(
            "query catalogue: %d terms x %d windows (%d slices pending)",
            len(catalogue),
            len(windows),
            created,
        )

    def _phase_channels(self, max_channels: int | None) -> None:
        """Crawl uploads playlists -- the cheap path to bulk volume."""
        self._fill_channel_details()

        channels = self._repo.channels_to_crawl(
            self._settings.channel_discovery_threshold, limit=max_channels
        )
        if not channels:
            LOGGER.info("no channels queued for crawling")
            return

        for channel in channels:
            if not channel.uploads_playlist_id:
                LOGGER.warning("channel %s has no uploads playlist; skipping", channel.channel_id)
                channel.crawl_state = "skipped"
                continue
            LOGGER.info(
                "crawling %s (%s), already have %d",
                channel.title,
                channel.channel_id,
                channel.crawled_video_count,
            )
            self._crawl_channel(channel)
            self._repo.commit()
            self._report.channels_crawled += 1

    def _phase_search(self, max_pages: int | None, include_generated: bool) -> None:
        """Spend the search share of the budget on discovery."""
        total, done = self._repo.query_count()
        if total == 0:
            self._phase_queries(include_generated)

        search_cost = self._settings.quota_cost("search.list")
        share_budget = int(self._quota.remaining() * self._settings.search_budget_share)
        allowed_pages = max(0, share_budget // search_cost)
        if max_pages is not None:
            allowed_pages = min(allowed_pages, max_pages)
        if allowed_pages == 0 and self._quota.can_afford("search.list") and max_pages != 0:
            # The share rounds to zero on a small budget. Doing literally
            # nothing when a page is affordable and search was asked for is
            # more confusing than useful, so allow one.
            allowed_pages = 1
        if allowed_pages == 0:
            LOGGER.info("search share of the budget is zero; skipping search phase")
            return

        LOGGER.info("search phase: up to %d pages (%d units)", allowed_pages, allowed_pages * search_cost)

        pages = 0
        while pages < allowed_pages:
            slices = self._repo.pending_queries(limit=25)
            if not slices:
                LOGGER.info("every query slice is exhausted")
                break
            progressed = False
            for slice_row in slices:
                if pages >= allowed_pages:
                    break
                if not self._quota.can_afford("search.list"):
                    raise QuotaExceeded("search budget exhausted for today")
                self._search_one_page(slice_row)
                pages += 1
                progressed = True
                self._repo.commit()
            if not progressed:
                break

        self._report.search_pages += pages

    def _phase_new_uploads(self, max_channels: int | None) -> None:
        """Pick up uploads published since a channel was last fully crawled.

        Walks the uploads playlist from the newest end and stops on the first
        page that contains nothing new -- typically one 1-unit call per channel.
        """
        channels = self._repo.channels_for_update(limit=max_channels)
        if not channels:
            LOGGER.info("no fully crawled channels to check for new uploads")
            return
        LOGGER.info("checking %d channels for new uploads", len(channels))
        for channel in channels:
            self._crawl_channel(channel, stop_at_known=True)
            self._repo.commit()
            self._report.channels_crawled += 1

    def _phase_hydrate(self) -> None:
        """Fill in duration/statistics for ids seen only in search results."""
        pending = self._repo.unhydrated_video_ids()
        if not pending:
            LOGGER.info("nothing to hydrate")
            return
        LOGGER.info("hydrating %d videos (%d units)", len(pending), (len(pending) + 49) // 50)
        self._hydrate_ids(pending)

    def _phase_refresh(self) -> None:
        """Re-pull statistics for rows whose counters have gone stale."""
        stale = self._repo.stale_video_ids(self._settings.refresh_after_days)
        if not stale:
            LOGGER.info("no stale statistics to refresh")
            return
        LOGGER.info("refreshing %d videos (%d units)", len(stale), (len(stale) + 49) // 50)
        self._hydrate_ids(stale, refresh=True)

    # -- phase internals ------------------------------------------------------

    def _fill_channel_details(self) -> None:
        """Batch ``channels.list`` for channels lacking an uploads playlist."""
        pending = self._repo.channels_needing_details()
        # Only bother with channels that have earned a crawl.
        threshold = self._settings.channel_discovery_threshold
        pending = [
            channel
            for channel in pending
            if channel.is_seed or (channel.cr_hits or 0) >= threshold
        ]
        if not pending:
            return

        for start in range(0, len(pending), 50):
            batch = pending[start : start + 50]
            if not self._quota.can_afford("channels.list"):
                raise QuotaExceeded("no quota left for channel details")
            response = self._api.channels(channel_ids=[c.channel_id for c in batch])
            for item in response.get("items", []):
                values = parse_channel(item)
                if values:
                    self._repo.upsert_channel(values)
            self._repo.commit()

    def _crawl_channel(self, channel: Any, *, stop_at_known: bool = False) -> None:
        """Walk one uploads playlist, hydrating each page of new ids as it goes.

        With ``stop_at_known`` the walk starts at the newest upload and stops on
        the first page containing nothing new -- the incremental update path.
        """
        if stop_at_known:
            page_token = None
        else:
            channel.crawl_state = "in_progress"
            page_token = channel.crawl_page_token
        cap = self._settings.max_videos_per_channel

        while True:
            if not self._quota.can_afford("playlistItems.list"):
                raise QuotaExceeded("no quota left for playlist pages")

            response = self._api.playlist_items(
                channel.uploads_playlist_id, page_token=page_token
            )
            items = response.get("items", [])
            video_ids: list[str] = []
            for item in items:
                content = item.get("contentDetails") or {}
                video_id = content.get("videoId")
                if video_id:
                    video_ids.append(video_id)

            # Only ids we have never hydrated cost anything here; re-crawling a
            # channel therefore stays cheap. Refreshing counters on known rows
            # is the separate job of the "refresh" phase (the update command).
            known = self._repo.existing_video_ids(video_ids)
            new_ids = [vid for vid in video_ids if vid not in known]
            if new_ids:
                self._hydrate_ids(new_ids, source_channel=channel.channel_id)

            channel.last_crawled_at = datetime.now(timezone.utc)
            page_token = response.get("nextPageToken")

            if stop_at_known:
                LOGGER.debug(
                    "  %s: update page (+%d new of %d)",
                    channel.channel_id,
                    len(new_ids),
                    len(video_ids),
                )
                # Uploads playlists are newest-first, so a page with nothing
                # new means everything older is already in the database.
                if not new_ids or not page_token:
                    break
                self._repo.commit()
                continue

            channel.crawled_video_count = (channel.crawled_video_count or 0) + len(video_ids)
            channel.crawl_page_token = page_token
            self._repo.commit()

            LOGGER.debug(
                "  %s: page done (+%d ids, %d new)",
                channel.channel_id,
                len(video_ids),
                len(new_ids),
            )

            if not page_token:
                channel.crawl_state = "complete"
                channel.crawl_page_token = None
                break
            if cap and channel.crawled_video_count >= cap:
                LOGGER.info("  %s: hit per-channel cap %d", channel.channel_id, cap)
                break

    def _search_one_page(self, slice_row: Any) -> None:
        """Fetch one page of one query slice and record thin video rows."""
        try:
            response = self._api.search(
                slice_row.query,
                page_token=slice_row.next_page_token,
                published_after=slice_row.published_after,
                published_before=slice_row.published_before,
            )
        except ApiError as exc:
            LOGGER.warning("search failed for %r: %s", slice_row.query, exc)
            slice_row.exhausted = True
            self._report.warnings.append(f"search failed: {slice_row.query}: {exc}")
            return

        items = response.get("items", [])
        now = datetime.now(timezone.utc)
        new_count = 0

        for item in items:
            values = parse_search_item(item, query=slice_row.query)
            if not values:
                continue
            # The channel row MUST exist before the video row: videos.channel_id
            # is a real foreign key, and inserting the video first fails the
            # constraint on autoflush for any channel we have not seen before --
            # which is most of them during discovery.
            if values.get("channel_id"):
                self._repo.note_channel_hit(values["channel_id"], values.get("channel_title"))
            # thin=True: a search snippet has a truncated description and no
            # duration/statistics, so it may only fill blanks on a known row.
            _row, created = self._repo.upsert_video(values, thin=True)
            if created:
                new_count += 1
                self._report.new_videos += 1
            else:
                self._report.updated_videos += 1

        slice_row.results_seen = (slice_row.results_seen or 0) + len(items)
        slice_row.new_videos = (slice_row.new_videos or 0) + new_count
        slice_row.pages_fetched = (slice_row.pages_fetched or 0) + 1
        slice_row.quota_spent = (slice_row.quota_spent or 0) + self._settings.quota_cost(
            "search.list"
        )
        slice_row.last_run_at = now
        if slice_row.first_run_at is None:
            slice_row.first_run_at = now

        token = response.get("nextPageToken")
        slice_row.next_page_token = token
        if not token or not items:
            slice_row.exhausted = True

    def _hydrate_ids(
        self,
        video_ids: Sequence[str],
        *,
        source_channel: str | None = None,
        refresh: bool = False,
    ) -> None:
        """``videos.list`` in batches of 50 -- 1 unit each, the cheap workhorse."""
        unique = list(dict.fromkeys(video_ids))
        for start in range(0, len(unique), 50):
            batch = unique[start : start + 50]
            if not self._quota.can_afford("videos.list"):
                raise QuotaExceeded("no quota left for video hydration")

            response = self._api.videos(batch)
            items = response.get("items", [])
            for item in items:
                values = parse_video(
                    item,
                    shorts_max_seconds=self._settings.shorts_max_seconds,
                    topic_terms=self._settings.topic_terms,
                    discovered_via="channel" if source_channel else None,
                )
                if not values:
                    continue
                values.pop("_privacy_status", None)
                # Same foreign-key ordering rule as the search path: the parent
                # channel row has to exist first. Not a "hit" -- hydration is
                # not a discovery signal, so it must not move the threshold.
                if values.get("channel_id"):
                    self._repo.ensure_channel(values["channel_id"], values.get("channel_title"))
                _row, created = self._repo.upsert_video(values)
                if created:
                    self._report.new_videos += 1
                elif refresh:
                    self._report.updated_videos += 1
                self._report.hydrated_videos += 1

            returned = {item.get("id") for item in items}
            missing = [vid for vid in batch if vid not in returned]
            if missing:
                # Deleted or private since discovery: mark hydrated so the id
                # is not retried on every future run.
                for video_id in missing:
                    self._repo.upsert_video({"video_id": video_id, "is_hydrated": True})
                LOGGER.debug("%d ids returned nothing (deleted/private)", len(missing))

            self._repo.commit()
