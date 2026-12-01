"""Effects engine: real per-frame image effects, parameterised into hundreds of presets.

Every effect is `fn(img, k, t, p, ctx) -> img`:
    img  uint8 BGR frame (already camera-composed)
    k    0..1 strength (the preset's intensity x the timing envelope)
    t    seconds since the effect started (for animated effects)
    p    the preset's parameters
    ctx  a per-shot dict for effects that need memory (echo trails)

Presets live in motion/library/effects.json (data, editable); this module only
holds the machinery. Heavy effects work at reduced resolution and upscale.
Photosensitivity: nothing here strobes; flashes are soft single pulses.
"""

from __future__ import annotations

import math
from functools import lru_cache

import cv2
import numpy as np


# -- helpers ------------------------------------------------------------------ #

def _blend(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    if k >= 0.999:
        return b
    if k <= 0.001:
        return a
    return cv2.addWeighted(b, float(k), a, float(1 - k), 0)


@lru_cache(maxsize=8)
def _grid(h: int, w: int) -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return xx, yy


def _lut(gain=1.0, gamma=1.0, lift=0.0) -> np.ndarray:
    x = np.arange(256, dtype=np.float32) / 255.0
    y = np.clip(lift + (1 - lift) * gain * x, 0, 1) ** (1.0 / gamma)
    return np.clip(y * 255, 0, 255).astype(np.uint8)


@lru_cache(maxsize=64)
def _grade_luts(r, g, b, contrast) -> tuple:
    def ch(c):
        gain, gamma, lift = c
        x = np.arange(256, dtype=np.float32) / 255.0
        y = np.clip(lift + (1 - lift) * gain * x, 0, 1) ** (1.0 / gamma)
        y = np.clip((y - 0.5) * contrast + 0.5, 0, 1)
        return np.clip(y * 255, 0, 255).astype(np.uint8)
    return ch(b), ch(g), ch(r)


def _sat(img: np.ndarray, s: float) -> np.ndarray:
    if abs(s - 1) < 0.01:
        return img
    gray = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    return cv2.addWeighted(img, s, gray, 1 - s, 0)


def _small(img: np.ndarray, f: int) -> np.ndarray:
    h, w = img.shape[:2]
    return cv2.resize(img, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)


def _up(img: np.ndarray, w: int, h: int) -> np.ndarray:
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_LINEAR)


# -- colour ------------------------------------------------------------------- #

@lru_cache(maxsize=256)
def _grade_lut3(r, g, b, contrast, k64: int) -> np.ndarray:
    """One (1, 256, 3) LUT = the per-channel curves already mixed with the original by k
    (a convex mix of two LUTs is still a LUT, and cannot clip)."""
    k = k64 / 64.0
    x = np.arange(256, dtype=np.float32)
    chans = [k * l.astype(np.float32) + (1 - k) * x for l in _grade_luts(r, g, b, contrast)]
    return np.clip(np.stack(chans, axis=1) + 0.5, 0, 255).astype(np.uint8).reshape(1, 256, 3)


def grade(img, k, t, p, ctx):
    """Per-channel curves (gain, gamma, lift) + contrast + saturation: film looks."""
    r = tuple(p.get("r", (1, 1, 0)))
    g = tuple(p.get("g", (1, 1, 0)))
    b = tuple(p.get("b", (1, 1, 0)))
    contrast, sat = float(p.get("contrast", 1.0)), float(p.get("sat", 1.0))
    if k <= 0.001:
        return img
    if abs(sat - 1) < 0.01:  # the common case: ONE LUT call does curves + intensity blend
        return cv2.LUT(img, _grade_lut3(r, g, b, contrast, int(round(min(k, 1.0) * 64))))
    out = cv2.LUT(img, _grade_lut3(r, g, b, contrast, 64))
    return _blend(img, _sat(out, sat), k)


def duotone(img, k, t, p, ctx):
    """Luminance mapped between two colours (shadow -> highlight)."""
    lo = np.array(p["lo"][::-1], np.float32)
    hi = np.array(p["hi"][::-1], np.float32)
    ramp = np.linspace(0, 1, 256, dtype=np.float32)[:, None]
    lut = (lo + (hi - lo) * ramp).astype(np.uint8).reshape(256, 1, 3)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = cv2.applyColorMap(gray, lut)
    return _blend(img, out, k)


