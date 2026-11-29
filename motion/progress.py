"""Overall completion percentage for long jobs (a session takes hours).

Work is a set of weighted steps (weights are rough seconds of effort). Each step
reports its own fraction and the overall percent is the weighted sum, shown
three ways:

* terminal: one live line, redrawn in place
      [#########-----------]  45.2%  game02 short 2/3: rendering  | 1h12m elapsed, ~1h28m left
* log file / pipe: one line per whole percent (or when the step changes)
* machine (env MOTION_PROGRESS=machine): "@@progress 0.4521 <message>" lines, which
  `backend.main auto` reads to draw its own bar over the whole run, uploads included

The shown percent never goes backwards, even when the plan is refined after
the split reveals how many matches the recording holds.
"""

from __future__ import annotations

import os
import sys
import time


def _clock(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m // 60}h{m % 60:02d}m" if m >= 60 else f"{m}m"


def bar(frac: float, width: int = 24) -> str:
    n = int(round(frac * width))
    return "[" + "#" * n + "-" * (width - n) + "]"


class Progress:
    def __init__(self, stream=None, mode: str | None = None) -> None:
        self.out = stream or sys.stdout
        self.mode = mode or os.environ.get("MOTION_PROGRESS") or ("tty" if self.out.isatty() else "log")
        self.weights: dict[str, float] = {}
        self.done: dict[str, float] = {}
        self.msg = ""
        self.t0 = time.time()
        self._shown = 0.0
        self._last_print = (-1, "")

    # -- plan ------------------------------------------------------------------ #
    def set_steps(self, weights: dict[str, float]) -> None:
        """(Re)declare the steps. Progress already made on a kept step is preserved."""
        self.weights = dict(weights)
        self.done = {k: v for k, v in self.done.items() if k in self.weights}

    def skip(self, key: str) -> None:
        """A step that needs no work this run (its output is already up to date)."""
        self.update(key, 1.0)

    # -- report ---------------------------------------------------------------- #
    def update(self, key: str, frac: float, msg: str | None = None) -> None:
        if key in self.weights:
            self.done[key] = max(self.done.get(key, 0.0), min(1.0, max(0.0, frac)))
        if msg is not None:
            self.msg = msg
        self._emit()

    def note(self, msg: str) -> None:
        """A human line (kept out of the bar). Ends any live line first."""
        if self.mode == "tty":
            self.out.write("\r" + " " * 110 + "\r")
        self.out.write(msg + "\n")
        self.out.flush()
        self._emit(force=True)

    @property
    def fraction(self) -> float:
        total = sum(self.weights.values()) or 1.0
        return min(1.0, sum(self.weights[k] * f for k, f in self.done.items()) / total)

    def finish(self, msg: str = "done") -> None:
        self._shown = 1.0
        self.msg = msg
        self._emit(force=True, final=True)

    def _emit(self, force: bool = False, final: bool = False) -> None:
        frac = self._shown = max(self._shown, self.fraction) if not final else 1.0
        if self.mode == "machine":
            key = (round(frac, 3), self.msg)
            if force or final or key != self._last_print:
                self._last_print = key
                self.out.write(f"@@progress {frac:.4f} {self.msg}\n")
                self.out.flush()
            return
        elapsed = time.time() - self.t0
        eta = f", ~{_clock(elapsed / frac - elapsed)} left" if 0.03 < frac < 1 else ""
        line = f"{bar(frac)} {frac * 100:5.1f}%  {self.msg}  | {_clock(elapsed)} elapsed{eta}"
        if self.mode == "tty":
            self.out.write("\r" + line[:110].ljust(110) + ("\n" if final else ""))
            self.out.flush()
            return
        key = (int(frac * 100), self.msg)
        if force or final or key[0] != self._last_print[0] or key[1] != self._last_print[1]:
            self._last_print = key
            self.out.write(line + "\n")
            self.out.flush()
