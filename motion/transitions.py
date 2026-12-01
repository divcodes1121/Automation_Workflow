"""Frame effects for transitions and impacts (numpy/OpenCV ports of the classic
gl-transitions ideas: CrossZoom, LinearBlur/whip, glitch, chromatic aberration).

Transitions are split into an OUT half (end of the left shot) and an IN half
(start of the right shot) so the timeline stays linear - each frame belongs to
exactly one shot, and the eye reads the blur peak as the cut point.
"""

from __future__ import annotations

import math

import cv2
import numpy as np


def zoom_blur(frame: np.ndarray, strength: float, samples: int = 6) -> np.ndarray:
    """Radial (zoom) blur about the centre; strength ~0..0.35."""
    if strength < 0.01:
        return frame
    h, w = frame.shape[:2]
    acc = frame.astype(np.float32)
    for i in range(1, samples):
        s = 1 + strength * i / (samples - 1)
        m = cv2.getRotationMatrix2D((w / 2, h / 2), 0, s)
        acc += cv2.warpAffine(frame, m, (w, h), borderMode=cv2.BORDER_REFLECT101)
    return (acc / samples).astype(np.uint8)


def motion_blur(frame: np.ndarray, length: int, horizontal: bool = True) -> np.ndarray:
    if length < 3:
        return frame
    k = (length, 1) if horizontal else (1, length)
    return cv2.blur(frame, k)


def whip(frame: np.ndarray, p: float, direction: str, outgoing: bool) -> np.ndarray:
    """Whip-pan half. p: 0->1 progress within this half."""
    h, w = frame.shape[:2]
    horizontal = direction in ("left", "right")
    span = w if horizontal else h
    sign = -1 if direction in ("left", "up") else 1
    # outgoing accelerates away; incoming arrives from the opposite side and settles
    travel = (p ** 2.2) if outgoing else -((1 - p) ** 2.2)
    shift = sign * travel * span * 0.9
    blur = int(220 * (p if outgoing else 1 - p) ** 0.8) | 1
    m = np.float32([[1, 0, shift if horizontal else 0], [0, 1, 0 if horizontal else shift]])
    moved = cv2.warpAffine(frame, m, (w, h), borderMode=cv2.BORDER_REFLECT101)
    return motion_blur(moved, blur, horizontal)


def glitch(frame: np.ndarray, amount: float, seed: int) -> np.ndarray:
    """Digital glitch: RGB split + displaced horizontal bands + scanline dim."""
    if amount < 0.02:
        return frame
    rng = np.random.default_rng(seed)
    h, w = frame.shape[:2]
    out = frame.copy()
    shift = int(40 * amount)
    out[..., 2] = np.roll(frame[..., 2], shift, axis=1)
    out[..., 0] = np.roll(frame[..., 0], -shift, axis=1)
    for _ in range(int(4 + 10 * amount)):
        y = int(rng.integers(0, h - 20))
        bh = int(rng.integers(8, 90))
        dx = int(rng.integers(-1, 2) * rng.integers(20, 160) * amount)
        out[y:y + bh] = np.roll(out[y:y + bh], dx, axis=1)
    out[::4] = (out[::4] * (1 - 0.35 * amount)).astype(np.uint8)
    return out


def aberration(frame: np.ndarray, amount: float) -> np.ndarray:
    """Chromatic aberration burst - an impact accent with no strobe."""
    if amount < 0.02:
        return frame
    h, w = frame.shape[:2]
    out = frame.copy()
    for ch, s in ((2, 1 + 0.018 * amount), (0, 1 - 0.018 * amount)):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), 0, s)
        out[..., ch] = cv2.warpAffine(frame[..., ch], m, (w, h), borderMode=cv2.BORDER_REFLECT101)
    return out


def dip(frame: np.ndarray, amount: float, color=(255, 255, 255)) -> np.ndarray:
    """Dip to a colour (used soft - never a full-frame strobe)."""
    if amount < 0.01:
        return frame
    col = np.array(color[::-1], np.float32)
    return (frame.astype(np.float32) * (1 - amount) + col * amount).astype(np.uint8)


def spin(frame: np.ndarray, k: float, direction: str) -> np.ndarray:
    """Rotational blur-spin: the frame twists away (out) / settles back (in)."""
    if k < 0.01:
        return frame
    h, w = frame.shape[:2]
    sign = 1 if direction == "cw" else -1
    acc = np.zeros_like(frame, dtype=np.float32)
    steps = 5
    for i in range(steps):  # smear along the rotation = motion blur
        ang = sign * (k ** 2) * 75 * (1 - i * 0.06)
        m = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1 + 0.35 * k)
        acc += cv2.warpAffine(frame, m, (w, h), borderMode=cv2.BORDER_REFLECT101)
    return (acc / steps).astype(np.uint8)


