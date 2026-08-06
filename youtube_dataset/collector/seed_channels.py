"""Curated seed channels and their resolution to channel ids.

A channel name is not an identifier, so every seed has to be resolved to a
``UC...`` id before it can be crawled. Two routes:

* ``channels.list?forHandle=@name`` -- 1 unit, exact, but only if the handle
  is right;
* ``search.list?type=channel`` -- 100 units, fuzzy, and perfectly capable of
  returning a fan channel with a similar name.

Both routes are therefore gated on a title-similarity check. A candidate whose
title does not look like the seed name is recorded as unresolved for manual
review rather than silently crawled: an entire wrong channel's uploads would
poison the dataset far more than a missing one.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

__all__ = ["SEED_CHANNELS", "SeedChannel", "name_similarity", "resolve_seed_channels"]

LOGGER = logging.getLogger(__name__)

# Below this title similarity a candidate is not accepted automatically.
MIN_NAME_SIMILARITY = 0.62


@dataclass(frozen=True)
class SeedChannel:
    """A channel we want crawled in full, by name and (maybe) by handle."""

    name: str
    # Best-known @handle. Only a hint: a handle that resolves to a channel
    # whose title does not match ``name`` is rejected like any other candidate.
    handle: str | None = None
    # Alternative spellings accepted by the similarity gate.
    aliases: tuple[str, ...] = ()


SEED_CHANNELS: tuple[SeedChannel, ...] = (
    SeedChannel("Clash Royale", handle="ClashRoyale", aliases=("Clash Royale Official",)),
    SeedChannel("SirTag", handle="SirTagCR", aliases=("SirTagCR",)),
    SeedChannel("Ian77", handle="Ian77", aliases=("Ian77 - Clash Royale",)),
    SeedChannel("Ryley", aliases=("Ryley Clash Royale", "RyleyCR")),
    SeedChannel("Boss_CR", aliases=("Boss CR", "BossCR")),
    SeedChannel("Hunter CR", aliases=("HunterCR", "Hunter")),
    SeedChannel("Eragon", aliases=("Eragon Clash Royale", "EragonCR")),
    SeedChannel("Morten Royale", aliases=("Morten", "MortenRoyale")),
    SeedChannel("Orange Juice Gaming", handle="OrangeJuiceGaming", aliases=("OJ", "OJ Gaming")),
    SeedChannel("Ken", aliases=("Ken Clash Royale", "KFC Ken")),
    SeedChannel("B-rad", aliases=("Brad", "B rad", "BradCR")),
    SeedChannel("Surgical Goblin", handle="SurgicalGoblin", aliases=("SurgicalGoblin",)),
)


def _normalise(text: str) -> str:
    """Lowercase, strip punctuation and collapse spaces for comparison."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def name_similarity(seed: SeedChannel, candidate_title: str) -> float:
    """Best similarity of ``candidate_title`` against the seed's names."""
    candidate = _normalise(candidate_title)
    if not candidate:
        return 0.0
    best = 0.0
    for name in (seed.name, *seed.aliases):
        target = _normalise(name)
        if not target:
            continue
        # A containment match ("ian77 clash royale" contains "ian77") is the
        # common real-world case and SequenceMatcher underrates it.
        if target in candidate or candidate in target:
            best = max(best, 0.95)
        best = max(best, SequenceMatcher(None, target, candidate).ratio())
    return best


def resolve_seed_channels(
    api,  # youtube_dataset.collector.api.YouTubeApi
    repository,  # youtube_dataset.database.repository.DatasetRepository
    *,
    seeds: tuple[SeedChannel, ...] = SEED_CHANNELS,
    allow_search: bool = True,
) -> dict[str, str | None]:
    """Resolve each seed to a channel id, registering it for a full crawl.

    Returns ``{seed name: channel_id or None}``. Already-resolved seeds are
    skipped without spending a unit, so this is safe to call on every run.
    """
    from youtube_dataset.collector.parsers import parse_channel  # noqa: PLC0415

    resolved: dict[str, str | None] = {}

    for seed in seeds:
        progress_key = f"seed_channel:{seed.name}"
        existing = repository.get_progress(progress_key)
        if existing is not None and existing.value:
            resolved[seed.name] = existing.value
            LOGGER.debug("seed %s already resolved to %s", seed.name, existing.value)
            continue

        candidates: list[dict] = []

        if seed.handle:
            try:
                response = api.channels(handle=seed.handle)
                candidates.extend(response.get("items", []))
            except Exception as exc:  # a bad handle must not abort the run
                LOGGER.warning("handle lookup failed for %s: %s", seed.name, exc)

        if not candidates and allow_search:
            try:
                response = api.search(seed.name, result_type="channel", order="relevance")
                ids = [
                    (item.get("id") or {}).get("channelId")
                    for item in response.get("items", [])
                ]
                ids = [value for value in ids if value][:5]
                if ids:
                    detail = api.channels(channel_ids=ids)
                    candidates.extend(detail.get("items", []))
            except Exception as exc:
                LOGGER.warning("channel search failed for %s: %s", seed.name, exc)

        best_item = None
        best_score = 0.0
        for item in candidates:
            title = ((item.get("snippet") or {}).get("title")) or ""
            score = name_similarity(seed, title)
            if score > best_score:
                best_item, best_score = item, score

        if best_item is None or best_score < MIN_NAME_SIMILARITY:
            LOGGER.warning(
                "seed channel %r unresolved (best score %.2f) -- add its handle to "
                "SEED_CHANNELS or its channel id manually",
                seed.name,
                best_score,
            )
            repository.set_progress(
                progress_key, None, {"status": "unresolved", "best_score": best_score}
            )
            resolved[seed.name] = None
            continue

        values = parse_channel(best_item) or {}
        values.update(
            {
                "is_seed": True,
                "is_cr_channel": True,
                "discovered_via": "seed",
                "resolution_confidence": round(best_score, 3),
            }
        )
        row, _created = repository.upsert_channel(values)
        if row.crawl_state not in {"in_progress", "complete"}:
            row.crawl_state = "pending"
        repository.set_progress(
            progress_key, row.channel_id, {"status": "resolved", "score": best_score}
        )
        resolved[seed.name] = row.channel_id
        LOGGER.info(
            "seed channel %r -> %s (%r, score %.2f)",
            seed.name,
            row.channel_id,
            row.title,
            best_score,
        )

    repository.commit()
    return resolved
