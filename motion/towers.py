"""Tower-destruction detector: the crowns of a match, from pixels alone.

A destroyed tower becomes rubble, so its region stops resembling its own
start-of-battle appearance and NEVER recovers; troops walking over a tower or a
spell landing on it only dip the similarity briefly. Rule: similarity to the
reference (normalised cross-correlation on a small, blurred, grayscale patch)
stays below `drop` for `hold_s` seconds -> destroyed at the START of that run.

ROIs are fractions of the frame, measured on the portrait replay layout
(1178x2560 / 1320x2868, same aspect). 'opp' = top half (opponent's towers).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from motion.config import MotionSettings
from motion.media import FrameReader, VideoInfo

TOWERS = {  # name: (x, y, w, h) fractions
    "opp_left":   (0.15, 0.285, 0.16, 0.105),
    "opp_king":   (0.39, 0.235, 0.21, 0.105),
    "opp_right":  (0.695, 0.285, 0.16, 0.105),
    "my_left":    (0.145, 0.66, 0.17, 0.09),
    "my_king":    (0.39, 0.725, 0.215, 0.10),
    "my_right":   (0.69, 0.66, 0.17, 0.09),
}


@dataclass
class TowerEvent:
    tower: str
    t: float              # source seconds (start of the collapse)
    side: str             # "opp" (we took it) | "my" (we lost it)
    king: bool


def _patch(frame: np.ndarray, roi) -> np.ndarray:
    h, w = frame.shape[:2]
    x, y, rw, rh = roi
    p = frame[int(y * h):int((y + rh) * h), int(x * w):int((x + rw) * w)]
    p = cv2.resize(p, (40, 40), interpolation=cv2.INTER_AREA).astype(np.float32)
    p = cv2.GaussianBlur(p, (5, 5), 0)
    return (p - p.mean()) / (p.std() + 1e-6)


def _bar_fraction(frame_bgr: np.ndarray, name: str) -> float:
    """Share of HP-bar-coloured pixels in the tower's bar strip.

    Opponent bars are red/pink and sit on TOP of the tower; ours are blue and
    sit across the lower-middle. A destroyed tower's bar vanishes for good.
    """
    h, w = frame_bgr.shape[:2]
    x, y, rw, rh = TOWERS[name]
    p = frame_bgr[int(y * h):int((y + rh) * h), int(x * w):int((x + rw) * w)]
    ph = p.shape[0]
    strip = p[: int(ph * 0.22)] if name.startswith("opp") else p[int(ph * 0.5): int(ph * 0.78)]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    if name.startswith("opp"):
        mask = ((hue < 8) | (hue > 160)) & (sat > 110) & (val > 120)
    else:
        mask = (hue > 95) & (hue < 125) & (sat > 120) & (val > 120)
    return float(mask.mean())


def detect_bars(info: VideoInfo, settings: MotionSettings, battle_start: float, battle_end: float,
                fps: float = 2.0, hold_s: float = 2.5) -> tuple[list[TowerEvent], dict]:
    """Princess-tower kills from HP-bar presence (kings: see `detect`)."""
    reader = FrameReader(info, battle_start, battle_end, fps, settings, width=360)
    names = [k for k in TOWERS if not k.endswith("king")]
    times, fr = [], {k: [] for k in names}
    for t, frame in reader.frames():
        times.append(t)
        for k in names:
            fr[k].append(_bar_fraction(frame, k))
    reader.close()
    times = np.array(times)
    need = max(2, int(hold_s * fps))
    events = []
    for k in names:
        f = np.array(fr[k])
        base = np.percentile(f[: max(4, len(f) // 5)], 75)  # early battle: bar clearly present
        if base < 0.05:
            continue  # bar never seen -> ROI or layout problem, claim nothing
        absent = f < base * 0.3
        for i in range(len(f) - need + 1):
            if absent[i:i + need].all() and absent[i:].mean() > 0.9:
                events.append(TowerEvent(k, float(times[i]), k.split("_")[0], False))
                break
    events.sort(key=lambda e: e.t)
    return events, {"times": times, "fractions": fr}


def tower_similarity(info: VideoInfo, settings: MotionSettings, start: float, end: float,
                     fps: float = 2.0) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    reader = FrameReader(info, start, end, fps, settings, width=360, gray=True)
    ref: dict[str, np.ndarray] = {}
    times, sims = [], {k: [] for k in TOWERS}
    for t, frame in reader.frames():
        times.append(t)
        for k, roi in TOWERS.items():
            p = _patch(frame, roi)
            if k not in ref:
                ref[k] = p
            sims[k].append(float((p * ref[k]).mean()))
    reader.close()
    return np.array(times), {k: np.array(v) for k, v in sims.items()}


def detect(info: VideoInfo, settings: MotionSettings, battle_start: float, battle_end: float,
           drop: float = 0.45, hold_s: float = 6.0, fps: float = 2.0) -> tuple[list[TowerEvent], dict]:
    """Towers destroyed between battle_start (reference) and battle_end."""
    times, sims = tower_similarity(info, settings, battle_start + 1.0, battle_end, fps)
    need = int(hold_s * fps)
    events = []
    for k, s in sims.items():
        low = s < drop
        for i in range(len(low)):
            if low[i:i + need].all() and len(low[i:i + need]) == need:
                # destroyed for good only if it never comes back above the line
                if (s[i:] < drop + 0.15).mean() > 0.9:
                    events.append(TowerEvent(k, float(times[i]), k.split("_")[0], k.endswith("king")))
                break
    events.sort(key=lambda e: e.t)
    return events, {"times": times, "sims": sims}