_CMAPS = {n: getattr(cv2, f"COLORMAP_{n.upper()}") for n in (
    "autumn", "bone", "jet", "winter", "rainbow", "ocean", "summer", "spring", "cool", "hsv", "pink", "hot",
    "parula", "magma", "inferno", "plasma", "viridis", "cividis", "twilight", "turbo", "deepgreen")
    if hasattr(cv2, f"COLORMAP_{n.upper()}")}


def colormap(img, k, t, p, ctx):
    """Thermal / neon looks from OpenCV colour maps, blended over the game."""
    out = cv2.applyColorMap(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), _CMAPS.get(p.get("map", "inferno"), 0))
    return _blend(img, out, k)


def drain(img, k, t, p, ctx):
    """Colour drains out over time (the pause / tension look)."""
    s = 1 - min(1.0, k * (0.5 + t * float(p.get("rate", 2.0))))
    out = _sat(img, max(0.0, s))
    return cv2.convertScaleAbs(out, alpha=1 + 0.15 * k, beta=-8 * k)


def invert(img, k, t, p, ctx):
    return _blend(img, 255 - img, k)


def sepia(img, k, t, p, ctx):
    m = np.array([[0.131, 0.534, 0.272], [0.168, 0.686, 0.349], [0.189, 0.769, 0.393]], np.float32)
    return _blend(img, cv2.transform(img, m), k)


def posterize(img, k, t, p, ctx):
    lv = int(p.get("levels", 5))
    step = 256 // lv
    out = (img // step * step + step // 2).astype(np.uint8)
    return _blend(img, out, k)


def tint(img, k, t, p, ctx):
    col = np.full_like(img, p.get("color", (255, 0, 0))[::-1])
    mode = p.get("mode", "screen")
    if mode == "multiply":
        out = cv2.multiply(img, col, scale=1 / 255)
    else:
        out = 255 - cv2.multiply(255 - img, 255 - col, scale=1 / 255)
    return _blend(img, out, k * float(p.get("amount", 0.5)))


# -- light ---------------------------------------------------------------------- #

def bloom(img, k, t, p, ctx):
    h, w = img.shape[:2]
    thr = int(p.get("threshold", 170))
    s = _small(img, 4)
    bright = cv2.threshold(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY), thr, 255, cv2.THRESH_TOZERO)[1]
    glow = cv2.GaussianBlur(cv2.bitwise_and(s, s, mask=(bright > 0).astype(np.uint8) * 255), (0, 0),
                            float(p.get("radius", 8)))
    return cv2.add(img, _up((glow * (k * float(p.get("amount", 1.2)))).clip(0, 255).astype(np.uint8), w, h))


def _mblend(img: np.ndarray, other: np.ndarray, a: np.ndarray) -> np.ndarray:
    """img*(1-a) + other*a, a = float32 HxW map (native OpenCV blend)."""
    a = np.clip(a, 0, 1).astype(np.float32)
    return cv2.blendLinear(other, img, a, 1.0 - a)


def vignette(img, k, t, p, ctx):
    h, w = img.shape[:2]
    m = _vig(h, w, float(p.get("size", 0.55)))
    col = np.full_like(img, p.get("color", (0, 0, 0))[::-1])
    return _mblend(img, col, m * float(k * float(p.get("amount", 0.8))))


@lru_cache(maxsize=8)
def _vig(h, w, size):
    xx, yy = _grid(h, w)
    r = np.sqrt(((xx / w - 0.5) / 0.5) ** 2 + ((yy / h - 0.5) / 0.5) ** 2 * 0.8)
    return np.clip((r - size) / (1.25 - size), 0, 1) ** 1.5


def spotlight(img, k, t, p, ctx):
    """Darken everything but an ellipse on the action (the camera keeps it centred)."""
    h, w = img.shape[:2]
    m = _spot(h, w, float(p.get("radius", 0.33)))
    return _mblend(img, np.zeros_like(img), m * float(k * float(p.get("amount", 0.65))))


@lru_cache(maxsize=8)
def _spot(h, w, radius):
    xx, yy = _grid(h, w)
    r = np.sqrt(((xx - w / 2) / (w * radius)) ** 2 + ((yy - h * 0.46) / (w * radius)) ** 2)
    return np.clip((r - 1.0) / 0.45, 0, 1)


