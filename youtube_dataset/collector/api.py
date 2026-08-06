"""Thin, quota-aware wrapper around the YouTube Data API v3.

Responsibilities kept deliberately narrow: authenticate with an API key, spend
quota through the tracker, retry the transient failures, and hand back raw API
dictionaries. Parsing lives in :mod:`youtube_dataset.collector.parsers` so it
can be unit-tested with fixtures and no network.

The google client libraries are imported lazily, exactly like
``backend/services/uploader.py`` does, so that merely importing this module
does not require them (and so the offline entry points can never drag them in).
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Iterable, Iterator, Sequence
from datetime import datetime
from typing import Any

from youtube_dataset.collector.quota import QuotaExceeded, QuotaTracker
from youtube_dataset.config.settings import DatasetSettings

LOGGER = logging.getLogger(__name__)

# HTTP statuses worth retrying. 403 is deliberately excluded from the blanket
# retry: it is usually quotaExceeded or a disabled key, which retrying cannot fix.
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class ApiError(RuntimeError):
    """A YouTube API call failed in a way retrying will not fix."""


class ApiKeyMissing(ApiError):
    """No ``YOUTUBE_API_KEY`` is configured."""


class YouTubeApi:
    """Quota-metered access to the handful of endpoints collection needs."""

    def __init__(self, settings: DatasetSettings, quota: QuotaTracker) -> None:
        if not settings.api_key:
            raise ApiKeyMissing(
                "YOUTUBE_API_KEY is not set. Create a Data API v3 key in Google "
                "Cloud Console and add YOUTUBE_API_KEY=... to the .env file. "
                "Prefer a Cloud project separate from the uploader's, so "
                "collection cannot spend the daily upload quota."
            )
        self._settings = settings
        self._quota = quota
        self._service: Any | None = None
        self._last_call = 0.0

    # -- plumbing -------------------------------------------------------------

    @property
    def service(self) -> Any:
        """Lazily built googleapiclient service."""
        if self._service is None:
            try:
                from googleapiclient.discovery import build  # noqa: PLC0415
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise ApiError(
                    "google-api-python-client is not installed. "
                    "Run: pip install google-api-python-client"
                ) from exc
            self._service = build(
                "youtube",
                "v3",
                developerKey=self._settings.api_key,
                cache_discovery=False,
            )
        return self._service

    def _throttle(self) -> None:
        if self._settings.rate_limit_seconds <= 0:
            return
        elapsed = time.monotonic() - self._last_call
        if elapsed < self._settings.rate_limit_seconds:
            time.sleep(self._settings.rate_limit_seconds - elapsed)

    def _execute(self, endpoint: str, request: Any) -> dict[str, Any]:
        """Execute ``request``, charging quota once per successful call."""
        from googleapiclient.errors import HttpError  # noqa: PLC0415

        self._quota.check(endpoint)
        attempt = 0
        while True:
            self._throttle()
            try:
                response = request.execute(num_retries=0)
                self._last_call = time.monotonic()
                self._quota.charge(endpoint)
                return dict(response)
            except HttpError as exc:
                status = getattr(exc.resp, "status", None)
                reason = _http_reason(exc)
                # A rejected call still consumes quota on YouTube's side for
                # most error classes; charge it so the ledger stays honest.
                self._quota.charge(endpoint)
                if reason in {"quotaExceeded", "dailyLimitExceeded"}:
                    raise QuotaExceeded(
                        "YouTube reports the project quota is exhausted "
                        f"({reason}). Progress is saved; resume after the "
                        "Pacific-midnight reset."
                    ) from exc
                if status not in _RETRY_STATUSES or attempt >= self._settings.max_retries:
                    raise ApiError(f"{endpoint} failed ({status} {reason}): {exc}") from exc
            except (TimeoutError, ConnectionError, OSError) as exc:
                if attempt >= self._settings.max_retries:
                    raise ApiError(f"{endpoint} failed after retries: {exc}") from exc
                LOGGER.warning("%s transport error (%s); retrying", endpoint, exc)

            attempt += 1
            delay = self._settings.retry_backoff_seconds * (2 ** (attempt - 1))
            delay += random.uniform(0, 0.5)  # jitter so parallel runs desynchronise
            LOGGER.warning("%s retry %d/%d in %.1fs", endpoint, attempt, self._settings.max_retries, delay)
            time.sleep(delay)

    # -- endpoints ------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        page_token: str | None = None,
        published_after: datetime | None = None,
        published_before: datetime | None = None,
        order: str = "date",
        result_type: str = "video",
    ) -> dict[str, Any]:
        """One page of ``search.list`` (100 units -- the expensive endpoint)."""
        params: dict[str, Any] = {
            "part": "snippet",
            "q": query,
            "type": result_type,
            "maxResults": self._settings.page_size,
            "order": order,
        }
        if page_token:
            params["pageToken"] = page_token
        if published_after:
            params["publishedAfter"] = _rfc3339(published_after)
        if published_before:
            params["publishedBefore"] = _rfc3339(published_before)
        if self._settings.search_region:
            params["regionCode"] = self._settings.search_region
        if self._settings.search_language:
            params["relevanceLanguage"] = self._settings.search_language
        return self._execute("search.list", self.service.search().list(**params))

    def videos(self, video_ids: Sequence[str]) -> dict[str, Any]:
        """``videos.list`` for up to 50 ids -- 1 unit for the whole batch."""
        if len(video_ids) > 50:
            raise ValueError("videos.list accepts at most 50 ids per call")
        request = self.service.videos().list(
            part="snippet,contentDetails,statistics,status,topicDetails",
            id=",".join(video_ids),
            maxResults=50,
        )
        return self._execute("videos.list", request)

    def channels(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        handle: str | None = None,
        username: str | None = None,
    ) -> dict[str, Any]:
        """``channels.list`` by id (<=50), @handle, or legacy username."""
        params: dict[str, Any] = {
            "part": "snippet,contentDetails,statistics,topicDetails,brandingSettings",
            "maxResults": 50,
        }
        if channel_ids:
            params["id"] = ",".join(channel_ids)
        elif handle:
            params["forHandle"] = handle if handle.startswith("@") else f"@{handle}"
        elif username:
            params["forUsername"] = username
        else:
            raise ValueError("channels.list needs channel_ids, handle, or username")
        return self._execute("channels.list", self.service.channels().list(**params))

    def playlist_items(self, playlist_id: str, *, page_token: str | None = None) -> dict[str, Any]:
        """One page of a playlist -- 1 unit for up to 50 video ids."""
        params: dict[str, Any] = {
            "part": "snippet,contentDetails",
            "playlistId": playlist_id,
            "maxResults": self._settings.page_size,
        }
        if page_token:
            params["pageToken"] = page_token
        return self._execute(
            "playlistItems.list", self.service.playlistItems().list(**params)
        )

    def video_categories(self, region_code: str = "US") -> dict[str, Any]:
        request = self.service.videoCategories().list(part="snippet", regionCode=region_code)
        return self._execute("videoCategories.list", request)

    # -- helpers --------------------------------------------------------------

    def iter_video_batches(self, video_ids: Iterable[str]) -> Iterator[list[dict[str, Any]]]:
        """Hydrate ids 50 at a time, yielding each batch's ``items``."""
        batch: list[str] = []
        for video_id in video_ids:
            batch.append(video_id)
            if len(batch) == 50:
                yield self.videos(batch).get("items", [])
                batch = []
        if batch:
            yield self.videos(batch).get("items", [])


def _http_reason(exc: Any) -> str:
    """Best-effort extraction of the API's machine-readable error reason."""
    try:
        details = exc.error_details  # googleapiclient >= 2.x
        if details:
            return str(details[0].get("reason", ""))
    except Exception:  # pragma: no cover - defensive
        pass
    try:
        return str(exc._get_reason()).strip()  # noqa: SLF001
    except Exception:  # pragma: no cover - defensive
        return ""


def _rfc3339(moment: datetime) -> str:
    """Format a datetime the way the API's published* filters expect."""
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