def pixelate(frame: np.ndarray, k: float) -> np.ndarray:
    block = int(1 + 70 * k ** 1.5)
    if block < 2:
        return frame
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (max(1, w // block), max(1, h // block)), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def defocus(frame: np.ndarray, k: float) -> np.ndarray:
    if k < 0.02:
        return frame
    h, w = frame.shape[:2]
    f = 1 + int(14 * k)
    small = cv2.resize(frame, (w // f, h // f), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 1 + 3 * k)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)


def stretch(frame: np.ndarray, k: float, direction: str) -> np.ndarray:
    """Vertical rubber-band stretch with streak blur (anime-style)."""
    if k < 0.01:
        return frame
    h, w = frame.shape[:2]
    sy = 1 + 1.4 * k ** 1.6
    cy = 0 if direction == "up" else h
    m = np.float32([[1 - 0.1 * k, 0, w * 0.05 * k], [0, sy, cy * (1 - sy)]])
    out = cv2.warpAffine(frame, m, (w, h), borderMode=cv2.BORDER_REFLECT101)
    return motion_blur(out, int(160 * k) | 1, horizontal=False)


def shake_cut(frame: np.ndarray, k: float, seed: int) -> np.ndarray:
    if k < 0.02:
        return frame
    rng = np.random.default_rng(seed)
    h, w = frame.shape[:2]
    dx, dy = rng.uniform(-1, 1, 2) * 70 * k
    m = cv2.getRotationMatrix2D((w / 2, h / 2), float(rng.uniform(-4, 4) * k), 1 + 0.08 * k)
    m[:, 2] += (dx, dy)
    return aberration(cv2.warpAffine(frame, m, (w, h), borderMode=cv2.BORDER_REFLECT101), 1.5 * k)


def iris(frame: np.ndarray, k: float) -> np.ndarray:
    """Circle closes to black (out) / opens from black (in) - the cartoon iris."""
    if k < 0.01:
        return frame
    h, w = frame.shape[:2]
    r = int((1 - k) * np.hypot(w, h) / 2)
    mask = np.zeros((h, w), np.uint8)
    if r > 0:
        cv2.circle(mask, (w // 2, int(h * 0.48)), r, 255, -1, cv2.LINE_AA)
    out = frame.copy()
    out[mask == 0] = 0
    if r > 0:  # thin white rim sells the shape
        cv2.circle(out, (w // 2, int(h * 0.48)), r, (255, 255, 255), 6, cv2.LINE_AA)
    return out


def apply_half(frame: np.ndarray, kind: str, p: float, outgoing: bool, direction: str,
               seed: int) -> np.ndarray:
    k = p if outgoing else 1 - p
    if kind == "spin":
        return spin(frame, k, direction)
    if kind == "pixelate":
        return pixelate(frame, k)
    if kind == "blur":
        return defocus(frame, k)
    if kind == "stretch":
        return stretch(frame, k, direction)
    if kind == "shake":
        return shake_cut(frame, k, seed + int(p * 20))
    if kind == "iris":
        return iris(frame, easing_in_out(k))
    if kind == "whip":
        return whip(frame, p, direction, outgoing)
    if kind == "zoom":
        k = p if outgoing else 1 - p
        return zoom_blur(frame, 0.32 * k ** 1.4)
    if kind == "glitch":
        k = p if outgoing else 1 - p
        return glitch(frame, k, seed + int(p * 12))
    if kind == "flashdip":
        k = p if outgoing else 1 - p
        return dip(frame, 0.55 * k ** 2)
    if kind == "fadeblack":  # an ending: ease to black (in_out sine) - or up from black when incoming
        k = p if outgoing else 1 - p
        return dip(frame, 0.5 - 0.5 * np.cos(np.pi * k), (0, 0, 0))
    return frame


def zoom_push(kind: str, p: float, outgoing: bool) -> float:
    """Extra camera zoom contributed by a transition half (CrossZoom feel)."""
    if kind != "zoom":
        return 1.0
    return 1 + (0.55 * p ** 2.5 if outgoing else 0.35 * (1 - p) ** 2)


def easing_in_out(k: float) -> float:
    return 3 * k * k - 2 * k * k * k


def ease_pulse(t: float, t0: float, attack: float = 0.04, decay: float = 0.35) -> float:
    if t < t0:
        return 0.0
    if t < t0 + attack:
        return (t - t0) / attack
    return math.exp(-(t - t0 - attack) / decay)
