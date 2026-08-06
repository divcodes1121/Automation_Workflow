"""Consumer for the offline title-intelligence artifact.

The ``youtube_dataset/`` subsystem collects real Clash Royale YouTube titles and
measures which shapes, words and lengths the watched videos use. It writes
``exports/title_intelligence.json``. This module is the *backend* side of that
handoff.

The coupling is a FILE, exactly like the analyzer's ``gameplay_analysis.json``:
nothing here imports ``youtube_dataset``, and the artifact is read as a plain
dict. If it is missing, stale, or malformed, every function degrades to
"no opinion" and :func:`backend.services.publish_metadata.pick_title` falls back
to its original deterministic rotation. Publishing must never depend on the
dataset existing.

Two rules the scorer will not break, both inherited from how this repo already
publishes:

* **Nothing may claim an outcome.** Keywords and formulas the dataset flags
  ``requires_claim`` (a win, a rank, a win rate, "#1 in the meta") are ignored
  when scoring, so evidence can never nudge a title toward a claim the analyzer
  cannot back. The template library's own ``unverifiable`` gate is unchanged
  and still runs first.
* **Weak evidence is not evidence.** Rows below the dataset's own
  ``min_support`` are dropped rather than trusted.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["TitleIntelligence", "load_title_intelligence", "score_title"]

_WORD_RE = re.compile(r"[a-z0-9']+")
_SPACE_RE = re.compile(r"\s+")

# Defence in depth. The dataset already flags claim wording with
# ``requires_claim``, but the publisher must be safe against an OLD or sloppier
# artifact too -- a single stemmed word ("wins", "rate") once slipped past the
# dataset's own regex, and the publisher should not have to trust it. Any
# keyword or formula containing one of these is discarded on load, so measured
# evidence can never bias a title toward a claim the analyzer cannot back.
_CLAIM_WORDS = frozenset(
    """
    win wins winning won victory victories beat beats beaten lose loses lost
    losing defeat defeated destroy destroys destroyed comeback comebacks clutch
    undefeated flawless rate rates winrate percent champion champions champ
    trophy trophies rank ranked ranking record records unbeaten perfect
    """.split()
)

# A view_index this far from 1.0 is treated as the pattern having no effect;
# it keeps near-median noise from reordering titles for no reason.
_NEUTRAL_BAND = 0.05
# Caps so one wild keyword cannot dominate the ranking.
_MAX_KEYWORD_BONUS = 0.60
_MAX_FORMULA_BONUS = 0.50
_MAX_LENGTH_BONUS = 0.20


@dataclass(frozen=True)
class TitleIntelligence:
    """A loaded, validated view of the dataset's findings.

    ``available`` is False for the "no dataset yet" case, which is the normal
    state until the user has run the collector. Every accessor is safe to call
    either way.
    """

    available: bool = False
    generated_at: str | None = None
    videos: int = 0
    min_support: int = 0
    # word -> view_index, claim-flagged words already removed.
    keyword_index: dict[str, float] = field(default_factory=dict)
    # normalised formula/prefix wording -> view_index.
    formula_index: dict[str, float] = field(default_factory=dict)
    # Character-length band that performed best, as (low, high), and how much
    # better it actually did. The band is only worth weighting in proportion to
    # its measured effect: on real data it came out at 1.04x, so a flat bonus
    # would have let a 4% effect outvote a 40% keyword effect.
    best_length: tuple[int, int] | None = None
    best_length_index: float = 1.0
    source_path: Path | None = None

    def describe(self) -> str:
        """One line for the CLI/log, so a run says which evidence it used."""
        if not self.available:
            return "title intelligence: none (using the curated rotation)"
        parts = [
            f"{self.videos:,} videos",
            f"{len(self.keyword_index)} keywords",
            f"{len(self.formula_index)} formulas",
        ]
        if self.best_length:
            parts.append(f"best length {self.best_length[0]}-{self.best_length[1]} chars")
        return "title intelligence: " + ", ".join(parts)


def _default_path() -> Path:
    """Where the dataset subsystem writes its artifact by default.

    ``TITLE_INTELLIGENCE_PATH`` overrides it, which is how you point the
    publisher at an older snapshot -- or at nothing, to reproduce a previous
    run's titles exactly.
    """
    import os  # noqa: PLC0415 - only needed for the override

    override = os.getenv("TITLE_INTELLIGENCE_PATH", "").strip()
    project_root = Path(__file__).resolve().parent.parent.parent
    if override:
        candidate = Path(override)
        return candidate if candidate.is_absolute() else project_root / candidate
    return project_root / "youtube_dataset" / "exports" / "title_intelligence.json"


def _parse_bucket(label: Any) -> tuple[int, int] | None:
    """``"41-50"`` -> ``(41, 50)``; ``"100+"`` -> ``(100, 140)``."""
    if not isinstance(label, str):
        return None
    text = label.strip()
    if text.endswith("+"):
        try:
            low = int(text[:-1])
        except ValueError:
            return None
        return low, low + 40
    parts = text.split("-")
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def _normalise(text: str) -> str:
    return _SPACE_RE.sub(" ", re.sub(r"[^a-z0-9{}\s]+", " ", text.lower())).strip()


@lru_cache(maxsize=4)
def load_title_intelligence(path: str | None = None) -> TitleIntelligence:
    """Load the artifact, or return an unavailable instance.

    Cached per path: the file is read once per process. Any problem at all --
    absent, unreadable, wrong schema -- yields ``available=False`` and a single
    log line, never an exception. A missing dataset must not be able to fail an
    upload.
    """
    target = Path(path) if path else _default_path()

    if not target.is_file():
        logger.debug("No title intelligence at %s; using the curated rotation", target)
        return TitleIntelligence(source_path=target)

    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Could not read title intelligence (%s); using the rotation", exc)
        return TitleIntelligence(source_path=target)

    if not isinstance(payload, dict) or "keywords" not in payload:
        logger.warning("%s is not a title-intelligence artifact; using the rotation", target)
        return TitleIntelligence(source_path=target)

    dataset = payload.get("dataset") or {}
    min_support = int(dataset.get("min_support") or 0)

    keyword_index: dict[str, float] = {}
    for row in (payload.get("keywords") or {}).get("lift", []) or []:
        word, index = _usable_row(row, "word", min_support)
        if word:
            keyword_index[word] = index
    for row in (payload.get("keywords") or {}).get("drag", []) or []:
        word, index = _usable_row(row, "word", min_support)
        if word:
            keyword_index[word] = index

    formula_index: dict[str, float] = {}
    for row in payload.get("formulas") or []:
        wording, index = _usable_row(row, "formula", min_support)
        if not wording:
            continue
        # Curated formulas are display strings ("I Tried ____"); the blank is
        # not part of the wording to match against a candidate title.
        cleaned = _normalise(wording.replace("_", " "))
        if len(cleaned) >= 4:
            formula_index[cleaned] = index

    overall = (payload.get("length") or {}).get("overall") or {}
    best_bucket = overall.get("best_bucket")
    best_length = None
    best_length_index = 1.0
    if isinstance(best_bucket, dict):
        best_length = _parse_bucket(best_bucket.get("bucket"))
        raw_index = best_bucket.get("view_index")
        if isinstance(raw_index, (int, float)):
            best_length_index = float(raw_index)

    intelligence = TitleIntelligence(
        available=bool(keyword_index or formula_index or best_length),
        generated_at=payload.get("generated_at"),
        videos=int(dataset.get("videos") or 0),
        min_support=min_support,
        keyword_index=keyword_index,
        formula_index=formula_index,
        best_length=best_length,
        best_length_index=best_length_index,
        source_path=target,
    )
    logger.info(intelligence.describe())
    return intelligence


def _usable_row(row: Any, key: str, min_support: int) -> tuple[str | None, float]:
    """Extract ``(wording, view_index)`` from one artifact row, or ``(None, 1.0)``.

    Drops rows that assert something unverifiable, that lack a measured index,
    or that do not clear the dataset's own support threshold.
    """
    if not isinstance(row, dict):
        return None, 1.0
    if row.get("requires_claim"):
        return None, 1.0
    wording = row.get(key)
    index = row.get("view_index")
    if not isinstance(wording, str) or not isinstance(index, (int, float)):
        return None, 1.0
    if min_support and int(row.get("titles") or 0) < min_support:
        return None, 1.0

    cleaned = wording.strip().lower()
    # Second gate, independent of the artifact's own flagging.
    if _CLAIM_WORDS.intersection(_WORD_RE.findall(cleaned)):
        return None, 1.0
    return cleaned, float(index)


def score_title(title: str, intelligence: TitleIntelligence) -> float:
    """Score a candidate title against the dataset. Higher is better.

    ``0.0`` means "no evidence either way", which is what every title gets when
    no dataset exists -- so the caller's original ordering survives untouched.

    The score combines three measured effects, each capped so no single signal
    can dominate:

    * words the dataset associates with above/below-median views,
    * formula wording (curated patterns and mined openings) present in the title,
    * distance from the length band that actually performed.
    """
    if not intelligence.available or not title:
        return 0.0

    normalised = _normalise(title)
    score = 0.0

    words = set(_WORD_RE.findall(normalised))
    deltas = [
        intelligence.keyword_index[word] - 1.0
        for word in words
        if word in intelligence.keyword_index
        and abs(intelligence.keyword_index[word] - 1.0) > _NEUTRAL_BAND
    ]
    if deltas:
        # Mean, not sum: a long title should not win by containing more words.
        mean_delta = sum(deltas) / len(deltas)
        score += max(-_MAX_KEYWORD_BONUS, min(_MAX_KEYWORD_BONUS, mean_delta))

    best_formula = 0.0
    for wording, index in intelligence.formula_index.items():
        if wording and wording in normalised:
            best_formula = max(best_formula, index - 1.0)
    if abs(best_formula) > _NEUTRAL_BAND:
        score += max(-_MAX_FORMULA_BONUS, min(_MAX_FORMULA_BONUS, best_formula))

    if intelligence.best_length:
        # Worth only what it was measured to be worth, capped.
        weight = min(_MAX_LENGTH_BONUS, max(0.0, intelligence.best_length_index - 1.0))
        if weight > _NEUTRAL_BAND:
            low, high = intelligence.best_length
            length = len(title)
            if low <= length <= high:
                score += weight
            else:
                # Linear falloff: 20 characters outside the band cancels it.
                distance = low - length if length < low else length - high
                score += weight * max(-1.0, 1.0 - distance / 20.0)

    return score
