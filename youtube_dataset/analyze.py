"""analyze -- offline analysis of the collected dataset.

OFFLINE command. Network access is blocked before anything else is imported,
so this cannot call the YouTube API even by accident:

    python youtube_dataset/analyze.py

Writes exports/analytics.json, exports/title_intelligence.json and
exports/analysis_report.md.

Exit codes
    0  analysis written
    2  no usable dataset (collect first)
    5  something in the analysis attempted to go online (should never happen)
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Enforced FIRST, before pandas/sklearn/anything else is imported.
from youtube_dataset.offline import OfflineViolation, enforce_offline  # noqa: E402

enforce_offline()

import typer  # noqa: E402

from youtube_dataset import console  # noqa: E402
from youtube_dataset.config.settings import get_settings  # noqa: E402
from youtube_dataset.logging_setup import configure_logging  # noqa: E402

app = typer.Typer(add_completion=False, help=__doc__)


@app.callback(invoke_without_command=True)
def main(
    no_nlp: bool = typer.Option(
        False, "--no-nlp", help="Skip TF-IDF, clustering and keyword extraction."
    ),
    include_off_topic: bool = typer.Option(
        False,
        "--include-off-topic",
        help="Include videos with no Clash Royale term in their metadata.",
    ),
    min_support: int = typer.Option(
        None,
        "--min-support",
        help="Minimum titles behind a reported pattern (default: scales with dataset size).",
    ),
    similar: str = typer.Option(
        None, "--similar", help="After analysing, show titles most similar to this text."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging."),
) -> None:
    """Analyse titles offline and write the intelligence artifacts."""
    settings = get_settings()
    settings.ensure_directories()
    log_path = configure_logging("analyze", settings.logs_dir, verbose=verbose)

    from youtube_dataset.analysis.loader import EmptyDatasetError  # noqa: PLC0415
    from youtube_dataset.analysis.report import run_analysis  # noqa: PLC0415

    try:
        report = run_analysis(
            settings,
            include_nlp=not no_nlp,
            on_topic_only=not include_off_topic,
            min_support=min_support,
        )
    except EmptyDatasetError as exc:
        typer.echo(f"ERROR: {exc}")
        raise typer.Exit(2) from exc
    except OfflineViolation as exc:  # pragma: no cover - the guard doing its job
        typer.echo(f"ERROR: offline analysis tried to use the network: {exc}")
        raise typer.Exit(5) from exc

    typer.echo("")
    typer.echo("--- analysis ---")
    typer.echo(f"  videos    : {report.videos:,}")
    typer.echo(f"  channels  : {report.channels:,}")
    typer.echo(f"  clusters  : {report.clusters}")
    typer.echo(f"  formulas  : {report.formulas}")
    for warning in report.warnings:
        typer.echo(f"  warning: {warning}")
    typer.echo("")
    typer.echo(f"  analytics    : {report.analytics_path}")
    typer.echo(f"  intelligence : {report.intelligence_path}")
    typer.echo(f"  report       : {report.report_path}")

    if similar:
        _show_similar(settings, similar, not include_off_topic)

    typer.echo(f"log: {log_path}")


def _show_similar(settings, query: str, on_topic_only: bool) -> None:  # type: ignore[no-untyped-def]
    """Cosine-similarity search over the dataset's titles."""
    from youtube_dataset.analysis.loader import load_videos  # noqa: PLC0415
    from youtube_dataset.analysis.nlp import build_title_model, similar_titles  # noqa: PLC0415

    frame = load_videos(settings.database_path, on_topic_only=on_topic_only)
    model = build_title_model(
        frame,
        max_features=settings.tfidf_max_features,
        n_clusters=settings.kmeans_clusters,
    )
    console.echo("")
    console.echo(f"--- titles similar to {query!r} ---")
    for row in similar_titles(model, query, limit=20):
        # Titles carry emoji; console.echo keeps a cp1252 terminal alive.
        console.echo(f"  {row['similarity']:.3f}  {row['title']}")


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    app()
