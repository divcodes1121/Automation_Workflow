"""Hype voice-overs with real emotion: Chatterbox (default) or Kokoro (fallback).

ENGINES (both local, both commercially licensed, both run as subprocess
sidecars in their own venvs - the 3.13 code never imports torch):
  chatterbox  Resemble AI, MIT. Emotion dial (`exaggeration`) + pacing (`cfg_weight`),
              so a line can be SHOUTED, whispered with tension, or delivered cool.
              Optional voice cloning from a reference clip (use only a voice you own
              or have consent for - e.g. the creator's own 10s recording).
  kokoro      Apache-2.0. Clean but flat; kept as the fast fallback.

Every line is cached by sha1(engine|voice|text|emotion) so re-directing an edit
never re-synthesises. Captions sync to the speech: Kokoro gives word timings;
for Chatterbox, word onsets are recovered from the audio (voiced runs matched to
words, else syllable-weighted spacing across the voiced span).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal

from motion.config import ROOT, MotionSettings
from motion.media import write_wav

KOKORO_PY = Path(os.environ.get("KOKORO_PYTHON",
                                ROOT / "experiments" / "kokoro" / ".venv312" / "Scripts" / "python.exe"))
KOKORO_WORKER = Path(os.environ.get("KOKORO_WORKER", ROOT / "tts_worker" / "kokoro_worker.py"))
CHATTER_PY = Path(os.environ.get("CHATTERBOX_PYTHON", ROOT / ".venv-chatterbox" / "Scripts" / "python.exe"))
CHATTER_WORKER = ROOT / "tts_worker" / "chatterbox_worker.py"

# Emotion presets -> Chatterbox controls. Higher exaggeration = more intense,
# lower cfg_weight = slower, more deliberate delivery (Resemble's own guidance).
EMOTIONS = {
    "hype":     {"exaggeration": 0.85, "cfg_weight": 0.35, "temperature": 0.85},
    "shout":    {"exaggeration": 1.05, "cfg_weight": 0.3, "temperature": 0.9},
    "dramatic": {"exaggeration": 0.9, "cfg_weight": 0.25, "temperature": 0.8},
    "tense":    {"exaggeration": 0.5, "cfg_weight": 0.25, "temperature": 0.75},
    "cool":     {"exaggeration": 0.6, "cfg_weight": 0.45, "temperature": 0.8},
}

AUDITION_VOICES = ["am_michael", "am_fenrir", "am_puck", "am_adam", "af_heart", "af_bella"]


class VoiceUnavailable(RuntimeError):
    pass


@dataclass
class VoiceClip:
    text: str
    path: Path            # processed 48k stereo wav
    duration: float
    words: list[tuple[str, float, float]]  # (word, start, end) seconds


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    """16-bit PCM WAV -> mono float32."""
    import wave

    with wave.open(str(path), "rb") as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise VoiceUnavailable(f"unexpected sample width {width} in {path}")
    a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    return (a.reshape(-1, ch).mean(axis=1) if ch > 1 else a), rate


def _fx_character(x: np.ndarray, rate: int, fx: str) -> np.ndarray:
    """Narrator character on top of the base chain (mono float64 in/out)."""
    if fx == "radio":
        x = signal.sosfilt(signal.butter(4, [380, 3400], "bandpass", fs=rate, output="sos"), x)
        return np.tanh(3.0 * x / (np.abs(x).max() + 1e-9))
    if fx == "deep":  # -2 semitones (formants shift too: trailer-ish, not chipmunk)
        k = 2 ** (-2 / 12)
        idx = np.arange(0, len(x) - 1, k)
        return np.interp(idx, np.arange(len(x)), x)
    if fx == "caster":
        pres = signal.sosfilt(signal.butter(2, [2000, 6000], "bandpass", fs=rate, output="sos"), x)
        return x + 0.35 * pres
    return x


def voice_fx(mono: np.ndarray, rate_in: int, rate: int, natural: bool = True, fx: str = "natural") -> np.ndarray:
    """Commentator chain: HPF, presence, gentle compression, small room.

    ``natural`` keeps dynamics (an expressive take must not be squashed flat);
    the harder chain is for flat TTS that needs help to cut through.
    """
    x = signal.resample_poly(mono.astype(np.float64), rate // 1000, rate_in // 1000)
    x = signal.sosfilt(signal.butter(2, 95, "highpass", fs=rate, output="sos"), x)
    x = _fx_character(x, rate, fx)
    presence = signal.sosfilt(signal.butter(2, [2400, 5500], "bandpass", fs=rate, output="sos"), x)
    warmth = signal.sosfilt(signal.butter(2, [130, 300], "bandpass", fs=rate, output="sos"), x)
    x = x + (0.3 if natural else 0.55) * presence + 0.2 * warmth
    x = x / (np.abs(x).max() + 1e-9)
    # RMS-follower compressor (5ms attack / 150ms release)
    a_att, a_rel = np.exp(-1 / (0.005 * rate)), np.exp(-1 / (0.15 * rate))
    env = np.abs(x)
    follow = np.empty_like(env)
    acc = 0.0
    for i, v in enumerate(env):
        coef = a_att if v > acc else a_rel
        acc = coef * acc + (1 - coef) * v
        follow[i] = acc
    thr, ratio = (10 ** (-16 / 20), 2.5) if natural else (10 ** (-18 / 20), 4.0)
    x = x * np.where(follow > thr, (thr / np.maximum(follow, 1e-9)) ** (1 - 1 / ratio), 1.0)
    drive = 1.1 if natural else 2.2
    x = np.tanh(drive * x / (np.abs(x).max() + 1e-9)) / np.tanh(drive)
    left, right = x.copy(), x.copy()
    if fx == "stadium":  # long arena tail
        rng = np.random.default_rng(3)
        n = int(1.4 * rate)
        tail = np.exp(-np.arange(n) / rate / 0.35)
        for ch, arr in ((0, left), (1, right)):
            ir = rng.standard_normal(n) * tail
            ir[: int(0.03 * rate)] = 0
            ir /= np.sqrt((ir ** 2).sum())
            arr += 0.22 * signal.fftconvolve(x, ir)[: len(x)]
    for ms, g in ((17, 0.13), (29, 0.09), (43, 0.06)):
        d, dr = int(ms * rate / 1000), int((ms + 4) * rate / 1000)
        left[d:] += x[:-d] * g
        right[dr:] += x[:-dr] * g
    out = np.stack([left, right], 1)
    return (out * (0.92 / (np.abs(out).max() + 1e-9))).astype(np.float32)


def _syllables(word: str) -> int:
    return max(1, len(re.findall(r"[aeiouy]+", word.lower())))


def estimate_words(audio: np.ndarray, rate: int, text: str) -> list[tuple[str, float, float]]:
    """Word onsets from the waveform (for engines without timestamps)."""
    words = [w for w in re.findall(r"[A-Za-z0-9']+", text)]
    if not words:
        return []
    hop = int(0.01 * rate)
    frames = len(audio) // hop
    rms = np.sqrt(np.mean(audio[: frames * hop].reshape(frames, hop) ** 2, axis=1))
    voiced = rms > max(0.02, 0.12 * rms.max())
    idx = np.flatnonzero(voiced)
    if len(idx) == 0:
        return [(w, 0.0, len(audio) / rate) for w in words]
    # voiced runs separated by >= 50ms of quiet
    runs, start, prev = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - prev > 5:
            runs.append((start, prev))
            start = i
        prev = i
    runs.append((start, prev))
    if len(runs) == len(words):
        return [(w, a * hop / rate, (b + 1) * hop / rate) for w, (a, b) in zip(words, runs)]
    s0, s1 = idx[0] * hop / rate, (idx[-1] + 1) * hop / rate
    weights = np.array([_syllables(w) for w in words], float)
    edges = s0 + (s1 - s0) * np.concatenate([[0], np.cumsum(weights) / weights.sum()])
    return [(w, round(float(a), 3), round(float(b), 3)) for w, a, b in zip(words, edges[:-1], edges[1:])]


REFERENCE_TEXT = ("Welcome back to the arena! What a match we have for you today. "
                  "Both players are locked in, the elixir is ticking, and every single card counts. "
                  "Let's see who takes the crown!")


def make_reference(settings: MotionSettings, kokoro_voice: str) -> Path:
    """A ~12s clean reference in a Kokoro voice, used to CLONE that timbre into Chatterbox.

    Kokoro voices are synthetic (Apache-2.0), so cloning them raises no consent
    question - unlike cloning a real person, which needs that person's permission.
    """
    refs = settings.cache_dir / "voice" / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    out = refs / f"{kokoro_voice}.wav"
    if out.is_file():
        return out
    if not (KOKORO_PY.is_file() and KOKORO_WORKER.is_file()):
        raise VoiceUnavailable("Kokoro sidecar needed to build reference voices")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        req = {"voice": kokoro_voice, "lang": "b" if kokoro_voice[:1] == "b" else "a",
               "output_dir": str(tmp),
               "segments": [{"index": 1, "segment_uuid": "ref", "text": REFERENCE_TEXT, "speed": 1.05}]}
        (tmp / "req.json").write_text(json.dumps(req), encoding="utf-8")
        proc = subprocess.run([str(KOKORO_PY), str(KOKORO_WORKER), str(tmp / "req.json"), str(tmp / "resp.json")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise VoiceUnavailable(f"reference synthesis failed: {proc.stderr[-400:]}")
        audio, rate = _read_wav(tmp / "001.wav")
        import wave

        with wave.open(str(out), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return out


class VoiceOver:
    """Synthesise + cache commentary lines. Items: text or (text, emotion)."""

    def __init__(self, settings: MotionSettings, voice: str = "chatterbox", speed: float = 1.1,
                 reference: Path | None = None, timbre: str | None = None, fx: str = "natural") -> None:
        """voice: 'chatterbox' | 'chatterbox-turbo' | a Kokoro voice id.

        For Chatterbox, ``reference`` (a real recording you own) wins; else ``timbre``
        (a Kokoro voice id) is cloned from a synthetic reference; else the built-in voice.
        """
        self.s = settings
        self.engine = "chatterbox" if voice.startswith("chatterbox") else "kokoro"
        self.turbo = voice == "chatterbox-turbo"
        self.voice, self.speed, self.fx = voice, speed, fx
        self.timbre = timbre
        self.reference = reference
        self.dir = settings.cache_dir / "voice"

    def _reference(self) -> Path | None:
        if self.reference or self.engine != "chatterbox":
            return self.reference
        if self.timbre:
            return make_reference(self.s, self.timbre)
        return None

    @property
    def available(self) -> bool:
        if self.engine == "chatterbox":
            return CHATTER_PY.is_file() and CHATTER_WORKER.is_file()
        return KOKORO_PY.is_file() and KOKORO_WORKER.is_file()

    def _key(self, text: str, emotion: str) -> str:
        ref = self.reference.name if self.reference else (self.timbre or "")
        raw = f"{self.voice}|{ref}|{text}|{emotion}|{self.speed:.2f}|{self.fx}|fx4"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def lines(self, items: list) -> list[VoiceClip]:
        norm = [(i, "hype") if isinstance(i, str) else (i[0], i[1] if isinstance(i[1], str) else "hype")
                for i in items]
        self.dir.mkdir(parents=True, exist_ok=True)
        todo = [(t, e) for t, e in norm if not (self.dir / f"{self._key(t, e)}.json").is_file()]
        if todo:
            if not self.available:
                raise VoiceUnavailable(f"{self.engine} sidecar not installed")
            (self._synth_chatterbox if self.engine == "chatterbox" else self._synth_kokoro)(todo)
        out = []
        for t, e in norm:
            meta = json.loads((self.dir / f"{self._key(t, e)}.json").read_text(encoding="utf-8"))
            out.append(VoiceClip(t, Path(meta["path"]), meta["duration"], [tuple(w) for w in meta["words"]]))
        return out

    def _run(self, py: Path, worker: Path, req: dict, tmp: Path) -> dict:
        (tmp / "req.json").write_text(json.dumps(req), encoding="utf-8")
        proc = subprocess.run([str(py), str(worker), str(tmp / "req.json"), str(tmp / "resp.json")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        with open(self.dir / "synth.log", "a", encoding="utf-8") as log:  # per-line timings
            log.writelines(l + "\n" for l in proc.stderr.splitlines() if "_worker]" in l)
        if proc.returncode != 0:
            raise VoiceUnavailable(f"{worker.name} failed: {proc.stderr[-800:]}")
        return json.loads((tmp / "resp.json").read_text(encoding="utf-8"))

    def _synth_chatterbox(self, todo: list[tuple[str, str]]) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            ref = self._reference()
            req = {"output_dir": str(tmp), "model": "turbo" if self.turbo else "standard",
                   "audio_prompt": str(ref) if ref else None,
                   "segments": [{"index": i + 1, "text": t, "seed": 11 + i, **EMOTIONS.get(e, EMOTIONS["hype"])}
                                for i, (t, e) in enumerate(todo)]}
            if self.turbo and not ref:
                raise VoiceUnavailable("chatterbox-turbo needs a reference voice (timbre or --voice-ref)")
            resp = self._run(CHATTER_PY, CHATTER_WORKER, req, tmp)
            for (text, emo), seg in zip(todo, resp["segments"]):
                audio, rate_in = _read_wav(Path(seg["audio_file"]))
                self._finish(text, emo, audio, rate_in, None, natural=True)

    def _synth_kokoro(self, todo: list[tuple[str, str]]) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            req = {"voice": self.voice, "lang": "a", "output_dir": str(tmp),
                   "segments": [{"index": i + 1, "segment_uuid": f"vo{i}", "text": t,
                                 "speed": self.speed * (0.9 if e == "tense" else 1.0)}
                                for i, (t, e) in enumerate(todo)]}
            resp = self._run(KOKORO_PY, KOKORO_WORKER, req, tmp)
            for (text, emo), seg in zip(todo, resp["segments"]):
                audio, rate_in = _read_wav(Path(seg["audio_file"]))
                words = [(w["text"], w["start_seconds"], w["end_seconds"]) for w in seg.get("words", [])
                         if w.get("text") and any(ch.isalnum() for ch in w["text"])]
                self._finish(text, emo, audio, rate_in, words, natural=False)

    def _finish(self, text: str, emotion: str, audio: np.ndarray, rate_in: int,
                words: list | None, natural: bool) -> None:
        # trim leading/trailing silence so a cue lands exactly where it is placed
        nz = np.flatnonzero(np.abs(audio) > 0.01)
        lead = max(0, (int(nz[0]) if len(nz) else 0) - int(0.01 * rate_in))
        tail = int(nz[-1]) + int(0.12 * rate_in) if len(nz) else len(audio)
        audio = audio[lead:tail]
        shift = lead / rate_in
        if words is None:
            words = estimate_words(audio, rate_in, text)
        else:
            words = [(w, round(a - shift, 3), round(b - shift, 3)) for w, a, b in words]
        rate = self.s.sample_rate
        fx = voice_fx(audio, rate_in, rate, natural=natural, fx=self.fx)
        key = self._key(text, emotion)
        wav = self.dir / f"{key}.wav"
        write_wav(wav, fx, rate)
        meta = {"text": text, "engine": self.engine, "voice": self.voice, "emotion": emotion,
                "path": str(wav), "duration": round(len(fx) / rate, 3), "words": words}
        (self.dir / f"{key}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
