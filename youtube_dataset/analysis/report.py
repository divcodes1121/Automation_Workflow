"""Analysis orchestrator: compute everything, write the artifacts.

Produces three files in the exports directory:

``analytics.json``            every computed statistic, machine-readable
``title_intelligence.json``   the compact, actionable artifact
``analysis_report.md``        the same findings written for a human

Pure offline: the caller (``analyze.py``) has already blocked socket creation
before this module is imported.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from youtube_dataset.analysis import formulas as formula_module
from youtube_dataset.analysis import nlp, stats
from youtube_dataset.analysis.loader import load_channels, load_videos
from youtube_dataset.analysis.title_intel import build_title_intelligence
from youtube_dataset.config.settings import DatasetSettings

LOGGER = logging.getLogger(__name__)


@dataclass
class AnalysisReport:
    """Paths written and headline numbers, for the CLI summary."""

    analytics_path: Path
    intelligence_path: Path
    report_path: Path
    videos: int
    channels: int
    clusters: int
    formulas: int
    warnings: list[str] = field(default_factory=list)


def run_analysis(
    settings: DatasetSettings,
    *,
    include_nlp: bool = True,
    on_topic_only: bool = True,
    min_support: int | None = None,
) -> AnalysisReport:
    """Compute the full analysis suite and write the three artifacts."""
    settings.ensure_directories()
    frame = load_videos(settings.database_path, on_topic_only=on_topic_only)
    channels = load_channels(settings.database_path)
    warnings: list[str] = []

    support = min_support if min_support is not None else max(5, len(frame) // 500)
    LOGGER.info("analysing %d videos (min support %d)", len(frame), support)

    analytics: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overview": stats.dataset_overview(frame),
        "top_videos": stats.top_videos(frame, settings.top_n),
        "top_channels": stats.top_channels(frame, settings.top_n),
        "title_length": stats.title_length_stats(frame),
        "words": stats.word_frequency(frame, 300),
        "bigrams": stats.ngram_frequency(frame, 2, 150),
        "trigrams": stats.ngram_frequency(frame, 3, 150),
        "emojis": stats.emoji_frequency(frame),
        "punctuation": stats.punctuation_frequency(frame),
        "caps": stats.caps_frequency(frame),
        "categories": stats.category_breakdown(frame),
        "upload_trends": stats.upload_trends(frame),
        "views_by_bucket": stats.views_by_bucket(frame),
        "format": stats.format_breakdown(frame),
        "tags": stats.tag_frequency(frame, 200),
    }

    card_names = formula_module.load_card_names(
        settings.project_root / "assets" / "cards",
        settings.project_root / "assets" / "Evolutions",
    )
    if not card_names:
        warnings.append(
            "no card art found under assets/; mined templates will not "
            "generalise card names into {card}"
        )

    curated = formula_module.curated_formulas(frame)
    mined = formula_module.mined_templates(
        frame,
        card_names=card_names,
        min_support=max(settings.min_template_support, support // 2 or 2),
    )
    analytics["formulas"] = curated
    analytics["templates"] = mined

    keywords: list[dict[str, Any]] = []
    clusters: list[dict[str, Any]] = []
    if include_nlp:
        try:
            model = nlp.build_title_model(
                frame,
                max_features=settings.tfidf_max_features,
                n_clusters=settings.kmeans_clusters,
            )
            keywords = nlp.keyword_extraction(model)
            clusters = nlp.cluster_summary(model, frame)
            analytics["tfidf_keywords"] = keywords
            analytics["clusters"] = clusters
            analytics["tfidf_vocabulary_size"] = model.vocabulary_size()
        except Exception as exc:  # noqa: BLE001 - NLP is additive, not essential
            LOGGER.warning("NLP stage failed: %s", exc)
            warnings.append(f"NLP stage skipped: {exc}")
    else:
        LOGGER.info("NLP stage skipped by request")

    if not channels.empty:
        analytics["channel_table"] = {
            "rows": int(len(channels)),
            "seed_channels": int((channels["is_seed"] == 1).sum()),
            "fully_crawled": int((channels["crawl_state"] == "complete").sum()),
        }

    intelligence = build_title_intelligence(
        frame,
        analytics=analytics,
        formulas=curated,
        templates=mined,
        keywords=keywords,
        min_support=support,
    )

    analytics_path = settings.exports_dir / "analytics.json"
    intelligence_path = settings.exports_dir / "title_intelligence.json"
    report_path = settings.exports_dir / "analysis_report.md"

    _write_json(analytics_path, analytics)
    _write_json(intelligence_path, intelligence)
    report_path.write_text(
        _render_markdown(analytics, intelligence, warnings), encoding="utf-8"
    )

    LOGGER.info("wrote %s", analytics_path)
    LOGGER.info("wrote %s", intelligence_path)
    LOGGER.info("wrote %s", report_path)

    return AnalysisReport(
        analytics_path=analytics_path,
        intelligence_path=intelligence_path,
        report_path=report_path,
        videos=int(len(frame)),
        channels=int(frame["channel_id"].nunique()),
        clusters=len(clusters),
        formulas=len(intelligence.get("formulas", [])),
        warnings=warnings,
    )


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )


def _fmt(value: Any, digits: int = 0) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "-"
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |"]
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def _render_markdown(
    analytics: dict[str, Any], intelligence: dict[str, Any], warnings: list[str]
) -> str:
    overview = analytics["overview"]
    parts: list[str] = []

    parts.append("# Clash Royale YouTube title analysis\n")
    parts.append(f"Generated {analytics['generated_at']} (offline, from the local dataset).\n")

    parts.append("## Dataset\n")
    parts.append(
        _table(
            ["metric", "value"],
            [
                ["videos", _fmt(overview["videos"])],
                ["channels", _fmt(overview["channels"])],
                ["shorts", _fmt(overview["shorts"])],
                ["long-form", _fmt(overview["long_form"])],
                ["total views", _fmt(overview["total_views"])],
                ["median views", _fmt(overview["median_views"])],
                ["published from", overview["date_range"]["first"] or "-"],
                ["published to", overview["date_range"]["last"] or "-"],
            ],
        )
    )
    parts.append("")

    if warnings:
        parts.append("## Warnings\n")
        parts.extend(f"- {warning}" for warning in warnings)
        parts.append("")

    fmt = analytics["format"]
    parts.append("## Shorts vs long-form\n")
    parts.append(
        _table(
            ["format", "videos", "median views", "median like rate", "avg title chars"],
            [
                [
                    label,
                    _fmt(fmt[label]["count"]),
                    _fmt(fmt[label]["median_views"]),
                    _fmt(fmt[label]["median_like_rate"], 4),
                    _fmt(fmt[label]["avg_title_length"], 1),
                ]
                for label in ("shorts", "long_form")
                if label in fmt
            ],
        )
    )
    parts.append("")

    length = analytics["title_length"]
    parts.append("## Title length\n")
    parts.append(
        f"Average {_fmt(length['avg_char_length'], 1)} characters "
        f"/ {_fmt(length['avg_word_count'], 1)} words; "
        f"median {_fmt(length['median_char_length'], 0)} characters.\n"
    )
    parts.append(
        _table(
            ["length bucket", "titles", "median views"],
            [
                [row["bucket"], _fmt(row["titles"]), _fmt(row["median_views"])]
                for row in analytics["views_by_bucket"]["by_title_length"]
            ],
        )
    )
    parts.append("")

    parts.append("## Top channels by collected views\n")
    parts.append(
        _table(
            ["channel", "videos", "total views", "median views"],
            [
                [
                    row.get("channel_title") or row.get("channel_id"),
                    _fmt(row["videos"]),
                    _fmt(row["total_views"]),
                    _fmt(row["median_views"]),
                ]
                for row in analytics["top_channels"][:25]
            ],
        )
    )
    parts.append("")

    parts.append("## Most viewed titles\n")
    parts.append(
        _table(
            ["views", "short", "title"],
            [
                [
                    _fmt(row["view_count"]),
                    "Y" if row.get("is_short") else "N",
                    str(row["title"]).replace("|", "\\|"),
                ]
                for row in analytics["top_videos"][:25]
            ],
        )
    )
    parts.append("")

    parts.append("## Title categories\n")
    parts.append(
        _table(
            ["category", "titles", "share", "median views", "view index"],
            [
                [
                    row["category"],
                    _fmt(row["titles"]),
                    f"{row['share']:.1%}",
                    _fmt(row["median_views"]),
                    _fmt(row["view_index"], 2),
                ]
                for row in analytics["categories"]
            ],
        )
    )
    parts.append("")

    parts.append("## Title formulas (curated patterns)\n")
    parts.append(
        _table(
            ["formula", "titles", "median views", "view index"],
            [
                [
                    row["formula"],
                    _fmt(row["titles"]),
                    _fmt(row["median_views"]),
                    _fmt(row["view_index"], 2),
                ]
                for row in analytics["formulas"][:25]
            ],
        )
    )
    parts.append("")

    prefixes = analytics["templates"]["prefixes"][:25]
    if prefixes:
        parts.append("## Repeated title openings (mined)\n")
        parts.append(
            _table(
                ["opening", "titles", "channels", "median views", "view index"],
                [
                    [
                        row["prefix"],
                        _fmt(row["titles"]),
                        _fmt(row.get("channels")),
                        _fmt(row["median_views"]),
                        _fmt(row["view_index"], 2),
                    ]
                    for row in prefixes
                ],
            )
        )
        parts.append("")

    words = [row for row in analytics["words"] if row.get("view_index")][:30]
    parts.append("## Most common title words\n")
    parts.append(
        _table(
            ["word", "titles", "median views", "view index"],
            [
                [row["word"], _fmt(row["titles"]), _fmt(row["median_views"]), _fmt(row["view_index"], 2)]
                for row in words
            ],
        )
    )
    parts.append("")

    emojis = analytics["emojis"]
    parts.append("## Style signals\n")
    parts.append(
        f"- Emoji in {emojis['share_with_emoji']:.1%} of titles; "
        f"most common: {' '.join(row['emoji'] for row in emojis['top'][:10]) or '(none)'}\n"
        f"- ALL CAPS words in {analytics['caps']['share_with_caps']:.1%} of titles; "
        f"most common: {', '.join(row['word'] for row in analytics['caps']['top'][:10]) or '(none)'}\n"
        f"- Most common punctuation: "
        f"{', '.join(row['mark'] for row in analytics['punctuation'][:10])}\n"
    )

    trends = analytics.get("upload_trends") or {}
    if trends.get("by_year"):
        parts.append("## Upload trend by year\n")
        parts.append(
            _table(
                ["year", "uploads", "median views", "shorts"],
                [
                    [
                        _fmt(row.get("published_year")),
                        _fmt(row.get("uploads")),
                        _fmt(row.get("median_views")),
                        _fmt(row.get("shorts")),
                    ]
                    for row in trends["by_year"]
                ],
            )
        )
        parts.append("")

    clusters = analytics.get("clusters") or []
    if clusters:
        parts.append("## Title clusters (TF-IDF + KMeans)\n")
        parts.append(
            _table(
                ["cluster", "titles", "median views", "top terms"],
                [
                    [
                        row["cluster"],
                        _fmt(row["titles"]),
                        _fmt(row["median_views"]),
                        ", ".join(row["top_terms"][:6]),
                    ]
                    for row in clusters
                ],
            )
        )
        parts.append("")

    parts.append("## How to read these numbers\n")
    parts.extend(f"- {note}" for note in intelligence["interpretation"])
    parts.append("")

    return "\n".join(parts)
