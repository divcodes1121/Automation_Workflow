"""Paths and render constants for the motion package."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:  # .env holds the version-pinned FFmpeg paths on this machine
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover - dotenv is a backend dependency
    pass


@dataclass(frozen=True)
class MotionSettings:
    ffmpeg: str = os.environ.get("FFMPEG_PATH", "ffmpeg")
    ffprobe: str = os.environ.get("FFPROBE_PATH", "ffprobe")
    width: int = 1080            # Shorts canvas (9:16)
    height: int = 1920
    fps: int = 60                # the source is 60fps; keep the motion smooth
    # x264 veryfast @ crf 17 vs medium @ crf 18, measured on a rendered Short: 2x the encode
    # speed, SSIM -0.002 (0.9413 vs 0.9433), +5% size - and YouTube re-encodes every upload.
    crf: int = 17
    preset: str = "veryfast"
    sample_rate: int = 48000
    assets: Path = ROOT / "assets"
    cards_dir: Path = ROOT / "assets" / "cards"
    evolutions_dir: Path = ROOT / "assets" / "Evolutions"
    heroes_dir: Path = ROOT / "assets" / "Heroes"
    fonts_dir: Path = ROOT / "assets" / "fonts"
    sfx_dir: Path = ROOT / "assets" / "audio"
    cache_dir: Path = ROOT / "motion" / "cache"
    output_dir: Path = ROOT / "edited"
    # Fractions of SOURCE height (portrait Clash Royale replay layout, measured
    # on the 1178x2560 / 1320x2868 captures - both are the same 0.46 aspect).
    arena_top: float = 0.24
    arena_bottom: float = 0.86
    base_center_y: float = 0.53  # 9:16 window keeps clock + arena + player hand
    extra: dict = field(default_factory=dict)


def get_settings(**overrides) -> MotionSettings:
    return MotionSettings(**overrides)
