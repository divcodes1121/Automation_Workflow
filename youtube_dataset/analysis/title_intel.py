"""The deliverable: a compact, offline title-intelligence artifact.

Everything else in ``analysis/`` describes the dataset. This module turns that
description into something a title generator can consume: which lengths, words,
and formulas are associated with the videos that actually get watched -- with
the support behind each claim attached, so a weak finding is visibly weak.

Two honesty rules are baked in, both inherited from how this repo already
publishes:

* Every figure carries its ``titles`` support count and a ``view_index``
  relative to the dataset median. An index of 1.4 on 6 titles is noise; the
  consumer can see that and ignore it.
* Anything whose wording asserts an outcome the pipeline cannot verify -- a win
  rate, a trophy count, a rank, a "best in the game" claim -- is flagged
  ``requires_claim``. The existing publish path already refuses to assert
  unverifiable things (winner detection is deferred, so no title may imply a
  result); this flag is what lets it keep refusing while still using the rest.

The artifact is a file, not an import. Nothing in ``backend/`` is touched by
this subsystem; wiring it in is a separate, deliberate step.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

import pandas as pd

LOGGER = logging.getLogger(__name__)

__all__ = ["SCHEMA_VERSION", "build_title_intelligence"]

SCHEMA_VERSION = "1.0"

# Wording that asserts something this pipeline cannot measure. Mirrors the
# "unverifiable" tagging already used in backend/recipes/title_templates.json.
_CLAIM_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b\d{1,3}\s?%", "asserts a percentage"),
    (r"\bwin\s?rates?\b|\brates?\b", "asserts a win rate"),
    (r"\b\d+\s?(?:wins?|w)\b", "asserts a win count"),
    # Plural and participle forms matter: these are matched against SINGLE
    # WORDS from the keyword table as well as whole formulas, and "\bwin\b"
    # does not match "wins" -- which is exactly how "wins" and "rate" first
    # leaked through to the publisher's scorer.
    (
        r"\b(?:won|wins?|winning|victory|victories|beat|beats|beaten|destroyed|"
        r"destroys?|comeback|comebacks|clutch|undefeated|flawless)\b",
        "asserts an outcome",
    ),
    (
        r"\b(?:ultimate champion|grand champion|royal champion|champion|champions|"
        r"master \d|rank(?:ed|ing)?)\b",
        "asserts a rank",
    ),
    (r"\b\d{4,}\s*(?:trophies|trophy)\b|\btroph(?:y|ies)\b", "asserts a trophy count"),
    (r"\b(?:#1|number one|best in the game|no\.?\s?1)\b", "asserts a meta standing"),
    (r"\bevery pro\b|\ball pros\b", "asserts what pros do"),
    (r"\bworld'?s\b", "asserts a world record"),
)

_CLAIM_RE = [(re.compile(pattern, re.IGNORECASE), reason) for pattern, reason in _CLAIM_PATTERNS]


def _claim_flags(text: str) -> list[str]:
    """Reasons ``text`` would be an unverifiable claim for this pipeline."""
    return [reason for pattern, reason in _CLAIM_RE if pattern.search(text or "")]


def _median(series: pd.Series) -> float | None:
    value = series.median()
    return None if pd.isna(value) else float(value)


def _best_bucket(buckets: list[dict[str, Any]], min_support: int) -> dict[str, Any] | None:
    """Best-performing bucket that has enough titles behind it.

    Ranked on ``view_index`` (peer-relative), not raw views: absolute views
    mostly reflect which era and which channel a bucket's videos came from, so
    ranking on them would pick whichever title length happened to be
    fashionable in the game's biggest year.
    """
    eligible = [
        bucket
        for bucket in buckets
        if (bucket.get("titles") or 0) >= min_support and bucket.get("view_index") is not None
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda bucket: bucket["view_index"])


def build_title_intelligence(
    frame: pd.DataFrame,
    *,
    analytics: dict[str, Any],
    formulas: list[dict[str, Any]],
    templates: dict[str, Any],
    keywords: list[dict[str, Any]],
    min_support: int = 20,
    top_keywords: int = 60,
    top_formulas: int = 40,
) -> dict[str, Any]:
    """Assemble the title-intelligence artifact from the computed analytics."""
    overall_median = _median(frame["view_count"]) or 0.0

    shorts = frame[frame["is_short"] == True]  # noqa: E712
    long_form = frame[frame["is_short"] == False]  # noqa: E712

    buckets = analytics.get("views_by_bucket", {})

    length = {
        "overall": {
            "avg_char_length": float(frame["char_length"].mean()),
            "median_char_length": float(frame["char_length"].median()),
            "best_bucket": _best_bucket(buckets.get("by_title_length", []), min_support),
        },
        "shorts": {
            "titles": int(len(shorts)),
            "avg_char_length": float(shorts["char_length"].mean()) if len(shorts) else None,
            "median_views": _median(shorts["view_count"]) if len(shorts) else None,
        },
        "long_form": {
            "titles": int(len(long_form)),
            "avg_char_length": float(long_form["char_length"].mean()) if len(long_form) else None,
            "median_views": _median(long_form["view_count"]) if len(long_form) else None,
        },
    }

    style = {
        "emoji": {
            "share_with_emoji": analytics.get("emojis", {}).get("share_with_emoji"),
            "by_count": buckets.get("by_emoji_count", []),
            "best_bucket": _best_bucket(buckets.get("by_emoji_count", []), min_support),
            "top": analytics.get("emojis", {}).get("top", [])[:20],
        },
        "all_caps": {
            "share_with_caps": analytics.get("caps", {}).get("share_with_caps"),
            "by_count": buckets.get("by_caps_count", []),
            "best_bucket": _best_bucket(buckets.get("by_caps_count", []), min_support),
            "top": analytics.get("caps", {}).get("top", [])[:30],
        },
        "punctuation": analytics.get("punctuation", [])[:15],
    }

    # Keywords worth using: enough support, and out-performing the median.
    keyword_rows: list[dict[str, Any]] = []
    for row in analytics.get("words", []):
        if (row.get("titles") or 0) < min_support:
            continue
        index = row.get("view_index")
        if index is None:
            continue
        keyword_rows.append(
            {
                "word": row["word"],
                "titles": row["titles"],
                "median_views": row["median_views"],
                "view_index": round(index, 3),
                "requires_claim": bool(_claim_flags(row["word"])),
            }
        )
    keyword_rows.sort(key=lambda row: row["view_index"], reverse=True)
    lift = keyword_rows[:top_keywords]
    drag = sorted(keyword_rows, key=lambda row: row["view_index"])[:20]

    # Formulas: curated first (comparable across collections), then mined
    # prefixes that more than one channel uses.
    formula_rows: list[dict[str, Any]] = []
    for row in formulas:
        if (row.get("titles") or 0) < min_support:
            continue
        flags = _claim_flags(row["formula"]) or _claim_flags(" ".join(row.get("examples", [])[:1]))
        formula_rows.append(
            {
                "formula": row["formula"],
                "source": "curated",
                "titles": row["titles"],
                "median_views": row["median_views"],
                "view_index": round(row["view_index"], 3) if row.get("view_index") else None,
                "top_slots": row.get("top_slots", [])[:5],
                "examples": row.get("examples", [])[:2],
                "requires_claim": bool(flags),
                "claim_reasons": flags,
            }
        )

    for row in templates.get("prefixes", []):
        # A prefix used by a single channel is that channel's series format,
        # not a convention worth copying.
        if (row.get("channels") or 0) < 2 or (row.get("titles") or 0) < min_support:
            continue
        flags = _claim_flags(row["prefix"])
        formula_rows.append(
            {
                "formula": row["prefix"],
                "source": "mined_prefix",
                "titles": row["titles"],
                "channels": row["channels"],
                "median_views": row["median_views"],
                "view_index": round(row["view_index"], 3) if row.get("view_index") else None,
                "examples": row.get("examples", [])[:2],
                "requires_claim": bool(flags),
                "claim_reasons": flags,
            }
        )

    formula_rows.sort(
        key=lambda row: (row["view_index"] or 0, row["titles"]), reverse=True
    )

    categories = [
        {
            "category": row["category"],
            "titles": row["titles"],
            "share": round(row["share"], 4),
            "median_views": row["median_views"],
            "view_index": round(row["view_index"], 3) if row.get("view_index") else None,
        }
        for row in analytics.get("categories", [])
        if (row.get("titles") or 0) >= min_support
    ]

    first = frame["published_at"].min()
    last = frame["published_at"].max()

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "videos": int(len(frame)),
            "channels": int(frame["channel_id"].nunique()),
            "shorts": int(len(shorts)),
            "long_form": int(len(long_form)),
            "median_views": overall_median,
            "published_from": None if pd.isna(first) else first.isoformat(),
            "published_to": None if pd.isna(last) else last.isoformat(),
            "min_support": min_support,
        },
        "length": length,
        "style": style,
        "keywords": {
            "lift": lift,
            "drag": drag,
            "distinctive_terms": keywords[:top_keywords],
        },
        "formulas": formula_rows[:top_formulas],
        "categories": categories,
        "interpretation": [
            "view_index is PEER-RELATIVE: the median performance of matching "
            "titles against their own channel in their own year (1.0 = typical "
            "for that creator that year). This is deliberate. Measured against "
            "a global median instead, the top words in this dataset were "
            "2016-era vocabulary -- 2016 uploads average ~28x the views of 2026 "
            "uploads, and the biggest channel here averages ~100x the smallest, "
            "so a raw index would rank words by era and channel size rather "
            "than by anything about the title.",
            "It is still a correlation over a self-selected sample, not proof "
            "that a pattern causes views. Peer-relative measurement removes the "
            "era and channel-size effects; it does not remove the possibility "
            "that a creator uses a certain phrasing precisely on the videos "
            "they already expect to do well.",
            "Every row carries its support ('titles'). Treat anything under the "
            "dataset's min_support as decoration, not evidence.",
            "requires_claim marks wording that asserts something this pipeline "
            "cannot verify (a win, a rank, a win rate). The publisher must not "
            "use those unless the fact is independently established -- match "
            "outcome detection is still deferred in the analyzer.",
        ],
    }
