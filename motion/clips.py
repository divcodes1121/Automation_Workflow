"""Renderer bridge: motion clips made by ANY engine, composited by the Python compositor.

A clip is a short transparent animation (a kinetic title, a Lottie sticker, a Remotion
lower third, a Blender card spin) rendered to an RGBA PNG sequence at the edit's fps and
laid over the gameplay by the `clip` overlay kind. The EDL only stores the clip's SPEC;
frames are rendered on first use and cached by content, so re-renders are free and the
edit stays data.

Spec (``Overlay("clip", start, end, {"clip": spec, "x": .5, "y": .2, ...})``)::

    {"engine": "html", "page": "hook_kinetic", "props": {...}, "size": [1080, 640]}
    {"engine": "command", "cmd": ["npx", "remotion", "render", ..., "{out}"], "cwd": "...",
     "props": {...}, "size": [w, h]}

engine "html"     a seekable page (GSAP / motion-kit / HyperFrames-style ``window.__timelines``,
                  CSS keyframes, or ``window.__seek``), screenshotted frame by frame in headless
                  Chrome/Edge by ``bridge/render_html.mjs`` (Node + puppeteer-core). ``page`` is a
                  clip name under library/clips/ or library/user/clips/ (``<name>/index.html``),
                  or a path to an .html file.
engine "command"  anything with a CLI (Remotion, Blender, Manim, a Lottie renderer...). The
                  command must leave a PNG sequence or ONE alpha video (.mov qtrle/prores 4444,
                  .webm vp9) in ``{out}``. Placeholders: {out} {fps} {width} {height}
                  {duration} {frames} {props_json} {props_file}.

The page/command gets ``props`` plus the overlay's ``word_times`` (spoken-word onsets from
the voice-over, set by the director's voice sync), so clips stay locked to the narrator.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from motion.config import ROOT, MotionSettings

BRIDGE = Path(__file__).resolve().parent / "bridge"
_CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


class ClipError(RuntimeError):
    pass


def clip_dirs(settings: MotionSettings) -> list[Path]:
    lib = Path(__file__).resolve().parent / "library"
    return [lib / "user" / "clips", lib / "clips"]  # user clips shadow built-ins


def list_clips(settings: MotionSettings) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for d in reversed(clip_dirs(settings)):
        if d.is_dir():
            for p in sorted(d.glob("*/index.html")):
                out[p.parent.name] = p
    return out


def resolve_page(page: str, settings: MotionSettings) -> Path:
    for d in clip_dirs(settings):
        p = d / page / "index.html"
        if p.is_file():
            return p
    p = Path(page)
    if not p.is_absolute():
        p = ROOT / p
    if p.is_file():
        return p
    raise ClipError(f"clip page not found: {page!r} (looked in library/clips, library/user/clips)")


def _chrome() -> str:
    env = os.environ.get("CHROME_PATH")
    if env and Path(env).is_file():
        return env
    for c in _CHROME_CANDIDATES:
        if Path(c).is_file():
            return c
    raise ClipError("no Chrome or Edge found; set CHROME_PATH in .env")


def _node() -> str:
    node = shutil.which("node")
    if not node:
        raise ClipError("Node.js is not on PATH (needed for html clips)")
    if not (BRIDGE / "node_modules" / "puppeteer-core").is_dir():
        raise ClipError("bridge dependencies missing: run `npm install` in motion/bridge")
    return node


def _tree_digest(root: Path) -> str:
    """Hash every file next to the page (scripts, fonts, json) - editing any re-renders."""
    h = hashlib.sha1()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def _props(params: dict) -> dict:
    props = dict(params.get("clip", {}).get("props", {}))
    if params.get("word_times") is not None:
        props["word_times"] = params["word_times"]
    return props


def clip_size(params: dict, width: int, height: int) -> tuple[int, int]:
    w, h = params.get("clip", {}).get("size") or (width, height)
    return int(w), int(h)


def key(params: dict, width: int, height: int, fps: int, duration: float,
        settings: MotionSettings) -> str:
    spec = params["clip"]
    w, h = clip_size(params, width, height)
    parts = {"spec": {k: v for k, v in spec.items() if k != "props"}, "props": _props(params),
             "w": w, "h": h, "fps": fps, "dur": round(duration, 3), "v": 1}
    if spec.get("engine", "html") == "html":
        page = resolve_page(spec["page"], settings)
        parts["tree"] = _tree_digest(page.parent)
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def ensure(params: dict, width: int, height: int, fps: int, duration: float,
           settings: MotionSettings, log=print) -> Path:
    """Render the clip once (cached by content); returns the directory of RGBA PNG frames."""
    k = key(params, width, height, fps, duration, settings)
    out = settings.cache_dir / "clips" / k
    if (out / "done.json").is_file():
        return out
    spec = params["clip"]
    w, h = clip_size(params, width, height)
    props = _props(params)
    engine = spec.get("engine", "html")
    tmp = out.with_name(k + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    label = spec.get("page") or spec.get("name") or engine
    log(f"clip {label}: rendering {w}x{h} {duration:.2f}s @ {fps}fps ({engine})")
    if engine == "html":
        _render_html(spec, props, tmp, w, h, fps, duration, settings)
    elif engine == "command":
        _render_command(spec, props, tmp, w, h, fps, duration, settings)
    else:
        raise ClipError(f"unknown clip engine {engine!r} (html | command)")
    n = len(list(tmp.glob("*.png")))
    if n == 0:
        raise ClipError(f"clip {label}: the engine produced no frames")
    (tmp / "done.json").write_text(json.dumps({"frames": n, "fps": fps, "size": [w, h],
                                               "spec": spec}, indent=1), encoding="utf-8")
    shutil.rmtree(out, ignore_errors=True)
    for attempt in range(20):  # OneDrive/AV briefly lock a fresh folder: retry, then copy
        try:
            tmp.rename(out)
            break
        except PermissionError:
            time.sleep(0.25 * (attempt + 1))
    else:
        shutil.copytree(tmp, out, dirs_exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def _render_html(spec, props, out: Path, w, h, fps, duration, settings) -> None:
    page = resolve_page(spec["page"], settings)
    job = {"page": str(page), "out_dir": str(out), "width": w, "height": h, "fps": fps,
           "duration": duration, "props": props, "chrome": _chrome()}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(job, f)
        job_path = f.name
    try:
        r = subprocess.run([_node(), str(BRIDGE / "render_html.mjs"), job_path],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        os.unlink(job_path)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout).strip().splitlines()[-6:]
        raise ClipError(f"html clip {spec['page']!r} failed:\n  " + "\n  ".join(tail))


def _render_command(spec, props, out: Path, w, h, fps, duration, settings) -> None:
    frames = max(1, round(duration * fps))
    props_file = out / "props.json"
    props_file.write_text(json.dumps(props), encoding="utf-8")
    subs = {"out": str(out), "fps": str(fps), "width": str(w), "height": str(h),
            "duration": f"{duration:.3f}", "frames": str(frames), "props_json": json.dumps(props),
            "props_file": str(props_file)}
    cmd = [str(a).format(**subs) for a in spec["cmd"]]
    cwd = spec.get("cwd")
    r = subprocess.run(cmd, cwd=str(ROOT / cwd) if cwd else None, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", shell=os.name == "nt" and
                       cmd[0] in ("npx", "npm"))
    props_file.unlink(missing_ok=True)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout).strip().splitlines()[-6:]
        raise ClipError(f"command clip failed ({cmd[0]}):\n  " + "\n  ".join(tail))
    if not list(out.glob("*.png")):
        vids = [p for p in out.iterdir() if p.suffix.lower() in (".mov", ".webm", ".mkv", ".mp4")]
        if len(vids) != 1:
            raise ClipError("command clip must leave a PNG sequence or exactly one alpha video in {out}")
        _explode(vids[0], out, w, h, fps, settings)
        vids[0].unlink()
    pngs = sorted(out.glob("*.png"))  # normalise names to 00000.png ...
    for i, p in enumerate(pngs):
        p.rename(out / f"_{i:05d}.png")
    for p in sorted(out.glob("_*.png")):
        p.rename(out / p.name[1:])


def _explode(video: Path, out: Path, w, h, fps, settings) -> None:
    """Alpha video -> RGBA PNGs (VP9 alpha needs the libvpx decoder, not the native one)."""
    pre = ["-c:v", "libvpx-vp9"] if video.suffix.lower() == ".webm" else []
    cmd = [str(settings.ffmpeg), "-v", "error", "-y", *pre, "-i", str(video),
           "-vf", f"fps={fps},scale={w}:{h}:flags=lanczos,format=rgba", str(out / "%05d.png")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ClipError(f"could not decode {video.name}: {r.stderr.strip()[-300:]}")


class ClipFrames:
    """Random access to a rendered clip's BGRA frames, a few kept in memory."""

    def __init__(self, folder: Path, keep: int = 4) -> None:
        self.files = sorted(folder.glob("*.png"))
        meta = json.loads((folder / "done.json").read_text(encoding="utf-8"))
        self.fps = meta["fps"]
        self._lru: OrderedDict[int, np.ndarray] = OrderedDict()
        self._keep = keep

    def __len__(self) -> int:
        return len(self.files)

    def at(self, t: float) -> np.ndarray | None:
        if not self.files:
            return None
        i = min(len(self.files) - 1, max(0, int(t * self.fps + 1e-6)))
        if i not in self._lru:
            img = cv2.imread(str(self.files[i]), cv2.IMREAD_UNCHANGED)
            if img is not None and img.ndim == 3 and img.shape[2] == 3:
                img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
            self._lru[i] = img
            if len(self._lru) > self._keep:
                self._lru.popitem(last=False)
        return self._lru[i]
