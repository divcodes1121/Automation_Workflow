"""Renders an EditDecisionList: audio from the time-map, video frame by frame.

Audio and video are driven by the SAME `Piece.src_time` mapping. Audio is a
varispeed resample of the game track (so 0.4x slow-mo pitches DOWN - the
cinematic "slowed" sound - and a freeze is silence), with synth/sampled SFX
mixed on top and a soft limiter. Video is camera -> transition -> impact FX ->
overlays per frame, piped raw into FFmpeg.
"""

from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path

import numpy as np

from motion import camera as cam_mod
from motion import fxlib, mixlib, sfx, transitions
from motion.config import MotionSettings, get_settings
from motion.easing import EASINGS
from motion.media import (BufferedFrames, Encoder, FrameReader, VideoInfo, load_audio,
                          load_sound, probe, write_wav)
from motion.overlays import OverlayRenderer
from motion.timeline import EditDecisionList, Piece, Shot

logger = logging.getLogger(__name__)

_EDGE_FADE_S = 0.006


# -- audio ------------------------------------------------------------------- #

def _piece_src_times(piece: Piece, n: int, rate: int) -> np.ndarray:
    taus = np.arange(n, dtype=np.float64) / rate
    p = np.clip(taus / piece.out_dur, 0, 1) if piece.out_dur else np.ones(n)
    curve = np.vectorize(EASINGS[piece.curve], otypes=[float]) if piece.curve != "linear" else None
    k = curve(p) if curve else p
    return piece.src_start + (piece.src_end - piece.src_start) * k


def _envelope(x: np.ndarray, rate: int, hold_s: float = 0.12, smooth_s: float = 0.08) -> np.ndarray:
    """0..1 activity envelope of a (n, 2) track, for sidechain ducking."""
    from scipy.ndimage import maximum_filter1d, uniform_filter1d

    a = np.abs(x).max(axis=1)
    a = maximum_filter1d(a, max(1, int(hold_s * rate)))
    a = uniform_filter1d(a, max(1, int(smooth_s * rate)))
    return np.clip(a / 0.06, 0, 1).astype(np.float32)


def _rms(x: np.ndarray) -> float:
    m = np.abs(x).max(axis=1) > 1e-4
    return float(np.sqrt((x[m] ** 2).mean())) if m.any() else 0.0


