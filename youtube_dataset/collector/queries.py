"""Search-term catalogue and time-window slicing.

Three tiers of query, ordered by priority so the quota is spent on the good
stuff first:

1. the curated seed terms (priority 10),
2. card-name terms derived from the repo's own card art (priority 40) -- the
   ``assets/cards`` and ``assets/Evolutions`` folders already enumerate every
   card in the game, so the query list stays current for free,
3. generated modifier x subject combinations (priority 60).

Each term is then sliced into published-at windows, because ``search.list``
returns at most ~500 results per query no matter how many pages you ask for.
Slicing by date is the only way past that ceiling.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

__all__ = [
    "SEED_QUERIES",
    "card_queries",
    "expand_windows",
    "generated_queries",
    "seed_queries",
]

# -- Tier 1: the curated list (verbatim; this is the spine of the dataset) -----
SEED_QUERIES: tuple[str, ...] = (
    "Clash Royale",
    "Clash Royale Gameplay",
    "Clash Royale Deck",
    "Clash Royale Best Deck",
    "Clash Royale Evolution",
    "Clash Royale Evo",
    "Clash Royale Ranked",
    "Clash Royale Ultimate Champion",
    "Clash Royale Ladder",
    "Clash Royale Challenge",
    "Clash Royale Tournament",
    "Clash Royale Funny",
    "Clash Royale Meme",
    "Clash Royale Shorts",
    "Clash Royale Short",
    "Clash Royale New Card",
    "Clash Royale Balance Changes",
    "Clash Royale Pro",
    "Clash Royale Live",
    "Clash Royale Tips",
    "Clash Royale Guide",
    "Clash Royale 2026",
    "Clash Royale Arena",
    "Clash Royale Draft",
    "Clash Royale 2v2",
    "Clash Royale Goblin Queen",
    "Clash Royale 20 Win",
    "Clash Royale Path of Legends",
    "Clash Royale Giant",
    "Clash Royale Hog Rider",
    "Clash Royale Pekka",
    "Clash Royale Log Bait",
    "Clash Royale Miner",
    "Clash Royale Lavaloon",
    "Clash Royale Beatdown",
    "Clash Royale Cycle",
    "Clash Royale Bridge Spam",
    "Clash Royale Royal Giant",
    "Clash Royale X Bow",
    "Clash Royale Mortar",
    "Clash Royale Balloon",
    "Clash Royale Ram Rider",
    "Clash Royale Electro Giant",
    "Clash Royale Mega Knight",
    "Clash Royale Elite Barbarians",
    "Clash Royale Skeleton King",
    "Clash Royale Monk",
    "Clash Royale Archer Queen",
    "Clash Royale Little Prince",
    "Clash Royale Evo Firecracker",
    "Clash Royale Evo Knight",
    "Clash Royale Evo Bomber",
    "Clash Royale Evo Wizard",
    "Clash Royale Evo Valkyrie",
)

# -- Tier 3 building blocks ---------------------------------------------------
# Kept small on purpose: the combination count is the product of these lists,
# and every extra term is another 100-unit search page.
_MODIFIERS: tuple[str, ...] = (
    "Deck",
    "Best Deck",
    "Gameplay",
    "Guide",
    "Tips",
    "Challenge",
    "Shorts",
    "Pro",
    "Funny",
    "Ranked",
)

_ARCHETYPES: tuple[str, ...] = (
    "Log Bait",
    "Hog Cycle",
    "Beatdown",
    "Bridge Spam",
    "Control",
    "Siege",
    "Lavaloon",
    "Golem",
    "Graveyard",
    "Miner Poison",
    "Splashyard",
    "Three Musketeers",
)

_META_TERMS: tuple[str, ...] = (
    "Balance Changes",
    "New Card",
    "New Evolution",
    "Season Update",
    "Meta Deck",
    "Ladder Push",
    "Trophy Push",
    "Grand Challenge",
    "Classic Challenge",
    "Clan Wars",
    "Path of Legends",
    "Ultimate Champion",
    "Goblin Queen",
    "Mega Draft",
    "Touchdown",
)

_PREFIX = "Clash Royale"

# Card art file stems are slugs ("hog-rider", "mega-knight"); a couple of them
# do not title-case into the in-game name, so they get an explicit mapping.
_SLUG_OVERRIDES: dict[str, str] = {
    "pekka": "PEKKA",
    "mini-pekka": "Mini PEKKA",
    "x-bow": "X-Bow",
    "the-log": "The Log",
    "e-wiz": "Electro Wizard",
    "e-dragon": "Electro Dragon",
    "e-giant": "Electro Giant",
    "e-spirit": "Electro Spirit",
    "pekka-evolution": "PEKKA",
}


def seed_queries() -> list[tuple[str, int, bool]]:
    """Curated terms as ``(query, priority, is_generated)``."""
    return [(term, 10, False) for term in SEED_QUERIES]


def card_queries(*card_dirs: Path, modifiers: Sequence[str] = ("Deck", "Gameplay")) -> list[
    tuple[str, int, bool]
]:
    """Terms built from the card art already bundled in this repo.

    Reads only file names -- no image is opened, and the analyzer package is
    not imported. Missing directories are skipped silently so the collector
    still works in a checkout without the art.
    """
    names: set[str] = set()
    for directory in card_dirs:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.png")):
            display = _slug_to_name(path.stem)
            if display:
                names.add(display)

    out: list[tuple[str, int, bool]] = []
    for name in sorted(names):
        out.append((f"{_PREFIX} {name}", 40, True))
        for modifier in modifiers:
            out.append((f"{_PREFIX} {name} {modifier}", 60, True))
    return out


def generated_queries(*, year: int | None = None) -> list[tuple[str, int, bool]]:
    """Modifier x archetype x meta-term combinations."""
    current_year = year or datetime.now(timezone.utc).year
    out: list[tuple[str, int, bool]] = []

    for archetype in _ARCHETYPES:
        out.append((f"{_PREFIX} {archetype}", 40, True))
        for modifier in _MODIFIERS:
            out.append((f"{_PREFIX} {archetype} {modifier}", 60, True))

    for term in _META_TERMS:
        out.append((f"{_PREFIX} {term}", 40, True))
        out.append((f"{_PREFIX} {term} {current_year}", 60, True))

    for modifier in _MODIFIERS:
        out.append((f"{_PREFIX} {modifier} {current_year}", 50, True))

    return out


def build_catalogue(
    *,
    include_generated: bool = True,
    card_dirs: Sequence[Path] = (),
    year: int | None = None,
) -> list[tuple[str, int, bool]]:
    """The full, de-duplicated query catalogue in priority order."""
    entries = seed_queries()
    if include_generated:
        entries += card_queries(*card_dirs)
        entries += generated_queries(year=year)

    best: dict[str, tuple[str, int, bool]] = {}
    for query, priority, generated in entries:
        normalised = re.sub(r"\s+", " ", query).strip()
        key = normalised.lower()
        current = best.get(key)
        if current is None or priority < current[1]:
            best[key] = (normalised, priority, generated)
    return sorted(best.values(), key=lambda item: (item[1], item[0]))


def expand_windows(
    *,
    start_year: int,
    window_days: int,
    now: datetime | None = None,
) -> list[tuple[datetime, datetime]]:
    """Contiguous ``(published_after, published_before)`` slices, newest first.

    Newest first because recent titles are the ones worth learning from: an
    interrupted collection should already have covered the useful period.
    """
    end = now or datetime.now(timezone.utc)
    start = datetime(start_year, 1, 1, tzinfo=timezone.utc)
    step = timedelta(days=window_days)

    windows: list[tuple[datetime, datetime]] = []
    cursor = end
    while cursor > start:
        window_start = max(start, cursor - step)
        windows.append((window_start, cursor))
        cursor = window_start
    return windows


def iter_query_windows(
    catalogue: Sequence[tuple[str, int, bool]],
    windows: Sequence[tuple[datetime, datetime]],
) -> Iterator[tuple[str, int, bool, datetime, datetime]]:
    """Cross the catalogue with the windows, newest window of each term first."""
    for query, priority, generated in catalogue:
        for after, before in windows:
            yield query, priority, generated, after, before


def _slug_to_name(slug: str) -> str | None:
    """Turn a card-art file stem into the card's display name."""
    cleaned = slug.strip().lower()
    if not cleaned or cleaned.startswith("_"):
        return None
    if cleaned in _SLUG_OVERRIDES:
        return _SLUG_OVERRIDES[cleaned]
    words = [word for word in re.split(r"[-_\s]+", cleaned) if word]
    if not words:
        return None
    return " ".join(word.upper() if len(word) <= 2 else word.capitalize() for word in words)
