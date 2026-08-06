"""Title formula extraction.

Two complementary views of "what shape is this title":

* **Curated formulas** -- the hand-written patterns the brief asked for
  ("I Tried ____", "Best ____", "Can You ____"). Matching against a fixed list
  makes the result comparable between collections: the same pattern, measured
  again.
* **Mined templates** -- skeletons discovered from the data itself. Every title
  is normalised (numbers to ``{n}``, card names to ``{card}``, emoji dropped)
  and identical skeletons are counted. This is what surfaces the formulas
  nobody thought to write down.

Both report support (how many titles) alongside median views, and both keep
real examples so a template can be sanity-checked by eye rather than trusted
blind.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

LOGGER = logging.getLogger(__name__)

__all__ = ["curated_formulas", "load_card_names", "mined_templates", "CURATED_FORMULAS"]

# name -> (regex with one capturing group for the slot, display template)
CURATED_FORMULAS: dict[str, tuple[str, str]] = {
    "i_tried": (r"\bi\s+tried\s+(.{2,60})", "I Tried ____"),
    "i_used": (r"\bi\s+used\s+(.{2,60})", "I Used ____"),
    "i_reached": (r"\bi\s+(?:reached|hit|got\s+to)\s+(.{2,60})", "I Reached ____"),
    "i_played": (r"\bi\s+played\s+(.{2,60})", "I Played ____"),
    "best": (r"\bbest\s+(.{2,60})", "Best ____"),
    "top_n": (r"\btop\s+\d+\s+(.{2,60})", "Top N ____"),
    "this_deck": (r"\bthis\s+deck\s+(.{2,60})", "This Deck ____"),
    "this_card": (r"\bthis\s+card\s+(.{2,60})", "This Card ____"),
    "this_is": (r"\bthis\s+is\s+(?:the\s+)?(.{2,60})", "This Is (The) ____"),
    "only": (r"\bonly\s+(.{2,60})", "Only ____"),
    "can_you": (r"\bcan\s+you\s+(.{2,60})", "Can You ____"),
    "how_to": (r"\bhow\s+to\s+(.{2,60})", "How To ____"),
    "why": (r"\bwhy\s+(.{2,60})", "Why ____"),
    "new": (r"\bnew\s+(.{2,60})", "New ____"),
    "worlds": (r"\bworld'?s\s+(.{2,60})", "World's ____"),
    "never": (r"\bnever\s+(.{2,60})", "Never ____"),
    "stop": (r"\bstop\s+(.{2,60})", "Stop ____"),
    "you_need": (r"\byou\s+need\s+(?:to\s+)?(.{2,60})", "You Need ____"),
    "nobody": (r"\bnobody\s+(.{2,60})", "Nobody ____"),
    "what_happens": (r"\bwhat\s+happens\s+(.{2,60})", "What Happens ____"),
    "the_x_that": (r"\bthe\s+(.{2,40}?)\s+that\b", "The ____ That ..."),
    "n_wins": (r"\b(\d{1,3})\s*(?:wins?|w)\b", "N Wins"),
    "percent": (r"\b(\d{1,3})\s?%", "N%"),
    "vs": (r"\b(.{2,40}?)\s+vs\.?\s+(.{2,40})", "____ vs ____"),
    "in_year": (r"\bin\s+(20\d\d)\b", "... in YEAR"),
    "deck_guide": (r"\b(.{2,40}?)\s+deck\s+guide\b", "____ Deck Guide"),
    "ultimate": (r"\bultimate\s+(.{2,60})", "Ultimate ____"),
    "insane": (r"\b(insane|crazy|broken|op)\b\s*(.{0,60})", "INSANE/BROKEN ____"),
}

_NUMBER_RE = re.compile(r"\d+")
# Same blocks as youtube_dataset.analysis.text, written as escape sequences so
# this file stays pure ASCII (a standing rule in this repo).
_EMOJI_STRIP_RE = re.compile(
    "["
    "\\U0001f000-\\U0001faff"
    "\\u2600-\\u27bf"
    "\\u2b00-\\u2bff"
    "\\ufe00-\\ufe0f"
    "\\u2190-\\u21ff"
    "\\u2900-\\u297f"
    "]"
)
_PUNCT_RE = re.compile(r"[^\w\s{}|]")
_SPACE_RE = re.compile(r"\s+")

# Titles routinely split into "hook | channel tagline"; the tagline is noise.
# Pipe, hyphen, double hyphen, bullet (U+2022), en dash (U+2013).
_SEPARATORS = ("|", " - ", " -- ", "\u2022", "\u2013")


def load_card_names(*directories: Path) -> list[str]:
    """Card display names taken from the repo's own card art file names.

    Reads file names only -- no image is opened and the analyzer package is
    not imported, so this stays a pure offline helper.
    """
    names: set[str] = set()
    for directory in directories:
        if not directory.is_dir():
            continue
        for path in directory.glob("*.png"):
            slug = path.stem.strip().lower()
            if not slug or slug.startswith("_"):
                continue
            names.add(re.sub(r"[-_]+", " ", slug))
    # Longest first so "mega knight" wins over "knight" during replacement.
    return sorted(names, key=len, reverse=True)


def _median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return float((ordered[middle - 1] + ordered[middle]) / 2)


def curated_formulas(frame: pd.DataFrame, *, examples: int = 5) -> list[dict[str, Any]]:
    """Match every curated formula against the dataset.

    ``view_index`` is peer-relative (see
    :func:`youtube_dataset.analysis.loader._relative_views`): how the matching
    titles did against their own channel in their own year, not against a
    global median that would mostly encode era and channel size.
    """
    titles = list(frame["title"])
    views = list(frame["view_count"])
    relatives = list(frame["relative_views"])

    out: list[dict[str, Any]] = []
    for name, (pattern, display) in CURATED_FORMULAS.items():
        compiled = re.compile(pattern, re.IGNORECASE)
        hits: list[str] = []
        hit_views: list[float] = []
        hit_relative: list[float] = []
        slots: Counter[str] = Counter()

        for title, view, relative in zip(titles, views, relatives, strict=False):
            match = compiled.search(title or "")
            if not match:
                continue
            hits.append(title)
            if view is not None and not pd.isna(view):
                hit_views.append(float(view))
            if relative is not None and not pd.isna(relative):
                hit_relative.append(float(relative))
            slot = (match.group(1) or "").strip(" -|:,.")
            if slot:
                slots[slot.lower()] += 1

        if not hits:
            continue

        median = _median(hit_views)
        out.append(
            {
                "formula": display,
                "key": name,
                "pattern": pattern,
                "titles": len(hits),
                "share": len(hits) / len(titles) if titles else 0.0,
                "median_views": median,
                "view_index": _median(hit_relative),
                "top_slots": [
                    {"value": value, "count": count} for value, count in slots.most_common(10)
                ],
                "examples": hits[:examples],
            }
        )

    return sorted(out, key=lambda row: row["titles"], reverse=True)


def _skeleton(title: str, card_names: Sequence[str]) -> str:
    """Normalise one title into a comparable template skeleton."""
    text = _EMOJI_STRIP_RE.sub(" ", title or "")

    # Drop a trailing "| channel branding" segment: it is per-creator noise.
    for separator in _SEPARATORS:
        if separator in text:
            head = text.split(separator)[0]
            if len(head.strip()) >= 12:
                text = head
                break

    text = text.lower()
    # Card names arrive from file stems as space-separated ("x bow"), while
    # titles write them however they like ("X-Bow", "X_Bow"). Normalise the
    # separators first or the replacement silently misses.
    text = _SPACE_RE.sub(" ", re.sub(r"[-_/]+", " ", text))
    for name in card_names:
        if name and name in text:
            text = text.replace(name, "{card}")
    text = _NUMBER_RE.sub("{n}", text)
    text = _PUNCT_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip()


def mined_templates(
    frame: pd.DataFrame,
    *,
    card_names: Sequence[str] = (),
    min_support: int = 5,
    limit: int = 200,
    prefix_words: int = 4,
) -> dict[str, Any]:
    """Discover repeated title skeletons and repeated openings.

    ``full`` counts identical whole-title skeletons -- typically a creator's
    own series format. ``prefixes`` counts the first ``prefix_words`` words,
    which is what actually has to earn the click in a feed, and is the more
    portable finding of the two.
    """
    skeletons: Counter[str] = Counter()
    prefixes: Counter[str] = Counter()
    skeleton_views: dict[str, list[float]] = defaultdict(list)
    prefix_views: dict[str, list[float]] = defaultdict(list)
    skeleton_relative: dict[str, list[float]] = defaultdict(list)
    prefix_relative: dict[str, list[float]] = defaultdict(list)
    skeleton_examples: dict[str, list[str]] = defaultdict(list)
    prefix_examples: dict[str, list[str]] = defaultdict(list)
    channels_per_prefix: dict[str, set[str]] = defaultdict(set)

    channel_series = frame.get("channel_id")
    if channel_series is None:
        channel_series = pd.Series([None] * len(frame))

    for title, view, relative, channel in zip(
        frame["title"], frame["view_count"], frame["relative_views"], channel_series, strict=False
    ):
        skeleton = _skeleton(title or "", card_names)
        if not skeleton:
            continue
        value = float(view) if view is not None and not pd.isna(view) else None
        rel = float(relative) if relative is not None and not pd.isna(relative) else None

        skeletons[skeleton] += 1
        if value is not None:
            skeleton_views[skeleton].append(value)
        if rel is not None:
            skeleton_relative[skeleton].append(rel)
        if len(skeleton_examples[skeleton]) < 3:
            skeleton_examples[skeleton].append(title)

        words = skeleton.split()
        if len(words) >= prefix_words:
            prefix = " ".join(words[:prefix_words])
            prefixes[prefix] += 1
            if value is not None:
                prefix_views[prefix].append(value)
            if rel is not None:
                prefix_relative[prefix].append(rel)
            if len(prefix_examples[prefix]) < 3:
                prefix_examples[prefix].append(title)
            if isinstance(channel, str):
                channels_per_prefix[prefix].add(channel)

    def _rows(
        counter: Counter[str],
        views: dict[str, list[float]],
        relative: dict[str, list[float]],
        examples: dict[str, list[str]],
        key: str,
        channels: dict[str, set[str]] | None = None,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for template, count in counter.most_common():
            if count < min_support:
                break
            row: dict[str, Any] = {
                key: template,
                "titles": count,
                "median_views": _median(views.get(template, [])),
                # Peer-relative, so a template is not credited for having been
                # used by a big channel in a big year.
                "view_index": _median(relative.get(template, [])),
                "examples": examples.get(template, []),
            }
            if channels is not None:
                # A template used by many channels is a genuine convention;
                # one used by a single channel is that channel's own series.
                row["channels"] = len(channels.get(template, ()))
            rows.append(row)
            if len(rows) >= limit:
                break
        return rows

    return {
        "full": _rows(
            skeletons, skeleton_views, skeleton_relative, skeleton_examples, "template"
        ),
        "prefixes": _rows(
            prefixes,
            prefix_views,
            prefix_relative,
            prefix_examples,
            "prefix",
            channels_per_prefix,
        ),
        "min_support": min_support,
        "prefix_words": prefix_words,
    }
