"""Reels: any clips + a song -> a beat-cut 9:16 edit (CapCut / VN style).

    clips --prep--> one 1080x1920 source (reframed on faces or motion, one frame rate)
    song  --beats-> beat / downbeat grid, energy per beat, the drop
    director: cuts ON the beat (denser where the song is louder), each clip's most dynamic
              moment aligned to its beat, VELOCITY (slow-mo on the hit, accelerating into
              the next cut) or BEATCUT, zoom punch + shake on downbeats, flash + RGB split
              on the drop, theme transitions on bar lines, the theme's look and hook.
    -> the normal EDL -> the normal compositor (every effect, transition, clip, LUT).

Everything is data in the EDL, so `motion.main stills/render` work on a reel exactly as on
a Short. Nothing here knows about Clash Royale.
"""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from motion import graphics as gfx
from motion.config import ROOT, MotionSettings, get_settings
from motion.timeline import EditDecisionList, Overlay, Piece, Shot, SoundCue, Transition

OUT_W, OUT_H = 1080, 1920
# gl-transitions that pass through a solid/blank frame mid-way read as a glitch at reel speed
_GL_SKIP = {"CircleCrop", "DreamyZoom", "Rectangle", "RectangleCrop", "SimpleFlip", "circle", "fadecolor",
            "fadegrayscale"}
_YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
              "face_detection_yunet_2023mar.onnx")


# --------------------------------------------------------------------------- #
# 1. Prep: every clip reframed to 9:16 and joined into ONE source
# --------------------------------------------------------------------------- #

@dataclass
class ClipSpan:
    path: str
    start: float          # where this clip starts in the prepped source
    duration: float
    faces: bool           # reframed on faces (else on motion / centre)
    still: bool = False   # a photo (gets the 3D zoom)


_IMAGES = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


@dataclass
class Prep:
    source: str
    fps: int
    spans: list[ClipSpan] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.spans)


def _yunet(settings: MotionSettings):
    path = settings.cache_dir / "models" / "face_detection_yunet_2023mar.onnx"
    if not path.is_file():
        import urllib.request

        path.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(_YUNET_URL, path)  # MIT, OpenCV model zoo, 230 KB
    try:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)  # dnn backend chatter
    except AttributeError:
        pass
    return cv2.FaceDetectorYN.create(str(path), "", (320, 320), 0.7, 0.3, 50)


def _smooth(x: np.ndarray, alpha: float = 0.12) -> np.ndarray:
    from motion.camera import _zero_phase_ema

    return _zero_phase_ema(x.astype(np.float64), alpha)


