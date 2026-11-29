"""Render a labelled contact sheet of every effect preset and every transition.

    python -m motion.main gallery [--clip match.mp4] [-o motion/cache/gallery]

Uses two real frames from a match so each preset is judged on actual gameplay.
Also times every preset at full resolution (so a slow one is caught before a render).
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

from motion import fxlib, mixlib
from motion.config import MotionSettings, get_settings
from motion.library import load


def _frame(clip: Path, t: float, s: MotionSettings, w: int = 1080) -> np.ndarray:
    raw = subprocess.run([s.ffmpeg, "-v", "error", "-ss", str(t), "-i", str(clip), "-frames:v", "1",
                          "-vf", f"scale={w}:-2", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         capture_output=True).stdout
    h = len(raw) // (w * 3)
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).copy()


def _sheet(tiles: list[tuple[str, np.ndarray]], cols: int, tw: int = 150) -> np.ndarray:
    th = int(tiles[0][1].shape[0] * tw / tiles[0][1].shape[1])
    cells = []
    for name, im in tiles:
        c = cv2.resize(im, (tw, th), interpolation=cv2.INTER_AREA)
        cv2.rectangle(c, (0, th - 22), (tw, th), (0, 0, 0), -1)
        cv2.putText(c, name[:22], (3, th - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 255, 0), 1, cv2.LINE_AA)
        cells.append(c)
    while len(cells) % cols:
        cells.append(np.zeros_like(cells[0]))
    return np.vstack([np.hstack(cells[i:i + cols]) for i in range(0, len(cells), cols)])


def build(clip: Path, out_dir: Path, settings: MotionSettings | None = None) -> dict:
    s = settings or get_settings()
    out_dir.mkdir(parents=True, exist_ok=True)
    a = _frame(clip, 60, s)
    b = _frame(clip, 140, s)
    presets = load("effects")["presets"]
    fx_tiles, slow = [], []
    for name, pre in presets.items():
        if "__" in name:  # intensity tiers look like their base: show base presets only
            continue
        t0 = time.perf_counter()
        img = fxlib.EFFECTS[pre["fx"]](a.copy(), 1.0 * pre.get("intensity", 1.0), 0.4, pre.get("params", {}), {})
        ms = (time.perf_counter() - t0) * 1000
        if ms > 120:
            slow.append((name, round(ms)))
        fx_tiles.append((name, img))
    mixes = load("transitions")["mix"]
    mix_tiles = []
    for i, m in enumerate(mixes):
        t0 = time.perf_counter()
        img = mixlib.mix(a, b, 0.5, m)
        ms = (time.perf_counter() - t0) * 1000
        label = f"{m['mix']}:{','.join(str(v) for v in m['params'].values())}"[:22]
        if ms > 120:
            slow.append((label, round(ms)))
        mix_tiles.append((label, img))
    p1 = out_dir / "effects_gallery.jpg"
    p2 = out_dir / "transitions_gallery.jpg"
    cv2.imwrite(str(p1), _sheet(fx_tiles, 15), [cv2.IMWRITE_JPEG_QUALITY, 85])
    cv2.imwrite(str(p2), _sheet(mix_tiles, 15), [cv2.IMWRITE_JPEG_QUALITY, 85])
    report = {"effects": len(fx_tiles), "transitions_mix": len(mix_tiles),
              "transitions_half": len(load("transitions")["variants"]), "slow_over_120ms": slow,
              "effects_gallery": str(p1), "transitions_gallery": str(p2)}
    (out_dir / "gallery.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
