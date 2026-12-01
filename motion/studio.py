"""The studio: drop footage in a folder, describe the edit in words, get a finished reel.

    studio/input/                raw footage and photos (+ optional captions.txt: order, captions)
    studio/reference/newest/     THE edit to copy (look, text style, with `same song` its song)
    studio/reference/learning/   many edits: their common style (motion/reference.learn)
    studio/music/                OPTIONAL: the song (a file you have the rights to)
    studio/output/               finished reels + .edl.json + .report.json + .sound.txt
    studio/templates/            styles learned from references

Pipeline: brief (parse_brief) -> newest reference (reference.analyze: cuts, dissolves, colour,
OCR text style, end card) -> learned style (reference.learn) -> prep (reel.prep_clips: upright,
reframe, per-clip stabilization, shot matching, 2x flow frames) -> shot quality (quality.py) ->
song map (songmap.py) -> cut plan (songmap.plan_bars) -> clip per shot (assign_slots) -> speeds
(_music_speeds) -> edit (reel_templates.direct_template: windows, motion transitions) -> text
(_lyric_overlays / _vlog_text) -> render (compositor). Precedence: brief > newest > learning.
The user-facing guide is STUDIO_README below (written to studio/README.md on every run).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import cv2
import numpy as np

from motion import quality, songmap as music
from motion.config import ROOT, MotionSettings, get_settings

STUDIO = ROOT / "studio"
FOLDERS = ("input", "reference", "reference/newest", "reference/learning", "music", "output", "templates")
VIDEO = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi")
IMAGE = (".jpg", ".jpeg", ".png", ".webp")
AUDIO = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")

# words -> template (a brief can name several things; the best total wins)
KEYWORDS = {
    "vlog_clean": "vlog daily day life lifestyle clean natural simple aesthetic routine morning",
    "clean_cuts": "minimal pro professional sharp cuts corporate brand product",
    "velocity_hype": "velocity hype energetic montage fast speed ramp",
    "photo_beat_reveal": "photo photos pictures reveal pics",
    "photo_dump": "dump memories recap month year",
    "phonk_drift": "phonk car cars drift night drive dark aggressive",
    "sports_hype": "sport sports football soccer cricket basketball gym fitness match highlights athlete",
    "cinematic_travel": "travel cinematic trip scenic nature explore journey film movie",
    "soft_love": "love couple wedding friends soft dreamy romantic family",
    "glitch_hype": "glitch gaming game gameplay gamer tech neon cyber",
    "lyric_beat": "lyric lyrics quote quotes words text",
    "big_reveal": "reveal before after transformation glow up makeover",
    "story_3d": "3d parallax depth story",
}
PHRASES = {"photo dump": ("photo_dump", 3), "before after": ("big_reveal", 3), "glow up": ("big_reveal", 3),
           "night drive": ("phonk_drift", 3), "speed ramp": ("velocity_hype", 3), "day in my life": ("vlog_clean", 3),
           "highlight reel": ("sports_hype", 2), "3d zoom": ("story_3d", 3), "lyric video": ("lyric_beat", 3)}
LOOKS = {"warm": "look_warm_gold", "golden": "look_golden_hour", "cool": "look_cool_blue", "teal": "look_teal_orange",
         "orange": "look_teal_orange", "vintage": "look_faded_film", "film": "look_faded_film", "retro": "look_faded_film",
         "contrast": "look_crisp_contrast", "punchy": "look_vibrant_pop", "vibrant": "look_vibrant_pop",
         "moody": "look_bleach_bypass", "pastel": "look_pastel", "night": "look_night_blue"}


STUDIO_README = r"""# Studio: finished Reels from your own footage

Drop footage in a folder, describe the edit in one sentence, get a finished 9:16 Reel / Short.
This file is regenerated on every run (source: `motion/studio.py`, `STUDIO_README`).

## Folders

| Folder | What goes in it |
|---|---|
| `input/` | Your raw clips and photos (any phone, any orientation, 24/30/60 fps). Optional `captions.txt`: one line per clip, `file name \| caption` - the LINE ORDER is the story order. |
| `reference/newest/` | THE edit to copy for this video: its look, its on-screen text style (lyric words), and with `same song` its soundtrack. Only the newest file counts. |
| `reference/learning/` | As many reels / shorts as you like. The studio learns what they have in COMMON (pace in beats, quick cuts, transitions, ramps, punch-ins). One style per sub-folder (`learning/aesthetic/`, `learning/hype/`), picked with `learn from aesthetic`. Each reel is analysed once and cached. |
| `music/` | The song (a file you have the rights to). Without one: the reference's song (`same song`) or a royalty-free track. |
| `output/` | Finished edits: `.mp4`, `.edl.json` (the edit), `.report.json` (everything decided and why), `.sound.txt` (which part of the song). |
| `templates/` | What was learned: `learned*.json` (from `learning/`), `<reference>.json` + `.profile.json` (from a reference). |

## Run

    .venv\Scripts\python.exe -m motion.main studio "copy the reference, same song, keep the lighting normal, day in my life vlog, in order, title: Day in my life"

Add `--dry-run` to only see how the brief was understood.

**Who decides:** your brief > the newest reference > what was learned from `learning/` > defaults.

## What it does on its own

- **Picks the footage:** every moment of every clip is scored (sharpness, shake, exposure, whip pans, how good it looks - LAION aesthetic model); clips with under 0.8 s of usable footage are left out, each shot takes the clip's best stretch. Phone clips with a rotation flag are read upright.
- **Cleans it up:** stabilization per clip only where it measurably helps, colour casts matched between clips (exposure untouched), optical-flow in-between frames so slow motion glides and speeds never judder.
- **Listens to the song:** beats, bars, 4-bar phrases, sections, chord changes, loudness, and every sung syllable / lyric line (Whisper word timings + the voice band).
- **Cuts to the music:** bar by bar with editor patterns (hold, 1, 2+2, 3+1, 2+1+1), faster where the song is busier or wordier, a new clip on every phrase start, cuts one frame before the beat.
- **Moves with it:** one steady speed in minimal style; ramps into strong cuts and slow landings in the livelier styles.
- **Transitions that follow the camera:** a pan carries on as a whip, a walk forward as a zoom-through, a new section over still pictures as a dissolve - on phrase starts, used sparingly.
- **Copies a reference:** its cuts or its rhythm, its song, its colour (unless `natural`), its on-screen text (read with OCR): a lyric reference becomes kinetic lyric words on the singing, in its learned size, case and placement; end cards and watermarks are ignored.
- **Places words like a designer:** never over a face or the shot's main object, at most 30 % behind a person (text-behind effect, people only), on the calmest part of the frame.
- **Finishes:** typography (DM Serif Display / Poppins titles and captions, Bebas Neue lyric words), fade to black at the end, loudness to -14 LUFS.