def build_audio(edl: EditDecisionList, src_audio: np.ndarray, settings: MotionSettings) -> np.ndarray:
    """game bed (time-mapped) + music + SFX + voice; music/game duck under voice."""
    rate = settings.sample_rate
    total = int(round(edl.duration * rate))
    game = _game_bed(edl, src_audio, rate, total)
    fx = np.zeros((total, 2), np.float32)
    vo = np.zeros((total, 2), np.float32)
    vo_spans: list[tuple[int, int]] = []
    for cue in edl.sounds:
        params = dict(cue.params)
        role = params.pop("role", "sfx")
        try:
            if Path(cue.sound).suffix:
                snd = load_sound(Path(cue.sound), settings)
            else:
                snd = sfx.synth(cue.sound, rate, **params)
        except Exception as exc:  # a missing SFX must never sink a render
            logger.warning("sound %s skipped: %s", cue.sound, exc)
            continue
        start = int(round(cue.at * rate)) - _align_offset(snd, params.get("align"), rate)
        _place(vo if role == "voice" else fx, snd * cue.gain, start)
        if role == "voice":
            vo_spans.append((start, start + len(snd)))
    music = np.zeros((total, 2), np.float32)
    if edl.music.get("file"):  # a SONG (Reels): a slice of the user's track is the music bus
        song = load_sound(Path(edl.music["file"]), settings)
        a = int(round(float(edl.music.get("from", 0.0)) * rate))
        part = song[a:a + total] * float(edl.music.get("gain", 1.0))
        if edl.music.get("target_lufs") is not None:  # measured EBU R128 loudness (RMS misjudges dense mixes)
            part *= 10 ** ((float(edl.music["target_lufs"]) - _lufs(part, rate, settings)) / 20)
        elif edl.music.get("target_db") is not None:
            rms_db = 20 * np.log10(_rms(part) + 1e-9)
            part *= 10 ** ((float(edl.music["target_db"]) - rms_db) / 20)
        fin, fout = int(0.02 * rate), int(float(edl.music.get("fade_out", 0.6)) * rate)
        if len(part) > fin + fout:
            part[:fin] *= np.linspace(0, 1, fin, dtype=np.float32)[:, None]
            part[-fout:] *= np.linspace(1, 0, fout, dtype=np.float32)[:, None]
        _place(music, part, 0)
    elif edl.music:
        from motion.music import compose

        g = _rms(game) or 0.1
        segs = edl.music.get("segments")
        if segs:  # long-form: compose only where music plays (RAM stays small)
            for seg in segs:
                plan = seg["plan"]
                length = seg["end"] - seg["start"]
                if plan.get("loop"):  # a short composition tiled with crossfades (long beds, low RAM)
                    unit = compose(plan, float(plan["loop"]), rate)
                    xf = int(0.08 * rate)
                    reps = int(np.ceil(length * rate / (len(unit) - xf))) + 1
                    part = np.zeros(((len(unit) - xf) * reps + xf, 2), np.float32)
                    ramp = np.linspace(0, 1, xf, dtype=np.float32)[:, None]
                    for r in range(reps):
                        u = unit.copy()
                        if r:
                            u[:xf] *= ramp
                        u[-xf:] *= ramp[::-1]
                        a = r * (len(unit) - xf)
                        part[a:a + len(u)] += u
                    part = part[: int(length * rate)]
                elif plan.get("total"):  # a slice of one longer composition (continuous across chunks)
                    full = compose(plan, plan["total"], rate)
                    a = int(plan.get("offset", 0.0) * rate)
                    part = full[a:a + int(length * rate)]
                else:
                    part = compose(plan, length, rate)
                m = _rms(part)
                if m > 0:
                    part *= float(seg.get("level", 0.25)) * g / m
                _place(music, part, int(round(seg["start"] * rate)))
        else:
            music = compose(edl.music, edl.duration, rate)[:total]
            m = _rms(music)
            if m > 0:
                music *= float(edl.music.get("level", 0.32)) * g / m
    if np.abs(vo).max() > 0:
        duck = _envelope(vo, rate)[:, None]
        game *= 1 - 0.5 * duck
        music *= 1 - 0.7 * duck
        _ensure_intelligible(vo, game, music, vo_spans, rate)
    mix = game + music + fx + vo
    target = edl.music.get("target_lufs")
    if target is not None and len(mix) > rate:
        # Reels: the WHOLE mix to the loudness target with a TRANSPARENT limiter (the tanh curve
        # below boosts quiet material ~3 dB when the peak is just over the ceiling - measured).
        for _ in range(2):  # a second pass wins back what limiting took
            mix *= 10 ** ((float(target) - _lufs(mix, rate, settings)) / 20)
            mix = _soft_limit(mix)
    peak = float(np.max(np.abs(mix))) or 1.0
    if target is None and peak > 0.84:  # -1.5 dBFS ceiling: AAC adds inter-sample overshoot on top (measured)
        mix = np.tanh(mix * (1.4 / peak)) / np.tanh(1.4) * 0.84
    # 1 dB headroom: AAC decoding creates inter-sample overs (measured +0.1 dBFS at 0.95)
    edge = min(len(mix) // 2, int(0.012 * rate))  # click-free joins when chunks are concatenated
    if edge > 0:
        ramp = np.linspace(0, 1, edge, dtype=np.float32)[:, None]
        mix[:edge] *= ramp
        mix[-edge:] *= ramp[::-1]
    return mix.astype(np.float32)


_VOICE_OVER_BED_DB = 9.0  # commentary must clear the game+music bed by this much


def _ensure_intelligible(vo: np.ndarray, game: np.ndarray, music: np.ndarray,
                         spans: list[tuple[int, int]], rate: int) -> None:
    """Per voice line: lift the voice and dip the bed until voice/bed >= target.

    Busy moments (explosions, Overtime chaos) need more than the fixed duck; quiet
    ones need none. Split the shortfall: half as voice gain (capped +4 dB), the rest
    as extra bed attenuation, with 60ms ramps so nothing clicks.
    """
    def db(x):
        return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9)

    ramp = int(0.06 * rate)
    for i, j in spans:  # each line's OWN sample span
        i, j = max(0, i), min(len(vo), j)
        if j - i < ramp:
            continue
        short = _VOICE_OVER_BED_DB - (db(vo[i:j]) - db(game[i:j] + music[i:j]))
        if short <= 0:
            continue
        lift = min(short / 2, 4.0)
        dip = short - lift
        g_lift, g_dip = 10 ** (lift / 20), 10 ** (-dip / 20)
        vo[i:j] *= g_lift
        env = np.ones(j - i, np.float32) * g_dip
        k = min(ramp, (j - i) // 2)
        if k > 0:
            env[:k] = np.linspace(1, g_dip, k)
            env[-k:] = np.linspace(g_dip, 1, k)
        game[i:j] *= env[:, None]
        music[i:j] *= env[:, None]


def _place(track: np.ndarray, snd: np.ndarray, start: int) -> None:
    total = len(track)
    if start >= total:
        return
    if start < 0:
        snd, start = snd[-start:], 0
    end = min(total, start + len(snd))
    track[start:end] += snd[:end - start]


def _game_bed(edl: EditDecisionList, src_audio: np.ndarray, rate: int, total: int) -> np.ndarray:
    mix = np.zeros((total, 2), np.float32)
    pos = 0
    src_idx = np.arange(len(src_audio), dtype=np.float64)
    fade = int(_EDGE_FADE_S * rate)
    for shot in edl.shots:
        for piece in shot.pieces:
            n = int(round(piece.out_dur * rate))
            if n <= 0:
                continue
            n = min(n, total - pos)
            if piece.speed == 0 or piece.gain == 0:
                seg = np.zeros((n, 2), np.float32)
            else:
                st = _piece_src_times(piece, n, rate) * rate
                seg = np.stack([np.interp(st, src_idx, src_audio[:, c]) for c in (0, 1)], 1).astype(np.float32)
                seg *= piece.gain
            if n > 2 * fade:
                ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
                seg[:fade] *= ramp
                seg[-fade:] *= ramp[::-1]
            mix[pos:pos + n] += seg
            pos += n
    return mix


def _soft_limit(x: np.ndarray, ceil: float = 0.84, knee: float = 0.6) -> np.ndarray:
    """Untouched below ``knee``; above it, peaks are rounded into ``ceil`` (slope 1 at the knee)."""
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    y = x.copy()
    y[over] = np.sign(x[over]) * (knee + (ceil - knee) * np.tanh((a[over] - knee) / (ceil - knee)))
    return y


def _lufs(audio: np.ndarray, rate: int, settings: MotionSettings) -> float:
    """Integrated loudness (EBU R128) of a stereo float buffer, measured by FFmpeg."""
    import re
    import subprocess

    r = subprocess.run([settings.ffmpeg, "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(rate), "-ac", "2",
                        "-i", "-", "-af", "ebur128", "-f", "null", "-"], input=audio.astype(np.float32).tobytes(),
                       capture_output=True)
    m = re.findall(rb"I:\s+(-?[0-9.]+) LUFS", r.stderr)
    return float(m[-1]) if m else -14.0


def _align_offset(snd: np.ndarray, align: str | None, rate: int) -> int:
    """Samples to start a sound EARLY so its transient ('attack': first sample above 3% of the
    peak, i.e. -30 dB) or its loudest 10 ms ('peak') lands on the cue time. Hit on the frame."""
    if not align or not len(snd):
        return 0
    mono = np.abs(snd).max(axis=1) if snd.ndim == 2 else np.abs(snd)
    top = float(mono.max())
    if top <= 0:
        return 0
    if align == "attack":
        return int(np.argmax(mono >= 0.03 * top))
    win = max(1, rate // 100)
    env = np.convolve(mono, np.ones(win, np.float32) / win, mode="same")
    return int(np.argmax(env))


# -- video ------------------------------------------------------------------- #

class _ShotSource:
    """Frame access for one shot (streaming forward, buffered for rewinds)."""

    def __init__(self, shot: Shot, info: VideoInfo, settings: MotionSettings,
                 out_fps: float | None = None) -> None:
        self.shot, self.info, self.s = shot, info, settings
        self.out_fps = out_fps  # known when the whole shot is rendered frame by frame
        self._fwd: FrameReader | None = None
        self._last = -1.0
        self._buffers: dict[int, BufferedFrames] = {}

    def frame(self, piece_idx: int, src_t: float) -> np.ndarray:
        piece = self.shot.pieces[piece_idx]
        if piece.src_end < piece.src_start:
            if piece_idx not in self._buffers:
                count = max(8, int(piece.out_dur * 30))
                self._buffers[piece_idx] = BufferedFrames(self.info, piece.src_start, piece.src_end, count, self.s)
            return self._buffers[piece_idx].frame_at(src_t)
        if self._fwd is None or src_t < self._last - 1.0 / self.info.fps:
            if self._fwd:
                self._fwd.close()
            _, hi = self.shot.src_span
            self._fwd = FrameReader(self.info, src_t, hi + 0.2, self.info.fps, self.s,
                                    select=self._needed(src_t))
        self._last = src_t
        if abs(piece.speed - round(piece.speed)) > 0.02 or 0 < piece.speed < 0.98:
            return self._fwd.frame_blend(src_t)  # non-integer speed: even motion, no 2-3-2 judder
        return self._fwd.frame_at(src_t)

    def _needed(self, start: float) -> list[int] | None:
        """Every source frame (on the reader grid from ``start``) this shot will ask for, if
        it has a fast-forward - so the decoder can drop the rest before the pipe."""
        if not self.out_fps or not any(p.speed > 2.5 for p in self.shot.pieces):
            return None
        n = int(round(self.shot.duration * self.out_fps))
        out = []
        for k in range(n):
            pi, local = self.shot.locate(k / self.out_fps)
            piece = self.shot.pieces[pi]
            if piece.src_end < piece.src_start:
                continue  # rewinds come from their own buffer
            st = piece.src_time(local)
            if st >= start - 0.5 / self.info.fps:
                out.append(max(0, int(round((st - start) * self.info.fps))))
        return out or None

    def close(self) -> None:
        if self._fwd:
            self._fwd.close()
        for b in self._buffers.values():
            b.close()


class Compositor:
    def __init__(self, settings: MotionSettings | None = None) -> None:
        self.s = settings or get_settings()

    def _tracks(self, edl: EditDecisionList, info: VideoInfo) -> list:
        tracks = []
        for shot in edl.shots:
            if shot.follow > 0:
                lo, hi = shot.src_span
                tracks.append(cam_mod.track_action(info, lo - 0.6, hi + 0.6, self.s))
            else:
                tracks.append(None)
        return tracks

    def compose(self, shot: Shot, idx: int, tau: float, frame_src: np.ndarray, src_t: float,
                cam: cam_mod.Camera, track, global_t: float) -> np.ndarray:
        zoom = cam_mod.zoom_at(shot.zoom, tau)
        dur = shot.duration
        ti, to = shot.trans_in, shot.trans_out
        if ti.kind != "cut" and tau < ti.dur:
            zoom *= transitions.zoom_push(ti.kind, tau / ti.dur, outgoing=False)
        if to.kind != "cut" and tau > dur - to.dur:
            zoom *= transitions.zoom_push(to.kind, (tau - (dur - to.dur)) / to.dur, outgoing=True)
        cx, cy = cam.base_cx, cam.base_cy
        if track is not None and shot.follow > 0:
            ax, ay = track.at(src_t)
            # follow strength grows with zoom: a wide shot barely moves
            f = shot.follow * min(1.0, max(0.0, (zoom - 1.0) / 0.5))
            cx, cy = cx + (ax - cx) * f, cy + (ay - cy) * f
        dx, dy, roll = cam_mod.shake_offset(tau, shot.shakes, seed=idx + 3)
        if shot.shakes:
            zoom = max(zoom, 1.0 + 0.0)  # reflect border covers the jitter at 1.0
        angle = (cam_mod.zoom_at(shot.tilt, tau) if shot.tilt else 0.0) + roll
        cx, cy = cam.clamp_center(cx, cy, zoom)
        m = cam.matrix(cx, cy, zoom, angle, dx, dy)
        out = cam.render(frame_src, m)
        presets = self._presets()
        if shot.fx:  # moment effects (impact, slow-mo, pause, rewind, replay ...)
            out = fxlib.apply(out, shot.fx, tau, self._fxctx.setdefault(idx, {}), presets)
        if self._look:  # the video's colour identity, on every frame
            out = fxlib.apply(out, [self._look], 0.5, {}, presets)
        if ti.kind not in ("cut", "mix") and tau < ti.dur:
            out = transitions.apply_half(out, ti.kind, tau / ti.dur, False, ti.direction, idx * 31)
        if to.kind not in ("cut", "mix") and tau > dur - to.dur:
            out = transitions.apply_half(out, to.kind, (tau - (dur - to.dur)) / to.dur, True,
                                         to.direction, idx * 31 + 7)
        ab = sum(transitions.ease_pulse(tau, t0, 0.03, 0.18) for t0 in shot.aberration)
        if ab > 0.02:
            out = transitions.aberration(out, min(ab, 1.0) * 1.6)
        return out

    _fxctx: dict = {}
    _look: dict | None = None
    _preset_cache: dict | None = None

    def _presets(self) -> dict:
        if self._preset_cache is None:
            from motion.library import load

            self._preset_cache = load("effects")["presets"]
        return self._preset_cache

    def _setup(self, edl: EditDecisionList) -> None:
        self._fxctx = {}
        lk = edl.look or {}
        self._look = ({"preset": lk["preset"], "start": 0.0, "end": 1.0, "intensity": lk.get("intensity", 0.5),
                       "attack": 0.0, "release": 0.0} if lk.get("preset") else None)

    def _compose_at(self, edl, idx, tau, info, cam, tracks, g) -> np.ndarray:
        """Camera+fx frame of shot `idx` at local `tau` (used to peek across a mix transition)."""
        shot = edl.shots[idx]
        tau = min(max(0.0, tau), max(0.0, shot.duration - 1e-3))
        pi, local = shot.locate(tau)
        st = shot.pieces[pi].src_time(local)
        src = _ShotSource(shot, info, self.s)
        try:
            return self.compose(shot, idx, tau, src.frame(pi, st), st, cam, tracks[idx], g + tau)
        finally:
            src.close()

    @staticmethod
    def _mix_out(out, shot, tau, peek):
        to = shot.trans_out
        p = 0.5 * (tau - (shot.duration - to.dur)) / to.dur
        return mixlib.mix(out, peek, p, to.params)

    @staticmethod
    def _mix_in(out, shot, tau, prev_last):
        ti = shot.trans_in
        return mixlib.mix(prev_last, out, 0.5 + 0.5 * tau / ti.dur, ti.params)

    def _camera_and_canvas(self, edl: EditDecisionList, info: VideoInfo):
        """Camera sized to the gameplay panel; background canvas if the layout has one."""
        import cv2

        lay = edl.layout or {}
        if not lay.get("panel"):
            return cam_mod.Camera(info, self.s, edl.width, edl.height, lay.get("center_y")), None
        x, y, w, h = lay["panel"]
        bg = cv2.imread(str(lay["background"])) if lay.get("background") else None
        if bg is None:
            bg = np.zeros((edl.height, edl.width, 3), np.uint8)
        return cam_mod.Camera(info, self.s, w, h, lay.get("center_y")), bg

    @staticmethod
    def _place_on_canvas(panel: np.ndarray, canvas, edl: EditDecisionList) -> np.ndarray:
        if canvas is None:
            return panel
        x, y, w, h = edl.layout["panel"]
        out = canvas.copy()
        out[y:y + h, x:x + w] = panel
        return out

    def render(self, edl: EditDecisionList, video: Path, dest: Path, *, draft: bool = False,
               progress=None, on_fraction=None) -> dict:
        """`progress(i, n)` after each shot; `on_fraction(0..1)` about every second of output."""
        t0 = time.perf_counter()
        info = probe(video, self.s)
        fps = 30 if draft else edl.fps
        cam, canvas = self._camera_and_canvas(edl, info)
        overlays = OverlayRenderer(self.s, edl.width, edl.height)
        overlays.prepare(edl.overlays, fps)
        tracks = self._tracks(edl, info)
        self._setup(edl)
        audio = build_audio(edl, load_audio(info, self.s), self.s)
        dest.parent.mkdir(parents=True, exist_ok=True)
        total = edl.duration
        frames = 0
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:  # AV may hold mix.wav
            wav = Path(tmp) / "mix.wav"
            write_wav(wav, audio, self.s.sample_rate)
            del audio  # the mix is on disk now: free ~100 MB per long-form chunk before the frame loop
            import gc

            gc.collect()
            enc = Encoder(dest, wav, self.s, fps, edl.width, edl.height,
                          crf=23 if draft else edl.encode.get("crf"),
                          preset="ultrafast" if draft else edl.encode.get("preset"))
            g = 0.0
            prev_last = None
            for idx, shot in enumerate(edl.shots):
                src = _ShotSource(shot, info, self.s, out_fps=fps)
                n = int(round(shot.duration * fps))
                peek = None
                ti, to = shot.trans_in, shot.trans_out
                mix_out = to.kind == "mix" and idx + 1 < len(edl.shots) and to.dur > 0
                for k in range(n):
                    tau = k / fps
                    pi, local = shot.locate(tau)
                    st = shot.pieces[pi].src_time(local)
                    out = self.compose(shot, idx, tau, src.frame(pi, st), st, cam, tracks[idx], g + tau)
                    if k == n - 1:
                        last = out
                    if ti.kind == "mix" and prev_last is not None and tau < ti.dur:
                        out = self._mix_in(out, shot, tau, prev_last)
                    if mix_out and tau > shot.duration - to.dur:
                        if peek is None:  # the incoming shot's first frame, rendered once
                            peek = self._compose_at(edl, idx + 1, 0.0, info, cam, tracks, g + n / fps)
                        out = self._mix_out(out, shot, tau, peek)
                    out = self._place_on_canvas(out, canvas, edl)
                    overlays.draw(out, edl.overlays, g + tau, total, src_t=st)
                    enc.write(out)
                    frames += 1
                    if on_fraction and frames % fps == 0:
                        on_fraction(min(1.0, frames / max(1.0, total * fps)))
                src.close()
                prev_last = last if n else prev_last
                g += n / fps
                if progress:
                    progress(idx + 1, len(edl.shots))
            enc.close()
        elapsed = time.perf_counter() - t0
        return {"output": str(dest), "frames": frames, "duration": round(total, 2),
                "elapsed": round(elapsed, 1), "fps": fps}

    def stills(self, edl: EditDecisionList, video: Path, times: list[float], out_dir: Path) -> list[Path]:
        """Render single frames at global times (fast visual checks)."""
        import cv2

        info = probe(video, self.s)
        cam, canvas = self._camera_and_canvas(edl, info)
        overlays = OverlayRenderer(self.s, edl.width, edl.height)
        overlays.prepare(edl.overlays, edl.fps)
        starts = edl.shot_starts()
        self._setup(edl)
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for t in times:
            idx = max(i for i, s0 in enumerate(starts) if s0 <= t)
            shot = edl.shots[idx]
            tau = min(t - starts[idx], shot.duration - 1e-3)
            pi, local = shot.locate(tau)
            st = shot.pieces[pi].src_time(local)
            src = _ShotSource(shot, info, self.s)
            frame = src.frame(pi, st)
            track = None
            if shot.follow > 0:
                lo, hi = shot.src_span
                track = cam_mod.track_action(info, lo - 0.6, hi + 0.6, self.s)
            out = self.compose(shot, idx, tau, frame, st, cam, track, t)
            src.close()
            if shot.trans_in.kind == "mix" and idx > 0 and tau < shot.trans_in.dur:
                prev = edl.shots[idx - 1]
                tr = [None] * len(edl.shots)
                prev_last = self._compose_at(edl, idx - 1, prev.duration - 1e-3, info, cam, tr, starts[idx - 1])
                out = self._mix_in(out, shot, tau, prev_last)
            if (shot.trans_out.kind == "mix" and idx + 1 < len(edl.shots)
                    and tau > shot.duration - shot.trans_out.dur):
                tr = [None] * len(edl.shots)
                peek = self._compose_at(edl, idx + 1, 0.0, info, cam, tr, starts[idx + 1])
                out = self._mix_out(out, shot, tau, peek)
            out = self._place_on_canvas(out, canvas, edl)
            overlays.draw(out, edl.overlays, t, edl.duration, src_t=st)
            p = out_dir / f"still_{t:06.2f}.jpg"
            cv2.imwrite(str(p), out, [cv2.IMWRITE_JPEG_QUALITY, 88])
            paths.append(p)
        return paths
