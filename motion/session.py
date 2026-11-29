"""One recording in -> every match cut, analysed, 2-3 distinct shorts each + one long-form.

    python -m motion.main session [recording.mp4] [--shorts-per-game 3] [--no-longform] [--plan-only]

Steps (each RESUMABLE - finished outputs are kept and skipped on a re-run):
  1. split     analyzer CLI -> one clip per match            edited/sessions/<stem>/matches/
  2. analyze   analyzer CLI -> gameplay_analysis.json per match  gameplay/analysis/
  3. shorts    per match, N shorts with DIFFERENT recipes (format x narrator x FX x variant)
  4. longform  broadcast-style video of the whole session + chapters
  5. manifest  edited/sessions/<stem>/session.json (every output, its recipe, a suggested title)

The analyzer is driven through its CLI (subprocess), never imported: same
isolation rule as the rest of the project.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from motion.config import ROOT, MotionSettings, get_settings

FORMATS = ["replay", "top5", "speedrun"]
# narrators that suit hype commentary; rotated so a batch never repeats a voice back-to-back
NARRATORS = [("am_michael", "natural"), ("am_fenrir", "caster"), ("bm_george", "stadium"),
             ("af_bella", "natural"), ("am_puck", "caster"), ("bm_daniel", "natural"),
             ("am_echo", "stadium"), ("af_nicole", "caster"), ("am_liam", "natural"),
             ("bm_lewis", "caster"), ("af_sarah", "stadium"), ("am_eric", "natural")]


@dataclass
class ShortRecipe:
    game: int
    style: str
    timbre: str
    fx: str
    variant: int

    @property
    def name(self) -> str:
        return f"game{self.game:02d}_{self.style}_{self.timbre}"


@dataclass
class SessionManifest:
    recording: str
    session_dir: str
    matches: list[dict] = field(default_factory=list)
    shorts: list[dict] = field(default_factory=list)
    longform: dict | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None


def recipes(n_games: int, per_game: int, seed_text: str) -> list[ShortRecipe]:
    """Distinct (format, narrator, FX) per short; formats rotate per game so a session
    shows every format, and narrators rotate across the whole batch."""
    seed = zlib.crc32(seed_text.encode())
    out, voice_i = [], seed % len(NARRATORS)
    for g in range(1, n_games + 1):
        fmts = FORMATS[(g - 1) % 3:] + FORMATS[:(g - 1) % 3]
        for j in range(per_game):
            timbre, fx = NARRATORS[voice_i % len(NARRATORS)]
            voice_i += 1
            out.append(ShortRecipe(g, fmts[j % 3], timbre, fx, variant=g + 10 * j))
    return out


class Session:
    def __init__(self, settings: MotionSettings | None = None, profile: str = "iphone_16_pro_max",
                 log=print) -> None:
        self.s = settings or get_settings()
        self.profile = profile
        self.log = log
        self.py = sys.executable

    def _analyzer(self, *args: str) -> None:
        cmd = [self.py, "-m", "analyzer.main", *args]
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"analyzer {args[0]} failed ({proc.returncode}): {proc.stdout[-600:]}{proc.stderr[-600:]}")

    def run(self, recording: Path, *, per_game: int = 2, longform: bool = True, plan_only: bool = False,
            voice: str = "chatterbox-turbo") -> SessionManifest:
        recording = recording.resolve()
        sdir = self.s.output_dir / "sessions" / recording.stem
        mdir = sdir / "matches"
        man = SessionManifest(str(recording), str(sdir))
        t0 = time.time()

        # 1. split
        clips = sorted(mdir.glob("*.mp4"))
        if not clips:
            self.log(f"[1/4] splitting {recording.name} ...")
            mdir.mkdir(parents=True, exist_ok=True)
            self._analyzer("split", str(recording), "--profile", self.profile, "-o", str(mdir))
            clips = sorted(mdir.glob("*.mp4"))
        if not clips:
            raise RuntimeError("no matches found in the recording")
        self.log(f"[1/4] {len(clips)} match(es)")

        # 2. analyze
        analyses = []
        for c in clips:
            ap = ROOT / "gameplay" / "analysis" / f"{c.stem}.gameplay_analysis.json"
            if not ap.is_file():
                self.log(f"[2/4] analyzing {c.name} ...")
                self._analyzer("analyze", str(c), "--profile", self.profile, "--sample-fps", "1.0")
            analyses.append(ap)
            man.matches.append({"clip": str(c), "analysis": str(ap)})
        self.log(f"[2/4] analysis ready for {len(analyses)} match(es)")

        # 3. shorts
        from motion.compositor import Compositor
        from motion.director import Director

        comp, director = Compositor(self.s), Director(self.s)
        hooks_used: set[str] = set()  # no two shorts of a session share a hook or a look
        from motion.templates import choose_longform, choose_shorts

        jobs = [(g + 1, tpl) for g, picks in enumerate(choose_shorts(recording.stem, len(clips), per_game))
                for tpl in picks]
        for game, tpl in jobs:
            clip, ap = clips[game - 1], analyses[game - 1]
            name = f"game{game:02d}_{tpl['id'].replace('.', '_')}"
            out = sdir / "shorts" / f"{name}.mp4"
            edl_path = out.with_suffix(".edl.json")
            entry = {"game": game, "template": tpl["id"], "template_name": tpl["name"], "format": tpl["format"],
                     "narrator": f"{tpl['timbre']} ({tpl['voice_fx']})", "output": str(out), "edl": str(edl_path)}
            try:
                # plan again whenever the analysis, template or voice changed (not just when missing)
                plan_key = content_key(ap, clip.name, tpl["id"], voice, "plan-v8")
                if stale(edl_path, plan_key):
                    self.log(f"[3/4] planning {name}  [{tpl['name']}] ...")
                    edl = director.direct(json.loads(ap.read_text(encoding="utf-8")), clip, voice=voice,
                                          shared_hooks=hooks_used, template=tpl)
                    if voice != "none" and any("voice disabled" in n for n in edl.notes):
                        # never ship a short without its narrator: fail it so the next run retries
                        raise RuntimeError("voice synthesis failed (" + "; ".join(
                            n for n in edl.notes if "voice disabled" in n)[:200] + ") - will retry next run")
                    edl.save(edl_path)
                    mark(edl_path, plan_key)
                render_key = content_key(edl_path)
                if not plan_only and stale(out, render_key):
                    from motion.timeline import EditDecisionList

                    self.log(f"[3/4] rendering {name} ...")
                    edl = EditDecisionList.load(edl_path)
                    comp.render(edl, Path(edl.source), out)
                    mark(out, render_key)
                entry["title"] = suggest_title(edl_path)
                entry["status"] = "planned" if plan_only else "done"
            except Exception as exc:  # one failed short must not sink the batch
                entry["status"] = f"failed: {exc}"
                self.log(f"      !! {name}: {exc}")
            man.shorts.append(entry)
            self._save(man, sdir)

        # 4. long-form
        if longform:
            from motion.longform import LongformDirector, MatchInput

            lf = LongformDirector(self.s)
            work = sdir / "longform_work"
            dest = sdir / f"{recording.stem}.longform.mp4"
            self.log("[4/4] planning long-form ...")
            lf_tpl = choose_longform(recording.stem)
            self.log(f"[4/4] long-form template: {lf_tpl['name']}")
            chunks = lf.plan([MatchInput(c, a) for c, a in zip(clips, analyses)], work, voice=None,  # no narrator in the long-form
                             template=lf_tpl,
                             session_name=recording.stem)
            if plan_only:
                man.longform = {"status": "planned", "chunks": [c.name for c in chunks],
                                "duration": round(sum(c.edl.duration for c in chunks), 1)}
            else:
                self.log("[4/4] long-form (chunked; unchanged chunks are reused) ...")
                man.longform = {**lf.render(chunks, work, dest, log=self.log), "status": "done"}
        man.finished_at = time.time()
        self._save(man, sdir)
        self.log(f"done in {(time.time() - t0) / 60:.1f} min -> {sdir}")
        return man

    @staticmethod
    def _save(man: SessionManifest, sdir: Path) -> None:
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "session.json").write_text(json.dumps(asdict(man), indent=2), encoding="utf-8")


def suggest_title(edl_path: Path) -> str:
    """Honest Shorts title from the edit's own hook text (no outcome claims)."""
    from motion.timeline import EditDecisionList

    edl = EditDecisionList.load(edl_path)
    texts = [o.params.get("text", "") for o in edl.overlays if o.kind == "text" and o.start < 3.0]
    hook = " ".join(t for t in texts[:2] if t).title()
    return (hook[:80] + " #Shorts") if hook else "Clash Royale #Shorts"


def content_key(*parts) -> str:
    """Hash of everything an output depends on (file contents + settings)."""
    h = hashlib.sha1()
    for p in parts:
        h.update(p.read_bytes() if isinstance(p, Path) else str(p).encode())
    return h.hexdigest()[:16]


def stale(output: Path, key: str) -> bool:
    """True if `output` is missing or was produced from different inputs."""
    k = output.with_name(output.name + ".key")
    return not (output.is_file() and k.is_file() and k.read_text(encoding="utf-8").strip() == key)


def mark(output: Path, key: str) -> None:
    output.with_name(output.name + ".key").write_text(key, encoding="utf-8")


def newest_incoming() -> Path | None:
    inbox = ROOT / "gameplay" / "incoming"
    vids = sorted(inbox.glob("*.mp4"), key=lambda p: p.stat().st_mtime) if inbox.is_dir() else []
    return vids[-1] if vids else None
