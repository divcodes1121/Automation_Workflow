"""Motion CLI.

    python -m motion.main short  <analysis.json> <match.mp4> [-o out.mp4] [--draft] [--target 42]
    python -m motion.main plan   <analysis.json> <match.mp4> [-o edl.json]
    python -m motion.main render <edl.json> [-o out.mp4] [--draft]
    python -m motion.main stills <edl.json> --at 1.0,5.5,12 [-o dir]
    python -m motion.main sfx    <name> [-o file.wav]       (audition a synth)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

import typer

from motion.config import get_settings

app = typer.Typer(add_completion=False, help="Motion-graphics editor for Clash Royale Shorts.")


@app.callback()
def _root() -> None:
    """Motion: data-driven gameplay edits."""


def _template(tid: Optional[str]):
    if not tid:
        return None
    from motion.templates import catalog

    cat = catalog()
    if tid not in cat:
        typer.echo(f"unknown template {tid!r}; see `python -m motion.main templates`")
        raise typer.Exit(2)
    return cat[tid]


def _edl_path(video: Path) -> Path:
    return get_settings().output_dir / f"{video.stem}.motion_edl.json"


@app.command()
def plan(analysis: Path, video: Path, output: Optional[Path] = typer.Option(None, "-o"),
         target: float = typer.Option(45.0, help="Target length in seconds."),
         voice: str = typer.Option("chatterbox-turbo", help="chatterbox-turbo | chatterbox | <kokoro id> | none"),
         music: bool = typer.Option(True, help="Compose an original underscore."),
         voice_ref: Optional[Path] = typer.Option(None, help="10s+ clip of a voice you own, for cloning."),
         timbre: str = typer.Option("am_michael", help="Kokoro timbre cloned into Chatterbox (see library/voices.json)."),
         fx: str = typer.Option("natural", help="natural | caster | stadium | radio | deep"),
         style: str = typer.Option("replay", help="replay | top5 | speedrun"),
         template: Optional[str] = typer.Option(None, help="Template id (see `templates`); overrides style/voice."),
         variant: int = typer.Option(0, help="Re-roll every creative choice on the same footage."),
         hook_clip: Optional[str] = typer.Option(None, help="External clip for the hook (see `clip`), e.g. hook_kinetic.")) -> None:
    """Direct an edit (no render): analysis + match clip -> EDL JSON."""
    from motion.director import direct_file

    edl = direct_file(analysis, video.resolve(), target=target,
                      voice=None if voice.lower() == "none" else voice, music=music,
                      voice_ref=voice_ref, timbre=timbre, fx=fx, style=style, variant=variant,
                      template=_template(template), clips={"hook": hook_clip} if hook_clip else None)
    dest = edl.save(output or _edl_path(video))
    typer.echo(f"EDL: {dest}  ({len(edl.shots)} shots, {len(edl.overlays)} overlays, "
               f"{len(edl.sounds)} sounds, {edl.duration:.1f}s)")
    for note in edl.notes:
        typer.echo(f"  {note}")


@app.command()
def render(edl_path: Path, output: Optional[Path] = typer.Option(None, "-o"),
           draft: bool = typer.Option(False, help="30fps ultrafast preview.")) -> None:
    """Render an EDL to mp4."""
    from motion.compositor import Compositor
    from motion.timeline import EditDecisionList

    edl = EditDecisionList.load(edl_path)
    video = Path(edl.source)
    dest = output or get_settings().output_dir / f"{video.stem}.motion{'_draft' if draft else ''}.mp4"
    res = Compositor().render(edl, video, dest, draft=draft,
                              progress=lambda i, n: typer.echo(f"  shot {i}/{n}"))
    typer.echo(json.dumps(res, indent=2))


@app.command()
def short(analysis: Path, video: Path, output: Optional[Path] = typer.Option(None, "-o"),
          draft: bool = typer.Option(False), target: float = typer.Option(45.0),
          voice: str = typer.Option("chatterbox-turbo"), music: bool = typer.Option(True),
          voice_ref: Optional[Path] = typer.Option(None), timbre: str = typer.Option("am_michael"),
          fx: str = typer.Option("natural")) -> None:
    """Direct + render in one go."""
    plan(analysis, video, None, target, voice, music, voice_ref, timbre, fx)
    render(_edl_path(video), output, draft)


@app.command()
def voices(text: str = typer.Option("Sudden death! Next tower wins.", help="Line to audition."),
           output: Path = typer.Option(Path("motion/cache/voice_audition.wav"), "-o"),
           engine: str = typer.Option("chatterbox", help="chatterbox = every emotion; kokoro = every voice.")) -> None:
    """Audition a line (beep between takes): Chatterbox emotions, or Kokoro voices."""
    import numpy as np

    from motion import sfx as synth
    from motion.media import load_sound, write_wav
    from motion.voice import AUDITION_VOICES, EMOTIONS, VoiceOver

    s = get_settings()
    parts = []
    if engine == "chatterbox":
        takes = [(e, VoiceOver(s, "chatterbox")) for e in EMOTIONS]
        clips = takes[0][1].lines([(text, e) for e, _ in takes])
        names = [e for e, _ in takes]
    else:
        names = AUDITION_VOICES
        clips = [VoiceOver(s, v, 1.1).lines([text])[0] for v in names]
    for v, clip in zip(names, clips):
        parts += [synth.tick(s.sample_rate), np.zeros((int(0.25 * s.sample_rate), 2), np.float32),
                  load_sound(clip.path, s), np.zeros((int(0.6 * s.sample_rate), 2), np.float32)]
        typer.echo(f"  {v}: {clip.duration:.2f}s")
    output.parent.mkdir(parents=True, exist_ok=True)
    write_wav(output, np.concatenate(parts), s.sample_rate)
    typer.echo(f"order: {', '.join(names)} -> {output}")


@app.command()
def music_preview(seconds: float = typer.Option(24.0), seed: int = typer.Option(7),
                  output: Path = typer.Option(Path("motion/cache/music_preview.wav"), "-o")) -> None:
    """Compose a standalone underscore (intro -> build -> groove -> intense -> tail)."""
    from motion.music import compose
    from motion.media import write_wav

    s = get_settings()
    q = seconds / 6
    plan_ = {"seed": seed, "bpm": 140, "anchor": 4 * q, "sections": [
        {"start": 0, "end": q, "level": 1}, {"start": q, "end": 2 * q, "level": 2},
        {"start": 2 * q, "end": 3.5 * q, "level": 3}, {"start": 3.5 * q, "end": 5 * q, "level": 4},
        {"start": 5 * q, "end": seconds, "level": 5}]}
    output.parent.mkdir(parents=True, exist_ok=True)
    write_wav(output, compose(plan_, seconds, s.sample_rate), s.sample_rate)
    typer.echo(str(output))


@app.command()
def stills(edl_path: Path, at: str = typer.Option(..., help="Comma-separated output times."),
           output: Path = typer.Option(Path("motion/cache/stills"), "-o")) -> None:
    """Render single frames at output times (fast look-dev)."""
    from motion.compositor import Compositor
    from motion.timeline import EditDecisionList

    edl = EditDecisionList.load(edl_path)
    times = [float(x) for x in at.split(",") if x.strip()]
    for p in Compositor().stills(edl, Path(edl.source), times, output):
        typer.echo(str(p))


@app.command()
def sfx(name: str, output: Path = typer.Option(Path("motion/cache/sfx_preview.wav"), "-o")) -> None:
    """Write one synthesised sound to a wav to audition it."""
    from motion import sfx as synth
    from motion.media import write_wav

    s = get_settings()
    output.parent.mkdir(parents=True, exist_ok=True)
    write_wav(output, synth.synth(name, s.sample_rate), s.sample_rate)
    typer.echo(str(output))


@app.command()
def session(recording: Optional[Path] = typer.Argument(None, help="Recording with 3-4 matches (default: newest in gameplay/incoming)."),
            shorts_per_game: int = typer.Option(3, help="Shorts per match, each from a different random template."),
            longform: bool = typer.Option(True, help="Also build the long-form session video."),
            plan_only: bool = typer.Option(False, help="Plan every edit (incl. voice) but render nothing."),
            profile: str = typer.Option("iphone_16_pro_max", help="Analyzer calibration profile."),
            voice: str = typer.Option("chatterbox-turbo", help="chatterbox-turbo | chatterbox | none")) -> None:
    """ONE COMMAND: split -> analyze -> N shorts per match -> long-form -> session.json."""
    from motion.session import Session, newest_incoming

    rec = recording or newest_incoming()
    if rec is None:
        typer.echo("no recording given and gameplay/incoming/ is empty")
        raise typer.Exit(2)
    man = Session(profile=profile).run(rec, per_game=shorts_per_game, longform=longform, plan_only=plan_only,
                                       voice=voice)
    typer.echo(f"shorts: {sum(1 for x in man.shorts if x.get('status') in ('done', 'planned'))}/{len(man.shorts)}"
               f"  long-form: {(man.longform or {}).get('status', 'skipped')}")


@app.command(name="longform")
def longform_cmd(matches_dir: Path = typer.Argument(..., help="Folder of per-match clips (analysed)."),
                 output: Optional[Path] = typer.Option(None, "-o"),
                 timbre: str = typer.Option("am_michael"), fx: str = typer.Option("caster"),
                 voice: str = typer.Option("none", help="Narrator for the long-form (default none; shorts keep theirs)."),
                 plan_only: bool = typer.Option(False),
                 template: Optional[str] = typer.Option(None, help="Long-form template id (default: a random one, like `session`).")) -> None:
    """Full-screen long-form video from already-split + analysed matches."""
    from motion.config import ROOT
    from motion.longform import LongformDirector, MatchInput

    clips = sorted(matches_dir.glob("*.mp4"))
    ms = [MatchInput(c, ROOT / "gameplay" / "analysis" / f"{c.stem}.gameplay_analysis.json") for c in clips]
    name = matches_dir.parent.name if matches_dir.name == "matches" else matches_dir.name
    work = get_settings().output_dir / "longform" / name
    from motion.templates import choose_longform

    tpl = _template(template) if template else choose_longform(name)
    lf = LongformDirector()
    chunks = lf.plan(ms, work, voice=None if voice == "none" else voice, timbre=timbre, fx=fx, session_name=name,
                     template=tpl)
    typer.echo(f"template {tpl['id']} ({tpl['name']}); clips {tpl.get('clips') or 'none'}")
    typer.echo(f"{len(chunks)} chunks, {sum(c.edl.duration for c in chunks) / 60:.1f} min planned in {work}")
    if not plan_only:
        res = lf.render(chunks, work, output or get_settings().output_dir / f"{name}.longform.mp4",
                        log=typer.echo)
        typer.echo(json.dumps(res, indent=2))


@app.command()
def gallery(clip: Optional[Path] = typer.Option(None, help="A match clip to preview on (default: newest match)."),
            output: Path = typer.Option(Path("motion/cache/gallery"), "-o")) -> None:
    """Contact sheets of EVERY effect preset and transition, on real gameplay (+ speed check)."""
    from motion.gallery import build

    if clip is None:
        found = sorted(get_settings().output_dir.glob("sessions/*/matches/*.mp4"), key=lambda p: p.stat().st_mtime)
        if not found:
            typer.echo("no match clip found; pass --clip")
            raise typer.Exit(2)
        clip = found[-1]
    rep = build(clip, output)
    typer.echo(f"effects: {rep['effects']}  transitions: {rep['transitions_mix']} two-frame + "
               f"{rep['transitions_half']} single-shot")
    typer.echo(f"  {rep['effects_gallery']}")
    typer.echo(f"  {rep['transitions_gallery']}")
    if rep["slow_over_120ms"]:
        typer.echo(f"  slower than 120 ms/frame: {[n for n, _ in rep['slow_over_120ms']]}")


@app.command()
def templates(theme: Optional[str] = typer.Option(None, help="Only this theme.")) -> None:
    """List the template catalog (16 themes x formats x variants)."""
    from motion.templates import THEMES, catalog

    cat = catalog()
    for tid, t in cat.items():
        if theme and t["theme"] != theme:
            continue
        typer.echo(f"  {tid:34s} {t['name']:32s} look={t['look']:14s} fonts={'/'.join(t['fonts']):12s} "
                   f"voice={t['timbre']} ({t['voice_fx']})")
    typer.echo(f"{len(cat)} templates: {sum(1 for t in cat.values() if t['format'] != 'longform')} shorts + "
               f"{sum(1 for t in cat.values() if t['format'] == 'longform')} long-form, {len(THEMES)} themes")


@app.command()
def clip(name: Optional[str] = typer.Argument(None, help="Clip name (library/clips, library/user/clips) or an .html path. Omit to list."),
         props: str = typer.Option("{}", help="JSON props for the page."),
         dur: float = typer.Option(2.5, help="Clip length in seconds."),
         size: str = typer.Option("1080x680", help="WxH of the clip box."),
         fps: int = typer.Option(60),
         at: str = typer.Option("0.05,0.15,0.3,0.6,1.2,2.0,2.4", help="Times for the contact sheet."),
         background: Optional[Path] = typer.Option(None, help="Image to preview over (default: a checkerboard)."),
         output: Path = typer.Option(Path("motion/cache/clip_preview"), "-o")) -> None:
    """Render an external motion clip (renderer bridge) and write a contact sheet of it."""
    import cv2
    import numpy as np

    from motion import clips, graphics

    s = get_settings()
    if not name:
        for n, p in clips.list_clips(s).items():
            typer.echo(f"  {n:24s} {p.parent}")
        return
    w, h = (int(v) for v in size.lower().split("x"))
    params = {"clip": {"engine": "html", "page": name, "props": json.loads(props), "size": [w, h]}}
    folder = clips.ensure(params, w, h, fps, dur, s, log=typer.echo)
    frames = clips.ClipFrames(folder)
    if background:
        bg = cv2.resize(cv2.imread(str(background)), (w, h))
    else:
        yy, xx = np.mgrid[0:h, 0:w]
        bg = np.where(((yy // 40 + xx // 40) % 2)[..., None] == 0, 70, 105).astype(np.uint8).repeat(3, 2)
    output.mkdir(parents=True, exist_ok=True)
    tiles = []
    for t in (float(x) for x in at.split(",")):
        f = bg.copy()
        graphics.blit(f, frames.at(t), w / 2, h / 2)
        cv2.putText(f, f"t={t:.2f}s", (16, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 255, 255), 2, cv2.LINE_AA)
        tiles.append(cv2.resize(f, (w // 2, h // 2)))
    cols = 3
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    sheet = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
    dest = output / f"{Path(name).stem}_sheet.png"
    cv2.imwrite(str(dest), sheet)
    typer.echo(f"{len(frames)} frames in {folder}\ncontact sheet: {dest}")


@app.command()
def library() -> None:
    """Show how much creative material the library holds."""
    from motion.library import library_stats

    for k, v in library_stats(get_settings().assets).items():
        typer.echo(f"  {k:18s} {v}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    app()