def _reframe_track(info, settings: MotionSettings, det) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """(times, cx, cy) in source pixels of the point to keep in frame: the largest face,
    else the centroid of motion, else the centre. Sampled at 5 fps, gaps held, smoothed
    with a zero-phase filter so the virtual camera glides."""
    from motion.media import FrameReader

    w = 480
    r = FrameReader(info, 0.0, info.duration, 5.0, settings, width=w)
    k = info.width / r.w
    times, xs, ys, kinds = [], [], [], []
    prev = None
    for t, f in r.frames():
        det.setInputSize((f.shape[1], f.shape[0]))
        _, faces = det.detect(f)
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if faces is not None:  # a real face in a clip is big; cartoon/background heads are not
            faces = [d for d in faces if d[2] >= 0.06 * f.shape[1]]
        if faces is not None and len(faces):
            x, y, fw, fh = max(faces, key=lambda d: d[2] * d[3])[:4]
            times.append(t), xs.append((x + fw / 2) * k), ys.append((y + fh / 2) * k), kinds.append(1)
        elif prev is not None:
            d = np.abs(g - prev)
            d[d < 12] = 0
            s = float(d.sum())
            if s / d.size > 0.4:
                yy, xx = np.mgrid[0:d.shape[0], 0:d.shape[1]]
                times.append(t), xs.append(float((d * xx).sum() / s) * k), ys.append(float((d * yy).sum() / s) * k)
                kinds.append(0)
        prev = g
    r.close()
    faces_seen = sum(kinds) >= max(2, len(kinds) // 4)
    if faces_seen:  # once faces lead, motion samples would yank the frame off the person
        keep = [i for i, kd in enumerate(kinds) if kd == 1]
        times, xs, ys = [times[i] for i in keep], [xs[i] for i in keep], [ys[i] for i in keep]
    if not times:
        return np.array([0.0, info.duration]), np.full(2, info.width / 2), np.full(2, info.height / 2), False
    return np.array(times), _smooth(np.array(xs)), _smooth(np.array(ys)), faces_seen


def _cover_matrix(info, cx: float, cy: float, face: bool) -> np.ndarray:
    """Scale to COVER 1080x1920 and translate so (cx, cy) sits where the eye expects it
    (a face at 40 % height, action at the centre), clamped inside the source."""
    s = max(OUT_W / info.width, OUT_H / info.height)
    x0 = min(max(cx * s - OUT_W / 2, 0.0), info.width * s - OUT_W)
    y0 = min(max(cy * s - OUT_H * (0.40 if face else 0.5), 0.0), info.height * s - OUT_H)
    return np.array([[s, 0, -x0], [0, s, -y0]], np.float32)


def _blur_fit(frame: np.ndarray) -> np.ndarray:
    """The whole frame at native sharpness, centred on a blurred, darkened fill of itself -
    the pro answer for a LANDSCAPE clip in a vertical edit when cropping would upscale it 3x."""
    h, w = frame.shape[:2]
    s = OUT_W / w
    fg = cv2.resize(frame, (OUT_W, int(round(h * s))), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    sc = max(OUT_W / w, OUT_H / h)
    small = cv2.resize(frame, (max(1, int(w * sc / 8)), max(1, int(h * sc / 8))), interpolation=cv2.INTER_AREA)
    bg = cv2.resize(cv2.GaussianBlur(small, (0, 0), 6), (int(w * sc), int(h * sc)), interpolation=cv2.INTER_LINEAR)
    y0, x0 = (bg.shape[0] - OUT_H) // 2, (bg.shape[1] - OUT_W) // 2
    out = cv2.convertScaleAbs(bg[y0:y0 + OUT_H, x0:x0 + OUT_W], alpha=0.55)
    top = (OUT_H - fg.shape[0]) // 2
    out[top:top + fg.shape[0]] = fg
    return out


def _stabilizer(clip: Path, s: MotionSettings, log=print) -> str | None:
    """Gimbal-like smoothing of a handheld clip (vid.stab, two passes; the motion analysis is
    cached per clip). Returns the FFmpeg filter that applies it, or None if vid.stab fails.
    smoothing=18 (~0.6 s at 30 fps) keeps intended pans and walking but removes the hand
    wobble; optzoom=1 picks ONE fixed zoom that hides the moving borders (no breathing)."""
    import subprocess

    st = clip.stat()
    key = hashlib.sha1(f"stab-v1|{clip.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:14]
    trf = s.cache_dir / "reels" / f"stab_{key}.trf"
    trf.parent.mkdir(parents=True, exist_ok=True)
    def esc(p: Path) -> str:  # a quoted filter-option path: C\:/... (the drive colon escaped once)
        return "'" + p.as_posix().replace(":", "\\:") + "'"

    if not trf.is_file():
        log(f"reel prep: measuring camera shake in {clip.name}")
        tmp = trf.with_suffix(".tmp")
        r = subprocess.run([s.ffmpeg, "-v", "error", "-y", "-i", str(clip), "-vf",
                            f"vidstabdetect=shakiness=6:accuracy=15:result={esc(tmp)}",
                            "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not tmp.is_file():
            log(f"reel prep: stabilization skipped for {clip.name}: {r.stderr.strip()[:200]}")
            return None
        tmp.replace(trf)
    vf = f"vidstabtransform=input={esc(trf)}:smoothing=18:optzoom=1:interpol=bicubic"
    # Keep it only where it MEASURABLY helps: on our 11 test clips vid.stab halved the wobble of
    # some but lost track on others (night exterior 0.23 -> 10.5 px jitter, a whip-pan clip 0.5 -> 2.9).
    verdict = trf.with_suffix(".json")
    if not verdict.is_file():
        from motion.media import probe

        info = probe(clip, s)
        raw, stab = _jitter(info, s, None), _jitter(info, s, vf)
        verdict.write_text(json.dumps({"raw": raw, "stab": stab, "use": stab < 0.8 * raw and stab < 1.0}),
                           encoding="utf-8")
    v = json.loads(verdict.read_text(encoding="utf-8"))
    log(f"reel prep: {clip.name}: shake {v['raw']:.2f} -> {v['stab']:.2f} px "
        f"({'stabilized' if v['use'] else 'kept as shot'})")
    return vf if v["use"] else None


def _jitter(info, s: MotionSettings, vf_pre: str | None) -> float:
    """Mean high-frequency camera wobble (px per frame at 180 px wide): the frame-to-frame
    translation minus its 0.3 s moving average - hand shake, not intended pans or walking."""
    from motion.media import FrameReader

    r = FrameReader(info, 0.0, info.duration, 30, s, width=180, gray=True, vf_pre=vf_pre)
    fr = [f.astype(np.float32) for _, f in r.frames()]
    r.close()
    if len(fr) < 12:
        return 0.0
    d = np.array([cv2.phaseCorrelate(a, b)[0] for a, b in zip(fr, fr[1:])])
    hp = d - np.array([np.convolve(d[:, k], np.ones(9) / 9, mode="same") for k in range(2)]).T
    return round(float(np.abs(hp[5:-5]).mean()), 3)


def _wb_luts(infos, s: MotionSettings, log=print) -> list:
    """Shot matching: every clip's colour cast moved HALF-way to the group's typical white
    (gray-world on mid-tones, per-channel gains capped at +-8 %), so the cuts stop jumping
    between a warm lobby, a green office and blue daylight. Exposure is never touched: a night
    shot stays a night shot ("keep the lighting normal")."""
    from motion.media import FrameReader

    means = []
    for info in infos:
        r = FrameReader(info, 0.0, info.duration, 2.0, s, width=160)
        px = []
        for _t, f in r.frames():
            g = f.mean(axis=2)
            m = (g > 40) & (g < 215)
            if m.any():
                px.append(f[m].astype(np.float32))
        r.close()
        means.append(np.concatenate(px).mean(0) if px else None)
    ok = [m for m in means if m is not None]
    if len(ok) < 2:
        return [None] * len(infos)
    target = np.median(np.array([m / m.mean() for m in ok]), axis=0)  # typical cast, brightness-free
    luts = []
    x = np.arange(256, dtype=np.float32)
    for info, m in zip(infos, means):
        if m is None:
            luts.append(None)
            continue
        gain = np.clip((target / (m / m.mean())) ** 0.5, 0.92, 1.08)
        gain = gain / gain.mean() * 1.0  # cast only: overall brightness unchanged
        lut = np.stack([np.clip(x * g, 0, 255) for g in gain], 1).astype(np.uint8)[None]
        luts.append(lut)
        log(f"reel prep: {Path(info.path).name}: colour cast B/G/R x{gain[0]:.3f}/{gain[1]:.3f}/{gain[2]:.3f}")
    return luts


_DIS = None


def _midframe(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The frame halfway between a and b by optical flow (DIS, half resolution), both frames
    warped to the middle and blended - for slow motion that glides instead of stuttering."""
    global _DIS
    if _DIS is None:
        _DIS = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    h, w = a.shape[:2]
    ga = cv2.cvtColor(cv2.resize(a, (w // 2, h // 2), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(cv2.resize(b, (w // 2, h // 2), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    f = cv2.resize(_DIS.calc(ga, gb, None), (w, h)) * 2.0  # a(x) ~ b(x + f)
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    ma = cv2.remap(a, gx - 0.5 * f[..., 0], gy - 0.5 * f[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mb = cv2.remap(b, gx + 0.5 * f[..., 0], gy + 0.5 * f[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.addWeighted(ma, 0.5, mb, 0.5, 0)


def prep_clips(clips: list[Path], settings: MotionSettings | None = None, fps: int = 60,
               log=print, lut: Path | None = None, fit: str = "cover", stabilize: bool = False,
               harmonize: bool = False, smooth: bool = False) -> Prep:
    """``fit``: cover (crop to fill, following faces/action) | blur (whole frame on a blurred
    fill) | auto (blur for landscape clips a crop would upscale more than 2.2x, else cover)."""
    """Reframe every clip to 1080x1920 at ``fps`` and join them into one source (cached by
    content: same clips + same settings = no work)."""
    from motion.media import Encoder, FrameReader, load_audio, probe, write_wav

    s = settings or get_settings()
    h = hashlib.sha1(f"reel-prep-v6|{fps}|{fit}|{'stab' if stabilize else ''}|{'wb' if harmonize else ''}|"
                     f"{'x2' if smooth else ''}".encode())
    for c in clips:
        st = Path(c).stat()
        h.update(f"{Path(c).resolve()}|{st.st_size}|{st.st_mtime_ns}".encode())
    if lut:
        h.update(Path(lut).read_bytes())
    key = h.hexdigest()[:14]
    out_dir = s.cache_dir / "reels" / key
    manifest = out_dir / "prep.json"
    if manifest.is_file():
        d = json.loads(manifest.read_text(encoding="utf-8"))
        return Prep(d["source"], d["fps"], [ClipSpan(**x) for x in d["spans"]])
    out_dir.mkdir(parents=True, exist_ok=True)
    import subprocess

    stills = set()
    as_video = []
    for k, c in enumerate(clips):  # a photo becomes a 2.5 s still clip (then reframed like video)
        if Path(c).suffix.lower() in _IMAGES:
            v = out_dir / f"still_{k}.mp4"
            subprocess.run([s.ffmpeg, "-v", "error", "-y", "-loop", "1", "-i", str(c), "-t", "2.5", "-r", str(fps),
                            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-crf", "12",
                            "-pix_fmt", "yuv420p", str(v)], check=True)
            stills.add(k)
            as_video.append(v)
        else:
            as_video.append(Path(c))
    infos = [probe(Path(c), s) for c in as_video]
    wb = _wb_luts(infos, s, log) if harmonize else [None] * len(infos)
    det = _yunet(s)
    tracks = []
    for c, info in zip(clips, infos):
        log(f"reel prep: tracking {Path(c).name} ({info.width}x{info.height}, {info.duration:.1f}s)")
        tracks.append(_reframe_track(info, s, det))
    audio = []
    for info in infos:  # each clip's own sound, padded to its length (silent clips stay silent)
        n = int(round(info.duration * s.sample_rate))
        a = load_audio(info, s) if info.has_audio else np.zeros((0, 2), np.float32)
        audio.append(np.vstack([a[:n], np.zeros((max(0, n - len(a)), 2), np.float32)]))
    wav = out_dir / "audio.wav"
    write_wav(wav, np.vstack(audio) if audio else np.zeros((1, 2), np.float32), s.sample_rate)
    src = out_dir / "source.mp4"
    out_fps = fps * 2 if smooth else fps  # smooth: an optical-flow frame between every two
    enc = Encoder(src, wav, s, out_fps, OUT_W, OUT_H, crf=14, preset="veryfast")
    spans, t0 = [], 0.0
    for idx, (c, info, (tt, xs, ys, face)) in enumerate(zip(clips, infos, tracks)):
        n = int(math.floor(info.duration * fps))
        from motion.luts import ffmpeg_filter

        pre = _stabilizer(Path(as_video[idx]), s, log) if stabilize and idx not in stills else None
        r = FrameReader(info, 0.0, info.duration, fps, s, vf_extra=ffmpeg_filter(lut) if lut else None, vf_pre=pre)
        crop_up = max(OUT_W / info.width, OUT_H / info.height)
        blur = fit == "blur" or (fit == "auto" and info.width > info.height and crop_up > 2.2)
        def place(fr: np.ndarray, t: float) -> np.ndarray:
            if blur:
                return _blur_fit(fr)
            m = _cover_matrix(info, float(np.interp(t, tt, xs)), float(np.interp(t, tt, ys)), face)
            # upscales (phone/WhatsApp clips are often 576 px wide) use bicubic: visibly crisper
            return cv2.warpAffine(fr, m, (OUT_W, OUT_H), flags=cv2.INTER_AREA
                                  if m[0, 0] < 1 else cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT101)

        prev = None
        for k in range(n):
            t = k / fps
            cur = r.frame_at(t)
            if wb[idx] is not None:
                cur = cv2.LUT(cur, wb[idx])
            if smooth and prev is not None:
                enc.write(place(_midframe(prev, cur), t - 0.5 / fps))
            enc.write(place(cur, t))
            prev = cur.copy() if smooth else None
        if smooth and prev is not None:
            enc.write(place(prev, (n - 0.5) / fps))
        r.close()
        spans.append(ClipSpan(str(c), round(t0, 4), round(n / fps, 4), face, idx in stills))
        t0 += n / fps
        log(f"reel prep: {Path(c).name} -> {n} frames "
            f"({'blurred fill' if blur else ('faces' if face else 'motion') + ' reframe'}"
            f"{', stabilized' if pre else ''})")
    enc.close()
    prep = Prep(str(src), out_fps, spans)
    manifest.write_text(json.dumps({"source": prep.source, "fps": out_fps,
                                    "spans": [asdict(x) for x in spans]}, indent=1), encoding="utf-8")
    return prep


# --------------------------------------------------------------------------- #
# 2. The song: beats, downbeats, energy, the drop
# --------------------------------------------------------------------------- #

@dataclass
class Song:
    path: str
    duration: float
    bpm: float
    beats: np.ndarray        # seconds
    downbeat_phase: int      # beats[phase::4] are the downbeats
    energy: np.ndarray       # 0..1 loudness at each beat
    drop: float | None       # seconds: the biggest rise in loudness


def song_audio(path: Path, settings: MotionSettings | None = None) -> Path:
    """A file librosa can read: a video (e.g. the reference edit, to reuse its own song) or an
    .m4a/.aac is decoded once by FFmpeg to a cached WAV."""
    import subprocess

    path = Path(path)
    if path.suffix.lower() in (".wav", ".mp3", ".flac", ".ogg"):
        return path
    s = settings or get_settings()
    key = hashlib.sha1(f"{path.resolve()}|{path.stat().st_mtime}|{path.stat().st_size}".encode()).hexdigest()[:14]
    out = s.cache_dir / "reels" / f"song_{key}.wav"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([s.ffmpeg, "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "2", "-ar", "44100",
                        str(out)], check=True)
    return out


def analyze_song(path: Path) -> Song:
    import librosa

    path = song_audio(path)
    y, sr = librosa.load(str(path), sr=22050, mono=True)
    hop = 512
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    tempo, frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=hop)
    beats = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
    bpm = float(np.atleast_1d(tempo)[0])
    # downbeats: the bar phase whose beats carry the most KICK (low-band onsets)
    low = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, fmax=180, n_mels=32)
    lf = np.clip(frames, 0, len(low) - 1)
    phase = int(np.argmax([low[lf[p::4]].mean() if len(lf[p::4]) else 0 for p in range(4)]))
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    e = rms[np.clip(frames, 0, len(rms) - 1)]
    e = (e - e.min()) / (np.ptp(e) or 1.0)
    drop = None
    if len(beats) > 16:  # loudness over the next 2 bars minus the previous 2 bars
        sm = np.convolve(e, np.ones(8) / 8, mode="same")
        rise = np.array([sm[min(len(sm) - 1, i + 4)] - sm[max(0, i - 4)] for i in range(len(sm))])
        i = int(np.argmax(rise))
        if rise[i] > 0.15:
            down = beats[phase::4]
            drop = float(down[np.argmin(np.abs(down - beats[i]))])
    return Song(str(path), float(len(y) / sr), bpm, beats, phase, e, drop)


# --------------------------------------------------------------------------- #
# 3. The director
# --------------------------------------------------------------------------- #

def _source_energy(prep: Prep, settings: MotionSettings):
    """Motion energy over the whole prepped source (full frame, no arena mask)."""
    from motion.camera import track_action
    from motion.media import probe

    s = MotionSettings(**{**settings.__dict__, "arena_top": 0.0, "arena_bottom": 1.0, "base_center_y": 0.5})
    info = probe(Path(prep.source), s)
    return info, track_action(info, 0.0, info.duration, s)


def _scenes(prep: Prep) -> list[tuple[float, float]]:
    """Scene ranges in the prepped source: every clip, split at its hard cuts."""
    from scenedetect import ContentDetector, detect

    cuts = {round(sp.start, 3) for sp in prep.spans} | {round(prep.duration, 3)}
    try:
        for a, _b in detect(prep.source, ContentDetector(threshold=30.0, min_scene_len=12)):
            cuts.add(round(a.get_seconds(), 3))
    except Exception:  # scene detection is a refinement; clip boundaries already cut
        pass
    pts = sorted(cuts)
    return [(a, b) for a, b in zip(pts, pts[1:]) if b - a > 0.35]


def _windows(scenes, track, need: float) -> list[dict]:
    """Candidate source windows: per scene, its motion peaks (a long scene gives several)."""
    out = []
    for a, b in scenes:
        m = (track.times >= a) & (track.times <= b)
        ts, en = track.times[m], track.energy[m]
        if len(ts) == 0:
            out.append({"a": a, "b": b, "peak": a + min(0.3, (b - a) / 2), "energy": 0.0})
            continue
        n = max(1, int((b - a) // max(need, 1.5)))
        for k in range(n):
            lo, hi = a + (b - a) * k / n, a + (b - a) * (k + 1) / n
            mm = (ts >= lo) & (ts <= hi)
            if not mm.any():
                continue
            i = int(np.argmax(np.where(mm, en, -1)))
            out.append({"a": a, "b": b, "peak": float(ts[i]), "energy": float(en[i])})
    return out


def direct_reel(prep: Prep, song: Song, *, style: str = "velocity", length: float = 20.0,
                template: dict | None = None, title: str | None = None, subtitle: str | None = None,
                keep_audio: float = 0.0, fps: int = 30, settings: MotionSettings | None = None) -> EditDecisionList:
    from motion.director import Director
    from motion.library import Picker

    s = settings or get_settings()
    info, track = _source_energy(prep, s)
    seed_text = f"reel|{Path(song.path).stem}|{prep.source}|{style}|{template['id'] if template else ''}"
    pick = Picker(seed_text, s.assets, template=template)
    rng = np.random.default_rng(zlib.crc32(seed_text.encode()))

    # -- the song window: whole bars, the drop about a third of the way in
    down = song.beats[song.downbeat_phase::4]
    L = min(length, song.duration - 0.3)
    want = (song.drop - 0.33 * L) if song.drop else 0.0
    starts = [d for d in down if d + L <= song.duration] or [0.0]
    t_song = float(min(starts, key=lambda d: abs(d - want)))
    bar = 4 * 60.0 / song.bpm
    L = max(bar, round(L / bar) * bar)
    beats = [float(b - t_song) for b in song.beats if t_song - 1e-3 <= b < t_song + L - 0.05]
    is_down = {round(float(d - t_song), 3) for d in down}
    eidx = {round(float(b - t_song), 3): float(e) for b, e in zip(song.beats, song.energy)}
    drop_local = (song.drop - t_song) if song.drop and t_song <= song.drop < t_song + L else None

    # -- cut points: on beats; every beat when loud, every 2 when mid, every bar when quiet
    cuts = [0.0]
    for i, b in enumerate(beats[1:], 1):
        e = eidx.get(round(b + t_song, 3), 0.5)
        step = 1 if e > 0.66 else 2 if e > 0.33 else 4
        if style == "velocity":
            step = max(step, 2)  # velocity needs room for slow-then-fast
        if (i % step == 0) and b - cuts[-1] > 0.24:
            cuts.append(b)
    cuts.append(L)
    shots_t = [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a > 0.2]

    # -- assign clips: the loudest beats get the most dynamic moments, no repeats while fresh
    scenes = _scenes(prep)
    pool = sorted(_windows(scenes, track, 2.2 * bar / 2), key=lambda w: -w["energy"])
    # chronological, like an editor: the best unused moment for this beat, but every reuse of a
    # clip costs, and the same clip twice in a row is avoided (a high-motion POV clip would
    # otherwise win every slot - seen on raw skate footage)
    def clip_of(w):
        return max((k for k, sp in enumerate(prep.spans) if sp.start - 2e-3 <= w["a"]), default=-1)

    emax = max((w["energy"] for w in pool), default=1.0) or 1.0
    uses: dict[int, int] = {}
    chosen: dict[int, dict] = {}
    used: set[int] = set()
    prev = None
    for i, (a0, _b0) in enumerate(shots_t):
        loud = eidx.get(round(a0 + t_song, 3), 0.5)
        free = [j for j in range(len(pool)) if j not in used] or list(range(len(pool)))

        def score(j):
            c = clip_of(pool[j])
            return (pool[j]["energy"] / emax) * (0.6 + 0.4 * loud) - 0.35 * uses.get(c, 0)                 - (1.0 if c == prev and len(prep.spans) > 1 else 0.0)
        j = max(free, key=score)
        used.add(j)
        chosen[i] = pool[j]
        prev = clip_of(pool[j])
        uses[prev] = uses.get(prev, 0) + 1

    edl = EditDecisionList(source=prep.source, width=OUT_W, height=OUT_H, fps=fps, shots=[],
                           title=title or "", layout={"center_y": 0.5})
    people = any(sp.faces for sp in prep.spans)  # subject effects only make sense on people
    from motion import gltrans

    gl_names = [n for n in gltrans.catalog() if n not in _GL_SKIP] if gltrans.available() else []
    rng.shuffle(gl_names)
    gl_i = 0
    look = pick.effect("look")
    if look:
        edl.look = {"preset": look, "intensity": 0.45}
    gain = keep_audio
    t = 0.0
    for i, (a, b) in enumerate(shots_t):
        D = b - a
        w = chosen[i]
        downbeat = round(a, 3) in is_down or i == 0
        on_drop = drop_local is not None and abs(a - drop_local) < 1e-3
        p = w["peak"]
        if style == "velocity" and D >= 0.5:
            slow_out, slow_speed = 0.38 * D, 0.32
            fast_out, fast_speed = D - slow_out, 2.8
            s0 = max(w["a"], min(p - 0.04, w["b"] - slow_out * slow_speed - fast_out * fast_speed * 0.55))
            s1 = s0 + slow_out * slow_speed
            s2 = min(w["b"], s1 + fast_out * fast_speed)
            pieces = [Piece(s0, s1, slow_out, gain=gain), Piece(s1, max(s2, s1 + 0.05), fast_out, curve="in_cubic",
                                                                gain=gain)]
        else:
            s0 = max(w["a"], min(p - 0.08, w["b"] - D))
            pieces = [Piece(s0, min(w["b"], s0 + D) if w["b"] - s0 >= D else s0 + D, D, gain=gain)]
        shot = Shot(pieces=pieces, label=f"beat{i}{'+drop' if on_drop else ''}")
        punch = 1.22 if on_drop else 1.14 if downbeat else 1.06
        shot.zoom = [(0.0, punch), (min(0.3, D * 0.4), 1.04), (D, 1.0 + 0.04 * rng.random())]
        if prep.spans and prep.spans[max(clip_of(w), 0)].still:
            # a photo: one steady frame (the depth map is computed on it) + the 3D zoom
            shot.pieces = [Piece(w["a"] + 0.2, w["a"] + 0.2, D, gain=0.0)]
            shot.zoom = [(0.0, 1.0)]
            Director._fx(shot, pick, "still3d", 0.0, D, 1.0, attack=0.0, release=0.0)
        if downbeat:
            shot.shakes = [(0.0, 0.8 if on_drop else 0.35)]
        if on_drop:
            shot.aberration = [0.0]
            Director._fx(shot, pick, "impact", 0.0, min(D, 0.35), 1.0)
            if people:  # the drop isolates the person (glow / mono / dim / blur background)
                Director._fx(shot, pick, "subject", 0.0, D, 1.0, attack=0.04, release=0.12)
        if style == "velocity" and len(pieces) == 2:
            Director._fx(shot, pick, "slowmo", 0.0, pieces[0].out_dur, 0.5)
            Director._fx(shot, pick, "speed", pieces[0].out_dur, D, 0.45)
        if i > 0 and downbeat and round(a / bar) % 2 == 0:  # transitions on every other bar line
            if gl_names and (round(a / bar) // 2) % 2 == 1:  # alternate: a gl-transition (GPU) ...
                name = gl_names[gl_i % len(gl_names)]
                gl_i += 1
                tr = {"kind": "mix", "dur": 0.2, "direction": "", "sfx": "whoosh",
                      "params": {"mix": "gl", "params": {"name": name}}}
            else:  # ... and the theme's own transition family
                tr = pick.transition("hard")
            edl.shots[-1].trans_out = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
            shot.trans_in = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
            Director._sfx(edl, pick, tr["sfx"], t - tr["dur"], 0.3, hit=t)
        if on_drop:
            Director._sfx(edl, pick, "impact", t, 0.5)
        edl.shots.append(shot)
        t += D

    # -- title hook (the theme's clip, or the classic text)
    if title:
        d = Director(s)
        d._clips = (template or {}).get("clips") or {"hook": "hook_kinetic"}
        top = Overlay("text", 0.05, min(L, 2 * bar), {"text": title.upper(), "max_lines": 1, "size": 128, "y": 0.2,
                                                       "anim": "slam", "angle": -4, "max_width": 1000,
                                                       "color": pick.color(0), "style": pick.font()})
        bot = Overlay("text", 0.45, min(L, 2 * bar), {"text": (subtitle or "").upper() or " ", "size": 92,
                                                       "y": 0.29, "anim": "words", "angle": -4, "max_width": 980,
                                                       "color": pick.color(1), "style": pick.font()})
        ovs, _sync = d._hook_layer(top, bot) if subtitle else ([top], None)
        if people:  # CapCut's signature title: the words sit BEHIND the person
            for ov in ovs:
                ov.params["behind"] = True
        edl.overlays += ovs
    edl.music = {"file": song.path, "from": round(t_song, 4), "target_lufs": -14.0, "fade_out": min(0.8, bar / 2)}
    edl.notes.append(f"reel: {len(edl.shots)} cuts on the beat, {song.bpm:.1f} bpm, song {t_song:.2f}-"
                     f"{t_song + L:.2f}s{f', drop at {drop_local:.2f}s' if drop_local is not None else ''}, "
                     f"style {style}, {len(prep.spans)} clips")
    return edl
