"""Procedural sound design: whooshes, risers, sub booms, pops, rewinds.

Synthesised (not sampled), so there is no licensing question and every sound
can be tuned to the edit: a whoosh's length matches its transition, a riser
lands exactly on the hit. All output is float32 stereo at the canvas rate.
"""

from __future__ import annotations

import numpy as np


def _svf_lowpass(x: np.ndarray, cutoff: np.ndarray, rate: int, q: float = 0.9) -> np.ndarray:
    """Chamberlin state-variable low/band-pass with a time-varying cutoff."""
    low = band = 0.0
    out = np.empty_like(x)
    f = 2 * np.sin(np.pi * np.clip(cutoff, 20, rate / 6) / rate)
    damp = 1 / q
    for i in range(len(x)):
        low += f[i] * band
        high = x[i] - low - damp * band
        band += f[i] * high
        out[i] = band
    return out


def _stereo(mono: np.ndarray, pan: np.ndarray | float = 0.0) -> np.ndarray:
    pan = np.broadcast_to(np.asarray(pan, np.float32), mono.shape)
    left = mono * np.sqrt((1 - pan) / 2)
    right = mono * np.sqrt((1 + pan) / 2)
    return np.stack([left, right], axis=1).astype(np.float32)


def _norm(x: np.ndarray, peak: float) -> np.ndarray:
    m = float(np.max(np.abs(x))) or 1.0
    return x * (peak / m)


def whoosh(rate: int, dur: float = 0.35, direction: str = "left", seed: int = 1) -> np.ndarray:
    n = int(rate * dur)
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n).astype(np.float32)
    t = np.linspace(0, 1, n, dtype=np.float32)
    peak = 0.62
    env = np.where(t < peak, (t / peak) ** 2.2, np.exp(-(t - peak) * 9))
    cutoff = 300 + 5200 * np.where(t < peak, t / peak, 1 - (t - peak) / (1 - peak) * 0.7)
    y = _svf_lowpass(noise, cutoff, rate, q=1.4) * env
    sweep = np.linspace(-0.8, 0.8, n) * (-1 if direction in ("left", "up") else 1)
    return _stereo(_norm(y, 0.7), sweep)


def riser(rate: int, dur: float = 1.4, seed: int = 2) -> np.ndarray:
    n = int(rate * dur)
    t = np.linspace(0, 1, n, dtype=np.float32)
    rng = np.random.default_rng(seed)
    noise = _svf_lowpass(rng.standard_normal(n).astype(np.float32), 400 + 7000 * t ** 2, rate, q=2.0)
    freq = 180 * 2 ** (t * 2.2)
    phase = 2 * np.pi * np.cumsum(freq) / rate
    tone = np.sin(phase) + 0.4 * np.sin(phase * 2.01) + 0.25 * np.sin(phase * 0.5)
    y = (0.55 * _norm(noise, 1) + 0.45 * tone) * t ** 2.4
    y[-int(rate * 0.015):] *= np.linspace(1, 0, int(rate * 0.015))
    return _stereo(_norm(y, 0.6))


def boom(rate: int, dur: float = 1.3, seed: int = 3) -> np.ndarray:
    """Sub drop + transient click: the 'impact' that sells a hit."""
    n = int(rate * dur)
    t = np.arange(n, dtype=np.float32) / rate
    freq = 38 + 110 * np.exp(-t * 9)
    phase = 2 * np.pi * np.cumsum(freq) / rate
    sub = np.sin(phase) * np.exp(-t * 2.6)
    rng = np.random.default_rng(seed)
    click = _svf_lowpass(rng.standard_normal(n).astype(np.float32), np.full(n, 2600.0), rate) * np.exp(-t * 40)
    y = np.tanh(1.8 * (sub + 0.5 * _norm(click, 1)))
    return _stereo(_norm(y, 0.9))


def pop(rate: int, dur: float = 0.14, pitch: float = 620.0) -> np.ndarray:
    n = int(rate * dur)
    t = np.arange(n, dtype=np.float32) / rate
    freq = pitch * (1 + 1.6 * np.exp(-t * 60))
    phase = 2 * np.pi * np.cumsum(freq) / rate
    y = np.sin(phase) * np.exp(-t * 32) + 0.3 * np.sin(phase * 2) * np.exp(-t * 50)
    return _stereo(_norm(y, 0.55))


def rewind(rate: int, dur: float = 0.7, seed: int = 4) -> np.ndarray:
    """Tape-rewind warble: fast descending chirps over hiss."""
    n = int(rate * dur)
    t = np.linspace(0, 1, n, dtype=np.float32)
    freq = 900 * (1 + 0.6 * np.sin(2 * np.pi * 9 * t)) * (1.6 - t)
    phase = 2 * np.pi * np.cumsum(freq) / rate
    saw = 2 * ((phase / (2 * np.pi)) % 1) - 1
    rng = np.random.default_rng(seed)
    hiss = _svf_lowpass(rng.standard_normal(n).astype(np.float32), np.full(n, 5000.0), rate)
    env = np.minimum(1, t * 12) * np.minimum(1, (1 - t) * 8)
    y = (0.5 * saw + 0.5 * _norm(hiss, 1)) * env
    return _stereo(_norm(y, 0.45))


def tick(rate: int) -> np.ndarray:
    return pop(rate, 0.06, 1800.0)


SYNTHS = {"whoosh": whoosh, "riser": riser, "boom": boom, "pop": pop, "rewind": rewind, "tick": tick}


def synth(name: str, rate: int, **params) -> np.ndarray:
    return SYNTHS[name](rate, **params)
