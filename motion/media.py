"""FFmpeg-backed media I/O: probe, frame readers, audio decode, encoder pipe."""

from __future__ import annotations

import json
import bisect
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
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
    color_space: str = ""     # ffprobe color_space, e.g. "bt709" (YouTube re-encodes)


def probe(path: Path, settings: MotionSettings) -> VideoInfo:
    out = subprocess.run(
        [settings.ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if out.returncode != 0:
        raise MediaError(f"ffprobe failed on {path}: {out.stderr.strip()}")
    data = json.loads(out.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise MediaError(f"no video stream in {path}")
    num, den = (video.get("avg_frame_rate") or "60/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 60.0
    # Phone clips are often stored landscape with a rotation flag. FFmpeg
    # auto-rotates on decode, so report the size the decoder actually emits.
    rot = (video.get("tags") or {}).get("rotate")
    for side in video.get("side_data_list") or []:
        if "rotation" in side:
            rot = side["rotation"]
    w, h = int(video["width"]), int(video["height"])
    if rot is not None and round(abs(float(rot))) % 180 == 90:
        w, h = h, w
    return VideoInfo(
        path=path,
        width=w,
        height=h,
        fps=fps,
        duration=float(data["format"]["duration"]),
        has_audio=any(s["codec_type"] == "audio" for s in data["streams"]),
        color_space=str(video.get("color_space") or ""),
    )


class FrameReader:
    """Forward-only reader of a source range at a fixed sampling rate.

    ``frame_at(t)`` returns the sampled frame nearest to source time ``t``;
    times must be non-decreasing (a freeze simply asks for the same t again).
    """

    def __init__(self, info: VideoInfo, start: float, end: float, fps: float,
                 settings: MotionSettings, width: int | None = None, gray: bool = False,
                 select: list[int] | None = None, vf_extra: str | None = None,
                 vf_pre: str | None = None) -> None:
        """``select``: the only frame indices (on this reader's grid, from ``start``) that will
        be asked for. FFmpeg still decodes everything (VP9 decodes ~400 fps here) but drops the
        rest BEFORE the colour conversion and the pipe - a 14x fast-forward then moves 1 frame
        through the pipe per output frame instead of 14 (9 MB each at 1178x2560)."""
        self.start = max(0.0, start)
        self.end = min(info.duration, max(end, self.start + 1.0 / fps))
        self.fps = fps
        self.w = width or info.width
        self.h = int(round(info.height * self.w / info.width / 2) * 2)
        self.channels = 1 if gray else 3
        # Colour frames travel as YUV 4:2:0 (half the bytes of BGR) and are converted here by
        # OpenCV: the Windows pipe tops out near 230 MB/s, so 9 MB BGR frames capped decoding at
        # ~25 fps; YUV + cv2 reaches ~48 fps. BT.709 sources are remapped to the BT.601 matrix
        # cv2 uses (colormatrix, in YUV) - mean 1.1 / p99 3 levels from FFmpeg's own BGR.
        self._yuv = not gray and self.w % 2 == 0 and self.h % 2 == 0
        self._size = self.w * self.h * 3 // 2 if self._yuv else self.w * self.h * self.channels
        # vf_pre runs on the SOURCE frames before resampling (vidstab transforms are per source frame)
        vf = (f"{vf_pre}," if vf_pre else "") + f"fps={fps}" + (f",{vf_extra}" if vf_extra else "")  # e.g. a lut3d grade
        self._sel: list[int] | None = None
        # passthrough ALWAYS: the fps filter already sets the rate; the default (cfr) output
        # duplicated the first frame once -t became an input option (every frame 1 late).
        sync = ["-fps_mode", "passthrough"]
        if select:
            ranges = _select_ranges(sorted(set(select)))
            self._sel = [i for a, b in ranges for i in range(a, b + 1)]  # exactly what FFmpeg sends
            vf += f",select='{_select_expr(ranges)}'"
        if self.w != info.width:
            vf += f",scale={self.w}:{self.h}:flags=area"
        if self._yuv and info.color_space == "bt709":
            vf += ",colormatrix=bt709:bt601"
        pix = "gray" if gray else ("yuv420p" if self._yuv else "bgr24")
        self._proc = subprocess.Popen(
            # -t BEFORE -i limits what is DECODED: as an output option it never triggers once
            # `select` drops the frames after the shot, so FFmpeg decoded the rest of the match
            # (~35 s) before flushing the last frame. -flush_packets 1: each frame goes out whole.
            [settings.ffmpeg, "-v", "error", "-ss", f"{self.start:.4f}",
             "-t", f"{self.end - self.start + 0.5:.4f}", "-i", str(info.path),
             "-vf", vf, "-an", *sync, "-flush_packets", "1",
             "-pix_fmt", pix, "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=self._size * 2,
        )
        self._index = -1
        self._frame: np.ndarray | None = None

    def _read(self) -> bool:
        buf = self._proc.stdout.read(self._size)
        if len(buf) < self._size:
            return False
        self._prev = self._frame  # every read allocates a new array: no copy needed
        if self._yuv:
            self._frame = cv2.cvtColor(np.frombuffer(buf, np.uint8).reshape(self.h * 3 // 2, self.w),
                                       cv2.COLOR_YUV2BGR_I420)
        else:
            shape = (self.h, self.w) if self.channels == 1 else (self.h, self.w, 3)
            self._frame = np.frombuffer(buf, np.uint8).reshape(shape)
        self._index += 1
        return True

    def frame_at(self, t: float) -> np.ndarray:
        want = max(0, int(round((t - self.start) * self.fps)))
        if self._sel is not None:  # position in the selected stream of the frame at/before `want`
            want = max(0, bisect.bisect_right(self._sel, want) - 1)
        while self._index < want:
            if not self._read():
                break  # past the end: hold the last frame
        if self._frame is None:
            if not self._read():
                raise MediaError(f"could not decode frame at {t:.2f}s")
        return self._frame

    def frame_blend(self, t: float) -> np.ndarray:
        """The frame AT time t, blended from its two neighbours by the fractional position.
        Nearest-frame sampling at non-integer speeds (1.1x, 1.18x...) steps 2-3-2-2-3 source
        frames per output frame - visible judder (measured: cadence jitter 0.07 -> 0.40 on the
        smoothest clip). On a 60 fps (flow-interpolated) source the neighbours are 1/60 s apart,
        so the blend is even motion, not a ghost."""
        if self._sel is not None:
            return self.frame_at(t)
        pos = max(0.0, (t - self.start) * self.fps)
        i0 = int(np.floor(pos))
        w = pos - i0
        if w < 0.12 or w > 0.88:
            return self.frame_at(t)
        while self._index < i0 + 1:
            if not self._read():
                return self._frame
        if self._index != i0 + 1 or getattr(self, "_prev", None) is None:
            return self._frame
        return cv2.addWeighted(self._prev, 1.0 - w, self._frame, w, 0)

    def frames(self):
        while self._read():
            yield self.start + self._index / self.fps, self._frame

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()


def _select_ranges(idx: list[int], max_terms: int = 48) -> list[tuple[int, int]]:
    """Sorted frame indices -> at most ``max_terms`` inclusive ranges. FFmpeg's expression
    parser fails ("Cannot allocate memory") on a few hundred terms, so neighbours closer than a
    gap are merged, the gap doubling until it fits: a 3x stretch sends a few extra frames, a
    14x fast-forward keeps nearly all of its saving."""
    gap = 1
    while True:
        out = []
        for i in idx:
            if out and i - out[-1][1] <= gap:
                out[-1][1] = i
            else:
                out.append([i, i])
        if len(out) <= max_terms:
            return [(a, b) for a, b in out]
        gap *= 2


def _select_expr(ranges: list[tuple[int, int]]) -> str:
    """FFmpeg select expression for inclusive frame-index ranges."""
    return "+".join(f"eq(n,{a})" if a == b else f"between(n,{a},{b})" for a, b in ranges)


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