## Words the brief understands

| What | Words |
|---|---|
| Style | vlog, day in my life, clean, minimal / sophisticated / elegant, hype, velocity, speed ramp, photos, photo dump, phonk, car, night drive, sports, football, travel, cinematic, love, couple, glitch, gaming, lyrics / lyric video, reveal, before after, glow up, 3d |
| Look | warm, golden, cool, teal, orange, vintage, film, retro, contrast, punchy, vibrant, moody, pastel, night - or `natural` / `normal lighting` / `no grade` for the footage's own colour |
| Length, text | `20 seconds`, `title: ...`, `subtitle: ...` (stack with `/`: `title: A day at / the office`), `captions` / `no captions`, `no lyrics` |
| Order | `in order` (story order, `input/captions.txt`), `best moments` |
| Music | `same song` (the reference's soundtrack, from its start), `no music` |
| Reference | `copy the reference` / `ignore the reference`, `exact cuts` (the reference's own cut times), `learn from <style folder>`, `letterbox` |
| Rhythm | `faster` / `quick cuts`, `slower` / `calmer` |
| Transitions | `smooth transitions`, `trendy capcut transitions`, `hard cuts only`, `minimal` (default for vlogs) |
| Speed | `real speed` / `no slow mo` |
| Framing | `full screen` / `crop`, `framed` / `blur fill` |
| Clean-up | `no stabilization`, `no colour match` |

## Good to know

- 5-15 reels of ONE style per learning folder is plenty; mixing calm and hype averages into neither.
- Text in a reference is read (fonts and exact words are not copied), the creator's own lyric spelling corrects misheard lyrics.
- A song from a reference or your music folder is your responsibility; when posting, pick the same sound in Instagram's / TikTok's library and start it where `.sound.txt` says - the cuts stay on its beats.
- Rendering takes ~30 s per 15 s of video, ~2-3 min when words go behind people (person cut-outs).
"""


def init() -> Path:
    for f in FOLDERS:
        (STUDIO / f).mkdir(parents=True, exist_ok=True)
    (STUDIO / "README.md").write_text(STUDIO_README, encoding="utf-8")  # always current
    return STUDIO


def parse_brief(text: str) -> dict:
    """Keyword reading of the brief -> template id + overrides (and the words that decided it)."""
    t = text.lower()
    words = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
             for w in re.findall(r"[a-z0-9]+", t)]          # whole words, simple plural -> singular
    joined = " ".join(words)
    score = {k: sum(words.count(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
                    for w in v.split()) for k, v in KEYWORDS.items()}
    for ph, (k, wgt) in PHRASES.items():                      # a phrase outweighs loose words
        if ph in joined:
            score[k] += wgt
    best = max(score, key=lambda k: (score[k], k == "vlog_clean"))
    out: dict = {"template": best if score[best] > 0 else "vlog_clean",
                 "matched": {k: v for k, v in score.items() if v}}
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b", t)
    if m:
        out["seconds"] = float(m.group(1))
    for key in ("title", "subtitle"):
        m = re.search(rf"{key}\s*[:=]\s*\"?([^\",;]+)", text, re.I)
        if m:
            out[key] = m.group(1).strip()
    for w, look in LOOKS.items():
        if re.search(rf"\b{w}\b", t):
            out["look"] = look
            break
    if re.search(r"\bin order\b|\bchronolog", t):
        out["order"] = "given"
    if re.search(r"\bbest moments?\b", t):
        out["order"] = "best"
    if re.search(r"\bno music\b|\bmute\b|\bsilent\b", t):
        out["mute"] = True
    if re.search(r"\b(ignore|without|no) (the )?reference\b", t):
        out["reference"] = False
    elif re.search(r"\b(copy|mimic|like|match)\b.*\breference\b|\breference style\b", t):
        out["reference"] = True
    if re.search(r"\bletterbox|\bcinematic\b(?!.{0,20}transition)", t):
        out["letterbox"] = True
    # the reference's own song, cut where the reference cuts
    if re.search(r"same (song|music|audio|sound|track)|reference'?s? (song|music|audio)|(song|music) (of|from) the "
                 r"reference|listen to the song|same cuts|cuts? like the reference|copy the cuts", t):
        out["sync"] = True
    # cut exactly where the reference editor cut (default: cut to the song's own beats / lines)
    if re.search(r"same cuts|exact cuts|copy the cuts|cuts? like the reference", t):
        out["exact_cuts"] = True
    # keep the footage's own colour and light: no reference grade, no look
    if re.search(r"\bnatural\b|normal (light|colou?r)|light\w* (\w+ )?(remain|stay)?\s*normal|no (grade|grading|lut|filter)|"
                 r"original colou?r|untouched", t):
        out["natural"] = True
        out.pop("look", None)
    if re.search(r"\bno lyrics?\b|\bno words\b", t):
        out["no_lyrics"] = True
    if re.search(r"\bno captions?\b|\btitle only\b", t):
        out["captions"] = False
    elif re.search(r"\bcaptions?\b", t):
        out["captions"] = True
    # transitions: smooth (default - motion-matched whips / zoom-throughs), trendy (CapCut accents
    # on still cuts too), reference (only what the reference does: hard cuts + its dissolves)
    if re.search(r"\b(trendy|capcut|flashy|fancy|creative)\b.{0,20}transition|transitions?.{0,12}\b(trendy|capcut|flashy|fancy)\b", t):
        out["transitions"] = "trendy"
    elif re.search(r"\bhard cuts?\b|\bonly cuts\b|\bno transitions?\b|reference transitions?", t):
        out["transitions"] = "reference"
    elif re.search(r"\b(smooth|cinematic|seamless|motion)\b.{0,20}transition", t):
        out["transitions"] = "smooth"
    elif re.search(r"\b(minimal|minimalist|sophisticated|elegant|refined|classy)\b", t):
        out["transitions"] = "minimal"
    m = re.search(r"\blearn(?:ed|ing)? from (?:the |my )?([a-z0-9_-]+)", t)
    if m and m.group(1) not in ("all", "everything", "references", "reference"):
        out["learn_from"] = m.group(1)  # a style folder inside reference/learning
    if re.search(r"\bno stabili[sz]", t):
        out["stabilize"] = False
    if re.search(r"\b(faster|fast cuts|quick cuts|snappy)\b", t):
        out["pace"] = 0.8
    elif re.search(r"\b(slower|slow cuts|calmer|relaxed)\b", t):
        out["pace"] = 1.25
    if re.search(r"real ?speed|no slow ?mo|normal speed|no speed", t):  # footage at 1x, no ramps
        out["music_speed"] = False
    if re.search(r"no colou?r match|no shot match", t):
        out["harmonize"] = False
    return out


def _files(folder: Path, exts) -> list[Path]:
    return sorted((p for p in folder.glob("*") if p.suffix.lower() in exts), key=lambda p: (p.stat().st_mtime, p.name))


def read_captions(clips: list[Path]) -> tuple[list[Path], dict[str, str]]:
    """studio/input/captions.txt: one line per clip, `file name | caption` (the caption may be
    empty). The LINE ORDER is the story order - like filling CapCut slots. Clips not listed
    follow in capture order without a caption. Lines starting with # are notes."""
    f = STUDIO / "input" / "captions.txt"
    if not f.is_file():
        return clips, {}
    by_name = {c.name.lower(): c for c in clips}
    order, caps = [], {}
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, cap = line.partition("|")
        c = by_name.get(name.strip().lower())
        if c and c not in order:
            order.append(c)
            caps[c.name] = cap.strip()
    return order + [c for c in clips if c not in order], caps


def assign_slots(clip_durs: list[float], slot_durs: list[float], score=None,
                 clip_q: list[float] | None = None, repeat: float = 1.5,
                 must_change: list[bool] | None = None) -> list[int]:
    """Story-order matching of clips to a reference's slots (dynamic programming): every slot
    gets a clip, clips keep their order, a long clip may fill 2-3 slots (different moments of
    it). Cost = how much a clip would have to be slowed + repeats + (with ``score(clip, secs)``,
    motion/quality) how poor its best moment of that length is. A clip that is mostly blur or
    whip (``clip_q`` low) is cheap to leave out - an editor drops it."""
    n, m = len(clip_durs), len(slot_durs)
    INF = float("inf")
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back: dict[tuple[int, int], tuple[int, int]] = {}
    dp[0][0] = 0.0
    for i in range(n):
        avail = max(0.3, clip_durs[i] - 0.45)
        for j in range(m + 1):
            if dp[i][j] == INF:
                continue
            for k in range(0, 5):
                if j + k > m:
                    break
                if k == 0:
                    c = 2.5 if m >= n else 0.8  # skipping a clip the user gave us
                    if clip_q is not None:
                        c *= min(1.0, max(0.15, clip_q[i] / 0.45))
                else:
                    need = sum(slot_durs[j:j + k])
                    c = 6.0 * max(0.0, need / avail - 1.0) ** 2 + repeat * (k - 1) ** 2
                    if score is not None:
                        c += 4.0 * k * (1.0 - score(i, need / k))
                if must_change and k > 1 and any(must_change[j + 1:j + k]):
                    continue  # a phrase / section start always brings a NEW shot, never the same clip
                if dp[i][j] + c < dp[i + 1][j + k]:
                    dp[i + 1][j + k] = dp[i][j] + c
                    back[(i + 1, j + k)] = (j, k)
    if dp[n][m] == INF:
        return [s % n for s in range(m)]
    out: list[int] = [0] * m
    i, j = n, m
    while i > 0:
        pj, k = back[(i, j)]
        for s in range(pj, pj + k):
            out[s] = i - 1
        i, j = i - 1, pj
    return out


def _fix_lyrics(words: list, timeline: list | None) -> list:
    """Correct misheard lyrics with the text the reference SHOWED at that moment (OCR of the
    creator's own lyric captions): Whisper times + the creator's spelling. A Whisper word missing
    from everything on screen is swapped for an on-screen word first seen within -0.4..+0.6 s that
    no Whisper word accounts for ("don't bury him" -> "DOM PERIGNOM")."""
    if not timeline:
        return words
    import difflib
    from collections import Counter

    norm = lambda s: "".join(ch for ch in s.upper() if ch.isalnum())  # noqa: E731
    counts = Counter(norm(tok) for _t, xs in timeline for x in xs for tok in x.split() if norm(tok))
    # OCR of words SLIDING in reads fragments ("SA", "AID" of SAID) and near-misses ("PFRIGNOM"):
    # drop fragments of a longer word, map each spelling to the most frequent similar one
    toks = sorted(counts, key=lambda k: -counts[k])
    canon = {}
    for tk in toks:
        if any(tk != o and tk in o and counts[o] >= 1 and len(o) > len(tk) for o in toks):
            continue
        best = next((c for c in set(canon.values()) if difflib.SequenceMatcher(None, tk, c).ratio() >= 0.8), None)
        canon[tk] = best or tk
    vocab = set(canon.values())
    first, seen = [], set()
    for t, xs in timeline:  # first appearance of each on-screen word (canonical spelling)
        for x in xs:
            for tok in x.split():
                c = canon.get(norm(tok))
                if c and (c, round(t)) not in seen:
                    seen.add((c, round(t)))
                    first.append([t, c])
    used, out, last_swap = set(), [], -9.0
    for wi, (txt, a, b) in enumerate(words):
        nxt = norm(words[wi + 1][0]) if wi + 1 < len(words) else ""
        prv = norm(words[wi - 1][0]) if wi else ""
        if (not vocab or norm(txt) in vocab or len(norm(txt)) <= 2
                or norm(txt) + nxt in vocab or prv + norm(txt) in vocab):  # "TAKE"+"ME" = TAKEME on screen
            out.append([txt, a, b])
            continue
        if a - last_swap < 0.45:
            continue  # the tail of a word already replaced ("bury him" -> PERIGNOM)
        near = {norm(w[0]) for w in words if abs(w[1] - a) < 0.8}
        cand = [i for i, (t, x) in enumerate(first)
                if i not in used and -0.4 <= t - a <= 0.6 and norm(x) not in near and len(norm(x)) > 1]
        if cand:
            i = cand[0]
            used.add(i)
            out.append([first[i][1].strip('"').strip(), a, b])
            last_swap = a
        elif a - last_swap < 0.45:
            continue  # the tail of a word already replaced ("bury him" -> PERIGNOM)
        else:
            out.append([txt, a, b])
    return out


def _lyric_overlays(edl, mm, style: dict, t0: float, ocr: list | None = None, prep=None) -> int:
    """Kinetic lyrics: every sung word slides on as it is sung - refined: Bebas Neue (a light
    condensed face) with open letter-spacing, about half the reference's word size, gentle
    emphasis for short words. Each screen (a breath, ~2 words) is placed where the picture lets
    it breathe: never over a face or the shot's main object (a cup, a sign - found by salient
    object detection), at most 30 % behind a person's body (the text-behind effect, people
    only), and on the calmest part of the frame (few edges, no bright saturated colour)."""
    from motion.timeline import Overlay

    W, dur = edl.width, edl.duration
    edl.overlays = [o for o in edl.overlays if not (o.kind in ("text", "clip") and o.start < 0.25)]
    fade = edl.shots[-1].trans_out.dur if edl.shots and edl.shots[-1].trans_out.kind == "fadeblack" else 0.0
    starts = edl.shot_starts()
    shots: dict[int, dict] = {}

    def shot_at(t: float) -> dict:
        """What is in the shot at time t: person (box, head) or main object (box), busy map."""
        i = max(k for k, s0 in enumerate(starts) if s0 <= t + 1e-6)
        if i in shots:
            return shots[i]
        info = {"person": False, "box": None, "head": None, "busy": None}
        if prep is not None:
            try:
                from motion import subject
                from motion.config import get_settings
                from motion.media import FrameReader, probe

                s = get_settings()
                sh = edl.shots[i]
                pc = sh.pieces[len(sh.pieces) // 2]
                st = (pc.src_start + pc.src_end) / 2
                r = FrameReader(probe(Path(prep.source), s), st, st + 0.2, 10, s, width=288)
                fr = r.frame_at(st).copy()
                r.close()
                hgt, wid = fr.shape[:2]
                m = subject.person_matte(fr)
                ys, xs = np.where(m > 0.5)
                if len(ys) and (m > 0.5).mean() > 0.05 and (ys.max() - ys.min()) > 0.25 * hgt:
                    top = ys.min() + 0.2 * (ys.max() - ys.min())
                    hx = xs[ys <= top]
                    info.update(person=True, box=(xs.min() / wid, ys.min() / hgt, xs.max() / wid, ys.max() / hgt),
                                head=(hx.min() / wid, ys.min() / hgt, hx.max() / wid, top / hgt))
                else:  # no person: protect the shot's MAIN OBJECT (salient object model)
                    sal = subject.person_mask(fr, model="u2netp")
                    n_c, _lab, stats, _ = cv2.connectedComponentsWithStats((sal > 0.5).astype(np.uint8), 8)
                    if n_c > 1:
                        k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
                        if stats[k, cv2.CC_STAT_AREA] > 0.03 * sal.size:
                            x, y, w, h = stats[k, :4]
                            info["head"] = (x / wid, y / hgt, (x + w) / wid, (y + h) / hgt)
                # busy-ness: edges + bright saturated colour (neon, signage), per cell
                g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                edges = cv2.Canny(g, 60, 140).astype(np.float32) / 255.0
                hsv = cv2.cvtColor(fr, cv2.COLOR_BGR2HSV).astype(np.float32) / 255.0
                loud = np.clip(hsv[..., 1] * hsv[..., 2] * 1.6, 0, 1)
                info["busy"] = np.clip(3.0 * cv2.resize(edges, (27, 48), interpolation=cv2.INTER_AREA)
                                       + 0.8 * cv2.resize(loud, (27, 48), interpolation=cv2.INTER_AREA), 0, 1)
            except Exception:  # noqa: BLE001 - placement only
                pass
        shots[i] = info
        return info

    def over(cx, cy, bw, bh, b) -> float:
        if b is None:
            return 0.0
        ox = max(0.0, min(cx + bw / 2, b[2]) - max(cx - bw / 2, b[0]))
        oy = max(0.0, min(cy + bh / 2, b[3]) - max(cy - bh / 2, b[1]))
        return ox * oy / max(1e-6, bw * bh)

    def busy_in(cx, cy, bw, bh, busy) -> float:
        if busy is None:
            return 0.0
        hh, ww = busy.shape
        x0, x1 = int(max(0, (cx - bw / 2) * ww)), int(min(ww, (cx + bw / 2) * ww + 1))
        y0, y1 = int(max(0, (cy - bh / 2) * hh)), int(min(hh, (cy + bh / 2) * hh + 1))
        cell = busy[y0:y1, x0:x1]
        return float(cell.mean()) if cell.size else 0.0

    def place(pref_x: float, pref_y: float, bw: float, bh: float, infos: list) -> tuple[float, float]:
        """Best spot for a group over EVERY shot it is on screen for (a screen that runs across a
        cut must suit both pictures - one placed for the first shot sat on the BARISTA letters)."""
        best, best_c = (pref_x, pref_y), 9e9
        for cx in np.linspace(bw / 2 + 0.05, 1 - bw / 2 - 0.05, 11):
            for cy in np.linspace(0.13 + bh / 2, 0.64 - bh / 2, 11):
                c = 0.5 * abs(cx - pref_x) + 0.3 * abs(cy - pref_y)           # the reference's side
                for info in infos:
                    c += 6.0 * over(cx, cy, bw, bh, info["head"])                  # face / main object
                    c += 3.0 * max(0.0, over(cx, cy, bw, bh, info["box"]) - 0.3)  # body: <= 30 % behind
                    c += 1.5 * busy_in(cx, cy, bw, bh, info["busy"])               # a calm background
                if c < best_c:
                    best, best_c = (float(cx), float(cy)), c
        return best

    words = [[w[0], w[1] - t0, w[2] - t0] for w in (mm.word_items or [])
             if t0 - 0.05 <= w[1] < t0 + dur - 0.15 - fade]
    words = _fix_lyrics(words, ocr)
    if not words:
        return 0
    k_short = max(1.0, float(style.get("aspect", 1.0)))
    # refined scale: ~55 % of the reference's word size, emphasis only 1.3x
    cap_med = 0.55 * float(style.get("height_median", 0.09)) * k_short * W
    cap_max = min(cap_med * 1.3, 0.55 * float(style.get("height_max", 0.15)) * k_short * W)
    per = max(1, int(round(style.get("words_on_screen", 2))))
    sides = style.get("sides") or {"left": 0.5, "right": 0.5, "center": 0.0}
    upper = style.get("upper", 1.0) > 0.5
    font, tracking, cap_ratio = "BebasNeue-Regular.ttf", 0.06, 0.70
    rng = np.random.default_rng(7)
    screens, cur = [], []
    for w in words:
        if cur and (w[1] - cur[-1][2] > 0.3 or len(cur) >= per):
            screens.append(cur)
            cur = []
        cur.append(w)
    if cur:
        screens.append(cur)
    names = ["left", "right", "center"]
    pr = np.array([sides.get(k, 0.0) for k in names]) + 1e-3
    prev, run, n = None, 0, 0
    punct = ".,!?;:'" + chr(34)
    for si, sc in enumerate(screens):
        side = names[int(rng.choice(3, p=pr / pr.sum()))]
        if side == prev:
            run += 1
            if run >= 2:
                side = "right" if side == "left" else "left"
                run = 0
        else:
            run = 0
        prev = side
        end = screens[si + 1][0][1] - 0.02 if si + 1 < len(screens) else min(dur - 0.05 - fade, sc[-1][2] + 0.35)
        items, prev_size, dy = [], 0, 0.0
        for txt, a, _b in sc:
            word = txt.strip(punct)
            if not word:
                continue
            word = word.upper() if upper else word
            cap = cap_max if len(word) <= 2 else cap_med
            size = int(cap / cap_ratio)
            if prev_size:
                dy += (0.5 * prev_size + 0.5 * size) * 0.92 / edl.height
            prev_size = size
            items.append((word, a, size, dy))
        if not items:
            continue
        bw = min(0.9, max(len(wd) * (0.42 + tracking) * sz / W for wd, _a, sz, _d in items))
        bh = items[-1][3] + cap_ratio * (items[0][2] + items[-1][2]) / 2 / edl.height
        pref = {"left": 0.3, "right": 0.7, "center": 0.5}[side]
        span = [s0 for s0 in starts if items[0][1] - 1e-6 <= s0 < end] + [items[0][1]]
        infos = [shot_at(t_) for t_ in sorted(set(span))]
        info = {"person": any(x["person"] for x in infos)}
        gx, gy = place(pref, 0.3, bw, bh, infos)
        y0 = gy - items[-1][3] / 2
        for word, a, size, dyk in items:
            edl.overlays.append(Overlay("text", round(max(0.0, a - 0.02), 3), round(max(a + 0.15, end), 3), {
                "text": word, "style": font, "size": size, "tracking": tracking, "x": round(gx, 3),
                "y": round(y0 + dyk, 3), "anim": "slide", "from": "left" if gx <= 0.5 else "right",
                "stroke": 0, "shadow": 5, "shadow_alpha": 110, "max_width": int(W * 0.9), "max_lines": 1,
                "color": [255, 255, 255], "angle": 0,
                "behind": bool(info["person"])}))  # the text-behind effect for PEOPLE only
            n += 1
    return n



def _music_speeds(mm, cuts: list[float], why: list[str], t0: float) -> list[dict]:
    """Per shot, how fast the footage plays - set by the SONG under it: base 0.72x in a quiet
    passage up to ~1.1x when it is busy (soft slow motion is the calm-vlog signature; speeding
    phone footage up much makes it look cheap), a ramp INTO the next cut when that cut is a
    strong musical moment, and a slow landing right after one."""
    beats = np.array(mm.beats)
    energy = np.array(mm.energy)
    dens = np.array(mm.density) if getattr(mm, "density", None) else np.zeros(len(beats))
    strong = lambda w: any(k in (w or "") for k in ("phrase", "section"))  # noqa: E731
    out = []
    for j in range(len(cuts) - 1):
        a, b = t0 + cuts[j], t0 + cuts[j + 1]
        m = (beats >= a) & (beats < b)
        e = float(np.maximum(energy[m], dens[m]).mean()) if m.any() else 0.5  # the song's activity
        nxt = why[j + 1] if j + 1 < len(why) else ""
        cur = why[j] if j < len(why) else ""
        out.append({"base": round(0.92 + 0.3 * e, 3), "energy": round(e, 3),  # ~0.95x .. 1.2x
                    "ramp": strong(nxt) and (b - a) >= 1.0 and j + 1 < len(cuts) - 1,
                    "land": j > 0 and strong(cur) and (b - a) >= 1.5})
    return out


def _learned_style(want: dict, log=print) -> dict:
    """The style of studio/reference/learning (or learning/<name> when the brief says
    "learn from <name>"), saved to templates/learned[_<name>].json for inspection."""
    from motion import reference as R

    root = STUDIO / "reference" / "learning"
    name = want.get("learn_from")
    folder = root / name if name and (root / name).is_dir() else root
    paths = sorted(p for p in folder.rglob("*") if p.suffix.lower() in VIDEO)
    if not paths:
        return {}
    log(f"studio: learning from {len(paths)} edit(s) in {folder.relative_to(STUDIO)}")
    style = R.learn(paths, log=log)
    if style:
        out = STUDIO / "templates" / f"learned{'_' + name if folder != root else ''}.json"
        out.write_text(json.dumps(style, indent=1), encoding="utf-8")
    return style


def _song_window(mm, L: float) -> tuple[float, float]:
    """Which L seconds of a song to use: starting on a phrase (4-bar) boundary, ending on a bar
    line, the stretch with the most life in it (energy) - a chorus beats an intro."""
    beats = np.array(mm.beats)
    bars = [float(beats[i]) for i in range(mm.downbeat_phase, len(beats), 4)]
    if not bars or mm.duration <= L + 0.5:
        return 0.0, float(min(mm.duration, L))
    energy = np.array(mm.energy)
    best, best_sc = (0.0, min(mm.duration, L)), -1.0
    for j, t0 in enumerate(bars):
        t1 = min(bars, key=lambda b: abs(b - (t0 + L)))
        if t1 - t0 < 0.75 * L:
            t1 = t0 + L
        if t1 > mm.duration:
            break
        m = (beats >= t0) & (beats < t1)
        sc = float(energy[m].mean()) if m.any() else 0.0
        sc += 0.15 if j % 4 == 0 else 0.0  # a phrase start
        if sc > best_sc:
            best, best_sc = (t0, t1), sc
    return best


def _stack(text: str) -> str:
    """A title stacked like the reference ("Day in / my life"): `/` breaks where you say, else
    two balanced lines for 3+ words."""
    if "/" in text:
        return "\n".join(x.strip() for x in text.split("/") if x.strip())
    w = text.split()
    if len(w) < 3:
        return text
    h = (len(w) + 1) // 2
    return " ".join(w[:h]) + "\n" + " ".join(w[h:])


TITLE_FONT, TITLE_ITALIC, CAPTION_FONT = "DMSerifDisplay-Regular.ttf", "DMSerifDisplay-Italic.ttf", "Poppins-Medium.ttf"
CREAM = [245, 233, 170]


def _vlog_text(edl, prep, want: dict, caps: dict[str, str], show_caps: bool = True) -> None:
    """Soft day-in-my-life typography: a stacked serif title (cream, soft shadow, no outline -
    the "aesthetic vlog" look) with an italic subtitle on the first shot, and optionally a small
    clean sans caption per shot in the lower third (inside the Reels/TikTok safe area)."""
    from motion.timeline import Overlay

    title, sub = want.get("title"), want.get("subtitle")
    keep = []
    for o in edl.overlays:  # replace the template's loud hook with the calm title
        if o.kind in ("text", "clip") and o.start < 0.2:
            continue
        keep.append(o)
    edl.overlays = keep
    starts = edl.shot_starts()
    t_end = starts[1] if len(starts) > 1 else edl.duration
    if len(edl.shots) > 1 and edl.shots[0].trans_out.kind != "cut":  # gone before the whip / zoom starts
        t_end -= edl.shots[0].trans_out.dur
    soft = {"stroke": 0, "shadow": 8, "shadow_alpha": 150, "anim": "fade", "angle": 0}
    y_title, size = 0.20, 112
    if title:
        st = _stack(title)
        edl.overlays.append(Overlay("text", 0.08, t_end - 0.04, {**soft, "text": st, "style": TITLE_FONT,
                                    "size": size, "x": 0.31, "y": y_title, "max_width": 640, "max_lines": 4,
                                    "color": CREAM}))
    if sub:
        lines = (_stack(title).count("\n") + 1) if title else 0
        y_sub = y_title + (lines * size * 1.02 / 2 + 58) / 1920 if title else y_title
        edl.overlays.append(Overlay("text", 0.35, t_end - 0.04, {**soft, "text": sub, "style": TITLE_ITALIC,
                                    "size": 62, "x": 0.31, "y": y_sub, "max_width": 640, "max_lines": 2,
                                    "color": CREAM}))
    if not show_caps:
        return
    for i, (sh, t0) in enumerate(zip(edl.shots, starts)):
        if i == 0 and title:
            continue
        src = sh.pieces[0].src_start
        sp = max((x for x in prep.spans if x.start - 2e-3 <= src), key=lambda x: x.start, default=None)
        cap = caps.get(Path(sp.path).name, "") if sp else ""
        if cap:
            edl.overlays.append(Overlay("text", round(t0 + 0.06, 3), round(t0 + sh.duration - 0.03, 3), {
                **soft, "shadow": 5, "shadow_alpha": 170, "text": cap, "style": CAPTION_FONT, "size": 50,
                "y": 0.72, "max_width": 860, "max_lines": 2, "color": [255, 255, 255]}))


def _lab_stats(source: str, s: MotionSettings) -> tuple[list, list]:
    import cv2

    from motion.media import FrameReader, probe

    info = probe(Path(source), s)
    r = FrameReader(info, 0.0, info.duration, 2.0, s, width=240)
    labs = [cv2.cvtColor(f, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32) for _, f in r.frames()]
    r.close()
    lab = np.concatenate(labs)
    return lab.mean(0).tolist(), lab.std(0).tolist()


def run(brief: str, *, reference: Path | None = None, song: Path | None = None, template: str | None = None,
        fps: int = 30, settings: MotionSettings | None = None, log=print) -> dict:
    from motion import reference as R
    from motion.compositor import Compositor
    from motion.reel import analyze_song, prep_clips
    from motion.reel_templates import direct_template, templates

    s = settings or get_settings()
    init()
    want = parse_brief(brief)
    clips = _files(STUDIO / "input", VIDEO + IMAGE)
    if not clips:
        raise SystemExit(f"no footage: put clips or photos in {STUDIO / 'input'}")
    clips, caps = read_captions(clips)
    if caps:
        want.setdefault("order", "given")
    # reference/newest: THE edit to copy for this video (a file left directly in reference/ counts too)
    refs = [reference] if reference else (_files(STUDIO / "reference" / "newest", VIDEO)
                                          or _files(STUDIO / "reference", VIDEO))
    use_ref = bool(refs) and want.get("reference", True) and not template
    sync = bool(want.get("sync")) and use_ref
    if sync and song is None:  # the reference's own soundtrack, from its first frame
        song = refs[-1]
    song = song or next(iter(_files(STUDIO / "music", AUDIO)), None)
    if song is None:  # royalty-free fallback (CC0 library of the editing-videos skill)
        lib = ROOT / ".claude" / "skills" / "editing-videos" / "library" / "music"
        calm = want["template"] in ("vlog_clean", "cinematic_travel", "soft_love", "story_3d", "lyric_beat")
        pick = lib / ("music-cozy-acoustic.mp3" if calm else "music-funky-house.mp3")
        song = pick if pick.is_file() else None
    if song is None:
        raise SystemExit(f"no song: put one in {STUDIO / 'music'} or pass --song")
    report: dict = {"brief": brief, "understood": want, "clips": [p.name for p in clips], "song": Path(song).name,
                    "captions": caps}
    # reference/learning: general taste learned from MANY edits - fills in only what the brief and
    # the newest reference leave open (brief > newest > learning > defaults)
    learned = _learned_style(want, log)

    lut = None
    if template and (STUDIO / "templates" / f"{template}.json").is_file():  # a style learned earlier
        tpl = json.loads((STUDIO / "templates" / f"{template}.json").read_text(encoding="utf-8"))
        prof_path = STUDIO / "templates" / f"{template}.profile.json"
        prof = R.Profile(**json.loads(prof_path.read_text(encoding="utf-8"))) if prof_path.is_file() else None
    elif use_ref:
        ref = refs[-1]
        log(f"studio: breaking down the reference {ref.name}")
        prof = R.analyze(ref, s)
        name = re.sub(r"[^a-z0-9]+", "_", ref.stem.lower()).strip("_")[:40] or "reference"
        tpl = R.to_template(prof, name)
        (STUDIO / "templates").mkdir(parents=True, exist_ok=True)
        (STUDIO / "templates" / f"{name}.json").write_text(json.dumps(tpl, indent=1), encoding="utf-8")
        R.save(prof, STUDIO / "templates" / f"{name}.profile.json")
        report["reference"] = {"file": ref.name, "bpm": prof.bpm, "shots": len(prof.shots), "cuts_per_sec": prof.cuts_per_sec,
                               "on_beat": prof.on_beat_ratio, "flashes": prof.flashes, "letterbox": prof.letterbox,
                               "modes": {m: sum(sh["mode"] == m for sh in prof.shots) for m in
                                         ("normal", "fast", "slowmo", "velocity", "ramp_in")},
                               "saved_as": name}
    else:
        prof = None
        tpl = dict(templates()[template or want["template"]])
    tpl = dict(tpl)
    # brief > NEWEST reference > learning folder > defaults
    if prof is not None:
        content = [sh for sh in prof.shots if prof.content_end is None or sh["start"] < prof.content_end - 0.05]
        cps = max(0, len(content) - 1) / max(1.0, (prof.content_end or prof.duration))
        if cps < 0.25:  # one long take (the camera moves, the words carry the rhythm): hold shots
            want.setdefault("rhythm", "longtake")
            want.setdefault("transitions", "minimal")
            want.setdefault("pace", 1.6)
        lyric = bool((prof.text or {}).get("lyric")) and not want.get("no_lyrics")
        if lyric:
            want.setdefault("lyrics", True)
            want.setdefault("captions", False)
        report["newest_style"] = {"cuts_per_sec": round(cps, 2), "lyric_text": lyric,
                                  "end_card_from": prof.content_end, "text": {k: v for k, v in (prof.text or {}).items()
                                                                              if k != "timeline"}}
    if learned:
        report["learned"] = {k: learned[k] for k in ("references", "median_shot_beats", "median_shot_seconds",
                                                    "pace", "rhythm", "transitions", "speed_base", "ramps")}
        want.setdefault("pace", learned["pace"])
        want.setdefault("transitions", learned["transitions"])
        want.setdefault("rhythm", learned["rhythm"])
        if learned.get("speed_base"):
            want.setdefault("speed_base", learned["speed_base"])
    if want.get("look"):
        tpl["look"] = want["look"]
    if prof is not None and tpl.get("letterbox") and not want.get("letterbox"):
        # bars in a reference are usually landscape footage posted into a 9:16 reel - a format
        # accident, not a style. Vertical clips keep the full frame unless the brief says letterbox.
        tpl["letterbox"] = False
        report["letterbox"] = "reference is framed in black bars; not copied (say 'letterbox' to copy it)"
    if want.get("letterbox"):
        tpl["letterbox"] = True
    if want.get("natural"):  # the footage's own light and colour
        tpl.update(lut_from_reference=False, look=None)
    if want.get("title") and not tpl.get("hook"):  # a title you ask for always shows
        tpl["hook"] = {"clip": "hook_kinetic", "text": "title", "beats": 4}
    vlog = tpl["id"] == "vlog_clean" or tpl.get("calm") or bool(re.search(r"vlog|day in (my|the) life", brief, re.I))
    if want.get("order") == "given" and tpl.get("loop") and not sync:
        # one slot per clip, in story order (lengths set from the footage's quality below)
        tpl["loop"] = list(tpl.get("intro", [])) + list(tpl["loop"])
        tpl["intro"] = []
    report["template"] = tpl["id"]

    fit = "cover" if re.search(r"full ?screen|crop", brief, re.I) else "blur" if re.search(r"\bframed\b|blur(red)? (fill|background)", brief, re.I) else "auto"
    stab = want.get("stabilize", True)  # per clip, kept only where it measurably reduces shake
    # music speed (slow motion in quiet passages) needs in-between frames; shot matching evens
    # out the colour casts between clips (exposure untouched)
    mspeed = want.get("music_speed", True) and (sync or want.get("order") == "given")
    harm = want.get("harmonize", True)
    prep = prep_clips(clips, s, fps=fps, log=log, fit=fit, stabilize=stab, harmonize=harm, smooth=mspeed)
    if prof is not None and tpl.get("lut_from_reference"):  # colour matched to the reference
        mean, std = _lab_stats(prep.source, s)
        lut = R.color_lut(prof, mean, std, STUDIO / "templates" / f"{tpl['id']}.cube")
        prep = prep_clips(clips, s, fps=fps, log=log, lut=lut, fit=fit, stabilize=stab, harmonize=harm,
                          smooth=mspeed)
        report["lut"] = lut.name
    sg = analyze_song(Path(song))
    # -- what is worth keeping: every moment of every clip scored (sharp, steady, exposed, no whip)
    qtr = quality.analyze(prep.source, s, log=log, bounds=[sp.start for sp in prep.spans])
    rows = quality.clip_report(qtr, prep.spans)

    def best_score(k: int, need: float) -> float:
        sp = prep.spans[k]
        L = max(0.3, min(need, sp.duration - 0.1))
        return quality.best_window(qtr, sp.start + 0.05, sp.start + sp.duration - 0.05, L)[1]

    bars = tpl.get("bars") if want.get("order") == "given" else None
    if want.get("seconds") and not bars:
        bars = max(2, int(round(want["seconds"] * sg.bpm / 240)))
    cuts = assign = cut_why = None
    song_from = 0.0 if sync else None
    good = [k for k, r in enumerate(rows) if k == 0 or r["usable_seconds"] >= 0.8] or list(range(len(rows)))
    if sync or (want.get("order") == "given" and tpl.get("loop")):
        if sync and want.get("exact_cuts"):  # the reference's own cut points, as measured
            cuts = [float(sh["start"]) for sh in prof.shots] + [float(prof.shots[-1]["end"])]
            cuts = [min(c, sg.duration) for c in cuts]
            cut_why = ["start"] + ["reference cut"] * (len(cuts) - 2)
            tpl["loop"] = tpl["loop"][:len(cuts) - 1]
        else:
            # CUT TO THE MUSIC: the song's own beats, bars, phrases, sections, chord changes and
            # lyric lines (motion/songmap.py); pace from the reference (its average shot) or the
            # tempo, faster where the song is busier. Cuts lead the beat by one frame.
            mm = music.analyze(Path(song), s, log)
            report["_mm"] = mm
            if sync:
                end = (prof.content_end or prof.duration) if prof is not None else mm.duration
                t0, t1 = 0.0, min(mm.duration, end)  # never into the reference's end card
            else:
                L = want.get("seconds") or float(np.clip(sum(min(3.0, quality.good_run(
                    qtr, prep.spans[k].start, prep.spans[k].start + prep.spans[k].duration)) for k in good), 12, 30))
                t0, t1 = _song_window(mm, L)
            n_good = len(good)
            # bar-by-bar rhythm patterns (songmap.plan_bars); a clip may give 2-3 moments (beat jump
            # cuts), so the music - not the clip count - sets the pace
            rhythm = want.get("rhythm", "minimal" if want.get("transitions", "minimal" if vlog else "smooth")
                              == "minimal" else "full")
            minimal = rhythm in ("minimal", "longtake")
            pats = ("hold", "1") if rhythm == "longtake" else (music.MINIMAL if minimal else None)
            plan = music.plan_bars(mm, t0, t1, pace=want.get("pace", 1.0),
                                   max_shots=max(6, int((1.6 if minimal else 1.7) * n_good)),
                                   patterns=pats)
            report["rhythm"] = {"longtake": "long takes: a cut only on bar lines, shots held 1-2 bars",
                                "minimal": "minimal: every shot 2 or 4 beats"}.get(rhythm, "bar patterns")
            lead = 1.0 / fps
            cuts = [0.0] + [round(c.t - t0 - lead, 3) for c in plan] + [round(t1 - t0, 3)]
            cut_why = ["start"] + [c.why for c in plan]
            song_from = t0
            base_loop = [dict(sl, transition="cut") for sl in (tpl.get("loop") or [])] or [
                {"beats": 4, "mode": "normal", "zoom": "gentle", "transition": "cut"}]
            calm_tpl = tpl.get("calm") or tpl.get("id") == "vlog_clean" or vlog
            tpl["loop"] = [dict(base_loop[j % len(base_loop)], **({"mode": "normal", "fx": [], "zoom": "gentle"}
                                                                  if calm_tpl else {})) for j in range(len(cuts) - 1)]
            report["music"] = {"bpm": mm.bpm, "vocal": mm.vocal, "lyric_lines": mm.lyric_lines,
                               "sections": mm.sections, "song_window": [round(t0, 2), round(t1, 2)],
                               "cuts_on": [f"{c.t:.2f}s {c.why}" for c in plan]}
        sub = [k for k in good]  # usable clips only, in story order
        a_sub = assign_slots([prep.spans[k].duration for k in sub], [b - a for a, b in zip(cuts, cuts[1:])],
                             score=lambda i, need: best_score(sub[i], need), clip_q=[rows[k]["quality"] for k in sub],
                             repeat=0.5 if np.mean(np.diff(cuts)) < 1.6 else 1.5,  # fast edits reuse clips
                             must_change=[any(w in (cut_why[j] if j < len(cut_why) else "") for w in ("phrase", "section"))
                                          for j in range(len(cuts) - 1)])
        assign = [sub[i] for i in a_sub]
        # one clip in two slots back to back: hold it as ONE longer shot (skip that cut) when
        # it has a clean run long enough - a repeat with a punch-in only when it has not
        music_cut = bool(report.get("music"))
        m_cuts, m_assign, m_loop, m_why, merged = [cuts[0]], [], [], [cut_why[0]], 0
        for j, k in enumerate(assign):
            if m_assign and m_assign[-1] == k and not music_cut:
                # (fast edits keep the cut as a beat jump cut; minimal ones hold the shot instead)
                sp = prep.spans[k]
                span = cuts[j + 1] - m_cuts[-2]
                strong = any(w in (cut_why[j] if j < len(cut_why) else "") for w in ("phrase", "section"))
                if (not strong and span <= 4.5
                        and quality.good_run(qtr, sp.start, sp.start + sp.duration) >= 0.85 * span):
                    m_cuts[-1] = cuts[j + 1]
                    merged += 1
                    continue
            m_assign.append(k)
            m_loop.append(tpl["loop"][j])
            m_cuts.append(cuts[j + 1])
            if j + 1 < len(cut_why):
                m_why.append(cut_why[j + 1])
        cuts, assign, tpl["loop"], cut_why = m_cuts, m_assign, m_loop, m_why
        report["cuts"] = {"times": [round(c, 2) for c in cuts], "merged_repeats": merged,
                          "clip_per_shot": [Path(prep.spans[k].path).name for k in assign]}
    used = set(assign if assign is not None else range(len(prep.spans)))
    for k, r in enumerate(rows):
        r["used"] = k in used
        if not r["used"]:
            r["why_not"] = (f"only {r['usable_seconds']} s usable (blur/whip {int(r['blur_or_whip_share'] * 100)} %)"
                            if r["usable_seconds"] < 0.8 else "fewer shots than clips: weakest left out")
    report["clips_quality"] = rows
    tstyle = want.get("transitions", "minimal" if vlog else "smooth")
    mm = report.pop("_mm", None)
    report["_mm_l"] = mm
    speeds = _music_speeds(mm, cuts, cut_why, song_from or 0.0) if (mspeed and mm is not None and cuts) else None
    if speeds and tstyle == "minimal":  # ONE tempo for the whole piece: speed changing shot to shot reads as uneven
        g = round(float(want.get("speed_base") or np.mean([s_["base"] for s_ in speeds])) * 20) / 20
        speeds = [dict(s_, base=g, ramp=False, land=False) for s_ in speeds]
    if speeds:
        report["speeds"] = [f"{s_['base']:.2f}x{' land' if s_['land'] else ''}{' ramp' if s_['ramp'] else ''}"
                            for s_ in speeds]
    edl = direct_template(prep, sg, tpl, title=want.get("title"), subtitle=want.get("subtitle"), bars=bars,
                          fps=fps, order=want.get("order"), mute=want.get("mute", False), settings=s,
                          cuts=cuts, song_from=song_from, assign=assign, transition_style=tstyle, cut_why=cut_why,
                          speeds=speeds)
    report["transitions"] = next((n for n in edl.notes if n.startswith("TRANSITIONS")), tstyle)
    mm_l = report.pop("_mm_l", None)
    if want.get("lyrics") and mm_l is not None:  # kinetic lyrics in the reference's learned text style
        n_lyr = _lyric_overlays(edl, mm_l, (prof.text if prof is not None else {}) or {}, song_from or 0.0,
                                ocr=(prof.text or {}).get("timeline") if (prof is not None and sync) else None, prep=prep)
        report["lyrics"] = f"{n_lyr} words on screen, synced to the singing"
        if want.get("title"):
            report["title"] = "not shown: the lyric words carry the opening (as in the reference)"
    elif vlog:
        _vlog_text(edl, prep, want, caps, show_caps=want.get("captions", not sync))
    stamp = time.strftime("%Y%m%d-%H%M")
    out = STUDIO / "output" / f"{stamp}_{tpl['id']}.mp4"
    edl.save(out.with_suffix(".edl.json"))
    note = next((n for n in edl.notes if n.startswith("SONG SECTION")), "")
    out.with_suffix(".sound.txt").write_text(
        f"Song: {Path(song).name}\n{note}\nTo post with Instagram's/TikTok's licensed sound instead, pick the same "
        f"song and set its start to the first time above - the cuts are on its beats.\n", encoding="utf-8")
    log(f"studio: rendering {tpl['id']} ({edl.duration:.1f}s, {len(edl.shots)} shots)")
    res = Compositor(s).render(edl, Path(edl.source), out)
    report.update({"output": out.name, "duration": round(edl.duration, 1), "shots": len(edl.shots),
                   "render_seconds": round(res["elapsed"]), "notes": edl.notes})
    out.with_suffix(".report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report
