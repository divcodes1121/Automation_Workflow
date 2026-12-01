"""Two-frame transitions: A (outgoing) -> B (incoming), p = 0..1.

The classic editor catalog (in the spirit of gl-transitions), implemented with
numpy/OpenCV: mask transitions (wipes at any angle, iris, shapes, clock, barn
doors, blinds, checkerboard, block / noise / cloud dissolves, spiral, waves) and
motion transitions (push, slide, reveal, cross-zoom, spin, squeeze, split, flip,
zoom-in/out, ripple, swirl, glitch, blur and pixel dissolves).

Masks are computed at quarter resolution and upscaled (they are smooth), so a
1080x2346 transition frame costs a few milliseconds. Presets (with parameters)
live in motion/library/transitions.json under "mix".
"""

from __future__ import annotations

import math
from functools import lru_cache

import cv2
import numpy as np

_Q = 4  # mask downscale factor


def _ss(e0: float, e1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - e0) / max(e1 - e0, 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


@lru_cache(maxsize=8)
def _nxy(h: int, w: int) -> tuple[np.ndarray, np.ndarray]:
    """Normalised coords at mask resolution: x in [0,1], y in [0, h/w] (square units)."""
    hs, ws = max(2, h // _Q), max(2, w // _Q)
    yy, xx = np.mgrid[0:hs, 0:ws].astype(np.float32)
    return xx / (ws - 1), yy / (ws - 1)


def _blend_mask(a: np.ndarray, b: np.ndarray, m: np.ndarray) -> np.ndarray:
    """a*(1-m) + b*m with OpenCV's native per-pixel blend (5-10x faster than numpy floats)."""
    h, w = a.shape[:2]
    m = np.clip(cv2.resize(m.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR), 0, 1)
    return cv2.blendLinear(b, a, m, 1.0 - m)


def _shift(img: np.ndarray, dx: float, dy: float) -> np.ndarray:
    h, w = img.shape[:2]
    return cv2.warpAffine(img, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h), borderMode=cv2.BORDER_CONSTANT)


def _backdrop(img: np.ndarray) -> np.ndarray:
    """Blurred, dimmed copy of the frame: what shows behind a shrinking/turning frame
    (never a black void)."""
    h, w = img.shape[:2]
    small = cv2.resize(img, (max(1, w // 16), max(1, h // 16)), interpolation=cv2.INTER_AREA)
    return (cv2.resize(cv2.GaussianBlur(small, (5, 5), 0), (w, h)) * 0.45).astype(np.uint8)


def _affine_over(img, cx, cy, scale, angle=0.0, sx=None, sy=None):
    """Transform `img` and composite it over its own blurred backdrop."""
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((cx, cy), angle, 1.0)
    sx = scale if sx is None else sx
    sy = scale if sy is None else sy
    m[0, :2] *= sx
    m[1, :2] *= sy
    m[0, 2] = cx - (m[0, 0] * cx + m[0, 1] * cy)
    m[1, 2] = cy - (m[1, 0] * cx + m[1, 1] * cy)
    return cv2.warpAffine(img, m, (w, h), dst=_backdrop(img), borderMode=cv2.BORDER_TRANSPARENT)


def _affine(img, cx, cy, scale, angle=0.0, sx=None, sy=None):
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((cx, cy), angle, 1.0)
    sx = scale if sx is None else sx
    sy = scale if sy is None else sy
    m[0, :2] *= sx
    m[1, :2] *= sy
    m[0, 2] = cx - (m[0, 0] * cx + m[0, 1] * cy)
    m[1, 2] = cy - (m[1, 0] * cx + m[1, 1] * cy)
    return cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_CONSTANT)


_DIRS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


# -- mask transitions -------------------------------------------------------------- #

def dissolve(a, b, p, q):
    return cv2.addWeighted(b, float(p), a, float(1 - p), 0)


def dip(a, b, p, q):
    c = q.get("color", (0, 0, 0))
    col = np.full_like(a, c[::-1])
    peak = 0.85 if sum(c) > 300 else 1.0  # bright dips never hit a full-frame flash
    if p < 0.5:
        return cv2.addWeighted(col, float(p * 2 * peak), a, float(1 - p * 2 * peak), 0)
    k = (1 - (p - 0.5) * 2) * peak
    return cv2.addWeighted(col, float(k), b, float(1 - k), 0)


def wipe(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    ang = math.radians(float(q.get("angle", 0)))
    proj = x * math.cos(ang) + y * math.sin(ang)
    lo, hi = float(proj.min()), float(proj.max())
    proj = (proj - lo) / (hi - lo + 1e-6)
    soft = float(q.get("soft", 0.02))
    edge = p * (1 + soft)
    return _blend_mask(a, b, 1 - _ss(edge - soft, edge, proj))


def iris(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    cx, cy = q.get("center", (0.5, 0.5))
    cy *= h / w
    d = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
    dmax = float(d.max())
    soft = float(q.get("soft", 0.02))
    if q.get("mode", "open") == "open":
        r = p * (dmax + soft)
        m = 1 - _ss(r - soft, r, d)
    else:  # close: A shrinks into a circle, B outside
        r = (1 - p) * (dmax + soft)
        m = _ss(r - soft, r, d)
    return _blend_mask(a, b, m)


def shape(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    cx, cy = 0.5, 0.5 * h / w
    dx, dy = x - cx, y - cy
    kind = q.get("kind", "diamond")
    if kind == "diamond":
        d = np.abs(dx) + np.abs(dy)
    elif kind == "box":
        d = np.maximum(np.abs(dx), np.abs(dy))
    elif kind == "plus":
        d = np.minimum(np.abs(dx), np.abs(dy)) * 2.2
    elif kind == "star":
        th = np.arctan2(dy, dx)
        d = np.sqrt(dx * dx + dy * dy) / (0.7 + 0.3 * np.cos(5 * th))
    elif kind == "heart":
        X, Y = dx * 2.6, -dy * 2.6 + 0.25
        d = (X * X + Y * Y - 1) ** 3 - X * X * Y ** 3
        d = np.cbrt(np.maximum(d, -1) + 1) - 1 + 0.5
    else:  # hexagon-ish
        th = np.arctan2(dy, dx)
        d = np.sqrt(dx * dx + dy * dy) / np.cos((th % (math.pi / 3)) - math.pi / 6)
    dmax = float(d.max())
    soft = 0.02
    if q.get("mode", "open") == "open":
        r = p * (dmax + soft)
        m = 1 - _ss(r - soft, r, d)
    else:
        r = (1 - p) * (dmax + soft)
        m = _ss(r - soft, r, d)
    return _blend_mask(a, b, m)


def clock(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    th = np.arctan2(y - 0.5 * h / w, x - 0.5)
    start = math.radians(float(q.get("start", -90)))
    rel = ((th - start) % (2 * math.pi)) / (2 * math.pi)
    if not q.get("cw", True):
        rel = 1 - rel
    return _blend_mask(a, b, 1 - _ss(p - 0.01, p + 0.01, rel))


def barn(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    c = np.abs(x - 0.5) * 2 if q.get("axis", "x") == "x" else np.abs(y - 0.5 * h / w) / (0.5 * h / w)
    if q.get("mode", "open") == "open":
        m = 1 - _ss(p - 0.02, p + 0.02, c)
    else:
        m = _ss(1 - p - 0.02, 1 - p + 0.02, c)
    return _blend_mask(a, b, m)


def blinds(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    n = int(q.get("count", 8))
    c = (x * n) % 1.0 if q.get("axis", "x") == "x" else (y / (h / w) * n) % 1.0
    return _blend_mask(a, b, 1 - _ss(p - 0.03, p + 0.03, c))


def checker(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    n = int(q.get("count", 6))
    cell = ((np.floor(x * n) + np.floor(y * n)) % 2).astype(np.float32)
    local = np.clip(p * 2 - cell, 0, 1)
    return _blend_mask(a, b, _ss(0.0, 1.0, local))


@lru_cache(maxsize=16)
def _rand_field(hs: int, ws: int, cells: int, seed: int, smooth: bool) -> np.ndarray:
    rng = np.random.default_rng(seed)
    gh = max(2, int(cells * hs / ws))
    g = rng.random((gh, cells)).astype(np.float32)
    interp = cv2.INTER_CUBIC if smooth else cv2.INTER_NEAREST
    f = cv2.resize(g, (ws, hs), interpolation=interp)
    return (f - f.min()) / (f.max() - f.min() + 1e-6)


def squares(a, b, p, q):
    h, w = a.shape[:2]
    f = _rand_field(max(2, h // _Q), max(2, w // _Q), int(q.get("cells", 16)), int(q.get("seed", 1)), False)
    return _blend_mask(a, b, (f < p).astype(np.float32))


def noise(a, b, p, q):
    h, w = a.shape[:2]
    f = _rand_field(max(2, h // _Q), max(2, w // _Q), int(q.get("cells", 6)), int(q.get("seed", 2)), True)
    soft = float(q.get("soft", 0.08))
    edge = p * (1 + soft)
    return _blend_mask(a, b, 1 - _ss(edge - soft, edge, f))


def spiral(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    dx, dy = x - 0.5, y - 0.5 * h / w
    r = np.sqrt(dx * dx + dy * dy)
    th = (np.arctan2(dy, dx) / (2 * math.pi)) % 1.0
    f = (th + r * float(q.get("turns", 3))) % 1.0 * 0.5 + r / float(r.max()) * 0.5
    return _blend_mask(a, b, 1 - _ss(p - 0.03, p + 0.03, f))


def waves(a, b, p, q):
    h, w = a.shape[:2]
    x, y = _nxy(h, w)
    fr = float(q.get("freq", 4))
    if q.get("axis", "x") == "x":
        c = x + 0.06 * np.sin(y * fr * 2 * math.pi)
    else:
        c = y / (h / w) + 0.06 * np.sin(x * fr * 2 * math.pi)
    c = (c - c.min()) / (c.max() - c.min())
    return _blend_mask(a, b, 1 - _ss(p - 0.02, p + 0.02, c))


# -- motion transitions --------------------------------------------------------------- #

def _paste(dst: np.ndarray, src: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """Copy `src` shifted by (dx, dy) onto `dst` (rectangle slices, no masks)."""
    h, w = dst.shape[:2]
    x0, y0 = max(0, dx), max(0, dy)
    x1, y1 = min(w, w + dx), min(h, h + dy)
    if x1 > x0 and y1 > y0:
        dst[y0:y1, x0:x1] = src[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
    return dst


def push(a, b, p, q):
    h, w = a.shape[:2]
    dx, dy = _DIRS[q.get("dir", "left")]
    e = p * p * (3 - 2 * p)
    out = np.zeros_like(a)
    _paste(out, a, int(dx * e * w), int(dy * e * h))
    return _paste(out, b, int(-dx * (1 - e) * w), int(-dy * (1 - e) * h))


def whippan(a, b, p, q):
    """A real whip pan: BOTH shots travel through frame together (no mirrored fill at the edge),
    smeared along the move by a motion blur that follows the speed - zero at the ends, peaking
    mid-whip (blurred at half resolution: it is a smear anyway)."""
    h, w = a.shape[:2]
    dx, dy = _DIRS[q.get("dir", "left")]
    e = 0.5 - 0.5 * math.cos(math.pi * p)
    out = np.zeros_like(a)
    _paste(out, a, int(round(dx * e * w)), int(round(dy * e * h)))
    _paste(out, b, int(round(-dx * (1 - e) * w)), int(round(-dy * (1 - e) * h)))
    speed = math.sin(math.pi * p)  # derivative of e, 0..1
    L = int(speed * 0.22 * (w if dx else h) / 2)
    if L > 2:
        sm = cv2.resize(out, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        k = np.full((1, L) if dx else (L, 1), 1.0 / L, np.float32)
        sm = cv2.filter2D(sm, -1, k, borderType=cv2.BORDER_REPLICATE)
        out = cv2.resize(sm, (w, h), interpolation=cv2.INTER_LINEAR)
    return out


def slide(a, b, p, q):
    h, w = a.shape[:2]
    dx, dy = _DIRS[q.get("dir", "left")]
    e = 1 - (1 - p) ** 3
    return _paste(a.copy(), b, int(-dx * (1 - e) * w), int(-dy * (1 - e) * h))


def reveal(a, b, p, q):
    h, w = a.shape[:2]
    dx, dy = _DIRS[q.get("dir", "left")]
    e = p ** 2
    return _paste(b.copy(), a, int(dx * e * w), int(dy * e * h))


def crosszoom(a, b, p, q):
    """Cross-fade through a strong zoom blur (computed at half resolution: it is blurred anyway)."""
    h, w = a.shape[:2]
    inward = q.get("dir", "in") == "in"
    hs, ws = h // 2, w // 2
    sa = cv2.resize(a, (ws, hs), interpolation=cv2.INTER_AREA)
    sb = cv2.resize(b, (ws, hs), interpolation=cv2.INTER_AREA)
    s = 0.45 * math.sin(p * math.pi)

    def zblur(img):
        acc = img.astype(np.float32)
        for i in range(1, 5):
            acc += _affine(img, ws / 2, hs / 2, 1 + s * i / 4 if inward else 1 - s * i / 8)
        return (acc / 5).astype(np.uint8)

    mixed = cv2.addWeighted(zblur(sb), float(p), zblur(sa), float(1 - p), 0)
    return cv2.resize(mixed, (w, h), interpolation=cv2.INTER_LINEAR)


def spin(a, b, p, q):
    h, w = a.shape[:2]
    sign = 1 if q.get("dir", "cw") == "cw" else -1
    if p < 0.5:
        k = p * 2
        return _affine_over(a, w / 2, h / 2, 1 - 0.6 * k ** 2, sign * 180 * k ** 2)
    k = (1 - p) * 2
    return _affine_over(b, w / 2, h / 2, 1 - 0.6 * k ** 2, -sign * 180 * k ** 2)


def squeeze(a, b, p, q):
    h, w = a.shape[:2]
    x_axis = q.get("axis", "x") == "x"
    if p < 0.5:
        s = max(0.01, 1 - p * 2)
        img = a
    else:
        s = max(0.01, (p - 0.5) * 2)
        img = b
    return _affine_over(img, w / 2, h / 2, 1, 0, sx=s if x_axis else 1, sy=1 if x_axis else s)


def split(a, b, p, q):
    h, w = a.shape[:2]
    e = p ** 2
    out = b.copy()
    if q.get("axis", "x") == "x":
        half = w // 2
        off = int(e * half)
        if half - off > 0:
            out[:, :half - off] = a[:, off:half]
            out[:, half + off:] = a[:, half:w - off]
    else:
        half = h // 2
        off = int(e * half)
        if half - off > 0:
            out[:half - off] = a[off:half]
            out[half + off:] = a[half:h - off]
    return out


def flip(a, b, p, q):
    h, w = a.shape[:2]
    x_axis = q.get("axis", "x") == "x"
    k = abs(math.cos(p * math.pi))
    img = a if p < 0.5 else b
    shade = 1 - 0.4 * (1 - k)
    out = _affine_over(img, w / 2, h / 2, 1, 0, sx=max(0.01, k) if x_axis else 1,
                       sy=1 if x_axis else max(0.01, k))
    return (out.astype(np.float32) * shade).astype(np.uint8)


def _paste_scaled(dst: np.ndarray, src: np.ndarray, scale: float) -> np.ndarray:
    h, w = dst.shape[:2]
    sw, sh = max(1, int(w * scale)), max(1, int(h * scale))
    small = cv2.resize(src, (sw, sh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    x0, y0 = (w - sw) // 2, (h - sh) // 2
    dst[y0:y0 + sh, x0:x0 + sw] = small
    return dst


def zoomin(a, b, p, q):
    return _paste_scaled(a.copy(), b, max(0.01, 1 - (1 - p) ** 3))


def zoomout(a, b, p, q):
    return _paste_scaled(b.copy(), a, max(0.01, 1 - p ** 2))


def ripple(a, b, p, q):
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    amp = float(q.get("amp", 22)) * math.sin(p * math.pi)
    r = np.sqrt((xx - w / 2) ** 2 + (yy - h / 2) ** 2)
    off = amp * np.sin(r / float(q.get("wavelength", 40)) - p * 20)
    mx, my = xx + off, yy + off
    aa = cv2.remap(a, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)
    bb = cv2.remap(b, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)
    return cv2.addWeighted(bb, float(p), aa, float(1 - p), 0)


def swirlmix(a, b, p, q):
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx, dy = xx - w / 2, yy - h / 2
    r = np.sqrt(dx * dx + dy * dy)
    sign = 1 if q.get("dir", "cw") == "cw" else -1
    ang = sign * 3.0 * math.sin(p * math.pi) * np.exp(-r / (w * 0.45))
    c, s = np.cos(ang), np.sin(ang)
    mx, my = w / 2 + dx * c - dy * s, h / 2 + dx * s + dy * c
    aa = cv2.remap(a, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)
    bb = cv2.remap(b, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT101)
    return cv2.addWeighted(bb, float(p), aa, float(1 - p), 0)


def blurdissolve(a, b, p, q):
    h, w = a.shape[:2]
    s = 1 + int(10 * math.sin(p * math.pi))
    mix = cv2.addWeighted(b, float(p), a, float(1 - p), 0)
    if s < 2:
        return mix
    small = cv2.resize(mix, (w // s, h // s), interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(small, (5, 5), 0), (w, h), interpolation=cv2.INTER_LINEAR)


def pixeldissolve(a, b, p, q):
    h, w = a.shape[:2]
    blk = 1 + int(float(q.get("block", 48)) * math.sin(p * math.pi))
    img = a if p < 0.5 else b
    if blk < 2:
        return img
    small = cv2.resize(img, (max(1, w // blk), max(1, h // blk)), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def glitchmix(a, b, p, q):
    rng = np.random.default_rng(int(p * 40) + int(q.get("seed", 5)))
    h, w = a.shape[:2]
    k = math.sin(p * math.pi)
    out = (a if p < 0.5 else b).copy()
    sh = int(40 * k)
    out[..., 2] = np.roll(out[..., 2], sh, axis=1)
    out[..., 0] = np.roll(out[..., 0], -sh, axis=1)
    src = b if p < 0.5 else a
    for _ in range(int(6 + 14 * k)):
        y = int(rng.integers(0, h - 60))
        bh = int(rng.integers(8, 70))
        out[y:y + bh] = np.roll(src[y:y + bh] if rng.random() < 0.5 else out[y:y + bh],
                                int(rng.integers(-150, 150) * k), axis=1)
    return out


def gl(a, b, p, prm):
    """One of the 123 gl-transitions (motion/gltrans.py), on the GPU. params: {"name": ..,
    "uniforms": {..}}. Falls back to a dissolve if no OpenGL context is available."""
    try:
        from motion import gltrans

        return gltrans.transition(a, b, p, prm["name"], prm.get("uniforms"))
    except Exception:
        return dissolve(a, b, p, {})


MIXES = {f.__name__: f for f in (
    dissolve, dip, wipe, iris, shape, clock, barn, blinds, checker, squares, noise, spiral, waves,
    push, whippan, slide, reveal, crosszoom, spin, squeeze, split, flip, zoomin, zoomout, ripple, swirlmix,
    blurdissolve, pixeldissolve, glitchmix, gl)}


def mix(a: np.ndarray, b: np.ndarray, p: float, preset: dict) -> np.ndarray:
    fn = MIXES.get(preset.get("mix", "dissolve"), dissolve)
    return fn(a, b, float(min(1.0, max(0.0, p))), preset.get("params", {}))