def flash(img, k, t, p, ctx):
    """Soft single exposure pulse (never a strobe)."""
    a = k * float(p.get("amount", 0.35)) * math.exp(-t * float(p.get("decay", 6.0)))
    col = np.full_like(img, p.get("color", (255, 255, 255))[::-1])
    return _blend(img, col, a)


def leak(img, k, t, p, ctx):
    """Procedural light leak: warm blobs drifting across, screen-blended."""
    h, w = img.shape[:2]
    sh, sw = h // 8, w // 8
    xx, yy = np.mgrid[0:sh, 0:sw].astype(np.float32)
    layer = np.zeros((sh, sw, 3), np.float32)
    cols = p.get("colors", [(255, 140, 40), (255, 60, 120)])
    for i, c in enumerate(cols):
        cx = sw * (0.15 + 0.7 * (0.5 + 0.5 * math.sin(t * 0.9 + i * 2.1)))
        cy = sh * (0.2 + 0.6 * (0.5 + 0.5 * math.cos(t * 0.7 + i * 1.3)))
        blob = np.exp(-(((xx - cy) / (sh * 0.35)) ** 2 + ((yy - cx) / (sw * 0.45)) ** 2))
        layer += blob[..., None] * np.array(c[::-1], np.float32)
    layer = _up(np.clip(layer * k * float(p.get("amount", 0.6)), 0, 255).astype(np.uint8), w, h)
    return 255 - cv2.multiply(255 - img, 255 - layer, scale=1 / 255)


def scan_sweep(img, k, t, p, ctx):
    """A bright bar sweeping down the screen (hologram / scan)."""
    h, w = img.shape[:2]
    y = int((t * float(p.get("speed", 0.9)) % 1.0) * h)
    out = img.copy()
    band = max(4, int(h * 0.04))
    y0, y1 = max(0, y - band), min(h, y + band)
    out[y0:y1] = cv2.add(out[y0:y1], np.full_like(out[y0:y1], int(90 * k)))
    return out


# -- texture ---------------------------------------------------------------------- #

