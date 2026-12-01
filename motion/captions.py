"""Auto-captions: speech -> word timings -> animated caption overlays (CapCut style).

faster-whisper (MIT, CTranslate2 - no PyTorch, runs on CPU) gives a timestamp for every
word. Words are grouped into short phrases the way an editor does it (the video-use skill's
rules): 1-4 words, a new phrase at punctuation or a pause >= 0.3 s, never a phrase on screen
for less than 0.35 s. Each phrase becomes one `text` overlay:

    style "karaoke"  the whole phrase shows; the word being spoken lights up (accent colour)
    style "pop"      words appear one by one on their onsets
    style "bold"     1-2 words, uppercase, big, accent on the key word (Hormozi-like)

Transcripts are cached by audio content, so re-captioning is instant.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from motion.config import MotionSettings, get_settings
from motion.timeline import Overlay


@dataclass
class Word:
    text: str
    start: float
    end: float


def transcribe(media: Path, settings: MotionSettings | None = None, model: str = "small",
               language: str | None = None, log=print) -> list[Word]:
    """Word-level transcript of any audio/video file (cached by content + model)."""
    s = settings or get_settings()
    h = hashlib.sha1(f"cap-v1|{model}|{language}".encode())
    with open(media, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    cache = s.cache_dir / "captions" / f"{h.hexdigest()[:16]}.json"
    if cache.is_file():
        return [Word(**w) for w in json.loads(cache.read_text(encoding="utf-8"))]
    from faster_whisper import WhisperModel

    import numpy as np

    cache.parent.mkdir(parents=True, exist_ok=True)
    # decode with our FFmpeg to 16 kHz mono float32 and hand Whisper the array: its own
    # decoder (PyAV) breaks across versions
    raw = subprocess.run([s.ffmpeg, "-v", "error", "-i", str(media), "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    audio = np.frombuffer(raw, np.float32).copy()
    log(f"captions: transcribing {Path(media).name} ({len(audio) / 16000:.1f}s, whisper {model}, cpu)")
    wm = WhisperModel(model, device="cpu", compute_type="int8")
    segs, _info = wm.transcribe(audio, language=language, word_timestamps=True, vad_filter=True, beam_size=5)
    words = [Word(w.word.strip(), round(w.start, 3), round(w.end, 3))
             for seg in segs for w in (seg.words or []) if w.word.strip()]
    cache.write_text(json.dumps([w.__dict__ for w in words]), encoding="utf-8")
    return words


def phrases(words: list[Word], max_words: int = 4, min_dur: float = 0.35, gap: float = 0.3) -> list[list[Word]]:
    """Editor-style phrase chunks: break at punctuation, pauses and max_words; a phrase that
    would flash too briefly grows instead of being shown on its own."""
    out: list[list[Word]] = []
    cur: list[Word] = []
    for i, w in enumerate(words):
        if cur and (len(cur) >= max_words or w.start - cur[-1].end >= gap):
            out.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?,;:]$", w.text) and (cur[-1].end - cur[0].start) >= min_dur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    merged: list[list[Word]] = []
    for p in out:  # too short to read -> join the previous phrase if it has room
        if merged and (p[-1].end - p[0].start) < min_dur and len(merged[-1]) + len(p) <= max_words + 1:
            merged[-1] += p
        else:
            merged.append(p)
    return merged


def _clean(t: str, upper: bool) -> str:
    t = t.strip()
    return t.upper() if upper else t


def caption_overlays(words: list[Word], *, style: str = "karaoke", to_output=None, color=(255, 214, 0),
                     font: str = "punch", y: float = 0.70, size: int = 92) -> list[Overlay]:
    """Caption overlays. ``to_output(src_t) -> out_t | None`` maps source time to the edit's
    output time (None = that moment is not in the edit); identity when omitted."""
    m = to_output or (lambda t: t)
    upper = style in ("bold", "karaoke")
    out = []
    for ph in phrases(words, max_words=2 if style == "bold" else 4):
        a, b = m(ph[0].start), m(ph[-1].end)
        if a is None or b is None or b <= a:
            continue
        times = [max(0.0, (m(w.start) or a) - a) for w in ph]
        text = " ".join(_clean(w.text, upper) for w in ph)
        p = {"text": text, "y": y, "size": size if style != "bold" else int(size * 1.35), "style": font,
             "max_width": 940, "max_lines": 2, "word_times": times, "accent": list(color),
             "anim": "karaoke" if style in ("karaoke", "bold") else "words", "angle": 0}
        out.append(Overlay("text", round(a, 3), round(max(b + 0.12, a + 0.35), 3), p))
    for prev, nxt in zip(out, out[1:]):  # never two captions at once
        prev.end = min(prev.end, nxt.start)
    return out
