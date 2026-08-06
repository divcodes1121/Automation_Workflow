"""Thumbnail downloader.

Images come from ``i.ytimg.com``, not the API, so downloading them costs no
quota -- but it is still a network activity and therefore lives in the
collector half of the subsystem.

Files are stored under ``thumbnails/<first two chars of id>/<video_id>.jpg`` so
a hundred thousand images do not land in one directory (Windows Explorer and
most tools cope badly with that). What is recorded in the database is the
metadata: path, size, dimensions and a content hash. Actual pixel analysis is
left to a future computer-vision slice; the ``Thumbnail`` row already reserves
columns for it.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from youtube_dataset.config.settings import DatasetSettings
from youtube_dataset.database.repository import DatasetRepository

LOGGER = logging.getLogger(__name__)

_USER_AGENT = "cr-ai-workflow-dataset/1.0"


@dataclass
class ThumbnailReport:
    """Outcome of one thumbnail download pass."""

    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    bytes_written: int = 0


def download_thumbnails(
    settings: DatasetSettings,
    repository: DatasetRepository,
    *,
    limit: int | None = None,
    progress: bool = True,
) -> ThumbnailReport:
    """Download thumbnails for the highest-viewed videos that lack one."""
    cap = limit if limit is not None else settings.thumbnail_max_downloads
    if cap <= 0:
        LOGGER.info("thumbnail downloads disabled (limit 0)")
        return ThumbnailReport()

    targets = repository.videos_missing_thumbnail(cap)
    if not targets:
        LOGGER.info("no thumbnails to download")
        return ThumbnailReport()

    settings.thumbnails_dir.mkdir(parents=True, exist_ok=True)
    report = ThumbnailReport()

    iterator = targets
    if progress:
        try:
            from tqdm import tqdm  # noqa: PLC0415

            iterator = tqdm(targets, desc="thumbnails", unit="img")
        except ImportError:  # pragma: no cover - tqdm is a declared dependency
            pass

    for video_id, url, max_url in iterator:
        source = max_url or url
        if not source:
            report.skipped += 1
            continue

        destination = _destination_for(settings.thumbnails_dir, video_id)
        try:
            payload = _fetch(source, settings.request_timeout_seconds)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            # maxres does not exist for every video; fall back once.
            if max_url and source == max_url and url:
                try:
                    payload = _fetch(url, settings.request_timeout_seconds)
                    source = url
                except Exception as inner:  # noqa: BLE001 - reported, not raised
                    LOGGER.debug("thumbnail failed for %s: %s", video_id, inner)
                    report.failed += 1
                    continue
            else:
                LOGGER.debug("thumbnail failed for %s: %s", video_id, exc)
                report.failed += 1
                continue

        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)

        width, height = _image_size(destination)
        repository.upsert_thumbnail(
            {
                "video_id": video_id,
                "path": str(destination),
                "source_url": source,
                "quality": "maxres" if source == max_url else settings.thumbnail_quality,
                "width": width,
                "height": height,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
        report.downloaded += 1
        report.bytes_written += len(payload)
        if report.downloaded % 50 == 0:
            repository.commit()

    repository.commit()
    LOGGER.info(
        "thumbnails: %d downloaded, %d failed, %.1f MB",
        report.downloaded,
        report.failed,
        report.bytes_written / (1024 * 1024),
    )
    return report


def _destination_for(root: Path, video_id: str) -> Path:
    """Shard by the first two id characters to keep directories manageable."""
    safe = "".join(char for char in video_id if char.isalnum() or char in "-_")
    shard = safe[:2] or "__"
    return root / shard / f"{safe}.jpg"


def _fetch(url: str, timeout: float) -> bytes:
    request = Request(url, headers={"User-Agent": _USER_AGENT})
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed host
        return bytes(response.read())


def _image_size(path: Path) -> tuple[int | None, int | None]:
    """Read image dimensions if Pillow is available (it is, for the renderer)."""
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(path) as image:
            return image.width, image.height
    except Exception:  # noqa: BLE001 - dimensions are a nice-to-have
        return None, None
