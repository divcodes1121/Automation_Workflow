"""Person masks for subject effects (focus pop, text behind the subject).

rembg (MIT) runs U^2-Net person segmentation on CPU through onnxruntime. Measured here:
u2net_human_seg ~0.66 s/frame, u2netp ~0.29 s/frame at 288x512 - so masks are computed at
a reduced rate (``MASK_RATE`` per second of output) and reused in between, and only where a
subject effect or a behind-the-subject overlay is active. One session per process.
"""

from __future__ import annotations

import cv2
import numpy as np

MASK_RATE = 15.0          # masks per second of output (reused between)
_W, _H = 288, 512         # inference size (portrait); masks are scaled back up and feathered

_session = {}


def _sess(model: str):
    if model not in _session:
        from rembg import new_session

        _session[model] = new_session(model)
    return _session[model]


def person_mask(frame_bgr: np.ndarray, model: str = "u2net_human_seg") -> np.ndarray:
    """float32 0..1 mask, frame-sized, softly feathered."""
    from rembg import remove

    h, w = frame_bgr.shape[:2]
    small = cv2.resize(frame_bgr, (_W, _H) if h >= w else (_H, _W), interpolation=cv2.INTER_AREA)
    m = np.asarray(remove(small, session=_sess(model), only_mask=True), np.float32) / 255.0
    m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(m, (0, 0), max(1.0, w / 540))


def cached_mask(ctx: dict, frame_bgr: np.ndarray, t: float, model: str = "u2net_human_seg") -> np.ndarray:
    """A mask reused for 1/MASK_RATE s (ctx holds the last one): the expensive part runs
    at most MASK_RATE times per second of output."""
    if ctx.get("mask") is None or abs(t - ctx.get("mask_t", -9)) >= 1.0 / MASK_RATE \
            or ctx["mask"].shape != frame_bgr.shape[:2]:
        ctx["mask"], ctx["mask_t"] = person_mask(frame_bgr, model), t
    return ctx["mask"]


def _guided(guide: np.ndarray, src: np.ndarray, r: int, eps: float) -> np.ndarray:
    """He et al.'s guided filter (box filters only): the matte takes its EDGES from the picture
    itself - hair and shoulders follow the real outline instead of a stretched, blurred blob."""
    box = lambda x: cv2.boxFilter(x, -1, (2 * r + 1, 2 * r + 1))  # noqa: E731
    mi, mp = box(guide), box(src)
    cov = box(guide * src) - mi * mp
    var = box(guide * guide) - mi * mi
    a = cov / (var + eps)
    b = mp - a * mi
    return box(a) * guide + box(b)


def person_matte(frame_bgr: np.ndarray, model: str = "u2net_human_seg") -> np.ndarray:
    """A clean cut-out for TEXT BEHIND THE SUBJECT (float32 0..1, frame-sized):

    1. the network's probability is hardened (0.35..0.65 -> 0..1): a soft map left half-visible
       ghost text wherever the model was unsure;
    2. only the person survives: connected parts under 1.5 % of the frame, or under 15 % of
       the largest one, are dropped (stray blobs - a neon sign letter read as a person);
    3. eroded 1 px at model scale (no halo of background around the person), then refined at
       half the output size with a guided filter on the frame (edges follow the real outline
       - Refine Edge / Matte Magic), and upscaled.
    Empty (all zero) when no person is left."""
    from rembg import remove

    h, w = frame_bgr.shape[:2]
    small = cv2.resize(frame_bgr, (_W, _H) if h >= w else (_H, _W), interpolation=cv2.INTER_AREA)
    p = np.asarray(remove(small, session=_sess(model), only_mask=True), np.float32) / 255.0
    hard = np.clip((p - 0.35) / 0.3, 0.0, 1.0)
    n, lab, stats, _ = cv2.connectedComponentsWithStats((hard > 0.5).astype(np.uint8), 8)
    if n <= 1:
        return np.zeros((h, w), np.float32)
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = [k + 1 for k, a in enumerate(areas) if a >= 0.015 * hard.size and a >= 0.15 * areas.max()]
    if not keep:
        return np.zeros((h, w), np.float32)
    region = np.isin(lab, keep)
    region = cv2.dilate(region.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0  # keep the soft rim near the body
    hard = cv2.erode(hard * region, np.ones((3, 3), np.uint8))
    hw, hh = w // 2, h // 2
    guide = cv2.cvtColor(cv2.resize(frame_bgr, (hw, hh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    guide = guide.astype(np.float32) / 255.0
    m = cv2.resize(hard, (hw, hh), interpolation=cv2.INTER_LINEAR)
    m = np.clip(_guided(guide, m, max(2, hw // 90), 1e-3), 0.0, 1.0)
    m = np.clip((m - 0.15) / 0.7, 0.0, 1.0)  # firm again after the filter's smoothing
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)


def cached_matte(ctx: dict, frame_bgr: np.ndarray, t: float, model: str = "u2net_human_seg") -> np.ndarray:
    """person_matte at MASK_RATE per second, reused in between - but recomputed at once when
    the picture changes (a CUT: a reused matte drew the last shot's person on the new shot), and
    eased (60/40) toward the previous matte inside a shot so the edge does not flicker."""
    thumb = cv2.resize(frame_bgr, (32, 56), interpolation=cv2.INTER_AREA).astype(np.int16)
    cut = ctx.get("thumb") is None or float(np.abs(thumb - ctx["thumb"]).mean()) > 22
    stale = ctx.get("matte") is None or abs(t - ctx.get("matte_t", -9)) >= 1.0 / MASK_RATE \
        or ctx["matte"].shape != frame_bgr.shape[:2]
    if cut or stale:
        m = person_matte(frame_bgr, model)
        if not cut and ctx.get("matte") is not None and ctx["matte"].shape == m.shape:
            m = 0.6 * m + 0.4 * ctx["matte"]
        ctx["matte"], ctx["matte_t"] = m, t
    ctx["thumb"] = thumb
    return ctx["matte"]


def composite(fg: np.ndarray, bg: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """fg where the subject is, bg elsewhere (8-bit blend via OpenCV)."""
    a = (np.clip(mask, 0, 1) * 255).astype(np.uint8)
    a3 = cv2.merge([a, a, a])
    return cv2.add(cv2.multiply(fg, a3, scale=1 / 255.0), cv2.multiply(bg, cv2.bitwise_not(a3), scale=1 / 255.0))
