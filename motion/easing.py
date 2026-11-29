"""Easing curves and a damped spring - the vocabulary of motion design.

Every function maps progress p in [0, 1] to an eased value (usually in [0, 1],
overshooting for back/elastic/spring). Inputs outside [0, 1] are clamped.
"""

from __future__ import annotations

import math


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def linear(p: float) -> float:
    return clamp(p)


def in_cubic(p: float) -> float:
    p = clamp(p)
    return p * p * p


def out_cubic(p: float) -> float:
    p = clamp(p)
    return 1 - (1 - p) ** 3


def in_out_cubic(p: float) -> float:
    p = clamp(p)
    return 4 * p * p * p if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def in_expo(p: float) -> float:
    p = clamp(p)
    return 0.0 if p == 0 else 2 ** (10 * p - 10)


def out_expo(p: float) -> float:
    p = clamp(p)
    return 1.0 if p == 1 else 1 - 2 ** (-10 * p)


def in_out_sine(p: float) -> float:
    p = clamp(p)
    return -(math.cos(math.pi * p) - 1) / 2


def out_back(p: float, s: float = 1.70158) -> float:
    p = clamp(p)
    c3 = s + 1
    return 1 + c3 * (p - 1) ** 3 + s * (p - 1) ** 2


def out_elastic(p: float) -> float:
    p = clamp(p)
    if p in (0.0, 1.0):
        return p
    c4 = (2 * math.pi) / 3
    return 2 ** (-10 * p) * math.sin((p * 10 - 0.75) * c4) + 1


def spring(t: float, stiffness: float = 170.0, damping: float = 14.0, mass: float = 1.0) -> float:
    """Under-damped spring from 0 to 1 at time ``t`` seconds (closed form).

    The same physics Remotion/Framer use: it overshoots and settles, which reads
    as "alive" in a way a fixed curve never does.
    """
    if t <= 0:
        return 0.0
    w0 = math.sqrt(stiffness / mass)
    zeta = damping / (2 * math.sqrt(stiffness * mass))
    if zeta < 1:
        wd = w0 * math.sqrt(1 - zeta * zeta)
        return 1 - math.exp(-zeta * w0 * t) * (
            math.cos(wd * t) + (zeta * w0 / wd) * math.sin(wd * t)
        )
    return 1 - math.exp(-w0 * t) * (1 + w0 * t)  # critically damped fallback


EASINGS = {
    "linear": linear,
    "in_cubic": in_cubic,
    "out_cubic": out_cubic,
    "in_out_cubic": in_out_cubic,
    "in_expo": in_expo,
    "out_expo": out_expo,
    "in_out_sine": in_out_sine,
    "out_back": out_back,
    "out_elastic": out_elastic,
}


def ease(name: str, p: float) -> float:
    return EASINGS[name](p)


def lerp(a: float, b: float, p: float) -> float:
    return a + (b - a) * p


def keyframes(t: float, keys: list[tuple[float, float]], curve: str = "in_out_cubic") -> float:
    """Piecewise-eased interpolation over sorted (time, value) keys."""
    if not keys:
        return 0.0
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t <= t1:
            span = t1 - t0
            p = 1.0 if span <= 0 else (t - t0) / span
            return lerp(v0, v1, ease(curve, p))
    return keys[-1][1]
