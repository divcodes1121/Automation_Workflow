"""Flat-file exports.

Writes the files the brief asked for:

``videos.csv`` / ``videos.parquet`` / ``videos.xlsx``, ``channels.csv``,
``titles_only.txt``, ``short_titles.txt``, ``long_titles.txt``, plus
``thumbnails.csv`` when thumbnails have been downloaded.

Two format-specific realities are handled rather than ignored:

* Excel has a hard limit of 1,048,576 rows and a 32,767-character cell limit,
  and writing 100k rows of full descriptions through openpyxl is slow and
  produces a file nothing can open comfortably. The xlsx export therefore
  drops the description column and truncates, and refuses politely above the
  row limit rather than producing a corrupt file.
* Parquet is the format to actually analyse in: it keeps types, compresses
  well, and loads in a fraction of the time. It is the recommended one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from youtube_dataset.analysis.loader import load_channels, load_videos
from youtube_dataset.config.settings import DatasetSettings

LOGGER = logging.getLogger(__name__)

# Excel's own limits, not ours.
_XLSX_MAX_ROWS = 1_048_576
_XLSX_MAX_CELL = 32_767

_VIDEO_COLUMNS = [
    "video_id",
    "title",
    "description",
    "tags",
    "channel_id",
    "channel_title",
    "published_at",
    "duration_iso",
    "duration_seconds",
    "view_count",
    "like_count",
    "comment_count",
    "thumbnail_url",
    "thumbnail_max_url",
    "category_id",
    "default_language",
    "default_audio_language",
    "topic_categories",
    "url",
    "is_short",
    "short_signal",
    "is_on_topic",
    "discovered_via",
    "search_query",
    "definition",
    "dimension",
    "caption",
    "licensed_content",
    "live_broadcast_content",
    "char_length",
    "word_count",
    "emoji_count",
    "caps_word_count",
    "has_number",
    "is_question",
    "like_rate",
    "comment_rate",
    "published_year",
    "published_month",
    "published_weekday",
    "published_hour",
    "first_seen_at",
    "last_updated_at",
    "stats_updated_at",
]


@dataclass
class ExportReport:
    """Files written by one export run."""

    files: list[Path] = field(default_factory=list)
    rows: int = 0
    warnings: list[str] = field(default_factory=list)


def export_all(
    settings: DatasetSettings,
    *,
    formats: tuple[str, ...] = ("csv", "parquet", "xlsx", "txt"),
    on_topic_only: bool = True,
    hydrated_only: bool = True,
) -> ExportReport:
    """Export videos, channels and title lists in the requested formats."""
    settings.ensure_directories()
    report = ExportReport()

    frame = load_videos(
        settings.database_path,
        on_topic_only=on_topic_only,
        hydrated_only=hydrated_only,
    )
    report.rows = len(frame)

    columns = [column for column in _VIDEO_COLUMNS if column in frame.columns]
    export = frame.loc[:, columns].copy()
    # List columns need a flat representation outside parquet.
    flat = export.copy()
    for column in ("tags", "topic_categories"):
        if column in flat.columns:
            flat[column] = flat[column].map(
                lambda value: "|".join(value) if isinstance(value, list) else ""
            )

    out = settings.exports_dir

    if "csv" in formats:
        path = out / "videos.csv"
        flat.to_csv(path, index=False, encoding="utf-8")
        report.files.append(path)

    if "parquet" in formats:
        path = out / "videos.parquet"
        try:
            export.to_parquet(path, index=False)
            report.files.append(path)
        except Exception as exc:  # noqa: BLE001 - pyarrow is optional in practice
            LOGGER.warning("parquet export failed: %s", exc)
            report.warnings.append(f"parquet export failed: {exc}")

    if "xlsx" in formats:
        path = out / "videos.xlsx"
        if len(flat) > _XLSX_MAX_ROWS:
            message = (
                f"{len(flat):,} rows exceeds Excel's {_XLSX_MAX_ROWS:,}-row limit; "
                "skipped videos.xlsx (use videos.parquet or videos.csv)"
            )
            LOGGER.warning(message)
            report.warnings.append(message)
        else:
            excel = flat.drop(columns=[c for c in ("description",) if c in flat.columns])
            for column in excel.columns:
                if excel[column].dtype == object:
                    excel[column] = excel[column].map(
                        lambda value: value[:_XLSX_MAX_CELL]
                        if isinstance(value, str)
                        else value
                    )
            # Excel cannot store timezone-aware datetimes.
            for column in excel.columns:
                if pd.api.types.is_datetime64_any_dtype(excel[column]):
                    excel[column] = excel[column].dt.tz_localize(None)
            excel.to_excel(path, index=False, engine="openpyxl")
            report.files.append(path)

    channels = load_channels(settings.database_path)
    if not channels.empty:
        path = out / "channels.csv"
        channels.to_csv(path, index=False, encoding="utf-8")
        report.files.append(path)

    if "txt" in formats:
        report.files.extend(_export_title_lists(frame, out))

    thumbnails = _load_thumbnails(settings.database_path)
    if thumbnails is not None and not thumbnails.empty:
        path = out / "thumbnails.csv"
        thumbnails.to_csv(path, index=False, encoding="utf-8")
        report.files.append(path)

    LOGGER.info("exported %d rows to %d files", report.rows, len(report.files))
    return report


def _export_title_lists(frame: pd.DataFrame, out: Path) -> list[Path]:
    """One title per line: the rawest input for any downstream text tooling."""
    written: list[Path] = []

    def _write(path: Path, titles: pd.Series) -> None:
        cleaned = [
            str(title).replace("\n", " ").replace("\r", " ").strip()
            for title in titles
            if isinstance(title, str) and title.strip()
        ]
        path.write_text("\n".join(cleaned) + "\n", encoding="utf-8")
        written.append(path)

    ordered = frame.sort_values("view_count", ascending=False)
    _write(out / "titles_only.txt", ordered["title"])
    _write(out / "short_titles.txt", ordered.loc[ordered["is_short"] == True, "title"])  # noqa: E712
    _write(out / "long_titles.txt", ordered.loc[ordered["is_short"] == False, "title"])  # noqa: E712
    return written


def _load_thumbnails(database_path: Path) -> pd.DataFrame | None:
    import sqlite3  # noqa: PLC0415

    if not database_path.exists():
        return None
    uri = f"file:{database_path.as_posix()}?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as connection:
            return pd.read_sql_query(
                "SELECT video_id, path, source_url, quality, width, height, "
                "bytes, sha256, downloaded_at FROM thumbnails",
                connection,
            )
    except Exception as exc:  # noqa: BLE001 - the table may not exist yet
        LOGGER.debug("no thumbnails to export: %s", exc)
        return None
