"""Descriptive analytics over the collected titles.

Everything here returns plain, JSON-serialisable Python so the results can be
written to disk, diffed between collections, and consumed by the title
intelligence artifact without a pandas dependency downstream.

A note on interpretation that the report repeats: every "average views by X"
figure is a *correlation over a self-selected sample*. Big channels use certain
title habits and also get big views because they are big channels. These
numbers tell you what successful Clash Royale titles look like; they do not
prove that copying the habit causes the views.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any

import pandas as pd

from youtube_dataset.analysis.text import (
    caps_words,
    emoji_list,
    ngrams,
    punctuation_profile,
    tokenize,
)

LOGGER = logging.getLogger(__name__)

# Title categories, as literal regexes so the classification is auditable.
# Groups are all non-capturing: pandas' str.contains warns (loudly, once per
# pattern) when a capturing group appears in a match-only regex.
CATEGORY_PATTERNS: dict[str, str] = {
    "question": r"\?|^\s*(?:how|why|what|can|is|are|do|does|should|who|which|when)\b",
    "number": r"\d",
    "deck": r"\bdecks?\b",
    "evolution": r"\bevo(?:lution)?s?\b",
    "funny": r"\b(?:funny|hilarious|lol|fail|troll|meme|cursed|rage)\b",
    "challenge": r"\b(?:challenge|tournament|cup|event|draft)\b",
    "guide": r"\b(?:guide|how to|tips?|tutorial|learn|beginner|explained|mistakes?)\b",
    "reaction": r"\b(?:reaction|reacting|reacts?|review|reviewing)\b",
    "live": r"\b(?:live|livestream|stream(?:ing)?)\b",
    "win_rate": r"\b\d{1,3}\s?%|\bwin ?rate\b|\b\d+\s?(?:wins?|w)\b",
    "best": r"\bbest\b|\b#1\b|\bnumber one\b|\btop \d+\b",
    "new": r"\bnew\b|\bupdate\b|\bbalance\b|\bseason\b",
    "clickbait_superlative": r"\b(?:insane|crazy|broken|op|overpowered|unbelievable|shocking|secret|nobody|never|impossible|perfect|ultimate)\b",
    "ranked_ladder": r"\b(?:ladder|ranked|path of legends|ultimate champion|trophy|arena|league)\b",
    "shorts_tag": r"#shorts?\b",
}

_LENGTH_BINS = [0, 20, 30, 40, 50, 60, 70, 80, 100, 1000]
_LENGTH_LABELS = [
    "0-20",
    "21-30",
    "31-40",
    "41-50",
    "51-60",
    "61-70",
    "71-80",
    "81-100",
    "100+",
]


def _safe_int(value: Any) -> int | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _records(frame: pd.DataFrame, columns: list[str], limit: int) -> list[dict[str, Any]]:
    """Head-n of ``frame`` as JSON-safe records."""
    present = [column for column in columns if column in frame.columns]
    subset = frame.loc[:, present].head(limit)
    out: list[dict[str, Any]] = []
    for record in subset.to_dict(orient="records"):
        clean: dict[str, Any] = {}
        for key, value in record.items():
            if isinstance(value, pd.Timestamp):
                clean[key] = value.isoformat()
            elif value is None or (isinstance(value, float) and pd.isna(value)):
                clean[key] = None
            elif hasattr(value, "item"):
                clean[key] = value.item()
            else:
                clean[key] = value
        out.append(clean)
    return out


def _mean(series: pd.Series) -> float | None:
    value = series.mean()
    return None if pd.isna(value) else float(value)


def _median(series: pd.Series) -> float | None:
    value = series.median()
    return None if pd.isna(value) else float(value)


def top_videos(frame: pd.DataFrame, limit: int = 100) -> list[dict[str, Any]]:
    """The ``limit`` most-viewed videos in the dataset."""
    ordered = frame.sort_values("view_count", ascending=False)
    return _records(
        ordered,
        [
            "video_id",
            "title",
            "channel_title",
            "view_count",
            "like_count",
            "comment_count",
            "duration_seconds",
            "is_short",
            "published_at",
            "url",
        ],
        limit,
    )


def top_channels(frame: pd.DataFrame, limit: int = 100) -> list[dict[str, Any]]:
    """Channels ranked by total views across the videos we collected."""
    grouped = (
        frame.groupby(["channel_id", "channel_title"], dropna=False)
        .agg(
            videos=("video_id", "count"),
            total_views=("view_count", "sum"),
            median_views=("view_count", "median"),
            shorts=("is_short", "sum"),
            avg_title_length=("char_length", "mean"),
            first_upload=("published_at", "min"),
            last_upload=("published_at", "max"),
        )
        .reset_index()
        .sort_values("total_views", ascending=False)
    )
    return _records(
        grouped,
        [
            "channel_id",
            "channel_title",
            "videos",
            "total_views",
            "median_views",
            "shorts",
            "avg_title_length",
            "first_upload",
            "last_upload",
        ],
        limit,
    )


def title_length_stats(frame: pd.DataFrame) -> dict[str, Any]:
    """Length in characters and words, overall and split by format."""
    out: dict[str, Any] = {
        "avg_char_length": _mean(frame["char_length"]),
        "median_char_length": _median(frame["char_length"]),
        "avg_word_count": _mean(frame["word_count"]),
        "median_word_count": _median(frame["word_count"]),
    }
    if "is_short" in frame.columns:
        for label, subset in (
            ("shorts", frame[frame["is_short"] == True]),  # noqa: E712 - pandas boolean mask
            ("long_form", frame[frame["is_short"] == False]),  # noqa: E712
        ):
            out[label] = {
                "count": int(len(subset)),
                "avg_char_length": _mean(subset["char_length"]) if len(subset) else None,
                "avg_word_count": _mean(subset["word_count"]) if len(subset) else None,
                "median_views": _median(subset["view_count"]) if len(subset) else None,
            }
    return out


def word_frequency(frame: pd.DataFrame, limit: int = 200) -> list[dict[str, Any]]:
    """Most common title words, with their peer-relative performance.

    ``view_index`` is the median ``relative_views`` of titles containing the
    word -- i.e. how those titles did against *their own channel in their own
    year*. Measuring against a global median instead would mostly rank words
    by which era and which creator used them.
    """
    counter: Counter[str] = Counter()
    views_by_word: dict[str, list[float]] = {}
    relative_by_word: dict[str, list[float]] = {}

    for title, views, relative in zip(
        frame["title"], frame["view_count"], frame["relative_views"], strict=False
    ):
        seen = set(tokenize(title))
        for token in seen:
            counter[token] += 1
            if views is not None and not pd.isna(views):
                views_by_word.setdefault(token, []).append(float(views))
            if relative is not None and not pd.isna(relative):
                relative_by_word.setdefault(token, []).append(float(relative))

    out: list[dict[str, Any]] = []
    for word, count in counter.most_common(limit):
        values = sorted(views_by_word.get(word, []))
        out.append(
            {
                "word": word,
                "titles": count,
                "median_views": values[len(values) // 2] if values else None,
                "view_index": _median_of(relative_by_word.get(word, [])),
            }
        )
    return out


def _median_of(values: list[float]) -> float | None:
    """Median of a plain list, or ``None`` when empty."""
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return float((ordered[middle - 1] + ordered[middle]) / 2)


def ngram_frequency(frame: pd.DataFrame, n: int, limit: int = 100) -> list[dict[str, Any]]:
    """Most common n-grams over stopword-filtered title tokens."""
    counter: Counter[str] = Counter()
    for title in frame["title"]:
        counter.update(ngrams(tokenize(title), n))
    return [{"ngram": gram, "count": count} for gram, count in counter.most_common(limit)]


def emoji_frequency(frame: pd.DataFrame, limit: int = 100) -> dict[str, Any]:
    counter: Counter[str] = Counter()
    for title in frame["title"]:
        counter.update(emoji_list(title))
    total = int((frame["emoji_count"] > 0).sum()) if "emoji_count" in frame.columns else 0
    return {
        "titles_with_emoji": total,
        "share_with_emoji": (total / len(frame)) if len(frame) else 0.0,
        "top": [{"emoji": char, "count": count} for char, count in counter.most_common(limit)],
    }


def punctuation_frequency(frame: pd.DataFrame, limit: int = 40) -> list[dict[str, Any]]:
    counter: Counter[str] = Counter()
    for title in frame["title"]:
        counter.update(punctuation_profile(title))
    return [{"mark": mark, "count": count} for mark, count in counter.most_common(limit)]


def caps_frequency(frame: pd.DataFrame, limit: int = 100) -> dict[str, Any]:
    counter: Counter[str] = Counter()
    for title in frame["title"]:
        counter.update(caps_words(title))
    with_caps = int((frame["caps_word_count"] > 0).sum())
    return {
        "titles_with_caps": with_caps,
        "share_with_caps": (with_caps / len(frame)) if len(frame) else 0.0,
        "top": [{"word": word, "count": count} for word, count in counter.most_common(limit)],
    }


def category_breakdown(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Share and peer-relative performance of each title category."""
    out: list[dict[str, Any]] = []
    titles = frame["title"].fillna("")

    for name, pattern in CATEGORY_PATTERNS.items():
        mask = titles.str.contains(pattern, case=False, regex=True, na=False)
        subset = frame[mask]
        median = _median(subset["view_count"]) if len(subset) else None
        out.append(
            {
                "category": name,
                "pattern": pattern,
                "titles": int(len(subset)),
                "share": (len(subset) / len(frame)) if len(frame) else 0.0,
                "median_views": median,
                "view_index": _median(subset["relative_views"]) if len(subset) else None,
                "shorts_share": (
                    float((subset["is_short"] == True).mean())  # noqa: E712
                    if len(subset) and "is_short" in subset.columns
                    else None
                ),
            }
        )
    return sorted(out, key=lambda row: row["titles"], reverse=True)


