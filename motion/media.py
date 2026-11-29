"""FFmpeg-backed media I/O: probe, frame readers, audio decode, encoder pipe."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from motion.config import MotionSettings


class MediaError(RuntimeError):
    pass


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    duration: float
    has_audio: bool


def probe(path: Path, settings: MotionSettings) -> VideoInfo:
    out = subprocess.run(
        [settings.ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        raise MediaError(f"ffprobe failed on {path}: {out.stderr.strip()}")
    data = json.loads(out.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise MediaError(f"no video stream in {path}")
    num, den = (video.get("avg_frame_rate") or "60/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 60.0
    return VideoInfo(
        path=path,
        width=int(video["width"]),
        height=int(video["height"]),
        fps=fps,
        duration=float(data["format"]["duration"]),
        has_audio=any(s["codec_type"] == "audio" for s in data["streams"]),
    )


class FrameReader:
    """Forward-only reader of a source range at a fixed sampling rate.

    ``frame_at(t)`` returns the sampled frame nearest to source time ``t``;
    times must be non-decreasing (a freeze simply asks for the same t again).
    """

    def __init__(self, info: VideoInfo, start: float, end: float, fps: float,
                 settings: MotionSettings, width: int | None = None, gray: bool = False) -> None:
        self.start = max(0.0, start)
        self.end = min(info.duration, max(end, self.start + 1.0 / fps))
        self.fps = fps
        self.w = width or info.width
        self.h = int(round(info.height * self.w / info.width / 2) * 2)
        self.channels = 1 if gray else 3
        self._size = self.w * self.h * self.channels
        vf = f"fps={fps}"
        if self.w != info.width:
            vf += f",scale={self.w}:{self.h}:flags=area"
        self._proc = subprocess.Popen(
            [settings.ffmpeg, "-v", "error", "-ss", f"{self.start:.4f}", "-i", str(info.path),
             "-t", f"{self.end - self.start + 0.5:.4f}", "-vf", vf, "-an",
             "-pix_fmt", "gray" if gray else "bgr24", "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=self._size * 2,
        )
        self._index = -1
        self._frame: np.ndarray | None = None

    def _read(self) -> bool:
        buf = self._proc.stdout.read(self._size)
        if len(buf) < self._size:
            return False
        shape = (self.h, self.w) if self.channels == 1 else (self.h, self.w, 3)
        self._frame = np.frombuffer(buf, np.uint8).reshape(shape)
        self._index += 1
        return True

    def frame_at(self, t: float) -> np.ndarray:
        want = max(0, int(round((t - self.start) * self.fps)))
        while self._index < want:
            if not self._read():
                break  # past the end: hold the last frame
        if self._frame is None:
            if not self._read():
                raise MediaError(f"could not decode frame at {t:.2f}s")
        return self._frame

    def frames(self):
        while self._read():
            yield self.start + self._index / self.fps, self._frame

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()


class BufferedFrames:
    """Random-access frames for a short range (rewinds play it backwards)."""

    def __init__(self, info: VideoInfo, start: float, end: float, count: int,
                 settings: MotionSettings) -> None:
        lo, hi = sorted((start, end))
        fps = max(1.0, count / max(hi - lo, 1e-3))
        reader = FrameReader(info, lo, hi, fps, settings)
        self.start, self.fps = lo, fps
        self._frames = [f.copy() for _, f in reader.frames()]
        reader.close()
        if not self._frames:
            raise MediaError(f"could not buffer {lo:.2f}-{hi:.2f}s")

    def frame_at(self, t: float) -> np.ndarray:
        i = int(round((t - self.start) * self.fps))
        return self._frames[min(max(i, 0), len(self._frames) - 1)]

    def close(self) -> None:
        self._frames.clear()


def load_audio(info: VideoInfo, settings: MotionSettings) -> np.ndarray:
    """Decode the whole audio track to float32 stereo (n, 2) at the canvas rate."""
    if not info.has_audio:
        return np.zeros((int(info.duration * settings.sample_rate), 2), np.float32)
    out = subprocess.run(
        [settings.ffmpeg, "-v", "error", "-i", str(info.path), "-vn", "-ac", "2",
         "-ar", str(settings.sample_rate), "-f", "f32le", "-"],
        capture_output=True,
    )
    if out.returncode != 0:
        raise MediaError(f"audio decode failed: {out.stderr.decode(errors='ignore')[-300:]}")
    return np.frombuffer(out.stdout, np.float32).reshape(-1, 2).copy()


def load_sound(path: Path, settings: MotionSettings) -> np.ndarray:
    out = subprocess.run(
        [settings.ffmpeg, "-v", "error", "-i", str(path), "-ac", "2",
         "-ar", str(settings.sample_rate), "-f", "f32le", "-"],
        capture_output=True,
    )
    if out.returncode != 0:
        raise MediaError(f"could not decode sound {path}")
    return np.frombuffer(out.stdout, np.float32).reshape(-1, 2).copy()


def write_wav(path: Path, audio: np.ndarray, rate: int) -> None:
    import wave

    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


class Encoder:
    """Raw BGR frames in on stdin -> graded, sharpened H.264 + AAC mp4 out."""

    def __init__(self, dest: Path, audio_wav: Path, settings: MotionSettings,
                 fps: int, width: int, height: int, crf: int | None = None,
                 preset: str | None = None) -> None:
        grade = "eq=contrast=1.05:saturation=1.16:gamma=1.02,unsharp=5:5:0.55:5:5:0.0"
        self._proc = subprocess.Popen(
            [settings.ffmpeg, "-v", "error", "-y",
             "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
             "-i", str(audio_wav),
             "-vf", grade, "-map", "0:v", "-map", "1:a",
             "-c:v", "libx264", "-preset", preset or settings.preset, "-crf", str(crf or settings.crf),
             "-pix_fmt", "yuv420p", "-profile:v", "high",
             "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart", str(dest)],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def write(self, frame: np.ndarray) -> None:
        self._proc.stdin.write(np.ascontiguousarray(frame).tobytes())

    def close(self) -> None:
        self._proc.stdin.close()
        err = self._proc.stderr.read().decode(errors="ignore")
        if self._proc.wait() != 0:
            raise MediaError(f"encode failed: {err[-500:]}")
