"""update -- incremental refresh of an existing dataset.

ONLINE command, and like ``collect`` it only ever runs when you type it:

    python youtube_dataset/update.py

Two cheap jobs, both 1 unit per 50 videos:

* pick up uploads published since each channel was last crawled (the uploads
  playlist is newest-first, so this stops at the first page with nothing new);
* refresh view/like/comment counts on rows whose statistics have gone stale.

Statistics genuinely do drift -- a video's view count keeps climbing for
months -- so a periodic refresh is what keeps "median views" meaningful. It
does not need to happen often; the default staleness window is 14 days.

Exit codes
    0  finished (or stopped cleanly on the quota budget)
    2  configuration problem
    3  offline lock is on (YTD_OFFLINE_ONLY=true)
    4  API failure that retrying did not fix
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import typer  # noqa: E402

from youtube_dataset.config.settings import get_settings  # noqa: E402
from youtube_dataset.logging_setup import configure_logging  # noqa: E402

app = typer.Typer(add_completion=False, help=__doc__)


@app.callback(invoke_without_command=True)
def main(
    budget: int = typer.Option(
        None, "--budget", help="Quota units this run may spend today."
    ),
    max_channels: int = typer.Option(
        None, "--max-channels", help="Check at most this many channels for new uploads."
    ),
    no_new_uploads: bool = typer.Option(
        False, "--no-new-uploads", help="Only refresh statistics; do not look for uploads."
    ),
    no_refresh: bool = typer.Option(
        False, "--no-refresh", help="Only look for new uploads; do not refresh statistics."
    ),
    thumbnails: bool = typer.Option(
        False, "--thumbnails", help="Also download any missing thumbnails."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging."),
) -> None:
    """Refresh an existing dataset in place."""
    settings = get_settings()
    settings.ensure_directories()
    log_path = configure_logging("update", settings.logs_dir, verbose=verbose)

    if settings.offline_only:
        typer.echo(
            "ERROR: YTD_OFFLINE_ONLY is set, so updating is disabled. "
            "Unset it in .env to update."
        )
        raise typer.Exit(3)

    if not settings.api_key:
        typer.echo("ERROR: YOUTUBE_API_KEY is not set (see .env).")
        raise typer.Exit(2)

    if not settings.database_path.exists():
        typer.echo(
            f"ERROR: no dataset at {settings.database_path}. "
            "Run 'python youtube_dataset/collect.py' first."
        )
        raise typer.Exit(2)

    from youtube_dataset.collector.api import ApiError, YouTubeApi  # noqa: PLC0415
    from youtube_dataset.collector.harvester import Collector  # noqa: PLC0415
    from youtube_dataset.collector.quota import QuotaTracker  # noqa: PLC0415
    from youtube_dataset.database.repository import DatasetRepository  # noqa: PLC0415
    from youtube_dataset.database.session import create_engine_for  # noqa: PLC0415

    phases: list[str] = []
    if not no_new_uploads:
        phases.append("new_uploads")
    phases.append("hydrate")
    if not no_refresh:
        phases.append("refresh")

    engine = create_engine_for(settings.database_path)
    with DatasetRepository(engine) as repository:
        quota = QuotaTracker.create(settings, repository, budget=budget)
        typer.echo(
            f"quota day {quota.quota_day()}: {quota.remaining()} of {quota.budget} left"
        )
        if quota.remaining() <= 0:
            typer.echo("Nothing to do: today's budget is already spent.")
            raise typer.Exit(0)

        try:
            api = YouTubeApi(settings, quota)
            collector = Collector(settings, repository, quota, api)
            report = collector.run(phases=tuple(phases), max_channels=max_channels)
        except ApiError as exc:
            typer.echo(f"ERROR: {exc}")
            raise typer.Exit(4) from exc

        if thumbnails:
            from youtube_dataset.collector.thumbnails import download_thumbnails  # noqa: PLC0415

            download_thumbnails(settings, repository)

    typer.echo("")
    typer.echo("--- update ---")
    typer.echo(f"  new videos      : {report.new_videos:,}")
    typer.echo(f"  refreshed       : {report.updated_videos:,}")
    typer.echo(f"  channels checked: {report.channels_crawled:,}")
    typer.echo(f"  quota spent     : {report.quota_spent:,}")
    if report.stopped_on_quota:
        typer.echo("  stopped on the quota budget -- re-run tomorrow to continue")
    for warning in report.warnings[:10]:
        typer.echo(f"  warning: {warning}")
    typer.echo(f"log: {log_path}")


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    app()
