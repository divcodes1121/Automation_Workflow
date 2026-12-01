"""Music map + cut planner: cut where the MUSIC changes, at the pace the music sets.

How editors cut to a song (editing-videos skill: "cut music on its phrases, downbeats for key
cuts"; editor guides: "cut at the start of a phrase - 4 or 8 bars", "downbeats for scene
changes, beats 2 and 4 for smaller ones", "cut when a lyric brings new information or the
harmony / instrumentation changes", "don't cut on every kick - a metronome with pictures";
AutoMatch, arXiv 2303.01884: music boundaries alone do not decide cuts, the track's overall
style does). This module measures those events on the actual song:

  beats, downbeats, bars     librosa beat tracking + kick-weighted bar phase (reel.analyze_song)
  phrases                    every 4 bars from the first downbeat
  sections                   structural segmentation of beat-synchronous chroma + MFCC
  harmony                    chord changes: chroma distance between consecutive beats
  energy                     loudness per beat (sets the pace: busy -> shorter shots)
  lyrics                     line starts from Whisper word timings (the words are often wrong
                             on sung audio, their TIMES are good) - "the words changing"

and ``plan_cuts`` chooses the cut points with dynamic programming: every candidate (a beat, or
a lyric entrance just off it) earns points for what changes there, every shot pays for how far
its length is from the target at that moment of the song, and lengths stay inside a
not-too-fast / not-too-slow window.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from motion.config import MotionSettings, get_settings


@dataclass
class MusicMap:
    duration: float
    bpm: float
    beats: list            # seconds
    downbeat_phase: int    # beats[phase::4] are bar starts
    energy: list           # per beat, 0..1 (smoothed loudness)
    onset: list            # per beat, 0..1 (attack strength)
    harmony: list          # per beat, 0..1 (how much the chord changes INTO this beat)
    sections: list         # section start times
    lyric_lines: list      # lyric line start times
    words: list = field(default_factory=list)  # word start times
    vocal: bool = False
    syllables: list = field(default_factory=list)  # vocal-band onsets (sung syllables), seconds
    density: list = field(default_factory=list)
    word_items: list = field(default_factory=list)  # [text, start, end] of every sung word    # per beat, 0..1: how busy the VOICE is (6+/s = 1)

    @property
    def beat_dt(self) -> float:
        return 60.0 / self.bpm


def _norm(x: np.ndarray) -> np.ndarray:
    lo, hi = np.percentile(x, 5), np.percentile(x, 95)
    return np.clip((x - lo) / max(1e-9, hi - lo), 0.0, 1.0)


def _lyrics(wav: Path, s: MotionSettings, log) -> tuple[list[float], list[float]]:
    """Word starts and lyric-line starts of a sung track (Whisper, no VAD: VAD drops singing)."""
    try:
        from faster_whisper import WhisperModel
    except Exception:  # noqa: BLE001
        return [], [], []
    raw = subprocess.run([s.ffmpeg, "-v", "error", "-i", str(wav), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(raw, np.float32).copy()
    log(f"music: listening for vocals in {wav.name} (whisper small)")
    wm = WhisperModel("small", device="cpu", compute_type="int8")
    segs, _ = wm.transcribe(audio, word_timestamps=True, vad_filter=False, beam_size=5)
    words, lines, prev_end, items = [], [], -9.0, []
    for sg in segs:  # every word: on SUNG audio the confidence is low even for clear vocals (a
        # 0.25 floor dropped the whole soft-sung intro and the edit read it as "no words")
        if sg.no_speech_prob > 0.85:
            continue
        for k, w in enumerate(sg.words or []):
            if not w.word.strip():
                continue
            words.append(round(float(w.start), 3))
            items.append([w.word.strip(), round(float(w.start), 3), round(float(w.end), 3)])
            if k == 0 or w.start - prev_end >= 0.3:
                lines.append(round(float(w.start), 3))
            prev_end = float(w.end)
    lines = [t for i, t in enumerate(lines) if i == 0 or t - lines[i - 1] >= 0.8]  # one entrance per line
    return words, lines, items


def analyze(path: str | Path, settings: MotionSettings | None = None, log=print) -> MusicMap:
    import librosa

    from motion.reel import analyze_song, song_audio

    s = settings or get_settings()
    wav = song_audio(Path(path), s)
    h = hashlib.sha1(b"music-v4")
    with open(wav, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    cache = s.cache_dir / "reels" / f"music_{h.hexdigest()[:14]}.json"
    if cache.is_file():
        return MusicMap(**json.loads(cache.read_text(encoding="utf-8")))
    song = analyze_song(wav)
    y, sr = librosa.load(str(wav), sr=22050, mono=True)
    hop = 512
    bf = librosa.time_to_frames(song.beats, sr=sr, hop_length=hop)
    n = len(bf)
    # chord changes: beat-synchronous chroma, cosine distance to the previous beat (and the
    # previous 2-beat average, so a change held over two beats still counts)
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop)
    cs = librosa.util.sync(chroma, bf, aggregate=np.median)[:, :n]
    cs = cs / (np.linalg.norm(cs, axis=0, keepdims=True) + 1e-9)
    d1 = np.r_[0.0, 1 - (cs[:, 1:] * cs[:, :-1]).sum(0)]
    avg2 = np.c_[cs[:, :1], cs[:, :1], (cs[:, :-2] + cs[:, 1:-1]) / 2] if n > 2 else cs
    avg2 = avg2 / (np.linalg.norm(avg2, axis=0, keepdims=True) + 1e-9)
    d2 = 1 - (cs * avg2[:, :n]).sum(0)
    harmony = _norm(np.maximum(d1, d2))
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    e = librosa.util.sync(rms[None], bf, aggregate=np.mean)[0][:n]
    energy = _norm(np.convolve(e, np.ones(4) / 4, mode="same"))
    on = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    onset = _norm(on[np.clip(bf, 0, len(on) - 1)])
    # sections: agglomerative segmentation of beat-synchronous timbre + harmony
    sections = [0.0]
    try:
        mf = librosa.util.sync(librosa.feature.mfcc(y=y, sr=sr, hop_length=hop, n_mfcc=13), bf)[:, :n]
        feat = np.vstack([librosa.util.normalize(mf, axis=1), cs])
        k = int(max(2, min(8, round(song.duration / 10))))
        bounds = librosa.segment.agglomerative(feat, k)
        sections = sorted({0.0} | {round(float(song.beats[b]), 3) for b in bounds if 0 < b < n})
    except Exception:  # noqa: BLE001 - sections refine, beats suffice
        pass
    words, lines, items = _lyrics(wav, s, log)
    # sung syllables: onsets of the HARMONIC part in the voice band (250-3500 Hz) - drums removed
    # by HPSS, so these are the voice (and melody) moving, not the kick
    yh, _yp = librosa.effects.hpss(y, margin=2.0)
    S = librosa.feature.melspectrogram(y=yh, sr=sr, n_mels=48, fmin=250, fmax=3500, hop_length=256)
    venv = librosa.onset.onset_strength(S=librosa.power_to_db(S), sr=sr, hop_length=256)
    syl = librosa.onset.onset_detect(onset_envelope=venv, sr=sr, hop_length=256, units="time", delta=0.12, wait=4)
    allv = np.sort(np.r_[syl, np.array(words, float)]) if len(words) else np.asarray(syl)
    dens = []
    for b in song.beats:  # syllables per second in a 2-beat window around each beat
        lo, hi = b - song_dt(song), b + song_dt(song)
        dens.append(min(1.0, ((allv >= lo) & (allv < hi)).sum() / max(1e-6, hi - lo) / 6.0))
    density = np.convolve(np.array(dens), np.ones(3) / 3, mode="same")
    mm = MusicMap(duration=round(song.duration, 3), bpm=round(song.bpm, 2),
                  beats=[round(float(b), 3) for b in song.beats], downbeat_phase=int(song.downbeat_phase),
                  energy=[round(float(v), 3) for v in energy], onset=[round(float(v), 3) for v in onset],
                  harmony=[round(float(v), 3) for v in harmony], sections=sections, lyric_lines=lines,
                  words=words, vocal=len(words) >= 6, syllables=[round(float(x), 3) for x in syl],
                  density=[round(float(v), 3) for v in density], word_items=items)
    cache.write_text(json.dumps(asdict(mm)), encoding="utf-8")
    return mm


def song_dt(song) -> float:
    return 60.0 / song.bpm


@dataclass
class Cut:
    t: float           # song time
    score: float
    why: str


def candidates(mm: MusicMap, t0: float, t1: float) -> list[Cut]:
    """Every beat in the window (and lyric entrances that sit just off a beat), scored by what
    changes there. Weights: a phrase start or a new section > a new lyric line > a chord change
    > a downbeat > any beat (editor guides; checked by ear on the reference song)."""
    beats = np.array(mm.beats)
    lines = np.array(mm.lyric_lines) if mm.lyric_lines else np.array([])
    secs = np.array(mm.sections[1:]) if len(mm.sections) > 1 else np.array([])
    syl = np.array(mm.syllables) if mm.syllables else np.array([])
    out: list[Cut] = []
    for i, b in enumerate(beats):
        if not (t0 < b < t1):
            continue
        bar_pos = (i - mm.downbeat_phase) % 4
        bar = (i - mm.downbeat_phase) // 4
        why, sc = ["beat"], 0.4 + 0.5 * mm.onset[i]
        if bar_pos == 0:
            sc += 1.0
            why.append("downbeat")
            if bar % 4 == 0:
                sc += 1.0
                why.append("phrase")
        elif bar_pos == 2:
            sc += 0.3  # the half-bar: fine for smaller changes
        else:
            sc -= 0.3  # beats 2 and 4 of a bar: only for small changes
        if len(secs) and np.min(np.abs(secs - b)) < 0.12:
            sc += 1.6
            why.append("section")
        if len(lines) and np.min(np.abs(lines - b)) < 0.15:
            sc += 1.6
            why.append("lyric line")
        sc += 1.4 * mm.harmony[i]
        if syl.size and np.min(np.abs(syl - b)) < 0.07:  # a sung syllable lands on this beat
            sc += 0.5
            why.append("word on beat")
        if mm.harmony[i] > 0.6:
            why.append("chord change")
        out.append(Cut(float(b), sc, "+".join(why)))
    for ln in lines:  # a vocal entrance clearly off the beat (a pickup): cut ON the voice
        if t0 < ln < t1 and (not len(beats) or np.min(np.abs(beats - ln)) >= 0.15):
            out.append(Cut(float(ln), 1.5, "lyric line (off-beat entrance)"))
    return sorted(out, key=lambda c: c.t)


def plan_cuts(mm: MusicMap, t0: float, t1: float, base: float | None = None,
              n_range: tuple[int, int] | None = None, first_min: float = 1.5) -> list[Cut]:
    """Cut points between t0 and t1 (song time), best total = events hit - pacing error.

    base: the average shot length to aim for (a reference's own, or ~ one bar). The local
    target shrinks where the music is busier (energy) and grows where it is calm - the same
    song gets ~1.4x longer shots in its verse than in its chorus. Shots stay in
    [max(0.7 s, 1 beat), min(4.5 s, 3 bars)]: not too fast, not too slow.
    """
    bd = mm.beat_dt
    pace = base if base and base < 2.0 else 1.0  # base < 2 = a pace factor (0.8 faster .. 1.25 slower)
    lo_len, hi_len = max(0.7, bd * 0.95), min(3.6, 6 * bd)
    beats = np.array(mm.beats)
    energy = np.array(mm.energy)
    dens = np.array(mm.density) if mm.density else np.zeros(len(beats))
    phrase0 = float(beats[mm.downbeat_phase]) if len(beats) > mm.downbeat_phase else 0.0

    def target(a: float, b: float) -> float:
        # the song's ACTIVITY = the louder of its energy and how busy the voice is: a soft but
        # wordy verse still cuts quickly. 4 beats per shot when nothing happens, ~1.6 at full tilt.
        m = (beats >= a) & (beats <= b)
        act = float(np.maximum(energy[m], dens[m]).mean()) if m.any() else 0.5
        # breathe with the PHRASE (4 bars): hold at its start, cut quicker and quicker toward its
        # end - the build into the next downbeat. Same length every time = a metronome.
        ph = ((a - phrase0) / (16 * bd)) % 1.0
        return (4.0 - 2.4 * act) * bd * pace * (1.4 - 0.75 * ph)

    cands = candidates(mm, t0, t1)
    pts = [Cut(t0, 0.0, "start")] + cands + [Cut(t1, 0.0, "end")]
    N = len(pts)
    kmax = n_range[1] if n_range else N
    kmin = n_range[0] if n_range else 1
    NEG = -1e18
    dp = np.full((N, kmax + 1), NEG)
    back = np.full((N, kmax + 1), -1, int)
    dp[0, 0] = 0.0
    for j in range(1, N):
        for i in range(j):
            d = pts[j].t - pts[i].t
            mn = first_min if i == 0 else lo_len
            if d < mn - 1e-6 or d > hi_len + 1e-6:
                continue
            gain = pts[j].score - 4.0 * np.log(d / target(pts[i].t, pts[j].t)) ** 2
            for k in range(kmax):
                if dp[i, k] == NEG:
                    continue
                v = dp[i, k] + gain
                if v > dp[j, k + 1]:
                    dp[j, k + 1] = v
                    back[j, k + 1] = i
    ks = [k for k in range(kmin, kmax + 1) if dp[N - 1, k] > NEG]
    if not ks:  # constraints impossible: fall back to every 2nd beat
        return [Cut(float(t), 0.0, "beat") for t in beats[(beats > t0) & (beats < t1)][::2]]
    k = max(ks, key=lambda k: dp[N - 1, k])
    out, j = [], N - 1
    while j > 0:
        i = back[j, k]
        if j != N - 1:
            out.append(pts[j])
        j, k = i, k - 1
    return out[::-1]


# -- bar patterns: how editors actually cut to a song ------------------------------------------ #
# A bar is cut with a PATTERN (positions of cuts on its 4 beats). Hold-over bars and single cuts
# for quiet stretches, 2+2 for the groove, 3+1 / 2+1+1 for the build at a phrase's end, four
# quick cuts only as a final push. Density follows the song's activity (energy or busy vocals)
# and rises through each 4-bar phrase; two bars in a row never share a pattern (variety = groove,
# repetition = metronome).
PATTERNS = {"hold": (), "1": (0,), "2+2": (0, 2), "3+1": (0, 3), "2+1+1": (0, 2, 3), "1111": (0, 1, 2, 3)}
PHRASE_LIFT = (0.75, 1.0, 1.15, 1.45)  # bar 1..4 of a phrase


MINIMAL = ("hold", "1", "2+2")  # every shot 2 or 4 beats: the even, unhurried rhythm of refined edits


def plan_bars(mm: MusicMap, t0: float, t1: float, pace: float = 1.0, max_shots: int | None = None,
              first_min: float = 1.5, patterns: tuple | None = None) -> list[Cut]:
    beats = np.array(mm.beats)
    bd = mm.beat_dt
    cand = {round(c.t, 3): c for c in candidates(mm, t0, t1)}
    lines = np.array(mm.lyric_lines) if mm.lyric_lines else np.array([])
    energy = np.array(mm.energy)
    dens = np.array(mm.density) if mm.density else np.zeros(len(beats))
    bar_idx = [i for i in range(mm.downbeat_phase, len(beats), 4) if t0 - 1e-6 <= beats[i] < t1 - 0.3]
    if len(bar_idx) < 2:
        return plan_cuts(mm, t0, t1)

    def beat_score(i: int) -> tuple[float, str]:
        t = float(beats[i])
        c = cand.get(round(t, 3))
        sc, why = (c.score, c.why) if c else (0.4, "beat")
        if len(lines):  # a lyric line entering just before this beat (a pickup) counts here
            d = t - lines
            if np.any((d > 0.15) & (d < 0.35)):
                sc += 0.8
                why += "+lyric pickup"
        return sc, why

    max_open = 7  # beats: a shot never runs longer than ~1.75 bars
    nb = len(bar_idx)
    # state: (beats the current shot has run at the bar line, shots so far, previous pattern)
    from collections import defaultdict
    dp = [defaultdict(lambda: (-1e18, None)) for _ in range(nb + 1)]
    dp[0][(0, 1, "")] = (0.0, None)
    for k, bi in enumerate(bar_idx):
        a = beats[bi:bi + 4]
        m = (beats >= a[0]) & (beats < a[0] + 4 * bd)
        act = float(np.maximum(energy[m], dens[m]).mean()) if m.any() else 0.5
        want = float(np.clip(act * 2.2 * PHRASE_LIFT[k % 4] / pace, 0.3, 3.6))  # cuts wanted in this bar
        for (open_b, n, prev), (val, _bk) in list(dp[k].items()):
            if val <= -1e17:
                continue
            for name, pos in PATTERNS.items():
                if patterns and name not in patterns:
                    continue
                if name == prev and name != "hold" and not patterns:
                    continue
                ok, gain, o, cnt = True, 0.0, open_b, n
                last = 0
                for j in pos:
                    ii = bi + j
                    if ii >= len(beats) or beats[ii] >= t1 - 0.5:
                        ok = False
                        break
                    if k == 0 and j == 0:  # the edit's first frame is not a cut
                        continue
                    if beats[ii] - t0 < first_min:
                        ok = False
                        break
                    run = o + (j - last)
                    if run < 1 and cnt > 1:
                        ok = False
                        break
                    sc, _w = beat_score(ii)
                    gain += sc - 1.3  # a cut must EARN its place
                    o, last, cnt = 0, j, cnt + 1
                if not ok:
                    continue
                o += 4 - last
                if o > max_open or (max_shots and cnt > max_shots):
                    continue
                gain -= 0.9 * (len(pos) - want) ** 2
                key = (o, cnt, name)
                if dp[k][(open_b, n, prev)][0] + gain > dp[k + 1][key][0]:
                    dp[k + 1][key] = (val + gain, (open_b, n, prev, name))
    # end: the tail after the last bar line must not exceed the max either
    tail_beats = max(0.0, (t1 - beats[bar_idx[-1]]) / bd - 4)
    best = max(((v, s) for s, (v, _b) in dp[nb].items() if s[0] + tail_beats <= max_open + 2),
               key=lambda x: x[0], default=None)
    if best is None:
        return plan_cuts(mm, t0, t1)
    names, state = [], best[1]
    for k in range(nb, 0, -1):
        open_b, n, prev, name = dp[k][state][1]
        names.append(name)
        state = (open_b, n, prev)
    names.reverse()
    out = []
    for k, (bi, name) in enumerate(zip(bar_idx, names)):
        for j in PATTERNS[name]:
            if k == 0 and j == 0:
                continue
            sc, why = beat_score(bi + j)
            out.append(Cut(float(beats[bi + j]), sc, f"{why} [{name}]"))
    return out
