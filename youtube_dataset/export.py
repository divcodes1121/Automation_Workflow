"""export -- write the dataset out as flat files.

OFFLINE command; network access is blocked before anything else is imported.

    python youtube_dataset/export.py

Produces videos.csv / videos.parquet / videos.xlsx, channels.csv,
titles_only.txt, short_titles.txt, long_titles.txt (and thumbnails.csv when
images have been downloaded) in the exports directory.

Exit codes
    0  files written
    2  no usable dataset (collect first)
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from youtube_dataset.offline import enforce_offline  # noqa: E402

enforce_offline()

import typer  # noqa: E402

from youtube_dataset.config.settings import get_settings  # noqa: E402
from youtube_dataset.logging_setup import configure_logging  # noqa: E402

app = typer.Typer(add_completion=False, help=__doc__)


@app.callback(invoke_without_command=True)
def main(
    formats: str = typer.Option(
        "csv,parquet,xlsx,txt",
        "--formats",
        help="Comma-separated output formats: csv, parquet, xlsx, txt.",
    ),
    include_off_topic: bool = typer.Option(
        False, "--include-off-topic", help="Include rows flagged as off-topic."
    ),
    include_unhydrated: bool = typer.Option(
        False,
        "--include-unhydrated",
        help="Include rows that have no duration/statistics yet.",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging."),
) -> None:
    """Export the dataset to the exports directory."""
    settings = get_settings()
    settings.ensure_directories()
    log_path = configure_logging("export", settings.logs_dir, verbose=verbose)

    from youtube_dataset.analysis.loader import EmptyDatasetError  # noqa: PLC0415
    from youtube_dataset.exporter.exporter import export_all  # noqa: PLC0415

    selected = tuple(part.strip().lower() for part in formats.split(",") if part.strip())

    try:
        report = export_all(
            settings,
            formats=selected,
            on_topic_only=not include_off_topic,
            hydrated_only=not include_unhydrated,
        )
    except EmptyDatasetError as exc:
        typer.echo(f"ERROR: {exc}")
        raise typer.Exit(2) from exc

    typer.echo("")
    typer.echo(f"--- exported {report.rows:,} rows ---")
    for path in report.files:
        size_mb = path.stat().st_size / (1024 * 1024) if path.exists() else 0.0
        typer.echo(f"  {path.name:<24} {size_mb:8.2f} MB")
    for warning in report.warnings:
        typer.echo(f"  warning: {warning}")
    typer.echo(f"log: {log_path}")


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    app()
