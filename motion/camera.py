"""Virtual camera: follows the action, punches in, shakes - over a fixed source.

ActionTracker answers "where is the fight?" with a cheap, robust signal: the
centroid of frame-to-frame motion energy inside the ARENA (HUD and hands masked
out), sampled at low resolution and smoothed with a zero-phase filter so the
camera glides instead of twitching. This is deliberately NOT spell localisation
(the 2F spike showed frame-diff cannot isolate a single effect); a camera only
needs to know which part of the arena is busy, averaged over about a second.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from motion import easing
from motion.config import MotionSettings
from motion.media import FrameReader, VideoInfo

_TRACK_FPS = 10.0
_TRACK_W = 148


class ActionTrack:
    """Smoothed action centre (source pixels) and motion energy over a range."""

    def __init__(self, times: np.ndarray, xs: np.ndarray, ys: np.ndarray, energy: np.ndarray) -> None:
        self.times, self.xs, self.ys, self.energy = times, xs, ys, energy

    def at(self, t: float) -> tuple[float, float]:
        return float(np.interp(t, self.times, self.xs)), float(np.interp(t, self.times, self.ys))

    def energy_between(self, t0: float, t1: float) -> float:
        m = (self.times >= t0) & (self.times <= t1)
        return float(self.energy[m].mean()) if m.any() else 0.0


def _zero_phase_ema(x: np.ndarray, alpha: float) -> np.ndarray:
    if len(x) == 0:
        return x
    fwd = np.empty_like(x)
    acc = x[0]
    for i, v in enumerate(x):
        acc = acc + alpha * (v - acc)
        fwd[i] = acc
    out = np.empty_like(x)
    acc = fwd[-1]
    for i in range(len(x) - 1, -1, -1):
        acc = acc + alpha * (fwd[i] - acc)
        out[i] = acc
    return out


def track_action(info: VideoInfo, start: float, end: float, settings: MotionSettings,
                 smooth: float = 0.12) -> ActionTrack:
    """Low-res motion-energy centroid of the arena between ``start`` and ``end``."""
    reader = FrameReader(info, start, end, _TRACK_FPS, settings, width=_TRACK_W, gray=True)
    scale = info.width / reader.w
    top = int(settings.arena_top * reader.h)
    bot = int(settings.arena_bottom * reader.h)
    cx0, cy0 = info.width / 2, settings.base_center_y * info.height
    times, xs, ys, en = [], [], [], []
    prev = None
    lx, ly = cx0, cy0
    yy, xx = np.mgrid[top:bot, 0:reader.w]
    for t, frame in reader.frames():
        cur = cv2.GaussianBlur(frame[top:bot].astype(np.float32), (3, 3), 0)
        if prev is not None:
            diff = np.abs(cur - prev)
            diff[diff < 10] = 0  # codec shimmer / grass sway
            total = float(diff.sum())
            energy = total / diff.size
            if energy > 0.15:
                lx = float((diff * xx).sum() / total) * scale
                ly = float((diff * yy).sum() / total) * scale
            times.append(t)
            xs.append(lx)
            ys.append(ly)
            en.append(energy)
        prev = cur
    reader.close()
    if not times:
        return ActionTrack(np.array([start, end]), np.array([cx0, cx0]),
                           np.array([cy0, cy0]), np.zeros(2))
    xs_a = _zero_phase_ema(np.array(xs), smooth)
    ys_a = _zero_phase_ema(np.array(ys), smooth)
    return ActionTrack(np.array(times), xs_a, ys_a, np.array(en))


class Camera:
    """Maps a source frame to the 9:16 canvas for one shot."""

    def __init__(self, info: VideoInfo, settings: MotionSettings, out_w: int, out_h: int,
                 center_y: float | None = None) -> None:
        self.info, self.s = info, settings
        self.out_w, self.out_h = out_w, out_h
        self.base_scale = out_w / info.width   # zoom 1.0 = source width fills canvas width
        self.base_cx = info.width / 2
        self.base_cy = (center_y if center_y is not None else settings.base_center_y) * info.height

    def clamp_center(self, cx: float, cy: float, zoom: float) -> tuple[float, float]:
        sc = self.base_scale * zoom
        hw, hh = self.out_w / 2 / sc, self.out_h / 2 / sc
        cx = min(max(cx, hw), self.info.width - hw) if hw * 2 < self.info.width else self.info.width / 2
        cy = min(max(cy, hh), self.info.height - hh) if hh * 2 < self.info.height else self.info.height / 2
        return cx, cy

    def matrix(self, cx: float, cy: float, zoom: float, angle_deg: float = 0.0,
               dx: float = 0.0, dy: float = 0.0) -> np.ndarray:
        sc = self.base_scale * zoom
        a = math.radians(angle_deg)
        c, s = math.cos(a) * sc, math.sin(a) * sc
        tx = self.out_w / 2 + dx - (c * cx - s * cy)
        ty = self.out_h / 2 + dy - (s * cx + c * cy)
        return np.array([[c, -s, tx], [s, c, ty]], np.float32)

    def render(self, frame: np.ndarray, m: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if frame.shape[1] != self.info.width:  # buffered/low-res frames: rescale matrix
            k = self.info.width / frame.shape[1]
            m = m.copy()
            m[:, :2] *= k
        return cv2.warpAffine(frame, m, (self.out_w, self.out_h), dst=out,
                              flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)


def shake_offset(t: float, hits: list[tuple[float, float]], seed: int = 7) -> tuple[float, float, float]:
    """Trauma-model shake: each hit decays; offset = noise * trauma^2.

    Returns (dx px, dy px, roll degrees). Sum-of-sines noise is deterministic
    and smooth (Perlin-like), unlike per-frame random jitter.
    """
    trauma = 0.0
    for t0, k in hits:
        if t >= t0:
            trauma += k * math.exp(-(t - t0) * 6.0)
    trauma = min(trauma, 1.0)
    if trauma < 1e-3:
        return 0.0, 0.0, 0.0
    amp = trauma * trauma

    def n(f: float, ph: float) -> float:
        return (math.sin(t * f + ph) + 0.6 * math.sin(t * f * 2.3 + ph * 1.7)) / 1.6

    return 46 * amp * n(41, seed), 46 * amp * n(37, seed * 2.1), 2.2 * amp * n(29, seed * 0.7)


def zoom_at(keys: list[tuple[float, float]], t: float) -> float:
    return easing.keyframes(t, keys, "in_out_cubic")