@lru_cache(maxsize=4)
def _grain_bank(h: int, w: int) -> tuple:
    """Six pre-rendered unit-noise textures, cycled per frame (film grain without per-frame RNG)."""
    rng = np.random.default_rng(7)
    return tuple(_up(rng.normal(0, 1, (h // 2, w // 2)).astype(np.float32), w, h) for _ in range(6))


def grain(img, k, t, p, ctx):
    h, w = img.shape[:2]
    n = _grain_bank(h, w)[int(t * 24) % 6] * float(p.get("amount", 18)) * k
    return cv2.add(img, cv2.merge([n, n, n]), dtype=cv2.CV_8U)


def scanlines(img, k, t, p, ctx):
    period = int(p.get("period", 4))
    out = img.copy()
    out[::period] = (out[::period].astype(np.float32) * (1 - float(p.get("dark", 0.45)) * k)).astype(np.uint8)
    return out


def vhs(img, k, t, p, ctx):
    h, w = img.shape[:2]
    shift = int(10 * k)
    out = img.copy()
    out[..., 2] = np.roll(img[..., 2], shift, axis=1)
    out[..., 0] = np.roll(img[..., 0], -shift // 2, axis=1)
    out = scanlines(out, k, t, {"period": 3, "dark": 0.3}, ctx)
    y = int((t * 0.6 % 1.0) * h)  # rolling tracking band
    band = max(6, h // 40)
    out[y:y + band] = np.roll(out[y:y + band], int(30 * k), axis=1)
    return _sat(out, 1 - 0.25 * k)


def static(img, k, t, p, ctx):
    h, w = img.shape[:2]
    rng = np.random.default_rng(int(t * 60))
    n = rng.integers(0, 255, (h // 3, w // 3), np.uint8)
    n = cv2.cvtColor(_up(n, w, h), cv2.COLOR_GRAY2BGR)
    return _blend(img, n, k * float(p.get("amount", 0.35)))


def pixelate(img, k, t, p, ctx):
    block = int(1 + float(p.get("block", 24)) * k)
    if block < 2:
        return img
    h, w = img.shape[:2]
    return cv2.resize(_small(img, block), (w, h), interpolation=cv2.INTER_NEAREST)


def edges(img, k, t, p, ctx):
    """Comic outline / neon edge glow."""
    h, w = img.shape[:2]
    s = _small(img, 2)
    e_small = cv2.dilate(cv2.Canny(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY), 60, 140), np.ones((2, 2), np.uint8))
    e = _up(e_small, w, h)
    col = tuple(int(c) for c in p.get("color", (0, 0, 0))[::-1])
    out = img.copy()
    if p.get("glow"):  # the glow is a blur: build it at half resolution, scale it up
        g = cv2.cvtColor(_up(cv2.GaussianBlur(e_small, (0, 0), 1.5), w, h), cv2.COLOR_GRAY2BGR)
        out = cv2.add(out, cv2.multiply(g, col + (0,), scale=1 / 255.0))
    out = cv2.copyTo(_solid(w, h, col), e, out)  # paint the outlines
    return _blend(img, out, k)


@lru_cache(maxsize=8)
def _solid(w: int, h: int, col: tuple) -> np.ndarray:
    return np.full((h, w, 3), col, np.uint8)


def sharpen(img, k, t, p, ctx):
    blur = cv2.GaussianBlur(img, (0, 0), 2.0)
    return cv2.addWeighted(img, 1 + 1.2 * k, blur, -1.2 * k, 0)


def soften(img, k, t, p, ctx):
    h, w = img.shape[:2]
    return _blend(img, _up(cv2.GaussianBlur(_small(img, 4), (0, 0), 2 + 4 * k), w, h), k * 0.8)


def tiltshift(img, k, t, p, ctx):
    h, w = img.shape[:2]
    blurred = _up(cv2.GaussianBlur(_small(img, 4), (0, 0), 3), w, h)
    return _mblend(img, blurred, _tilt(h, w, float(p.get("band", 0.25))) * float(k))


@lru_cache(maxsize=8)
def _tilt(h, w, band):
    yy = np.arange(h, dtype=np.float32)[:, None] / h
    d = np.clip((np.abs(yy - 0.47) - band) / 0.2, 0, 1)
    return np.repeat(d, w, axis=1)


# -- distortion (remap) --------------------------------------------------------------- #

def _remap(img, mx, my):
    return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)


@lru_cache(maxsize=3)
def _lens_maps(h: int, w: int, s: float) -> tuple:
    xx, yy = _grid(h, w)
    # radius normalised by the HALF-DIAGONAL: corners sit at r=1 on any aspect. Normalising by the
    # width put the corners of a tall 1080x2346 frame at r^2 ~ 5.7, so a pinch (s < 0) divided
    # by zero there and scrambled the corners (measured on 4 shorts + 2 long-form chunks).
    rad = math.hypot(w, h) / 2
    nx, ny = (xx - w / 2) / rad, (yy - h / 2) / rad
    f = 1 / np.maximum(1 + s * (nx * nx + ny * ny), 0.25)
    return (nx * f * rad + w / 2).astype(np.float32), (ny * f * rad + h / 2).astype(np.float32)


def lens(img, k, t, p, ctx):
    """Barrel (bulge, >0) / pincushion (<0) lens - the fish-eye punch."""
    h, w = img.shape[:2]
    s = round(float(p.get("strength", 0.25)) * k * 10) / 10  # 0.1 steps, 3 cached maps (~20 MB each)
    if abs(s) < 0.01:
        return img
    return _remap(img, *_lens_maps(h, w, s))


def wave(img, k, t, p, ctx):
    h, w = img.shape[:2]
    xx, yy = _grid(h, w)
    amp = float(p.get("amp", 14)) * k
    fr = float(p.get("freq", 6))
    if p.get("axis", "x") == "x":
        return _remap(img, xx + amp * np.sin(yy / h * fr * 2 * math.pi + t * 8), yy)
    return _remap(img, xx, yy + amp * np.sin(xx / w * fr * 2 * math.pi + t * 8))


@lru_cache(maxsize=3)
def _swirl_maps(h: int, w: int, amount: float) -> tuple:
    xx, yy = _grid(h, w)
    cx, cy = w / 2, h * 0.46
    dx, dy = xx - cx, yy - cy
    ang = amount * np.exp(-np.sqrt(dx * dx + dy * dy) / (w * 0.35)) * 2 * math.pi * 0.25
    c, s = np.cos(ang), np.sin(ang)
    return (cx + dx * c - dy * s).astype(np.float32), (cy + dx * s + dy * c).astype(np.float32)


def swirl(img, k, t, p, ctx):
    h, w = img.shape[:2]
    amount = round(float(p.get("turns", 1.2)) * k * 10) / 10  # 0.1 steps, 3 cached maps (~20 MB each)
    if amount < 0.01:
        return img
    return _remap(img, *_swirl_maps(h, w, amount))


def mirror(img, k, t, p, ctx):
    mode = p.get("mode", "h")
    out = img.copy()
    h, w = img.shape[:2]
    if mode in ("h", "quad"):
        out[:, w // 2:] = out[:, :w - w // 2][:, ::-1]
    if mode in ("v", "quad"):
        out[h // 2:] = out[:h - h // 2][::-1]
    return _blend(img, out, k)


def rgbsplit(img, k, t, p, ctx):
    amt = int(float(p.get("amount", 14)) * k * (0.6 + 0.4 * math.sin(t * float(p.get("rate", 10)))))
    if amt < 1:
        return img
    out = img.copy()
    out[..., 2] = np.roll(img[..., 2], amt, axis=1)
    out[..., 0] = np.roll(img[..., 0], -amt, axis=1)
    return out


def glitchblocks(img, k, t, p, ctx):
    rng = np.random.default_rng(int(t * 24) + 3)
    h, w = img.shape[:2]
    out = img.copy()
    for _ in range(int(3 + 10 * k)):
        y = int(rng.integers(0, h - 40))
        bh = int(rng.integers(10, 80))
        out[y:y + bh] = np.roll(out[y:y + bh], int(rng.integers(-120, 120) * k), axis=1)
        if rng.random() < 0.3:
            ch = int(rng.integers(0, 3))
            out[y:y + bh, :, ch] = 255 - out[y:y + bh, :, ch]
    return out


def radialblur(img, k, t, p, ctx):
    h, w = img.shape[:2]
    s = _small(img, 2)
    acc = s.astype(np.float32)
    n = 5
    for i in range(1, n):
        z = 1 + float(p.get("strength", 0.12)) * k * i / (n - 1)
        m = cv2.getRotationMatrix2D((s.shape[1] / 2, s.shape[0] * 0.46), 0, z)
        acc += cv2.warpAffine(s, m, (s.shape[1], s.shape[0]), borderMode=cv2.BORDER_REFLECT101)
    return _up((acc / n).astype(np.uint8), w, h)


def motionblur(img, k, t, p, ctx):
    n = int(float(p.get("length", 40)) * k) | 1
    if n < 3:
        return img
    return cv2.blur(img, (n, 1) if p.get("axis", "x") == "x" else (1, n))


def pulse(img, k, t, p, ctx):
    """Heartbeat zoom pulse (scale in/out on a rhythm)."""
    bpm = float(p.get("bpm", 110))
    ph = (t * bpm / 60) % 1.0
    z = 1 + float(p.get("amount", 0.05)) * k * math.exp(-ph * 7)
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 0, z)
    return cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_REFLECT101)


def echo(img, k, t, p, ctx):
    """Ghost trails: blend with the previous output (slow-mo smear)."""
    prev = ctx.get("echo")
    out = img if prev is None or prev.shape != img.shape else cv2.addWeighted(
        img, 1 - 0.55 * k, prev, 0.55 * k, 0)
    ctx["echo"] = out
    return out


def speedlines(img, k, t, p, ctx):
    """Anime speed lines radiating from the action centre."""
    h, w = img.shape[:2]
    rng = np.random.default_rng(int(t * 30) + 11)
    lay = np.zeros((h // 2, w // 2), np.uint8)
    cx, cy = w // 4, int(h * 0.23)
    n = int(float(p.get("count", 70)) * k)
    for _ in range(n):
        a = rng.uniform(0, 2 * math.pi)
        r0 = rng.uniform(0.33, 0.5) * w / 2
        r1 = r0 + rng.uniform(0.6, 1.4) * w / 2
        cv2.line(lay, (int(cx + r0 * math.cos(a)), int(cy + r0 * math.sin(a))),
                 (int(cx + r1 * math.cos(a)), int(cy + r1 * math.sin(a))), 255, int(rng.integers(1, 4)),
                 cv2.LINE_AA)
    lay = _up(lay, w, h).astype(np.float32) * (0.85 / 255)
    return _mblend(img, np.full_like(img, p.get("color", (255, 255, 255))[::-1]), lay)


def impactframe(img, k, t, p, ctx):
    """Manga impact frame: hard black/white high-contrast for a beat (single use, finish only)."""
    if k < 0.5:
        return img
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if p.get("invert", True):
        bw = 255 - bw
    return cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)


def subject_pop(img, k, t, p, ctx):
    """The person stays sharp, the background changes: blur | mono | dim | glow (outline).
    Masks come from motion/subject.py (rembg, CPU), reused for 1/15 s - people footage only."""
    from motion import subject

    mask = subject.cached_mask(ctx, img, t, p.get("model", "u2net_human_seg"))
    mode = p.get("mode", "blur")
    if mode == "glow":
        edge = cv2.morphologyEx((mask > 0.5).astype(np.uint8) * 255, cv2.MORPH_GRADIENT, np.ones((9, 9), np.uint8))
        halo = cv2.GaussianBlur(edge, (0, 0), 8).astype(np.float32) / 255.0
        col = np.array(p.get("color", (255, 255, 255))[::-1], np.float32)
        out = np.clip(img.astype(np.float32) + halo[..., None] * col * 1.4, 0, 255).astype(np.uint8)
        return _blend(img, out, k)
    if mode == "blur":
        h, w = img.shape[:2]
        bg = _up(cv2.GaussianBlur(_small(img, 4), (0, 0), 6), w, h)
    elif mode == "mono":
        bg = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    else:  # dim
        bg = cv2.convertScaleAbs(img, alpha=0.38)
    return _blend(img, subject.composite(img, bg, mask), k)


def zoom3d(img, k, t, p, ctx):
    """CapCut-style 3D zoom on a still / freeze: near things magnify faster than far ones
    (depth from Depth Anything V2 Small, computed ONCE per shot via motion/depth.py)."""
    from motion import depth

    if "depth" not in ctx:
        try:
            ctx["depth"] = depth.depth_map(img)
        except depth.DepthUnavailable:
            ctx["depth"] = None
    d = ctx["depth"]
    if d is None or d.shape != img.shape[:2]:
        return img
    dur = max(0.1, float(p.get("dur", 2.0)))
    prog = easing_out(min(1.0, t / dur))
    if p.get("dir") == "out":
        prog = 1.0 - prog
    mx, my = depth.parallax_maps(d, prog, zoom=float(p.get("zoom", 0.2)) * k, pan=float(p.get("pan", 0.0)))
    return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)


def easing_out(x: float) -> float:
    return 1 - (1 - x) ** 3


EFFECTS = {f.__name__: f for f in (
    grade, duotone, colormap, drain, invert, sepia, posterize, tint, bloom, vignette, spotlight, flash, leak,
    scan_sweep, grain, scanlines, vhs, static, pixelate, edges, sharpen, soften, tiltshift, lens, wave, swirl,
    mirror, rgbsplit, glitchblocks, radialblur, motionblur, pulse, echo, speedlines, impactframe, subject_pop,
    zoom3d)}


def envelope(tau: float, start: float, end: float, attack: float, release: float) -> float:
    if tau < start or tau >= end:
        return 0.0
    a = min(1.0, (tau - start) / attack) if attack > 0 else 1.0
    r = min(1.0, (end - tau) / release) if release > 0 else 1.0
    return max(0.0, min(a, r))


def apply(img: np.ndarray, fx_list: list[dict], tau: float, ctx: dict, presets: dict) -> np.ndarray:
    """Apply a shot's effect instances active at shot-local time `tau`."""
    for fx in fx_list:
        k = envelope(tau, fx["start"], fx["end"], fx.get("attack", 0.08), fx.get("release", 0.12))
        if k <= 0:
            continue
        pre = presets.get(fx["preset"])
        if pre is None:
            continue
        fn = EFFECTS.get(pre["fx"])
        if fn is None:
            continue
        img = fn(img, k * float(fx.get("intensity", pre.get("intensity", 1.0))), tau - fx["start"],
                 pre.get("params", {}), ctx.setdefault(fx["preset"], {}))
    return img
