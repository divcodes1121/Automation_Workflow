"""Break down a reference edit and turn it into a template we can play with OUR footage.

What is measured (all from the pixels and the soundtrack - no metadata needed):
    cuts            PySceneDetect content cuts -> shot lengths, cuts per second
    beat grid       librosa on the reference audio -> bpm, every shot length IN BEATS, how many
                    cuts land on a beat (the "on-beat" score editors care about)
    motion / speed  per-shot frame-difference energy and its trend: fast, slow(-mo), ramping
                    into the next cut (velocity), braking (ramp in), steady
    flashes         luma spikes (white-flash cuts), counted per shot
    shake           high-frequency global jitter from phase correlation between frames
    zoom punches    scale jumps at shot starts (frame-to-frame zoom from the Fourier-Mellin trick
                    is overkill: a centre-crop correlation search over a few scales is enough)
    letterbox       black bars, top and bottom
    colour          Lab mean/std and saturation -> a LUT that moves OUR footage's colour toward
                    the reference (Reinhard colour transfer), baked as a .cube

The result is a JSON style profile plus a template in the reel_templates format: its slots are
the reference's own shot pattern in beats, so the edit keeps the reference's rhythm on any song.
The reference's music is never reused (copyright) - only its rhythm and look.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from motion.config import MotionSettings, get_settings

_FPS = 15.0
_W = 240


@dataclass
class Shot:
    start: float
    end: float
    beats: float = 0.0
    on_beat: bool = False
    energy: float = 0.0          # mean motion energy
    trend: float = 0.0           # >0 speeds up towards the cut, <0 brakes
    mode: str = "normal"
    flash: bool = False
    shake: float = 0.0
    zoom_punch: bool = False
    dissolve: float = 0.0        # >0: the shot ENTERS with a crossfade this long (s)


@dataclass
class Profile:
    source: str
    duration: float
    width: int
    height: int
    bpm: float | None
    cuts_per_sec: float
    avg_shot: float
    on_beat_ratio: float
    flashes: int
    letterbox: bool
    lab_mean: list
    lab_std: list
    saturation: float
    contrast: float
    shots: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    text: dict = field(default_factory=dict)     # on-screen text style (OCR), see text_style()
    content_end: float | None = None             # where an end card / outro starts (None = none)


def _frames(path: Path, s: MotionSettings):
    from motion.media import FrameReader, probe

    info = probe(path, s)
    r = FrameReader(info, 0.0, info.duration, _FPS, s, width=_W)
    out = [(t, f.copy()) for t, f in r.frames()]
    r.close()
    return info, out


def _letterbox(frames) -> bool:
    if not frames:
        return False
    g = np.mean([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for _, f in frames[:: max(1, len(frames) // 30)]], axis=0)
    h = g.shape[0]
    band = max(2, h // 14)
    return bool(g[:band].mean() < 18 and g[-band:].mean() < 18 and g[h // 3: 2 * h // 3].mean() > 35)


def _active_box(frames) -> tuple[int, int, int, int] | None:
    """The picture area inside black bars (y0, y1, x0, x1), or None when the picture fills the
    frame. A landscape edit framed in a 9:16 reel is ~40 % picture: cut detection and colour on
    the whole frame are diluted by the bars (a 13-cut reference read as ONE shot)."""
    if not frames:
        return None
    g = np.max([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for _, f in frames[:: max(1, len(frames) // 40)]], axis=0)
    rows, cols = np.where(g.mean(1) > 20)[0], np.where(g.mean(0) > 20)[0]
    if not len(rows) or not len(cols):
        return None
    y0, y1, x0, x1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
    h, w = g.shape
    if (y1 - y0) > 0.94 * h and (x1 - x0) > 0.94 * w:
        return None
    return y0 + 1, y1 - 1, x0 + 1, x1 - 1  # a pixel in: soft bar edges are not picture


def _cropped_proxy(path: Path, box, scale: float, s: MotionSettings) -> Path:
    """A small cropped copy of the reference for scene detection (content-cached)."""
    import hashlib
    import subprocess

    y0, y1, x0, x1 = (int(round(v * scale)) for v in box)
    key = hashlib.sha1(f"{path.resolve()}|{path.stat().st_mtime}|{y0},{y1},{x0},{x1}".encode()).hexdigest()[:14]
    out = s.cache_dir / "reels" / f"refcrop_{key}.mp4"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([s.ffmpeg, "-v", "error", "-y", "-i", str(path), "-an", "-vf",
                        f"crop={x1 - x0}:{y1 - y0}:{x0}:{y0},scale=480:-2", "-c:v", "libx264", "-preset",
                        "veryfast", "-crf", "18", str(out)], check=True)
    return out


def _zoom_change(a: np.ndarray, b: np.ndarray) -> float:
    """Scale of b relative to a (1.0 = none), by testing a few centre crops of a against b."""
    h, w = a.shape
    best, best_s = -1.0, 1.0
    for s in (0.88, 0.92, 0.96, 1.0, 1.04, 1.08, 1.12):
        if s >= 1.0:
            cw, ch = int(w / s), int(h / s)
            crop = a[(h - ch) // 2:(h - ch) // 2 + ch, (w - cw) // 2:(w - cw) // 2 + cw]
            cand = cv2.resize(crop, (w, h))
            ref = b
        else:
            cw, ch = int(w * s), int(h * s)
            crop = b[(h - ch) // 2:(h - ch) // 2 + ch, (w - cw) // 2:(w - cw) // 2 + cw]
            cand, ref = cv2.resize(crop, (w, h)), a
        c = float(cv2.matchTemplate(cand, ref, cv2.TM_CCOEFF_NORMED)[0, 0])
        if c > best:
            best, best_s = c, s
    return best_s


def analyze(path: Path, settings: MotionSettings | None = None) -> Profile:
    from scenedetect import ContentDetector, detect

    s = settings or get_settings()
    info, frames = _frames(path, s)
    notes = []
    letterbox = _letterbox(frames)
    box = _active_box(frames)
    det_path = path
    if box:  # measure the PICTURE, not the bars
        y0, y1, x0, x1 = box
        frames = [(t, f[y0:y1, x0:x1]) for t, f in frames]
        letterbox = True
        notes.append(f"picture framed inside bars: {x1 - x0}x{y1 - y0} of {_W}px-wide frame")
        try:
            det_path = _cropped_proxy(path, box, info.width / _W, s)
        except Exception as exc:
            notes.append(f"cropped proxy failed: {exc}")
    # -- cuts
    try:
        # threshold 40: measured on 3 of our own reels with known cuts - precision 0.95, recall 0.77
        # (27: 0.66 / 0.81 - flashes and speed ramps read as cuts; AdaptiveDetector recall <= 0.32)
        # A calm edit (no flashes) is re-read at 27: soft cuts between similar grey shots sit
        # under 40 there and nothing (flashes, ramps) makes false cuts - chosen below.
        scenes = detect(str(det_path), ContentDetector(threshold=40.0, min_scene_len=4))
        soft = detect(str(det_path), ContentDetector(threshold=27.0, min_scene_len=4))
        bounds = [0.0] + [round(a.seconds, 3) for a, _ in scenes[1:]] + [info.duration]
        bounds_soft = [0.0] + [round(a.seconds, 3) for a, _ in soft[1:]] + [info.duration]
    except Exception as exc:
        bounds = bounds_soft = [0.0, info.duration]
        notes.append(f"scene detection failed: {exc}")
    bounds = sorted(set(bounds))
    # -- beats of the reference's own soundtrack (rhythm only - the audio is never reused)
    bpm, beats = None, np.array([])
    if info.has_audio:
        try:
            import librosa

            from motion.media import load_audio

            a = load_audio(info, s).mean(axis=1)
            y = librosa.resample(a, orig_sr=s.sample_rate, target_sr=22050)
            onset = librosa.onset.onset_strength(y=y, sr=22050)
            tempo, fr = librosa.beat.beat_track(onset_envelope=onset, sr=22050)
            bpm = float(np.atleast_1d(tempo)[0])
            beats = librosa.frames_to_time(fr, sr=22050)
        except Exception as exc:
            notes.append(f"beat tracking failed: {exc}")
    else:
        notes.append("reference has no audio: rhythm measured in seconds only")
    beat = 60.0 / bpm if bpm else None
    # -- per-frame signals
    times = np.array([t for t, _ in frames])
    gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for _, f in frames]
    luma = np.array([g.mean() for g in gray])
    diff = np.array([0.0] + [float(np.abs(gray[i] - gray[i - 1]).mean()) for i in range(1, len(gray))])
    # flashes: a frame much brighter than its neighbours (white-flash cuts)
    med = np.median(luma)
    flash_t = [float(times[i]) for i in range(1, len(luma) - 1)
               if luma[i] > max(luma[i - 1], luma[i + 1]) + 25 and luma[i] > med + 30]
    if not flash_t:
        bounds = sorted(set(bounds_soft))
    # dissolves: a frame that is the AVERAGE of the frames either side of it, while those two
    # differ a lot (a pan or a walk differs too, but its middle frame is no blend)
    dissolves: list[tuple[float, float]] = []
    k = 3
    score = np.zeros(len(gray))
    for i in range(k, len(gray) - k):
        a, b = gray[i - k], gray[i + k]
        d_ab = float(np.abs(a - b).mean())
        if d_ab > 18:
            r = float(np.abs(gray[i] - (a + b) / 2).mean())
            score[i] = d_ab if r < 0.3 * d_ab else 0.0
    for i in np.argsort(-score):
        if score[i] <= 0:
            break
        ti = float(times[i])
        if any(abs(ti - c) < 0.5 for c in bounds) or any(abs(ti - c) < 0.5 for c, _ in dissolves):
            continue
        run = np.where(score[max(0, i - 8):i + 9] > 0)[0]
        dissolves.append((ti, max(0.2, min(0.8, (len(run) + 2 * k) / _FPS * 0.5))))
    if dissolves:
        notes.append(f"{len(dissolves)} dissolve(s): " + ", ".join(f"{c:.2f}s" for c, _ in sorted(dissolves)))
        bounds = sorted(set(bounds) | {round(c, 3) for c, _ in dissolves})
    jitter = np.zeros(len(gray))
    for i in range(1, len(gray)):
        (dx, dy), _r = cv2.phaseCorrelate(gray[i - 1], gray[i])
        jitter[i] = math.hypot(dx, dy)
    # flash and glitch transitions read as PAIRS of cuts a few frames apart: a cut that sits on
    # a flash with another cut within 0.3 s is the transition, not a new shot (measured on our own
    # renders: 5 false cuts of 23 before this)
    clean = [bounds[0]]
    for c in bounds[1:-1]:
        near_flash = any(abs(c - ft) < 0.12 for ft in flash_t)
        if c - clean[-1] < 0.3 and (near_flash or c - clean[-1] < 0.18):
            continue
        clean.append(c)
    bounds = clean + [bounds[-1]]
    shots = []
    for a, b in zip(bounds, bounds[1:]):
        if b - a < 0.08:
            continue
        m = (times >= a + 1e-3) & (times < b - 1e-3)
        d = diff[m][1:] if m.sum() > 2 else diff[m]
        sh = Shot(a, b)
        sh.energy = float(d.mean()) if len(d) else 0.0
        if len(d) >= 4:
            x = np.arange(len(d))
            sh.trend = float(np.polyfit(x, d, 1)[0] / (d.mean() + 1e-6) * len(d))
        jit = jitter[m]
        hp = np.abs(jit - np.convolve(jit, np.ones(5) / 5, mode="same")) if len(jit) >= 5 else jit
        sh.shake = float(np.percentile(hp, 90)) if len(hp) else 0.0
        sh.flash = any(a - 0.05 <= ft <= a + 0.25 for ft in flash_t)
        sh.dissolve = next((round(d, 2) for c, d in dissolves if abs(c - a) < 1e-3), 0.0)
        idx = np.where(m)[0]
        if len(idx) >= 3:
            z = _zoom_change(gray[idx[0]], gray[idx[min(2, len(idx) - 1)]])
            sh.zoom_punch = z < 0.97  # the frame zooms OUT right after the cut = it started punched in
        if beat:
            sh.beats = max(0.5, round((b - a) / beat * 2) / 2)
            if len(beats):
                sh.on_beat = bool(np.min(np.abs(beats - a)) < 0.11)  # beat jitter + 1/15 s sampling
        shots.append(sh)
    # -- speed modes from energy (relative to the edit's own median) and trend
    en = np.array([x.energy for x in shots]) if shots else np.array([1.0])
    lo, hi = np.percentile(en, 30), np.percentile(en, 75)
    for sh in shots:
        if sh.trend > 1.0 and sh.energy > lo:
            sh.mode = "velocity"
        elif sh.trend < -1.0:
            sh.mode = "ramp_in"
        elif sh.energy >= hi * 1.15:
            sh.mode = "fast"
        elif sh.energy <= lo * 0.8 and (sh.end - sh.start) > 0.6:
            sh.mode = "slowmo"
    # -- colour
    sample = [f for _, f in frames[:: max(1, len(frames) // 40)]]
    lab = np.concatenate([cv2.cvtColor(f, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32) for f in sample])
    hsv = np.concatenate([cv2.cvtColor(f, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32) for f in sample])
    dur = info.duration
    prof = Profile(source=str(path), duration=round(dur, 2), width=info.width, height=info.height,
                   bpm=round(bpm, 1) if bpm else None, cuts_per_sec=round(max(0, len(shots) - 1) / dur, 2),
                   avg_shot=round(float(np.mean([x.end - x.start for x in shots])) if shots else dur, 2),
                   on_beat_ratio=round(float(np.mean([x.on_beat for x in shots[1:]])) if len(shots) > 1 and bpm else 0.0, 2),
                   flashes=len(flash_t), letterbox=letterbox,
                   lab_mean=[round(float(v), 2) for v in lab.mean(0)], lab_std=[round(float(v), 2) for v in lab.std(0)],
                   saturation=round(float(hsv[:, 1].mean()), 1), contrast=round(float(lab[:, 0].std()), 1),
                   shots=[asdict(x) for x in shots], notes=notes)
    # an END CARD (a creator's logo / handle held still at the end) is not part of the edit
    if len(shots) >= 2:
        last = shots[-1]
        med_e = float(np.median([x.energy for x in shots[:-1]])) or 1.0
        if last.end - last.start >= 1.5 and last.energy < 0.2 * med_e:
            prof.content_end = round(last.start, 3)
            notes.append(f"end card from {last.start:.2f}s (static last shot) - not copied")
    try:
        prof.text = text_style(path, s, prof.content_end or info.duration)
    except Exception as exc:  # noqa: BLE001 - text is a refinement
        notes.append(f"text reading failed: {exc}")
    return prof


_OCR = None


def text_style(path: Path, s: MotionSettings, t_end: float, fps: float = 5.0) -> dict:
    """How the edit uses ON-SCREEN TEXT, read with RapidOCR (Apache-2.0, ONNX) 5x a second:
    size (cap height / frame width), side, all-caps share, colour, words on screen, how often the
    text changes - and whether it is a LYRIC edit (big words changing with the song). Text that
    sits still in one small spot for most of the edit is a watermark / handle and is ignored."""
    global _OCR
    from motion.media import FrameReader, probe

    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    info = probe(Path(path), s)
    W = 480
    r = FrameReader(info, 0.0, min(t_end, info.duration), fps, s, width=W)
    frames = []
    for t, f in r.frames():
        res, _ = _OCR(f)
        boxes = []
        for box, txt, sc in res or []:
            if float(sc) < 0.5 or not any(ch.isalpha() for ch in txt):  # RapidOCR scores are strings
                continue
            xs, ys = [q[0] for q in box], [q[1] for q in box]
            col = f[int(max(0, min(ys))):int(max(ys)) + 1, int(max(0, min(xs))):int(max(xs)) + 1]
            bright = float(np.percentile(col.reshape(-1, 3).mean(1), 90)) if col.size else 0.0
            boxes.append({"t": round(t, 2), "text": txt, "x": (min(xs) + max(xs)) / 2 / W, "y": (min(ys) + max(ys)) / 2 / f.shape[0],
                          "h": (max(ys) - min(ys)) / W, "upper": txt.upper() == txt, "bright": bright})
        frames.append((t, boxes))
    r.close()
    if not frames:
        return {}
    # watermark: the same small text in the same place in > 40 % of frames
    allb = [b for _, bs in frames for b in bs]
    def same(a, b):
        return abs(a["x"] - b["x"]) < 0.05 and abs(a["y"] - b["y"]) < 0.05 and abs(a["h"] - b["h"]) < 0.02
    keep = []
    for b in allb:
        n = sum(1 for _, bs in frames if any(same(b, o) for o in bs))
        if not (n > 0.4 * len(frames) and b["h"] < 0.06) and b["h"] >= 0.035:  # tiny = handle / UI text
            keep.append(b)
    ktimes = sorted({b["t"] for b in keep})
    shown = len(ktimes) / len(frames)
    if not keep:
        return {"share": 0.0, "lyric": False}
    sig = [" ".join(sorted(b["text"] for b in keep if b["t"] == tt)) for tt in ktimes]
    changes = sum(1 for a, b in zip(sig, sig[1:]) if a != b)
    dur = frames[-1][0] - frames[0][0] + 1.0 / fps
    hs = np.array([b["h"] for b in keep])
    per_frame = [sum(1 for b in keep if b["t"] == tt) for tt in ktimes]
    style = {
        "share": round(shown, 2),                                   # frames with (non-watermark) text
        "changes_per_s": round(changes / max(dur, 1e-6), 2),
        "height_median": round(float(np.median(hs)), 3),           # cap height / frame width
        "height_max": round(float(np.percentile(hs, 90)), 3),
        "upper": round(float(np.mean([b["upper"] for b in keep])), 2),
        "white": round(float(np.mean([b["bright"] > 200 for b in keep])), 2),
        "words_on_screen": round(float(np.median(per_frame)), 1),
        "sides": {"left": round(float(np.mean([b["x"] < 0.4 for b in keep])), 2),
                  "center": round(float(np.mean([0.4 <= b["x"] <= 0.6 for b in keep])), 2),
                  "right": round(float(np.mean([b["x"] > 0.6 for b in keep])), 2)},
        "y_median": round(float(np.median([b["y"] for b in keep])), 2),
        "aspect": round(info.width / info.height, 3),  # heights are per frame WIDTH: rescale by this
        "sample": [b["text"] for b in keep[:12]],
        # what was ON SCREEN when: [time, [texts]] (to correct misheard lyrics with the creator's own)
        "timeline": [[tt, [b["text"] for b in keep if b["t"] == tt]] for tt in ktimes],
    }
    style["lyric"] = bool(style["share"] > 0.35 and style["changes_per_s"] > 0.6 and style["height_median"] > 0.05)
    return style


def to_template(p: Profile, name: str) -> dict:
    """The reference's rhythm as a template: its shots, in beats, with what each shot did."""
    slots = []
    for sh in p.shots:
        beats = sh["beats"] or max(0.5, round((sh["end"] - sh["start"]) / 0.5) * 0.5)
        tr = "flash" if sh["flash"] else "dissolve" if sh.get("dissolve") else "cut"
        fx = ["@slowmo"] if sh["mode"] == "slowmo" else ["@speed"] if sh["mode"] in ("fast", "velocity") else []
        slots.append({"beats": beats, "mode": sh["mode"], "zoom": "punch" if sh["zoom_punch"] else "drift",
                      "transition": tr, "trans_dur": sh.get("dissolve") or 0.0, "start": sh["start"], "end": sh["end"], "fx": fx, "shake": round(min(0.8, sh["shake"] / 2.5), 2) if sh["shake"] > 1.2 else 0})
    calm = p.cuts_per_sec < 1.0 and p.flashes == 0  # a soft vlog: handheld motion read as "ramps"
    if calm:
        for sl in slots:
            sl.update(mode="normal", fx=[], shake=0, zoom="gentle")
    loudest = int(np.argmax([sh["energy"] for sh in p.shots])) if p.shots else 0
    total = sum(sl["beats"] for sl in slots) or 4
    return {"id": name, "name": f"Copied: {name}", "category": "From a reference edit",
            "inspired_by": f"Measured from {Path(p.source).name}: {len(p.shots)} shots, {p.cuts_per_sec} cuts/s, "
                           f"{int(p.on_beat_ratio * 100)}% of cuts on the beat, {p.flashes} flashes",
            "media": "any", "clips": "any", "bars": max(1, int(round(total / 4))), "bpm": [60, 180],
            "drop_slot": loudest, "theme": "esports_clean", "look": None, "letterbox": p.letterbox,
            "lut_from_reference": True, "calm": calm, "intro": [], "loop": slots, "outro": [],
            "accents": {"downbeat_shake": 0.0}}


