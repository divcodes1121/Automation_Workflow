"""Depth maps for 3D-zoom / parallax (CapCut "3D zoom"), via the ai_worker sidecar.

The model runs in .venv-chatterbox (torch + transformers live there) through a subprocess,
so the main 3.13 venv never imports torch. Depth is computed ONCE per shot (fx ctx) - the
effect is meant for stills and freeze frames.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from motion.config import ROOT

_PY = ROOT / ".venv-chatterbox" / "Scripts" / "python.exe"
_WORKER = ROOT / "ai_worker" / "depth_worker.py"


class DepthUnavailable(RuntimeError):
    pass


def _key(img_bgr: np.ndarray) -> str:
    """Content key robust to re-encoding: a 32x32 grey thumbnail quantised to 16 levels."""
    import hashlib

    g = cv2.resize(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY), (32, 32), interpolation=cv2.INTER_AREA) // 16
    return hashlib.sha1(g.tobytes() + str(img_bgr.shape).encode()).hexdigest()[:16]


def depth_map(img_bgr: np.ndarray, timeout: float = 300.0) -> np.ndarray:
    """float32 HxW, near = 1, far = 0 (smoothed so the warp does not tear at edges). Cached on
    disk by image content: a photo is estimated ONCE, however many slots reuse it."""
    from motion.config import get_settings

    cache = get_settings().cache_dir / "depth" / f"{_key(img_bgr)}.npy"
    if cache.is_file():
        return np.load(cache)
    d = _estimate(img_bgr, timeout)
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.save(cache, d)
    return d


def _estimate(img_bgr: np.ndarray, timeout: float) -> np.ndarray:
    if not _PY.is_file():
        raise DepthUnavailable(f"depth needs {_PY} (torch + transformers)")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.png", Path(tmp) / "out.npy"
        cv2.imwrite(str(src), img_bgr)
        r = subprocess.run([str(_PY), str(_WORKER), str(src), str(dst)], capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not dst.is_file():
            raise DepthUnavailable((r.stderr or r.stdout).strip().splitlines()[-1:] or "depth worker failed")
        d = np.load(dst)
    h, w = img_bgr.shape[:2]
    if d.shape != (h, w):
        d = cv2.resize(d, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(d, (0, 0), max(2.0, w / 200))


def parallax_maps(depth: np.ndarray, progress: float, zoom: float = 0.18, pan: float = 0.0,
                  lift: float = 0.04) -> tuple[np.ndarray, np.ndarray]:
    """remap() maps for a dolly-in: near pixels magnify more than far ones (2.5D). Sampling
    depth at the output pixel is the classic cheap approximation; the smoothed depth keeps
    it free of tears for moves this small."""
    h, w = depth.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    s = 1.0 + progress * zoom * (0.35 + 0.65 * depth)       # far still drifts a little
    cx, cy = w / 2, h * (0.5 - progress * lift)
    mx = cx + (xx - cx) / s - progress * pan * w * depth
    my = cy + (yy - cy) / s
    return mx, my
