"""3D LUTs (.cube): apply any LUT to clips, and export our own looks as .cube files.

* apply: FFmpeg's ``lut3d`` filter (native, fast) on the DECODED clip, so the grade sits under
  every caption/title like a clip filter in CapCut - see ``ffmpeg_filter``.
* export: every per-pixel look in our library (grade, duotone, colormap, sepia, tint, drain,
  invert, posterize presets - all ours) baked into a 33^3 .cube that CapCut, VN, Premiere,
  DaVinci Resolve and FFmpeg can load, so a client's look matches across tools.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

PER_PIXEL = ("grade", "duotone", "colormap", "sepia", "tint", "drain", "invert", "posterize")


def ffmpeg_filter(path: Path) -> str:
    """lut3d filter string. FFmpeg's filter parser treats ':' as a separator, so a Windows
    drive letter must not appear: use a path relative to the working directory."""
    p = Path(path).resolve()
    try:
        rel = os.path.relpath(p, os.getcwd())
    except ValueError:  # other drive: escape the colon instead
        rel = str(p).replace("\\", "/").replace(":", "\\:")
    return f"lut3d=file='{rel.replace(os.sep, '/')}'"


def _grid(size: int) -> np.ndarray:
    """All size^3 lattice colours as a BGR image (R varies fastest, as .cube expects)."""
    v = np.linspace(0, 255, size)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")   # b slowest ... r fastest
    rgb = np.stack([r.ravel(), g.ravel(), b.ravel()], 1)
    return np.round(rgb[:, ::-1]).astype(np.uint8).reshape(1, -1, 3)   # BGR row


def export_cube(preset: str, dest: Path, size: int = 33) -> Path:
    """Bake one per-pixel look preset into a .cube file (full intensity of the preset)."""
    from motion import fxlib
    from motion.library import load

    pre = load("effects")["presets"][preset]
    if pre["fx"] not in PER_PIXEL:
        raise ValueError(f"{preset} is a spatial effect ({pre['fx']}), not a colour look")
    img = _grid(size)
    out = fxlib.EFFECTS[pre["fx"]](img, float(pre.get("intensity", 1.0)), 0.0, pre.get("params", {}), {})
    rgb = out.reshape(-1, 3)[:, ::-1].astype(np.float64) / 255.0
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'TITLE "{preset}"', "# exported by the CR AI Workflow motion editor", f"LUT_3D_SIZE {size}",
             "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    lines += [f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in rgb]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def looks() -> list[str]:
    """Every colour look in the library that can become a LUT."""
    from motion.library import load

    p = load("effects")["presets"]
    return [n for n, v in p.items() if v["fx"] in PER_PIXEL and not n.endswith(("__lo", "__hi"))]