def upload_trends(frame: pd.DataFrame) -> dict[str, Any]:
    """Upload frequency by weekday, month, year, and hour."""
    dated = frame[frame["published_at"].notna()]
    if dated.empty:
        return {}

    weekday_order = [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]

    by_weekday = dated.groupby("published_weekday").agg(
        uploads=("video_id", "count"), median_views=("view_count", "median")
    )
    by_month = dated.groupby("published_month").agg(
        uploads=("video_id", "count"), median_views=("view_count", "median")
    )
    by_year = dated.groupby("published_year").agg(
        uploads=("video_id", "count"),
        median_views=("view_count", "median"),
        total_views=("view_count", "sum"),
        avg_title_length=("char_length", "mean"),
        shorts=("is_short", "sum"),
    )
    by_hour = dated.groupby("published_hour").agg(
        uploads=("video_id", "count"), median_views=("view_count", "median")
    )

    def _rows(grouped: pd.DataFrame, key: str) -> list[dict[str, Any]]:
        reset = grouped.reset_index().rename(columns={grouped.index.name or "index": key})
        return _records(reset, list(reset.columns), len(reset))

    weekday_rows = _rows(by_weekday, "published_weekday")
    weekday_rows.sort(
        key=lambda row: weekday_order.index(row["published_weekday"])
        if row["published_weekday"] in weekday_order
        else 99
    )

    return {
        "by_weekday": weekday_rows,
        "by_month": _rows(by_month, "published_month"),
        "by_year": _rows(by_year, "published_year"),
        "by_hour_utc": _rows(by_hour, "published_hour"),
        "first_upload": dated["published_at"].min().isoformat(),
        "last_upload": dated["published_at"].max().isoformat(),
    }


