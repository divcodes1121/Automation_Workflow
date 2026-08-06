"""Title text primitives: tokens, stopwords, emoji, caps, punctuation.

Deliberately dependency-light. NLTK is listed in the requirements and is used
when its corpora are already present, but its stopword list is downloaded on
first use -- a network call, which the offline guard blocks by design. So the
default stopword set is bundled here, extended with the Clash Royale terms that
appear in nearly every title and therefore carry no signal.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence

__all__ = [
    "ALL_STOPWORDS",
    "caps_words",
    "count_emojis",
    "emoji_list",
    "ngrams",
    "punctuation_profile",
    "title_shape",
    "tokenize",
]

# A compact English stopword list (the usual suspects; no download required).
_BASE_STOPWORDS = frozenset(
    """
a about above after again against all am an and any are aren as at be because been
before being below between both but by can cannot could couldn did didn do does
doesn doing don down during each few for from further had hadn has hasn have haven
having he her here hers herself him himself his how i if in into is isn it its
itself just ll me more most mustn my myself no nor not now o of off on once only
or other our ours ourselves out over own re s same shan she should shouldn so some
such t than that the their theirs them themselves then there these they this those
through to too under until up ve very was wasn we were weren what when where which
while who whom why will with won would wouldn y you your yours yourself yourselves
""".split()
)

# Domain terms that appear in most titles in this dataset: keeping them would
# just report that Clash Royale videos are about Clash Royale.
_DOMAIN_STOPWORDS = frozenset(
    {"clash", "royale", "cr", "clashroyale", "gameplay", "video", "youtube"}
)

ALL_STOPWORDS = _BASE_STOPWORDS | _DOMAIN_STOPWORDS

_TOKEN_RE = re.compile(r"[a-z0-9']+")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z']*")

# Emoji live across several Unicode blocks; this covers the pictographic ones
# that actually turn up in YouTube titles, plus the dingbats and flags.
_EMOJI_RANGES: tuple[tuple[int, int], ...] = (
    (0x1F300, 0x1FAFF),  # symbols & pictographs, supplemental, extended-A
    (0x1F000, 0x1F0FF),  # mahjong, dominoes, playing cards
    (0x2600, 0x27BF),  # misc symbols + dingbats
    (0x2B00, 0x2BFF),  # arrows / stars
    (0xFE00, 0xFE0F),  # variation selectors
    (0x1F1E6, 0x1F1FF),  # regional indicators (flags)
    (0x2190, 0x21FF),  # arrows
    (0x2900, 0x297F),
    (0x3030, 0x3030),
    (0x303D, 0x303D),
    (0x00A9, 0x00A9),
    (0x00AE, 0x00AE),
    (0x2122, 0x2122),
)

_PUNCTUATION_OF_INTEREST = "!?|.,:;-()[]{}\"'/\\&#*+%$@~<>="


def _is_emoji(char: str) -> bool:
    code = ord(char)
    return any(low <= code <= high for low, high in _EMOJI_RANGES)


def tokenize(text: str | None, *, drop_stopwords: bool = True, min_length: int = 2) -> list[str]:
    """Lowercase word tokens, accent-folded, optionally stopword-filtered."""
    if not text:
        return []
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    tokens = _TOKEN_RE.findall(folded.lower())
    out: list[str] = []
    for token in tokens:
        token = token.strip("'")
        if len(token) < min_length:
            continue
        if drop_stopwords and token in ALL_STOPWORDS:
            continue
        out.append(token)
    return out


def ngrams(tokens: Sequence[str], n: int) -> list[str]:
    """Space-joined n-grams over ``tokens``."""
    if n <= 0 or len(tokens) < n:
        return []
    return [" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)]


def emoji_list(text: str | None) -> list[str]:
    """Every emoji character in ``text`` (variation selectors excluded)."""
    if not text:
        return []
    return [
        char
        for char in text
        if _is_emoji(char) and not (0xFE00 <= ord(char) <= 0xFE0F)
    ]


def count_emojis(text: str | None) -> int:
    return len(emoji_list(text))


def caps_words(text: str | None, *, min_length: int = 2) -> list[str]:
    """ALL-CAPS words of at least ``min_length`` letters.

    Roman numerals and single letters are excluded by the length rule; this is
    about shouting ("INSANE", "BROKEN"), which is a measurable title tactic.
    """
    if not text:
        return []
    return [
        word
        for word in _WORD_RE.findall(text)
        if len(word) >= min_length and word.isupper()
    ]


def punctuation_profile(text: str | None) -> Counter[str]:
    """Counts of the punctuation marks that matter for title style."""
    counter: Counter[str] = Counter()
    if not text:
        return counter
    for char in text:
        if char in _PUNCTUATION_OF_INTEREST:
            counter[char] += 1
    return counter


def title_shape(title: str | None) -> dict[str, object]:
    """Per-title structural features used across the analytics."""
    text = title or ""
    words = _WORD_RE.findall(text)
    caps = caps_words(text)
    emojis = emoji_list(text)
    punctuation = punctuation_profile(text)
    digits = re.findall(r"\d+", text)

    return {
        "char_length": len(text),
        "word_count": len(words),
        "caps_word_count": len(caps),
        "caps_words": caps,
        "emoji_count": len(emojis),
        "emojis": emojis,
        "exclamation_count": punctuation.get("!", 0),
        "question_count": punctuation.get("?", 0),
        "pipe_count": punctuation.get("|", 0),
        "bracket_count": punctuation.get("(", 0) + punctuation.get("[", 0),
        "number_count": len(digits),
        "has_number": bool(digits),
        "is_question": text.strip().endswith("?") or bool(re.match(r"^\s*(how|why|what|can|is|are|do|does|should|who|which|when)\b", text, re.IGNORECASE)),
        "starts_with_number": bool(re.match(r"^\s*\d", text)),
        "uppercase_ratio": (sum(1 for c in text if c.isupper()) / len(text)) if text else 0.0,
    }


def most_common(items: Iterable[str], limit: int) -> list[tuple[str, int]]:
    """Convenience wrapper so callers do not each import Counter."""
    return Counter(items).most_common(limit)
