"""Original procedural underscore - composed per edit, 100% synthesised.

Nothing here is sampled or derived from a recording: every sound is built from
oscillators and filtered noise, and the notes come from a small chord grammar
seeded per video. So the music is original by construction and carries no
copyright claim risk (no Content ID match is possible against audio that has
never existed before).

Arrangement follows the EDIT, not a loop:
  level 0 dropout | 1 intro (dark pad + sub) | 2 build (hats, pluck, kick on 1)
  level 3 groove (half-time trap: kick/clap/hats/bass/arp) | 4 intense (+16th hats,
  open hats, brighter) | 5 tail (sustained resolve chord)
plus a tape-stop over the rewind. BPM is solved so the music's restart and the
climax hit both land on bar lines.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import signal

# minor-key progressions as scale-degree chords (semitones from the tonic, voiced)
_PROGRESSIONS = [
    [(0, 3, 7), (-4, 0, 3), (3, 7, 10), (-2, 2, 5)],    # i  VI  III VII
    [(0, 3, 7), (-2, 2, 5), (-4, 0, 3), (-5, -2, 2)],   # i  VII VI  v
    [(0, 3, 7), (5, 8, 12), (-4, 0, 3), (-2, 2, 5)],    # i  iv  VI  VII
]
_TONICS = [57, 53, 50, 52, 55]  # A3, F3, D3, E3, G3 (MIDI)


def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def solve_bpm(anchor: float, restart: float | None, lo: float = 132, hi: float = 150) -> float:
    """BPM in [lo, hi] that puts ``restart`` closest to a bar line counted back from ``anchor``."""
    if restart is None or restart >= anchor:
        return 140.0
    best, err = 140.0, 1e9
    for bpm in np.arange(lo, hi + 0.01, 0.25):
        bar = 240.0 / bpm
        k = (anchor - restart) / bar
        e = abs(k - round(k)) * bar
        if e < err - 1e-4:
            best, err = float(bpm), e
    return best


class _Synth:
    def __init__(self, rate: int, n: int, seed: int) -> None:
        self.rate, self.n = rate, n
        self.rng = np.random.default_rng(seed)

    def t(self, dur: float) -> np.ndarray:
        return np.arange(int(dur * self.rate), dtype=np.float32) / self.rate

    def place(self, track: np.ndarray, sample: np.ndarray, at: float, gain: float = 1.0) -> None:
        i = int(round(at * self.rate))
        if i >= self.n or i + len(sample) <= 0:
            return
        s = sample
        if i < 0:
            s, i = s[-i:], 0
        j = min(self.n, i + len(s))
        track[i:j] += s[:j - i] * gain

    # -- instruments ----------------------------------------------------------- #
    def kick(self) -> np.ndarray:
        t = self.t(0.45)
        f = 46 + 120 * np.exp(-t * 30)
        body = np.sin(2 * np.pi * np.cumsum(f) / self.rate) * np.exp(-t * 7.5)
        click = self.rng.standard_normal(len(t)) * np.exp(-t * 300) * 0.25
        return np.tanh(1.6 * (body + click)).astype(np.float32)

    def clap(self) -> np.ndarray:
        t = self.t(0.35)
        sos = signal.butter(2, [900, 3800], "bandpass", fs=self.rate, output="sos")
        noise = signal.sosfilt(sos, self.rng.standard_normal(len(t))).astype(np.float32)
        env = np.exp(-t * 18)
        for off in (0.0, 0.011, 0.022):  # three micro-hits = hand clap
            env = env + 0.6 * np.exp(-np.maximum(t - off, 0) * 140) * (t >= off)
        tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 40) * 0.3
        return (noise / (np.abs(noise).max() + 1e-6) * env * 0.7 + tone).astype(np.float32)

    def hat(self, open_: bool = False) -> np.ndarray:
        t = self.t(0.35 if open_ else 0.07)
        sos = signal.butter(4, 7200, "highpass", fs=self.rate, output="sos")
        noise = signal.sosfilt(sos, self.rng.standard_normal(len(t))).astype(np.float32)
        return (noise * np.exp(-t * (10 if open_ else 70)) * 0.5).astype(np.float32)

    def pluck(self, midi: float, dur: float = 0.45) -> np.ndarray:
        t = self.t(dur)
        f = _hz(midi)
        y = np.zeros_like(t)
        for k in range(1, 12):
            if f * k > self.rate / 2.5:
                break
            y += (1 / k) * np.sin(2 * np.pi * f * k * t) * np.exp(-t * (4 + 2.2 * k))
        return (y * np.minimum(1, t * 400)).astype(np.float32)

    def saw_chord(self, notes: list[float], dur: float) -> np.ndarray:
        t = self.t(dur)
        y = np.zeros_like(t)
        for m in notes:
            for cents in (-9, 0, 8):
                f = _hz(m) * 2 ** (cents / 1200)
                ph = self.rng.random()
                y += 2 * ((f * t + ph) % 1.0) - 1
        y /= len(notes) * 3
        fade = int(0.04 * self.rate)
        y[:fade] *= np.linspace(0, 1, fade)
        y[-fade:] *= np.linspace(1, 0, fade)
        return y.astype(np.float32)

    def bass(self, midi: float, dur: float) -> np.ndarray:
        t = self.t(dur)
        f = _hz(midi)
        y = np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t)
        env = np.minimum(1, t * 200) * np.minimum(1, (dur - t) * 30)
        return np.tanh(1.3 * y * env).astype(np.float32)


def _reverb(rate: int, x: np.ndarray, seconds: float = 1.6, seed: int = 9) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * rate)
    t = np.arange(n) / rate
    outs = []
    for c in range(2):
        ir = rng.standard_normal(n) * np.exp(-t / (seconds / 4.5))
        ir[: int(0.012 * rate)] = 0
        ir /= np.sqrt((ir ** 2).sum())
        outs.append(signal.fftconvolve(x, ir)[: len(x)])
    return np.stack(outs, 1).astype(np.float32)


def _level_env(sections: list[dict], n: int, rate: int, fn) -> np.ndarray:
    """Per-sample gain from section levels, with short crossfades."""
    env = np.zeros(n, np.float32)
    for s in sections:
        a, b = int(s["start"] * rate), int(s["end"] * rate)
        env[max(a, 0):min(b, n)] = fn(s["level"])
    k = int(0.06 * rate)
    return np.convolve(env, np.ones(k) / k, mode="same").astype(np.float32)


def compose(plan: dict, duration: float, rate: int) -> np.ndarray:
    """Render the underscore for one edit -> float32 stereo (n, 2), peak ~0.9."""
    n = int(round(duration * rate))
    seed = int(plan.get("seed", 1))
    sy = _Synth(rate, n, seed)
    bpm = float(plan.get("bpm", 140))
    beat = 60.0 / bpm
    bar = 4 * beat
    anchor = float(plan.get("anchor", 0.0))
    origin = anchor - math.ceil(anchor / bar) * bar if anchor > 0 else 0.0
    prog = _PROGRESSIONS[seed % len(_PROGRESSIONS)]
    tonic = _TONICS[(seed // 7) % len(_TONICS)]
    sections = plan.get("sections", [])

    def level_at(t: float) -> int:
        for s in sections:
            if s["start"] <= t < s["end"]:
                return int(s["level"])
        return 0

    drums = np.zeros(n, np.float32)
    kick_track = np.zeros(n, np.float32)
    hats = np.zeros(n, np.float32)
    clap_send = np.zeros(n, np.float32)
    pad = np.zeros(n, np.float32)
    bass = np.zeros(n, np.float32)
    arp = np.zeros(n, np.float32)
    kick, clap = sy.kick(), sy.clap()
    hat_c, hat_o = sy.hat(), sy.hat(True)
    kicks: list[float] = []

    nbars = int((duration - origin) / bar) + 2
    for bi in range(nbars):
        t0 = origin + bi * bar
        chord = prog[bi % len(prog)]
        notes = [tonic + c for c in chord]
        pad_chord = sy.saw_chord([m for m in notes] + [notes[0] - 12], bar + 0.05)
        sy.place(pad, pad_chord, t0)
        sy.place(bass, sy.bass(tonic + chord[0] - 24, bar * 0.5 - 0.02), t0)
        sy.place(bass, sy.bass(tonic + chord[0] - 24, bar * 0.25 - 0.02), t0 + bar * 0.625)
        for step in range(16):  # 16ths
            ts = t0 + step * beat / 4
            if ts < 0 or ts >= duration:
                continue
            lv = level_at(ts)
            if lv in (0, 5):
                continue
            swing = (beat / 4) * 0.12 if step % 2 else 0.0
            # kick: half-time trap pattern
            if (lv >= 3 and step in (0, 7, 10)) or (lv == 2 and step == 0):
                sy.place(kick_track, kick, ts)
                kicks.append(ts)
            if lv >= 3 and step == 8:
                sy.place(drums, clap, ts, 0.8)
                sy.place(clap_send, clap, ts, 0.8)
            if lv >= 2 and step % 2 == 0:
                vel = 0.55 if step % 4 == 0 else 0.35
                sy.place(hats, hat_c, ts + swing, vel)
            if lv >= 4 and step % 2 == 1:
                sy.place(hats, hat_c, ts + swing, 0.22)
            if lv >= 4 and step == 14:
                sy.place(hats, hat_o, ts, 0.3)
            if lv >= 3 and step == 15 and bi % 2 == 1:  # roll into the next bar
                for r in range(3):
                    sy.place(hats, hat_c, ts + r * beat / 12, 0.25)
            if lv >= 2 and step % 2 == 0:
                pattern = [0, 1, 2, 1, 2, 0, 1, 2]
                m = notes[pattern[(step // 2) % 8]] + 12
                sy.place(arp, sy.pluck(m), ts + swing, 0.5 if lv >= 3 else 0.35)

    # sidechain pump on pad + bass from the kicks
    pump = np.ones(n, np.float32)
    tt = np.arange(n, dtype=np.float32) / rate
    for k in kicks:
        i = int(k * rate)
        j = min(n, i + int(0.35 * rate))
        if i < n:
            seg = 1 - 0.55 * np.exp(-(tt[i:j] - k) / 0.09)
            pump[i:j] = np.minimum(pump[i:j], seg)

    # pad brightness follows the level: dark intro, open groove
    dark = signal.sosfilt(signal.butter(2, 650, "lowpass", fs=rate, output="sos"), pad)
    bright = signal.sosfilt(signal.butter(2, 2600, "lowpass", fs=rate, output="sos"), pad)
    mixk = _level_env(sections, n, rate, lambda lv: {0: 0, 1: 0, 2: 0.35, 3: 0.7, 4: 1.0, 5: 0.5}[lv])
    pad_f = (dark * (1 - mixk) + bright * mixk).astype(np.float32)

    g_pad = _level_env(sections, n, rate, lambda lv: {0: 0, 1: 0.9, 2: 0.8, 3: 0.65, 4: 0.7, 5: 0.9}[lv])
    g_bass = _level_env(sections, n, rate, lambda lv: {0: 0, 1: 0.5, 2: 0.35, 3: 0.8, 4: 0.85, 5: 0.0}[lv])
    g_arp = _level_env(sections, n, rate, lambda lv: {0: 0, 1: 0, 2: 0.7, 3: 0.8, 4: 0.9, 5: 0.0}[lv])
    g_drm = _level_env(sections, n, rate, lambda lv: {0: 0, 1: 0, 2: 1, 3: 1, 4: 1, 5: 0}[lv])

    # arp gets a 3/8-beat ping-pong delay
    d = int(beat * 0.75 * rate)
    arp_l, arp_r = arp.copy(), arp.copy()
    for k, g in ((1, 0.38), (2, 0.18), (3, 0.08)):
        tgt = arp_l if k % 2 == 0 else arp_r
        tgt[k * d:] += arp[:-k * d] * g if k * d < n else 0

    mono_dry = (pad_f * g_pad * pump * 0.55 + bass * g_bass * pump * 0.55)
    wet = _reverb(rate, pad_f * g_pad * 0.5 + clap_send * g_drm * 0.35 + arp * g_arp * 0.25, seed=seed)
    out = np.stack([mono_dry, mono_dry], 1)
    out += np.stack([arp_l, arp_r], 1) * (g_arp * 0.22)[:, None]
    hats = signal.sosfilt(signal.butter(1, 9000, "lowpass", fs=rate, output="sos"), hats)  # soften the sizzle
    out += ((kick_track * 0.85 + drums * 0.5 + hats * 0.26) * g_drm)[:, None]
    out += wet * 0.35

    # tail: a held resolve chord fading out (the result screen)
    for s in sections:
        if s["level"] == 5:
            dur = max(0.5, s["end"] - s["start"])
            chord = [tonic + c for c in prog[0]] + [tonic - 12]
            tail = sy.saw_chord(chord, dur)
            tail = signal.sosfilt(signal.butter(2, 1800, "lowpass", fs=rate, output="sos"), tail)
            tail *= np.exp(-np.arange(len(tail)) / rate / (dur * 0.6))
            i = int(s["start"] * rate)
            j = min(n, i + len(tail))
            out[i:j] += (tail[:j - i] * 0.6)[:, None]
            out[i:j] += _reverb(rate, tail[:j - i] * 0.5, seed=seed + 1) * 0.4

    # tape stop: slow the music to a halt over the rewind, then silence
    if plan.get("tapestop"):
        a, b = plan["tapestop"]
        i, j = int(a * rate), min(n, int(b * rate))
        if j > i:
            m = j - i
            speed = (1 - np.linspace(0, 1, m)) ** 1.6
            src = i + np.cumsum(speed)
            idx = np.arange(n)
            for c in range(2):
                out[i:j, c] = np.interp(src, idx, out[:, c])
            out[i:j] *= np.linspace(1, 0.2, m)[:, None]
    # silence where the plan says (after the tape stop, slow-mo dropout)
    silent = _level_env([{"start": s["start"], "end": s["end"], "level": 1} for s in sections
                         if s["level"] == 0], n, rate, lambda lv: 1.0)
    keep = 1 - np.clip(silent, 0, 1)
    if plan.get("tapestop"):  # the stop itself must stay audible
        a, b = plan["tapestop"]
        keep[int(a * rate):int(b * rate)] = 1.0
    out *= keep[:, None]

    out = np.tanh(out * 1.2) / np.tanh(1.2)
    peak = float(np.abs(out).max()) or 1.0
    return (out * (0.9 / peak)).astype(np.float32)
