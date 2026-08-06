"""collect -- build (or extend) the Clash Royale YouTube dataset.

ONLINE command. Run it by hand from a command prompt when you want fresh data:

    python youtube_dataset/collect.py

Nothing schedules this, nothing calls it on your behalf, and the analysis and
export commands cannot reach the network at all. Interrupting it is safe: every
cursor is committed as it goes, so re-running resumes where it stopped.

Exit codes
    0  finished (or stopped cleanly on the quota budget)
    2  configuration problem (missing API key, bad settings)
    3  offline lock is on (YTD_OFFLINE_ONLY=true)
    4  API failure that retrying did not fix
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow both "python youtube_dataset/collect.py" and "python -m youtube_dataset.collect".
if __package__ in (None, ""):  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import typer  # noqa: E402

from youtube_dataset.analysis.loader import dataset_summary  # noqa: E402
from youtube_dataset.config.settings import get_settings  # noqa: E402
from youtube_dataset.logging_setup import configure_logging  # noqa: E402

app = typer.Typer(add_completion=False, help=__doc__)

_DEFAULT_PHASES = "seeds,queries,search,channels,hydrate"


@app.callback(invoke_without_command=True)
def main(  # noqa: PLR0913 - a CLI surface, one option per knob
    phases: str = typer.Option(
        _DEFAULT_PHASES,
        "--phases",
        help=(
            "Comma-separated phases: seeds, queries, search, channels, "
            "new_uploads, hydrate, refresh."
        ),
    ),
    budget: int = typer.Option(
        None,
        "--budget",
        help="Quota units this run may spend today (default: YTD_DAILY_QUOTA).",
    ),
    max_channels: int = typer.Option(
        None, "--max-channels", help="Stop after crawling this many channels."
    ),
    max_search_pages: int = typer.Option(
        None, "--max-search-pages", help="Cap search pages (100 units each)."
    ),
    no_generated: bool = typer.Option(
        False, "--no-generated", help="Use only the curated seed queries."
    ),
    thumbnails: bool = typer.Option(
        False, "--thumbnails", help="Also download thumbnail images (no quota cost)."
    ),
    thumbnail_limit: int = typer.Option(
        None, "--thumbnail-limit", help="Maximum thumbnails to download this run."
    ),
    status: bool = typer.Option(
        False, "--status", help="Print dataset and quota status, then exit."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging."),
) -> None:
    """Collect Clash Royale videos into the local SQLite dataset."""
    settings = get_settings()
    settings.ensure_directories()
    log_path = configure_logging("collect", settings.logs_dir, verbose=verbose)

    from youtube_dataset.database.repository import DatasetRepository  # noqa: PLC0415
    from youtube_dataset.database.session import create_engine_for  # noqa: PLC0415

    engine = create_engine_for(settings.database_path)

    if status:
        _print_status(settings, engine)
        raise typer.Exit(0)

    if settings.offline_only:
        typer.echo(
            "ERROR: YTD_OFFLINE_ONLY is set, so collection is disabled. "
            "Unset it in .env to collect."
        )
        raise typer.Exit(3)

    if not settings.api_key:
        typer.echo(
            "ERROR: YOUTUBE_API_KEY is not set. Create a YouTube Data API v3 key "
            "in Google Cloud Console and add it to .env.\n"
            "        Use a Cloud project SEPARATE from the uploader's, or "
            "collection will spend the daily upload quota."
        )
        raise typer.Exit(2)

    from youtube_dataset.collector.api import ApiError, YouTubeApi  # noqa: PLC0415
    from youtube_dataset.collector.harvester import Collector  # noqa: PLC0415
    from youtube_dataset.collector.quota import QuotaTracker  # noqa: PLC0415

    phase_list = tuple(part.strip() for part in phases.split(",") if part.strip())

    with DatasetRepository(engine) as repository:
        quota = QuotaTracker.create(settings, repository, budget=budget)
        typer.echo(
            f"quota day {quota.quota_day()}: {quota.spent_today()} spent, "
            f"{quota.remaining()} of {quota.budget} left"
        )
        if quota.remaining() <= 0:
            typer.echo("Nothing to do: today's budget is already spent.")
            raise typer.Exit(0)

        try:
            api = YouTubeApi(settings, quota)
            collector = Collector(settings, repository, quota, api)
            report = collector.run(
                phases=phase_list,
                max_channels=max_channels,
                max_search_pages=max_search_pages,
                include_generated_queries=not no_generated,
            )
        except ApiError as exc:
            typer.echo(f"ERROR: {exc}")
            raise typer.Exit(4) from exc

        if thumbnails:
            from youtube_dataset.collector.thumbnails import download_thumbnails  # noqa: PLC0415

            download_thumbnails(settings, repository, limit=thumbnail_limit)

        _print_report(report)
        _print_status(settings, engine)

    typer.echo(f"log: {log_path}")


def _print_report(report) -> None:  # type: ignore[no-untyped-def]
    typer.echo("")
    typer.echo("--- collection run ---")
    typer.echo(f"  phases          : {', '.join(report.phases_run)}")
    typer.echo(f"  new videos      : {report.new_videos:,}")
    typer.echo(f"  hydrated        : {report.hydrated_videos:,}")
    typer.echo(f"  channels crawled: {report.channels_crawled:,}")
    typer.echo(f"  search pages    : {report.search_pages:,}")
    typer.echo(f"  quota spent     : {report.quota_spent:,}")
    typer.echo(f"  quota left today: {report.quota_remaining:,}")
    if report.stopped_on_quota:
        typer.echo("  stopped on the quota budget -- re-run tomorrow to continue")
    for warning in report.warnings[:10]:
        typer.echo(f"  warning: {warning}")


def _print_status(settings, engine) -> None:  # type: ignore[no-untyped-def]
    from youtube_dataset.database.repository import DatasetRepository  # noqa: PLC0415

    summary = dataset_summary(settings.database_path)
    typer.echo("")
    typer.echo("--- dataset ---")
    if not summary.get("exists"):
        typer.echo("  (no database yet)")
        return
    typer.echo(f"  videos      : {summary['videos']:,} ({summary['hydrated']:,} hydrated)")
    typer.echo(f"  shorts      : {summary['shorts']:,}")
    typer.echo(f"  channels    : {summary['channels']:,}")
    typer.echo(f"  thumbnails  : {summary['thumbnails']:,}")
    typer.echo(
        f"  query slices: {summary['query_slices_done']:,}/{summary['query_slices']:,} exhausted"
    )
    with DatasetRepository(engine) as repository:
        for row in repository.recent_quota(5):
            typer.echo(f"  quota {row.day}: {row.units:,} units over {row.calls:,} calls")


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    app()
