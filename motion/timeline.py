"""The edit as data: shots, time-map pieces, camera, overlays, sound cues.

An `EditDecisionList` is everything the compositor needs and nothing more; it
serialises to JSON so an edit can be inspected, diffed, hand-tweaked and
re-rendered without re-running the director.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from motion import easing


@dataclass
class Piece:
    """A stretch of output time mapped onto a stretch of source time.

    speed = (src_end - src_start) / out_dur. src_end < src_start plays in
    reverse (a rewind); src_end == src_start is a freeze frame. ``curve`` eases
    the mapping, so one piece can be a smooth speed ramp.
    """

    src_start: float
    src_end: float
    out_dur: float
    curve: str = "linear"
    gain: float = 1.0  # game-audio gain for this stretch

    @property
    def speed(self) -> float:
        return (self.src_end - self.src_start) / self.out_dur if self.out_dur else 0.0

    def src_time(self, tau: float) -> float:
        p = tau / self.out_dur if self.out_dur else 1.0
        return easing.lerp(self.src_start, self.src_end, easing.ease(self.curve, p))


@dataclass
class Transition:
    kind: str = "cut"   # cut | whip | zoom | glitch | ... (single-shot halves) | mix (two-frame A->B)
    dur: float = 0.0    # length of this half (out-half on the left shot, in-half on the right)
    direction: str = "left"
    params: dict = field(default_factory=dict)  # kind == "mix": {"mix": name, "params": {...}}


@dataclass
class Shot:
    pieces: list[Piece]
    zoom: list[tuple[float, float]] = field(default_factory=lambda: [(0.0, 1.0)])  # local t -> zoom
    follow: float = 0.0          # 0 = locked base framing, 1 = fully follow the action
    tilt: list[tuple[float, float]] = field(default_factory=list)  # local t -> degrees
    shakes: list[tuple[float, float]] = field(default_factory=list)  # (local t, intensity)
    aberration: list[float] = field(default_factory=list)  # local times of RGB-split hits
    trans_in: Transition = field(default_factory=Transition)
    trans_out: Transition = field(default_factory=Transition)
    label: str = ""
    # effect instances: {"preset": name, "start": local s, "end": local s, "intensity": 0..1,
    #                    "attack": s, "release": s} - presets live in library/effects.json
    fx: list = field(default_factory=list)

    @property
    def duration(self) -> float:
        return sum(p.out_dur for p in self.pieces)

    def locate(self, tau: float) -> tuple[int, float]:
        """(piece index, time inside that piece) for shot-local time ``tau``."""
        acc = 0.0
        for i, p in enumerate(self.pieces):
            if tau < acc + p.out_dur or i == len(self.pieces) - 1:
                return i, min(max(tau - acc, 0.0), p.out_dur)
            acc += p.out_dur
        return 0, 0.0

    def src_time(self, tau: float) -> float:
        i, local = self.locate(tau)
        return self.pieces[i].src_time(local)

    @property
    def src_span(self) -> tuple[float, float]:
        times = [t for p in self.pieces for t in (p.src_start, p.src_end)]
        return min(times), max(times)


@dataclass
class Overlay:
    kind: str                 # text | card | deck | banner | letterbox | progress | ring | tag | vignette
    start: float              # GLOBAL output time
    end: float
    params: dict = field(default_factory=dict)


@dataclass
class SoundCue:
    sound: str                # synth name ("whoosh") or a path to an audio file
    at: float                 # GLOBAL output time
    gain: float = 1.0
    params: dict = field(default_factory=dict)


@dataclass
class EditDecisionList:
    source: str
    width: int
    height: int
    fps: int
    shots: list[Shot]
    overlays: list[Overlay] = field(default_factory=list)
    sounds: list[SoundCue] = field(default_factory=list)
    title: str = ""
    notes: list[str] = field(default_factory=list)
    music: dict = field(default_factory=dict)  # motion.music.compose plan ({} = no music)
    # Canvas layout. {} = the camera fills the canvas (Shorts). {"panel": [x, y, w, h],
    # "background": png, "center_y": 0.555} = gameplay lives in a panel over a designed
    # background (long-form broadcast layout); overlays draw on the whole canvas.
    layout: dict = field(default_factory=dict)
    look: dict = field(default_factory=dict)  # whole-video grade {"preset": name, "intensity": 0..1}
    encode: dict = field(default_factory=dict)  # optional {"crf": .., "preset": ..}

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.shots)

    def shot_starts(self) -> list[float]:
        out, acc = [], 0.0
        for s in self.shots:
            out.append(acc)
            acc += s.duration
        return out

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> "EditDecisionList":
        raw = json.loads(path.read_text(encoding="utf-8"))
        shots = []
        for s in raw.pop("shots"):
            s["pieces"] = [Piece(**p) for p in s["pieces"]]
            s["trans_in"] = Transition(**s["trans_in"])
            s["trans_out"] = Transition(**s["trans_out"])
            s["zoom"] = [tuple(k) for k in s["zoom"]]
            s["tilt"] = [tuple(k) for k in s["tilt"]]
            s["shakes"] = [tuple(k) for k in s["shakes"]]
            shots.append(Shot(**s))
        overlays = [Overlay(**o) for o in raw.pop("overlays")]
        sounds = [SoundCue(**c) for c in raw.pop("sounds")]
        return cls(shots=shots, overlays=overlays, sounds=sounds, **raw)
