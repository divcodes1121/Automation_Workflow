"""Environment-driven configuration for the YouTube dataset subsystem.

Mirrors the pattern used by ``backend.config`` and ``analyzer.config``: paths
resolved against the repo root, one frozen settings object cached per process,
every knob overridable from the shared ``.env``. No secret is ever hardcoded --
the API key comes from ``YOUTUBE_API_KEY`` and nothing else.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field

# Repository root = two levels up (.../CR AI Workflow/youtube_dataset/config/settings.py).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent

# Bumped when the SQLite schema changes in a way an existing database cannot
# absorb; recorded in the api_progress table so a stale DB is detected early.
SCHEMA_VERSION = "1.0"

# Quota cost per API call, from the official YouTube Data API v3 cost table.
# search.list is a hundred times dearer than everything else, which is the
# single most important fact driving the collection strategy.
QUOTA_COSTS: dict[str, int] = {
    "search.list": 100,
    "videos.list": 1,
    "channels.list": 1,
    "playlistItems.list": 1,
    "playlists.list": 1,
    "videoCategories.list": 1,
}


def _env_path(var: str, default: Path) -> Path:
    """Return an absolute path from ``var``, falling back to ``default``."""
    raw = os.getenv(var)
    if raw is None or not raw.strip():
        return default
    candidate = Path(raw.strip())
    return candidate if candidate.is_absolute() else (_PROJECT_ROOT / candidate)


def _env_bool(var: str, default: bool) -> bool:
    """Parse a boolean environment variable (1/true/yes/on)."""
    raw = os.getenv(var)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(var: str, default: int) -> int:
    raw = os.getenv(var)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def _env_float(var: str, default: float) -> float:
    raw = os.getenv(var)
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


class DatasetSettings(BaseModel):
    """Immutable, validated view of the dataset subsystem's configuration."""

    model_config = ConfigDict(frozen=True)

    project_root: Path = _PROJECT_ROOT
    package_root: Path = _PACKAGE_ROOT

    # -- Credentials -----------------------------------------------------------
    # Never hardcoded, never written to disk by this code. A plain Data API key
    # (not OAuth): collection is read-only public data.
    api_key: str = Field(default="")

    # -- Working directories ---------------------------------------------------
    database_path: Path
    exports_dir: Path
    thumbnails_dir: Path
    logs_dir: Path

    # -- Global switches -------------------------------------------------------
    # Hard kill switch. When true even collect/update refuse to run, so a
    # scheduled/automated context can be locked offline while a human at a
    # command prompt simply unsets it.
    offline_only: bool = Field(default=False)

    # -- Quota management ------------------------------------------------------
    # The YouTube project quota is 10,000 units/day and it is shared with the
    # daily upload job (~1,600 units per videos.insert). Collecting with the
    # same Google Cloud project as the uploader WILL starve the uploads, so the
    # default leaves a full 4-upload day (6,400 units) untouched. Point the
    # collector at its own Cloud project and raise this to 9,500.
    daily_quota: int = Field(default=3000, gt=0)
    # Quota resets at midnight US/Pacific; ledger days are computed in that zone.
    quota_reset_timezone: str = Field(default="America/Los_Angeles")

    # -- Budget shares (fractions of the run budget) ---------------------------
    # Channel crawling is ~1 unit per 50 videos; search is 100 units per 50.
    # Bulk therefore comes from channels and search is used only for discovery.
    search_budget_share: float = Field(default=0.30, ge=0.0, le=1.0)

    # -- HTTP behaviour --------------------------------------------------------
    max_retries: int = Field(default=5, ge=0)
    retry_backoff_seconds: float = Field(default=2.0, gt=0)
    rate_limit_seconds: float = Field(default=0.0, ge=0.0)
    request_timeout_seconds: float = Field(default=30.0, gt=0)

    # -- Collection shape ------------------------------------------------------
    # Videos per page; 50 is the API maximum and the cheapest per video.
    page_size: int = Field(default=50, ge=1, le=50)
    # search.list only ever yields ~500 results per query, so each query is
    # sliced into publishedAfter/publishedBefore windows of this many days.
    search_window_days: int = Field(default=90, gt=0)
    search_start_year: int = Field(default=2016, gt=2004)
    search_region: str = Field(default="")
    search_language: str = Field(default="")
    # A channel seen this many times in Clash Royale results is auto-promoted
    # to a full uploads crawl.
    channel_discovery_threshold: int = Field(default=3, ge=1)
    # Stop crawling a channel after this many of its uploads (0 = no cap).
    max_videos_per_channel: int = Field(default=0, ge=0)
    # Refuse to crawl channels with fewer than this many Clash Royale hits.
    min_channel_videos: int = Field(default=1, ge=0)

    # -- Classification --------------------------------------------------------
    # A video at or under this duration counts as a Short by duration. YouTube
    # has since raised the Shorts ceiling to 180s; keep 60 for a comparable
    # historical series and override if you want the modern definition.
    shorts_max_seconds: int = Field(default=60, gt=0)
    # Videos whose title/description/tags miss every one of these terms are
    # kept but flagged off-topic, so analysis can exclude them.
    topic_terms: tuple[str, ...] = ("clash royale", "clashroyale", "#clashroyale")

    # -- Stats refresh (update command) ----------------------------------------
    # Rows whose statistics are older than this are eligible for refresh.
    refresh_after_days: int = Field(default=14, ge=0)

    # -- Thumbnails ------------------------------------------------------------
    thumbnail_quality: str = Field(default="high")  # default|medium|high|standard|maxres
    thumbnail_max_downloads: int = Field(default=2000, ge=0)

    # -- Analysis --------------------------------------------------------------
    tfidf_max_features: int = Field(default=5000, gt=0)
    kmeans_clusters: int = Field(default=12, gt=1)
    top_n: int = Field(default=100, gt=0)
    # A title template must appear this often to be reported as a formula.
    min_template_support: int = Field(default=5, ge=2)

    def ensure_directories(self) -> None:
        """Create the subsystem's working directories if they do not exist."""
        for path in (
            self.database_path.parent,
            self.exports_dir,
            self.thumbnails_dir,
            self.logs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def quota_cost(self, endpoint: str) -> int:
        """Return the documented quota cost of one call to ``endpoint``."""
        try:
            return QUOTA_COSTS[endpoint]
        except KeyError as exc:  # pragma: no cover - guards a typo, not input
            raise KeyError(f"unknown API endpoint '{endpoint}'") from exc


@lru_cache(maxsize=1)
def get_settings() -> DatasetSettings:
    """Load ``.env`` and build the process-wide :class:`DatasetSettings`."""
    load_dotenv(_PROJECT_ROOT / ".env", override=False)

    data_dir = _env_path("YTD_DATA_DIR", _PACKAGE_ROOT / "data")

    return DatasetSettings(
        api_key=os.getenv("YOUTUBE_API_KEY", "").strip(),
        database_path=_env_path("YTD_DATABASE", data_dir / "youtube_dataset.db"),
        exports_dir=_env_path("YTD_EXPORTS_DIR", _PACKAGE_ROOT / "exports"),
        thumbnails_dir=_env_path("YTD_THUMBNAILS_DIR", _PACKAGE_ROOT / "thumbnails"),
        logs_dir=_env_path("YTD_LOGS_DIR", _PACKAGE_ROOT / "logs"),
        offline_only=_env_bool("YTD_OFFLINE_ONLY", False),
        daily_quota=_env_int("YTD_DAILY_QUOTA", 3000),
        quota_reset_timezone=os.getenv("YTD_QUOTA_TZ", "America/Los_Angeles"),
        search_budget_share=_env_float("YTD_SEARCH_BUDGET_SHARE", 0.30),
        max_retries=_env_int("YTD_MAX_RETRIES", 5),
        retry_backoff_seconds=_env_float("YTD_RETRY_BACKOFF", 2.0),
        rate_limit_seconds=_env_float("YTD_RATE_LIMIT", 0.0),
        request_timeout_seconds=_env_float("YTD_TIMEOUT", 30.0),
        page_size=_env_int("YTD_PAGE_SIZE", 50),
        search_window_days=_env_int("YTD_SEARCH_WINDOW_DAYS", 90),
        search_start_year=_env_int("YTD_SEARCH_START_YEAR", 2016),
        search_region=os.getenv("YTD_SEARCH_REGION", "").strip(),
        search_language=os.getenv("YTD_SEARCH_LANGUAGE", "").strip(),
        channel_discovery_threshold=_env_int("YTD_CHANNEL_DISCOVERY_THRESHOLD", 3),
        max_videos_per_channel=_env_int("YTD_MAX_VIDEOS_PER_CHANNEL", 0),
        min_channel_videos=_env_int("YTD_MIN_CHANNEL_VIDEOS", 1),
        shorts_max_seconds=_env_int("YTD_SHORTS_MAX_SECONDS", 60),
        refresh_after_days=_env_int("YTD_REFRESH_AFTER_DAYS", 14),
        thumbnail_quality=os.getenv("YTD_THUMBNAIL_QUALITY", "high").strip(),
        thumbnail_max_downloads=_env_int("YTD_THUMBNAIL_MAX", 2000),
        tfidf_max_features=_env_int("YTD_TFIDF_MAX_FEATURES", 5000),
        kmeans_clusters=_env_int("YTD_KMEANS_CLUSTERS", 12),
        top_n=_env_int("YTD_TOP_N", 100),
        min_template_support=_env_int("YTD_MIN_TEMPLATE_SUPPORT", 5),
    )