def color_lut(p: Profile, src_lab_mean, src_lab_std, dest: Path, size: int = 33) -> Path:
    """A .cube moving footage with Lab stats (src) toward the reference's (Reinhard transfer),
    softened 30 % so a strong reference grade does not wreck skin tones."""
    v = np.linspace(0, 255, size)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")
    rgb = np.stack([r.ravel(), g.ravel(), b.ravel()], 1).astype(np.uint8)
    lab = cv2.cvtColor(rgb[:, ::-1].reshape(1, -1, 3), cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    sm, ss = np.array(src_lab_mean, np.float32), np.maximum(np.array(src_lab_std, np.float32), 1.0)
    tm, ts = np.array(p.lab_mean, np.float32), np.array(p.lab_std, np.float32)
    # copy the reference's TINT and contrast shape, not its exposure: a daylight reference must not
    # turn night footage into day (measured: unclamped, night car shots blew out to white)
    tm[0] = sm[0] + np.clip(tm[0] - sm[0], -12.0, 12.0)
    ratio = np.clip(ts / ss, [0.8, 0.6, 0.6], [1.25, 1.6, 1.6])
    moved = (lab - sm) * ratio + tm
    out = np.clip(lab + 0.7 * (moved - lab), 0, 255).astype(np.uint8)
    bgr = cv2.cvtColor(out.reshape(1, -1, 3), cv2.COLOR_LAB2BGR).reshape(-1, 3)
    rgbf = bgr[:, ::-1].astype(np.float64) / 255.0
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'TITLE "matched to {Path(p.source).name}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    lines += [f"{x:.6f} {y:.6f} {z:.6f}" for x, y, z in rgbf]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def save(p: Profile, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(asdict(p), indent=1), encoding="utf-8")
    return dest


# -- learning from MANY references ------------------------------------------------------------- #

def analyze_cached(path: Path, settings: MotionSettings | None = None, cache_dir: Path | None = None) -> Profile:
    """analyze() once per file (keyed by name, size and modification time): a learning folder of
    50 reels costs the analysis of the NEW ones only."""
    import hashlib

    s = settings or get_settings()
    st = Path(path).stat()
    key = hashlib.sha1(f"ref-v7|{Path(path).name}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
    cdir = cache_dir or (s.cache_dir / "references")
    cdir.mkdir(parents=True, exist_ok=True)
    f = cdir / f"{key}.json"
    if f.is_file():
        return Profile(**json.loads(f.read_text(encoding="utf-8")))
    p = analyze(Path(path), s)
    f.write_text(json.dumps(asdict(p)), encoding="utf-8")
    return p


def learn(paths: list[Path], settings: MotionSettings | None = None, log=print) -> dict:
    """What a collection of edits has IN COMMON, as studio settings. Medians, not means: one odd
    reel cannot drag the style. Every value is measured per reel first, then pooled.

      pace        median shot length in BEATS (tempo-free) -> the bar planner's pace factor
      quick       share of shots of a beat or less -> whether quick 1-beat cuts belong in the style
      transitions flash / dissolve rates per cut -> minimal | smooth | trendy
      speed       share of slow-motion vs fast / ramped shots -> base speed and ramps
      punch       share of shots that open punched in -> zoom punches on downbeats
      letterbox   share of reels framed in bars
      colour      median Lab mean / std and saturation (used only when the brief asks for the look)
    """
    s = settings or get_settings()
    profs = []
    for i, pth in enumerate(paths, 1):
        try:
            log(f"learning: {i}/{len(paths)} {Path(pth).name[:60]}")
            profs.append(analyze_cached(Path(pth), s))
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop the rest
            log(f"learning: skipped {Path(pth).name[:60]} ({exc})")
    profs = [p for p in profs if p.shots]
    if not profs:
        return {}
    per = []
    for p in profs:
        sh = p.shots
        beats = [x["beats"] for x in sh if x.get("beats")]
        cuts = max(1, len(sh) - 1)
        per.append({
            "shot_beats": float(np.median(beats)) if beats else None,
            "shot_s": float(np.median([x["end"] - x["start"] for x in sh])),
            "quick": float(np.mean([(x.get("beats") or 9) <= 1.0 for x in sh])),
            "flash": min(1.0, p.flashes / cuts),
            "dissolve": float(np.mean([bool(x.get("dissolve")) for x in sh[1:]])) if len(sh) > 1 else 0.0,
            "slow": float(np.mean([x["mode"] == "slowmo" for x in sh])),
            "fast": float(np.mean([x["mode"] in ("fast", "velocity", "ramp_in") for x in sh])),
            "ramp": float(np.mean([x["mode"] in ("velocity", "ramp_in") for x in sh])),
            "punch": float(np.mean([bool(x.get("zoom_punch")) for x in sh])),
            "on_beat": p.on_beat_ratio, "letterbox": bool(p.letterbox), "sat": p.saturation,
        })
    med = lambda k: float(np.median([d[k] for d in per if d[k] is not None])) if any(d[k] is not None for d in per) else None  # noqa: E731
    sb = med("shot_beats")
    flash, diss, quick = med("flash"), med("dissolve"), med("quick")
    punch = med("punch")
    # measured on our own renders: hype templates flash on ~10 % of cuts, cut 43 % of shots in a
    # beat or less and punch in on 34 %; the calm ones: 0 %, ~15 % (false cuts on stripes), 15 %
    trans = ("trendy" if flash > 0.06 or (quick > 0.3 and punch > 0.25)
             else "smooth" if diss > 0.15 else "minimal")
    style = {
        "references": len(profs),
        "median_shot_beats": round(sb, 2) if sb else None,
        "median_shot_seconds": round(med("shot_s"), 2),
        # the bar planner aims at ~2.6 beats per shot by default; a collection that holds 4 beats
        # gets pace 1.5 (slower), one that cuts every beat gets ~0.6
        "pace": round(float(np.clip((sb or 2.6) / 2.6, 0.6, 1.6)), 2),
        "rhythm": "full" if quick > 0.25 else "minimal",
        "transitions": trans,
        # "fast"/"slowmo" are labelled RELATIVE to each reel's own motion, so their shares are
        # ~45 % / ~10 % in every reel - not a habit, not applied. Ramps (a shot that accelerates or
        # brakes) are a real habit.
        "speed_base": None,
        "ramps": med("ramp") > 0.2,
        "punch": punch > 0.2,
        "letterbox": float(np.mean([d["letterbox"] for d in per])) > 0.5,
        "saturation": round(med("sat"), 1),
        "lab_mean": [round(float(v), 2) for v in np.median([p.lab_mean for p in profs], axis=0)],
        "lab_std": [round(float(v), 2) for v in np.median([p.lab_std for p in profs], axis=0)],
        "rates": {k: round(med(k), 3) for k in ("quick", "flash", "dissolve", "ramp", "punch", "on_beat")},
        "files": [Path(p.source).name for p in profs],
    }
    return style