def views_by_bucket(frame: pd.DataFrame) -> dict[str, Any]:
    """Median views bucketed by title length, emoji count and caps count."""
    result: dict[str, Any] = {}

    length_bucket = pd.cut(
        frame["char_length"], bins=_LENGTH_BINS, labels=_LENGTH_LABELS, right=True
    )
    result["by_title_length"] = _bucket_rows(frame, length_bucket, str)

    for column, key in (("emoji_count", "by_emoji_count"), ("caps_word_count", "by_caps_count")):
        capped = frame[column].clip(upper=5)
        result[key] = _bucket_rows(
            frame, capped, lambda value: f"{int(value)}+" if int(value) == 5 else str(int(value))
        )

    return result


def _bucket_rows(frame: pd.DataFrame, bucket: pd.Series, label) -> list[dict[str, Any]]:
    """Per-bucket counts, absolute views (for display) and peer-relative index.

    ``median_views`` is what the bucket actually got; ``view_index`` is how
    those titles did against their own channel and year, and is the figure to
    compare buckets on -- absolute views mostly track when the bucket's videos
    happened to be uploaded.
    """
    grouped = frame.groupby(bucket, observed=True).agg(
        titles=("video_id", "count"),
        median_views=("view_count", "median"),
        mean_views=("view_count", "mean"),
        view_index=("relative_views", "median"),
    )
    return [
        {
            "bucket": label(index),
            "titles": _safe_int(row["titles"]),
            "median_views": None if pd.isna(row["median_views"]) else float(row["median_views"]),
            "mean_views": None if pd.isna(row["mean_views"]) else float(row["mean_views"]),
            "view_index": None if pd.isna(row["view_index"]) else float(row["view_index"]),
        }
        for index, row in grouped.iterrows()
    ]


