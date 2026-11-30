"""One recording in -> every match cut, analysed, 2-3 distinct shorts each + one long-form.

    python -m motion.main session [recording.mp4] [--shorts-per-game 3] [--no-longform] [--plan-only]

Shows an overall completion percentage while it runs (motion/progress.py).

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

    def run(self, recording: Path, *, per_game: int = 3, longform: bool = True, plan_only: bool = False,
            voice: str = "chatterbox-turbo", progress=None) -> SessionManifest:
        from motion.progress import Progress

        pr = progress or Progress()
        self.log = pr.note
        recording = recording.resolve()
        sdir = self.s.output_dir / "sessions" / recording.stem
        mdir = sdir / "matches"
        man = SessionManifest(str(recording), str(sdir))
        t0 = time.time()

        def plan_steps(n: int) -> None:
            """Rough seconds of work per step (measured on this laptop with RAM free)."""
            w = {"split": 150.0}
            for i in range(n):
                w[f"analyze{i}"] = 200.0
            for j in range(n * per_game):
                w[f"short{j}:plan"] = 120.0
                w[f"short{j}:render"] = 0.0 if plan_only else 500.0
            if longform:
                w["long:plan"] = 100.0
                w["long:render"] = 0.0 if plan_only else 1000.0 * n
                w["long:join"] = 0.0 if plan_only else 60.0
            pr.set_steps(w)

        # 1. split
        clips = sorted(mdir.glob("*.mp4"))
        plan_steps(len(clips) or 3)
        if not clips:
            pr.update("split", 0.0, f"splitting {recording.name} into matches")
            mdir.mkdir(parents=True, exist_ok=True)
            self._analyzer("split", str(recording), "--profile", self.profile, "-o", str(mdir))
            clips = sorted(mdir.glob("*.mp4"))
        if not clips:
            raise RuntimeError("no matches found in the recording")
        plan_steps(len(clips))
        pr.update("split", 1.0, f"{len(clips)} match(es) found")

        # 2. analyze
        analyses = []
        for i, c in enumerate(clips):
            ap = ROOT / "gameplay" / "analysis" / f"{c.stem}.gameplay_analysis.json"
            if not ap.is_file():
                pr.update(f"analyze{i}", 0.0, f"analyzing match {i + 1}/{len(clips)} (cards, clock, elixir)")
                self._analyzer("analyze", str(c), "--profile", self.profile, "--sample-fps", "1.0")
            analyses.append(ap)
            man.matches.append({"clip": str(c), "analysis": str(ap)})
            pr.update(f"analyze{i}", 1.0)

        # 3. shorts
        from motion.compositor import Compositor
        from motion.director import Director

        comp, director = Compositor(self.s), Director(self.s)
        hooks_used: set[str] = set()  # no two shorts of a session share a hook or a look
        from motion.templates import choose_longform, choose_shorts

        jobs = [(g + 1, tpl) for g, picks in enumerate(choose_shorts(recording.stem, len(clips), per_game))
                for tpl in picks]
        for j, (game, tpl) in enumerate(jobs):
            clip, ap = clips[game - 1], analyses[game - 1]
            name = f"game{game:02d}_{tpl['id'].replace('.', '_')}"
            label = f"game {game}/{len(clips)} short {j % per_game + 1}/{per_game} [{tpl['name']}]"
            out = sdir / "shorts" / f"{name}.mp4"
            edl_path = out.with_suffix(".edl.json")
            entry = {"game": game, "template": tpl["id"], "template_name": tpl["name"], "format": tpl["format"],
                     "narrator": f"{tpl['timbre']} ({tpl['voice_fx']})", "output": str(out), "edl": str(edl_path)}
            try:
                # plan again whenever the analysis, template or voice changed (not just when missing)
                plan_key = content_key(ap, clip.name, tpl["id"], voice, "plan-v10",
                                       *([json.dumps(tpl["clips"], sort_keys=True)] if tpl.get("clips") else []))
                if stale(edl_path, plan_key):
                    pr.update(f"short{j}:plan", 0.0, f"{label}: planning + narrator voice")
                    edl = director.direct(json.loads(ap.read_text(encoding="utf-8")), clip,
                                          voice=None if voice == "none" else voice,
                                          shared_hooks=hooks_used, template=tpl,
                                          session=[json.loads(x.read_text(encoding="utf-8")) for x in analyses])
                    if voice != "none" and any("voice disabled" in n for n in edl.notes):
                        # never ship a short without its narrator: fail it so the next run retries
                        raise RuntimeError("voice synthesis failed (" + "; ".join(
                            n for n in edl.notes if "voice disabled" in n)[:200] + ") - will retry next run")
                    edl.save(edl_path)
                    mark(edl_path, plan_key)
                pr.update(f"short{j}:plan", 1.0)
                render_key = content_key(edl_path, *clip_pages_digest(edl_path))
                if not plan_only and stale(out, render_key):
                    from motion.timeline import EditDecisionList

                    pr.update(f"short{j}:render", 0.0, f"{label}: rendering")
                    edl = EditDecisionList.load(edl_path)
                    comp.render(edl, Path(edl.source), out,
                                on_fraction=lambda f, k=f"short{j}:render": pr.update(k, f))
                    mark(out, render_key)
                pr.update(f"short{j}:render", 1.0)
                entry["title"] = suggest_title(edl_path)
                entry["status"] = "planned" if plan_only else "done"
            except Exception as exc:  # one failed short must not sink the batch
                entry["status"] = f"failed: {exc}"
                self.log(f"      !! {name}: {exc}")
                pr.update(f"short{j}:plan", 1.0)
                pr.update(f"short{j}:render", 1.0)
            man.shorts.append(entry)
            self._save(man, sdir)

        # 4. long-form
        if longform:
            from motion.longform import LongformDirector, MatchInput

            lf = LongformDirector(self.s)
            work = sdir / "longform_work"
            dest = sdir / f"{recording.stem}.longform.mp4"
            lf_tpl = choose_longform(recording.stem)
            pr.update("long:plan", 0.0, f"long-form: planning [{lf_tpl['name']}]")
            chunks = lf.plan([MatchInput(c, a) for c, a in zip(clips, analyses)], work,
                             voice=None,  # no narrator in the long-form
                             template=lf_tpl, session_name=recording.stem)
            pr.update("long:plan", 1.0)
            if plan_only:
                man.longform = {"status": "planned", "chunks": [c.name for c in chunks],
                                "duration": round(sum(c.edl.duration for c in chunks), 1)}
            else:
                pr.update("long:render", 0.0, "long-form: rendering (unchanged parts are reused)")
                res = lf.render(chunks, work, dest, log=lambda m: None,
                                on_fraction=lambda f: pr.update("long:render", f))
                pr.update("long:join", 1.0, "long-form: joined + loudness checked")
                man.longform = {**res, "template": lf_tpl["id"], "template_name": lf_tpl["name"],
                                "chapters_file": str(dest.with_suffix(".chapters.txt")), "status": "done"}
        man.finished_at = time.time()
        self._save(man, sdir)
        pr.finish(f"videos ready in {(time.time() - t0) / 60:.0f} min -> {sdir}")
        return man

    @staticmethod
    def _save(man: SessionManifest, sdir: Path) -> None:
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "session.json").write_text(json.dumps(asdict(man), indent=2), encoding="utf-8")


def suggest_title(edl_path: Path) -> str:
    """Honest Shorts title from the edit's own hook text (no outcome claims)."""
    from motion.timeline import EditDecisionList

    edl = EditDecisionList.load(edl_path)
    texts = []
    for o in edl.overlays:
        if o.start >= 3.0:
            continue
        if o.kind == "text":
            texts.append(o.params.get("text", ""))
        elif o.kind == "clip":  # a hook drawn by an external clip keeps its words in the props
            props = o.params.get("clip", {}).get("props", {})
            texts += [props.get("top", ""), props.get("bottom", "")]
    hook = " ".join(t for t in texts[:2] if t).title()
    return (hook[:80] + " #Shorts") if hook else "Clash Royale #Shorts"


def clip_pages_digest(edl_path: Path) -> list[str]:
    """Digests of the HTML clip pages an EDL uses: editing a page must re-render the video
    even though the EDL bytes did not change."""
    from motion import clips
    from motion.config import get_settings

    raw = json.loads(edl_path.read_text(encoding="utf-8"))
    pages = sorted({o["params"]["clip"]["page"] for o in raw.get("overlays", [])
                    if o.get("kind") == "clip" and o["params"].get("clip", {}).get("engine", "html") == "html"})
    s = get_settings()
    return [clips._tree_digest(clips.resolve_page(p, s).parent) for p in pages]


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
