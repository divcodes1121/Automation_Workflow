"""Moment mining: every key beat of a match, not just win-condition plays.

Sources (all measured, none invented):
  play     every trusted player card play (win conditions, spells, units, evos)
  fight    motion-energy peaks with no play behind them (the opponent's pushes,
           big defensive scrambles) - the half of the arena the action sits in
           says ATTACK (opponent's half) or DEFENSE (ours); ambiguous = neutral
  phase    double elixir / overtime (sustained-phase rule)
  final10  the regulation clock reaching the last 10 seconds
  elixir   the analyzer reading the opponent at 0 elixir (sustained)

`select()` builds a WHOLE-MATCH summary: the battle is split into time bins and
each bin contributes its best moment before the rest compete on score, so the
short covers early, mid and late game instead of clustering on the finish.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from motion.camera import ActionTrack

RIVER_Y = 0.55      # river line as a fraction of source height
SIDE_MARGIN = 0.05  # action must sit clearly in one half to be labelled


@dataclass
class Moment:
    kind: str
    t: float
    lo: float
    hi: float
    score: float
    tag: str
    card: str | None = None
    variant: str = "base"
    side: str | None = None
    peak: float | None = None
    intensity: float = 0.0
    phase: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def dur(self) -> float:
        return self.hi - self.lo


def _smooth(e: np.ndarray, k: int = 5) -> np.ndarray:
    return np.convolve(e, np.ones(k) / k, mode="same") if len(e) > k else e


def _peak_in(track: ActionTrack, a: float, b: float) -> tuple[float, float]:
    m = (track.times >= a) & (track.times <= b)
    if not m.any():
        return (a + b) / 2, 0.0
    e = _smooth(track.energy)
    idx = np.flatnonzero(m)
    i = idx[int(np.argmax(e[idx]))]
    return float(track.times[i]), float(e[i])


def side_at(track: ActionTrack, t: float, height: int) -> str | None:
    _, y = track.at(t)
    f = y / height
    if f < RIVER_Y - SIDE_MARGIN:
        return "attack"
    if f > RIVER_Y + SIDE_MARGIN:
        return "defense"
    return None


def mine(analysis: dict, track: ActionTrack, trusted: set[str], weights, battle: tuple[float, float],
         height: int) -> list[Moment]:
    b0, b1 = battle
    med = float(np.median(track.energy)) or 1.0
    out: list[Moment] = []
    states = analysis.get("match_states") or []

    def state_at(t):
        if not states:
            return {}
        return min(states, key=lambda s: abs(float(s["timestamp_seconds"]) - t))

    # -- plays --
    for e in analysis.get("events", []):
        card, t = e.get("card"), float(e.get("timestamp_seconds") or 0)
        if card not in trusted or not (b0 + 1.0 <= t <= b1):
            continue
        variant = e.get("variant", "base")
        pk, pe = _peak_in(track, t - 0.6, t + 3.5)
        w, kind_tag = weights(card, variant)
        st = state_at(t)
        score = w + 0.6 * min(2.5, pe / med)
        score += 0.6 if st.get("phase") == "overtime" else 0.25 if st.get("elixir_multiplier") == 2 else 0
        out.append(Moment("play", t, t - 1.8, min(t + 1.0 + max(0.0, pk - t) * 0.6, t + 2.6), score,
                          kind_tag, card, variant, side_at(track, pk, height), pk, pe / med,
                          st.get("phase")))

    # -- fights: energy peaks no play explains --
    e = _smooth(track.energy)
    thr = np.percentile(e, 88)
    play_ts = [m.t for m in out]
    last = -1e9
    for i in range(1, len(e) - 1):
        t = float(track.times[i])
        if not (b0 + 3 <= t <= b1) or e[i] < thr or e[i] < e[i - 1] or e[i] < e[i + 1]:
            continue
        if t - last < 5.0 or any(-1.0 <= t - p <= 4.0 for p in play_ts):
            continue
        last = t
        side = side_at(track, t, height)
        out.append(Moment("fight", t, t - 1.6, t + 0.9, 1.4 + 0.7 * min(3.0, e[i] / med),
                          side or "fight", side=side, peak=t, intensity=float(e[i] / med),
                          phase=state_at(t).get("phase")))

    # -- clock & phase --
    def sustained(i, pred, run=4):
        w = states[i:i + run]
        return len(w) == run and all(pred(s) for s in w)

    seen = set()
    for i, s in enumerate(states):
        t = float(s["timestamp_seconds"])
        if not (b0 <= t <= b1):
            continue
        if "double" not in seen and s.get("phase") == "regulation" and sustained(
                i, lambda x: x.get("elixir_multiplier") == 2 and x.get("phase") == "regulation"):
            seen.add("double")
            out.append(Moment("phase", t, t - 0.4, t + 1.5, 2.6, "double", phase="regulation"))
        if "overtime" not in seen and sustained(i, lambda x: x.get("phase") == "overtime", 5):
            seen.add("overtime")
            out.append(Moment("phase", t, t - 0.4, t + 1.6, 3.0, "overtime", phase="overtime"))
        rem = s.get("time_remaining_seconds")
        if ("final10" not in seen and s.get("phase") == "regulation" and rem is not None and 0 < rem <= 10
                and (s.get("timer_confidence") or 0) > 0.6):
            seen.add("final10")
            out.append(Moment("clock", t, t - 0.3, t + 1.6, 2.0, "final10", phase="regulation"))
        if ("opp_no_elixir" not in seen and s.get("opponent_elixir") == 0
                and sustained(i, lambda x: x.get("opponent_elixir") == 0, 2)):
            seen.add("opp_no_elixir")
            out.append(Moment("elixir", t, t - 1.0, t + 1.6, 1.8, "opp_no_elixir", phase=s.get("phase")))
    out.sort(key=lambda m: m.t)
    return out


def select(moments: list[Moment], budget: float, window: tuple[float, float], min_gap: float = 0.4,
           bins: int | None = None) -> list[Moment]:
    """Pick a whole-match summary that fits `budget` seconds of 1x screen time."""
    a, b = window
    pool = [m for m in moments if a <= m.lo and m.hi <= b]
    if not pool:
        return []
    avg = float(np.mean([m.dur for m in pool]))
    n_bins = bins or max(3, int(budget / avg / 1.6))
    chosen: list[Moment] = []
    used = 0.0

    def fits(m: Moment) -> bool:
        return all(m.hi + min_gap <= c.lo or m.lo >= c.hi + min_gap for c in chosen)

    # phase/clock beats are the match's skeleton: always in if they fit
    for m in sorted((m for m in pool if m.kind in ("phase", "clock")), key=lambda m: -m.score):
        if used + m.dur <= budget and fits(m):
            chosen.append(m)
            used += m.dur
    # coverage: the best moment of every time bin
    edges = np.linspace(a, b, n_bins + 1)
    for lo, hi in zip(edges[:-1], edges[1:]):
        cands = sorted((m for m in pool if lo <= m.t < hi and m not in chosen), key=lambda m: -m.score)
        for m in cands:
            if used + m.dur <= budget and fits(m):
                chosen.append(m)
                used += m.dur
                break
    # then pure quality, with a variety nudge (don't stack the same card)
    rest = sorted((m for m in pool if m not in chosen), key=lambda m: -m.score)
    for m in rest:
        same = sum(1 for c in chosen if c.card and c.card == m.card)
        if used + m.dur <= budget and fits(m) and (m.score - 0.6 * same) > 1.6:
            chosen.append(m)
            used += m.dur
    chosen.sort(key=lambda m: m.t)
    return chosen
