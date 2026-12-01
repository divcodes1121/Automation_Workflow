"""Shot quality: what an editor checks before using a moment of footage.

One pass over a prepared source (10 fps, 180 px wide) measures, per moment:

  sharp     focus / motion blur          (log Laplacian variance, normalised per video)
  shake     hand wobble                  (frame translation minus its 0.9 s average, px)
  mag       camera/subject motion        (mean optical-flow speed, px per 0.1 s)
  dx, dy    which way the picture moves  (median flow: a pan or a walk)
  div       forward / backward motion    (flow pointing out of the centre = walking in)
  luma      exposure                     (mean, and the share of crushed / blown pixels)
  interest  colour + detail              (Hasler-Suesstrunk colourfulness + edge density)

and folds them into one score q in 0..1. ``best_window`` then finds the best stretch of a
clip for a slot of a given length (no whip pans or blur inside, a calm in- and out-point),
and ``motion_at`` says how the camera moves at a cut - the input of motion-matched
transitions (a pan continues as a whip in the same direction, a walk as a zoom-through).

Everything is measured on the user's own footage; nothing is trained offline. The weights
were set by checking the picks against what a person would keep on our test clips (the
WhatsApp office vlog: the badge-tap clip ends looking at the floor, the night clip opens on
a whip, the bag clip has a blurred swing in the middle).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from motion.config import MotionSettings, get_settings

FPS = 10.0
W = 180


@dataclass
class Track:
    t: np.ndarray
    sharp: np.ndarray
    shake: np.ndarray
    mag: np.ndarray
    dx: np.ndarray
    dy: np.ndarray
    div: np.ndarray
    luma: np.ndarray
    clipped: np.ndarray
    interest: np.ndarray
    q: np.ndarray

    def window(self, a: float, b: float) -> np.ndarray:
        m = (self.t >= a - 1e-6) & (self.t <= b + 1e-6)
        if not m.any():
            m = np.zeros(len(self.t), bool)
            m[int(np.argmin(np.abs(self.t - (a + b) / 2)))] = True
        return m


def _norm(x: np.ndarray, lo_p=10, hi_p=90) -> np.ndarray:
    lo, hi = np.percentile(x, lo_p), np.percentile(x, hi_p)
    return np.clip((x - lo) / max(1e-6, hi - lo), 0.0, 1.0)


def analyze(source: str | Path, settings: MotionSettings | None = None, log=print,
            bounds: list[float] | None = None) -> Track:
    """Quality track of a prepared source (cached beside it). ``bounds``: where one clip ends
    and the next begins - motion is never measured across a join (it read as 149 px of shake)."""
    from motion.media import FrameReader, probe

    s = settings or get_settings()
    source = Path(source)
    cache = source.with_name(source.stem + ".quality-v5.npz")
    if cache.is_file() and cache.stat().st_mtime >= source.stat().st_mtime:
        d = np.load(cache)
        return Track(**{k: d[k] for k in d.files})
    log(f"quality: scoring every moment of {source.name}")
    info = probe(source, s)
    r = FrameReader(info, 0.0, info.duration, FPS, s, width=W)
    ts, frames = [], []
    for t, f in r.frames():
        ts.append(t)
        frames.append(f.copy())
    r.close()
    n = len(frames)
    h = frames[0].shape[0]
    yy, xx = np.mgrid[0:h, 0:W].astype(np.float32)
    rx, ry = xx - W / 2, yy - h / 2
    rn = np.sqrt(rx ** 2 + ry ** 2) + 1e-3
    rx, ry = rx / rn, ry / rn
    sharp, mag, dx, dy, div, luma, clipped, inter, trans = (np.zeros(n) for _ in range(9))
    prev = None
    starts = sorted(bounds or [])
    first = np.zeros(n, bool)  # first sampled frame of each clip
    for b in starts:
        j = int(np.searchsorted(np.array(ts), b - 1e-6))
        if j < n:
            first[j] = True
    first[0] = True
    for i, f in enumerate(frames):
        if first[i]:
            prev = None
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        sharp[i] = np.log1p(cv2.Laplacian(g, cv2.CV_32F).var())
        luma[i] = g.mean()
        clipped[i] = float((g > 247).mean())  # BLOWN highlights only: black around neon is a look
        b, gg, rr = (f[..., k].astype(np.float32) for k in range(3))
        rg, yb = rr - gg, 0.5 * (rr + gg) - b
        colourful = np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2)
        edges = float((cv2.Canny(g, 60, 140) > 0).mean())
        inter[i] = colourful / 60.0 + edges * 6.0
        if prev is not None:
            fl = cv2.calcOpticalFlowFarneback(prev, g, None, 0.5, 3, 15, 3, 5, 1.2, 0)
            mag[i] = float(np.sqrt((fl ** 2).sum(-1)).mean())
            dx[i], dy[i] = float(np.median(fl[..., 0])), float(np.median(fl[..., 1]))
            div[i] = float((fl[..., 0] * rx + fl[..., 1] * ry).mean())
            (tx, ty), _ = cv2.phaseCorrelate(prev.astype(np.float32), g.astype(np.float32))
            trans[i] = np.hypot(tx, ty)
        prev = g
    for i in np.where(first)[0]:  # a clip's first frame borrows its second frame's motion
        if i + 1 < n and not first[i + 1]:
            mag[i], dx[i], dy[i], div[i], trans[i] = mag[i + 1], dx[i + 1], dy[i + 1], div[i + 1], trans[i + 1]
    shake = np.zeros(n)
    seg = np.split(np.arange(n), np.where(first)[0][1:])
    for idx in seg:  # wobble = translation minus its moving average, per clip
        if len(idx):
            k = np.ones(min(9, len(idx))) / min(9, len(idx))
            shake[idx] = np.abs(trans[idx] - np.convolve(trans[idx], k, mode="same"))
    sharp_n = _norm(sharp)
    inter_n = _norm(inter, 5, 95)
    shake_n = np.clip(shake / 3.0, 0, 1)
    # A whip is the WHOLE picture sliding (the median flow - the camera moving), not a sharp hand
    # moving close to the lens: the badge tap (action, keep it) read as a whip on mean flow.
    glob = np.hypot(dx, dy)
    whip = np.clip((glob - 5.0) / 5.0, 0, 1) * (1.0 - 0.6 * sharp_n)
    flow_ok = 1.0 - np.clip(np.abs(mag - 1.5) / 6.0, 0, 1)  # gentle movement reads as "alive"
    # dark only hurts when it is murky (dark AND featureless): neon on black is a great shot
    expo = np.clip((45 - luma) / 45, 0, 1) * 0.6 * (1.0 - inter_n) + np.clip((clipped - 0.1) * 2.0, 0, 0.6)
    q = 0.40 * sharp_n + 0.20 * inter_n + 0.20 * (1 - shake_n) + 0.20 * flow_ok - expo - 0.7 * whip
    q = np.clip(q, 0.0, 1.0)
    # how GOOD it looks, not only how clean: the LAION aesthetic model on CLIP (sidecar), as 40 %
    # of the score - one input, never the judge (it marks a striking neon sign down for its text)
    aes = aesthetic(frames[::5], s, log)
    if aes is not None:
        a = np.interp(np.arange(n), np.arange(0, n, 5)[:len(aes)], aes)
        aes_n = np.clip((a - 3.6) / 2.0, 0.0, 1.0)  # LAION scale: 3.6 = dull, 4.6 = average, 5.6 = great
        q = np.clip(0.6 * q + 0.4 * aes_n * (q > 0.05), 0.0, 1.0)  # never revives a blurred swing
    tr = Track(np.array(ts), sharp_n, shake, mag, dx, dy, div, luma, clipped, inter_n, q)
    np.savez_compressed(cache, **tr.__dict__)
    return tr


def aesthetic(frames: list, s: MotionSettings, log=print) -> np.ndarray | None:
    """LAION aesthetic score of each frame (ai_worker/aesthetic_worker.py in .venv-chatterbox),
    or None when that environment or the model head is missing."""
    import subprocess
    import tempfile

    from motion.config import ROOT

    py = ROOT / ".venv-chatterbox" / "Scripts" / "python.exe"
    worker = ROOT / "ai_worker" / "aesthetic_worker.py"
    head = s.cache_dir / "models" / "sa_0_4_vit_b_32_linear.pth"
    if not (py.is_file() and head.is_file() and frames):
        return None
    log(f"quality: aesthetic scoring of {len(frames)} frames (LAION / CLIP ViT-B/32)")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        paths = []
        for i, f in enumerate(frames):
            pth = Path(d) / f"f{i:05d}.jpg"
            h, w = f.shape[:2]
            k = 224 / min(h, w)
            cv2.imwrite(str(pth), cv2.resize(f, (max(224, int(w * k)), max(224, int(h * k)))))
            paths.append(str(pth))
        lst, out = Path(d) / "list.txt", Path(d) / "out.json"
        lst.write_text("\n".join(paths), encoding="utf-8")
        r = subprocess.run([str(py), str(worker), str(lst), str(out), str(head)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not out.is_file():
            log(f"quality: aesthetic model unavailable ({r.stderr.strip()[-160:]})")
            return None
        return np.array(json.loads(out.read_text(encoding="utf-8")), float)


def window_score(tr: Track, a: float, b: float) -> float:
    """How good [a, b] is as a shot: mean quality, the worst moment inside (a blurred swing
    ruins the shot even if it is short) and a clean in-point and out-point (cut on calm)."""
    m = tr.window(a, b)
    q = tr.q[m]
    ends = tr.q[tr.window(a, a + 0.2)].mean() + tr.q[tr.window(b - 0.2, b)].mean()
    return float(0.6 * q.mean() + 0.25 * np.percentile(q, 15) + 0.075 * ends)


def best_window(tr: Track, lo: float, hi: float, D: float, step: float = 0.1,
                energy: float | None = None) -> tuple[float, float]:
    """Start of the best D-second stretch inside [lo, hi] and its score. ``energy`` (0..1, the
    music under the shot) prefers a stretch whose MOVEMENT matches it: a calm moment of the clip
    under a quiet passage, its livelier moment under a busy one (audio-visual harmony)."""
    def sc(a: float) -> float:
        v = window_score(tr, a, a + D)
        if energy is not None:
            m = tr.window(a, a + D)
            move = float(np.clip(tr.mag[m].mean() / 4.0, 0.0, 1.0))
            v -= 0.2 * abs(move - energy)
        return v

    if hi - lo <= D:
        return lo, window_score(tr, lo, min(hi, lo + D))
    starts = np.arange(lo, hi - D + 1e-6, step)
    scores = [sc(a) for a in starts]
    i = int(np.argmax(scores))
    return float(starts[i]), float(scores[i])


def motion_at(tr: Track, a: float, b: float) -> dict:
    """Camera motion over [a, b]: direction of the picture (pan), forward walk (zoom) or still."""
    m = tr.window(a, b)
    dx, dy, div, mag = (float(np.mean(x[m])) for x in (tr.dx, tr.dy, tr.div, tr.mag))
    if abs(dx) > 1.2 and abs(dx) > 1.5 * abs(dy):
        kind, direction = "pan", "left" if dx < 0 else "right"
    elif abs(dy) > 1.2 and abs(dy) > 1.5 * abs(dx):
        kind, direction = "tilt", "up" if dy < 0 else "down"
    elif div > 0.35:
        kind, direction = "forward", "in"
    elif div < -0.35:
        kind, direction = "backward", "out"
    else:
        kind, direction = ("still" if mag < 1.0 else "handheld"), ""
    return {"kind": kind, "direction": direction, "dx": round(dx, 2), "dy": round(dy, 2),
            "div": round(div, 2), "mag": round(mag, 2)}


def clip_report(tr: Track, spans) -> list[dict]:
    """Per clip: overall quality, its usable seconds (q >= 0.45) and its best moment."""
    out = []
    for sp in spans:
        m = tr.window(sp.start, sp.start + sp.duration)
        q = tr.q[m]
        good = float((q >= 0.45).mean() * sp.duration)
        out.append({"clip": Path(sp.path).name, "seconds": round(sp.duration, 2),
                    "quality": round(float(q.mean()), 2), "usable_seconds": round(good, 1),
                    "blur_or_whip_share": round(float((tr.q[m] < 0.25).mean()), 2),
                    "dark": bool(np.median(tr.luma[m]) < 45)})
    return out


def save_report(path: Path, rows: list[dict]) -> None:
    path.write_text(json.dumps(rows, indent=1), encoding="utf-8")


def good_run(tr: Track, a: float, b: float, thr: float = 0.45) -> float:
    """Longest unbroken stretch (s) of usable footage (q >= thr) inside [a, b]: how much of a
    clip deserves screen time."""
    m = tr.window(a, b)
    ok = tr.q[m] >= thr
    best = cur = 0
    for v in ok:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best / FPS