def format_breakdown(frame: pd.DataFrame) -> dict[str, Any]:
    """Shorts vs long-form: counts, engagement and duration profile."""
    out: dict[str, Any] = {}
    for label, mask in (
        ("shorts", frame["is_short"] == True),  # noqa: E712
        ("long_form", frame["is_short"] == False),  # noqa: E712
    ):
        subset = frame[mask]
        out[label] = {
            "count": int(len(subset)),
            "share": (len(subset) / len(frame)) if len(frame) else 0.0,
            "median_views": _median(subset["view_count"]) if len(subset) else None,
            "mean_views": _mean(subset["view_count"]) if len(subset) else None,
            "median_like_rate": _median(subset["like_rate"]) if len(subset) else None,
            "median_comment_rate": _median(subset["comment_rate"]) if len(subset) else None,
            "median_duration_seconds": _median(subset["duration_seconds"]) if len(subset) else None,
            "avg_title_length": _mean(subset["char_length"]) if len(subset) else None,
            "avg_tag_count": _mean(subset["tag_count"]) if len(subset) else None,
        }
    if "short_signal" in frame.columns:
        out["short_signals"] = [
            {"signal": str(signal), "count": int(count)}
            for signal, count in frame["short_signal"].value_counts().items()
        ]
    return out


def tag_frequency(frame: pd.DataFrame, limit: int = 200) -> list[dict[str, Any]]:
    """Most common video tags (the creator's own keyword bets)."""
    counter: Counter[str] = Counter()
    for tags in frame["tags"]:
        counter.update(tag.strip().lower() for tag in tags if tag and tag.strip())
    return [{"tag": tag, "count": count} for tag, count in counter.most_common(limit)]


def dataset_overview(frame: pd.DataFrame) -> dict[str, Any]:
    """Headline counts that every report opens with."""
    return {
        "videos": int(len(frame)),
        "channels": int(frame["channel_id"].nunique()),
        "total_views": _safe_int(frame["view_count"].sum()),
        "median_views": _median(frame["view_count"]),
        "mean_views": _mean(frame["view_count"]),
        "shorts": int((frame["is_short"] == True).sum()),  # noqa: E712
        "long_form": int((frame["is_short"] == False).sum()),  # noqa: E712
        "with_tags": int((frame["tag_count"] > 0).sum()),
        "date_range": {
            "first": frame["published_at"].min().isoformat()
            if frame["published_at"].notna().any()
            else None,
            "last": frame["published_at"].max().isoformat()
            if frame["published_at"].notna().any()
            else None,
        },
    }
