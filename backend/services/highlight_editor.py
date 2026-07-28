"""Gaming-highlights editor (Phase 3.1 + 3.2): story-arc cuts, original audio.

The pivot from "AI documentary" to "gaming highlight editor". The analyzer's real
event timestamps (`gameplay_analysis.json`) drive the editing; the ORIGINAL Clash
Royale audio is kept — no TTS anywhere in this path.

The reel is a STORY, not a chronological summary, built around the deck's
signature win condition (default: rocket; parameterized so Hog/Miner/Graveyard
archetypes generalize later):

    HOOK   — open immediately on the first signature play (tight window)
    BEAT   — each middle play: ~1-2s before placement, launch, impact, aftermath
    FLASH  — a sub-2s phase splash (Double Elixir / Overtime) inserted only when
             the phase change falls BETWEEN plays (never its own long clip)
    HERO   — the final signature play gets the longest window (the payoff)
    VICTORY— the match ENDING closes the reel (the clock stopping, then the result)

Every window is bounded by the battle itself, recovered from the match clock (see
`_battle_window`). A match clip runs from the loading screen to past the crowns
banner — right for the long-form, but a 40s reel that inherits that pre/post-roll
opens on the arena fading in and ends on the app returning to the lobby.

Everything stays chronological (no reordering — honest editing), hard cuts only
(fast transitions/effects are the next slice; clip `role`s exist so that slice
can style each beat differently). Fully additive: the narrated pipeline is
untouched, and this module reads the analysis JSON as a dict (never imports the
analyzer package).
"""

from __future__ import annotations

import logging
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import Settings, get_settings
from backend.models import HighlightClip, HighlightPlan, HighlightRole

logger = logging.getLogger(__name__)

# Play-detection confirms a card ~1-2s AFTER the real placement, so the actual
# action sits BEFORE the recorded timestamp; windows lead with that in mind.
_HOOK_PRE_S, _HOOK_POST_S = 2.0, 3.5     # open right on the action
_BEAT_PRE_S, _BEAT_POST_S = 2.5, 3.0     # placement -> launch -> impact -> 1s after
_HERO_PRE_S, _HERO_POST_S = 2.5, 5.0     # the payoff breathes a little longer
_FLASH_PRE_S, _FLASH_POST_S = 0.5, 1.2   # phase splash: blink-and-it's-gone
_VICTORY_LEAD_S, _VICTORY_TAIL_S = 1.0, 3.0  # the match ENDING, around the clock
_MERGE_GAP_S = 0.25                      # near-adjacent windows fuse into one beat
_MIN_CLIP_S = 0.75                       # shorter than this is a flicker, not a beat
_MAX_REEL_S = 45.0                       # Shorts budget
_CRF = 20

# Cards whose plays read as a MOMENT on screen: win conditions that commit to a
# push, and heavy spells that visibly detonate. Plain frequency is the wrong
# signal for choosing what a reel is about -- cheap cycle cards dominate it.
# Measured on the reference matches, frequency picked "suspicious-bush" and
# "the-log" (played 10-11x each, visually nothing) over the cards the deck
# actually wins with. Lives here, in the editing layer, because both the reel
# selection and the published metadata need it and neither may import the other.
HIGHLIGHT_CARDS = frozenset({
    # Win conditions.
    "hog-rider", "royal-giant", "giant", "golem", "electro-giant", "goblin-giant",
    "miner", "graveyard", "balloon", "lava-hound", "x-bow", "mortar",
    "goblin-barrel", "skeleton-barrel", "ram-rider", "battle-ram", "wall-breakers",
    "elixir-golem", "goblin-drill", "royal-hogs", "three-musketeers",
    # Heavy / dramatic spells and tanks.
    "rocket", "lightning", "fireball", "poison", "earthquake",
    "sparky", "mega-knight", "pekka", "electro-dragon", "inferno-dragon",
})


# Viewer-facing card names for labels ("rocket" -> "ROCKET").
def _card_label(slug: str) -> str:
    return slug.replace("-", " ").upper()


class HighlightError(ValueError):
    """Raised when a highlight edit cannot be built or rendered."""


class HighlightEditor:
    """Builds and renders a story-arc highlight reel around a signature card."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    # -- Planning (pure) ----------------------------------------------------- #

    def build(
        self,
        analysis: dict[str, Any],
        video: Path,
        *,
        signature_card: str | None = "rocket",
        cards: set[str] | None = None,
    ) -> HighlightPlan:
        """Select the story beats and their event-synced windows (no I/O).

        Pass ``cards`` to summarise a match across several cards -- the plays that
        actually decide a game, its win conditions and spells -- instead of
        repeating one card. Each clip is then labelled with its own card, so the
        reel reads as "what happened in this match" rather than "every time I
        played X". ``signature_card`` keeps the original single-card behaviour.
        """
        if not isinstance(analysis, dict) or "events" not in analysis:
            raise HighlightError(
                "not a gameplay analysis (missing 'events'); pass a "
                "gameplay_analysis.json produced by the analyzer"
            )
        duration = float(analysis.get("duration_seconds") or 0.0)
        wanted = cards if cards else ({signature_card} if signature_card else set())
        # The clip is longer than the battle (see _battle_window) and detection
        # sometimes fires on a card the player never held (see _trusted_cards);
        # either one hijacks the HOOK, which is by definition the FIRST play.
        battle_start, battle_end = _battle_window(analysis, duration)
        trusted = _trusted_cards(analysis)
        plays: list[tuple[float, str]] = []
        for event in analysis.get("events", []):
            card = event.get("card")
            if card not in wanted or card not in trusted:
                continue
            ts = float(event.get("timestamp_seconds") or 0.0)
            if battle_start <= ts <= battle_end:
                plays.append((ts, card))
        plays.sort()
        if not plays:
            named = ", ".join(sorted(wanted)) or "(none)"
            raise HighlightError(
                f"no plays of {named} found between {battle_start:.0f}s and "
                f"{battle_end:.0f}s (the battle itself); pick a card with --card"
            )

        windows = _story_windows(
            plays, _phase_changes(analysis), duration, (battle_start, battle_end)
        )
        clips = [
            HighlightClip(
                index=i,
                role=w["role"],
                event_timestamp_seconds=round(w["ts"], 3),
                card=w["card"],
                phase=w["phase"],
                label=w["label"],
                source_start_seconds=round(w["start"], 3),
                source_end_seconds=round(w["end"], 3),
                duration_seconds=round(w["end"] - w["start"], 3),
            )
            for i, w in enumerate(windows)
        ]
        return HighlightPlan(
            generated_at=datetime.now(timezone.utc),
            source_analysis=str(analysis.get("video", video.name)),
            video=str(video),
            clip_count=len(clips),
            total_duration_seconds=round(sum(c.duration_seconds for c in clips), 3),
            clips=clips,
        )

    def save(self, plan: HighlightPlan, destination: Path | None = None) -> Path:
        """Persist the highlight plan as JSON."""
        dest = destination or self._settings.edited_dir / f"{Path(plan.video).stem}.highlight_plan.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        logger.info("Saved highlight plan (%d clips) to %s", plan.clip_count, dest)
        return dest

    # -- Render (FFmpeg) ----------------------------------------------------- #

    def render(
        self,
        plan: HighlightPlan,
        video: Path,
        output: Path | None = None,
        *,
        effects: bool = True,
        memes: bool = True,
    ) -> Path:
        """Cut the planned windows from ``video`` and concat, keeping game audio.

        With ``effects`` (default), each clip additionally gets its role's edit
        recipe (zoom/shake/flash/callout) from the Effects Engine. With ``memes``
        (default, and only when ``effects`` is on), a recipe's ``meme`` effect
        splices a meme-video interrupt in after that clip — the game freezes while
        the meme plays, then the reel resumes.
        """
        if not plan.clips:
            raise HighlightError("highlight plan has no clips to render")
        if not video.is_file():
            raise HighlightError(f"gameplay video not found: {video}")

        dest = output or self._settings.edited_dir / f"{video.stem}.highlight.mp4"
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Absolute video/dest because ffmpeg runs with cwd = project root: the
        # callout's fontfile must be a RELATIVE, colon-free path (this ffmpeg's
        # filter parser splits on the drive ':' even inside quotes - the same
        # Windows gotcha the 8B subtitle burn hit).
        argv = self._ffmpeg_argv(
            plan, video.resolve(), dest.resolve(), effects=effects, memes=memes
        )

        logger.info("Rendering highlight reel (%d clips) -> %s", plan.clip_count, dest)
        started = time.perf_counter()
        completed = subprocess.run(
            argv, capture_output=True, text=True, cwd=str(self._settings.project_root)
        )
        elapsed = time.perf_counter() - started
        if completed.returncode != 0:
            tail = (completed.stderr or "").strip()[-2000:]
            raise HighlightError(f"FFmpeg failed (exit {completed.returncode}).\n{tail}")
        logger.info(
            "Rendered highlight reel: %.1fs in %.1fs", plan.total_duration_seconds, elapsed
        )
        return dest

    def _ffmpeg_argv(
        self,
        plan: HighlightPlan,
        video: Path,
        dest: Path,
        *,
        effects: bool = True,
        memes: bool = True,
    ) -> list[str]:
        """One filter_complex trim+concat over a single source; keeps V+A.

        With effects, per-clip video chains come from the Editing Language, meme
        SFX are mixed OVER the concatenated game audio (never replacing it), and
        meme-video interrupts (freeze + overlay/cutaway) are spliced between clips.
        """
        chains: dict[int, str] = {}
        sfx_cues: list = []
        meme_cues: list = []
        width, height, fps = self._probe_video(video)
        if effects:
            # Imported lazily; recipes are data in backend/recipes/.
            from backend.services.effects_engine import EffectsEngine, EffectsError

            try:
                engine = EffectsEngine()
                # Seed the variant cycling from the video so it's reproducible
                # yet differs across matches.
                seed = engine.stable_seed(Path(plan.video).stem)
                chains, sfx_cues, meme_cues = engine.plan_chains(
                    plan.clips, width, height, seed=seed, memes=memes
                )
            except EffectsError as exc:
                raise HighlightError(f"effects engine: {exc}") from exc

        # A meme interrupt inserts a whole segment into the concat, so its audio
        # must share the meme files' format; normalise every clip's audio too.
        norm = bool(meme_cues)
        anorm = "aresample=48000,aformat=channel_layouts=stereo"

        # Resolve each meme's input file. 'subject' memes are AI-matted first
        # (background removed) into a cached alpha video, reused across cues.
        meme_files: list[Path] = []
        if any(c.mode == "subject" for c in meme_cues):
            from backend.services.meme_matte import MemeMatteError, MemeMatteService

            matter = MemeMatteService(self._settings)
            for cue in meme_cues:
                if cue.mode == "subject":
                    try:
                        meme_files.append(
                            matter.matte(cue.file, duration=cue.duration, fps=cue.fps)
                        )
                    except MemeMatteError as exc:
                        raise HighlightError(f"meme matte: {exc}") from exc
                else:
                    meme_files.append(cue.file)
        else:
            meme_files = [c.file for c in meme_cues]

        inputs = ["-i", str(video)]
        # Each meme cue is one extra input (indices 1..M), in cue order.
        meme_input: dict[int, int] = {}
        for j, cue in enumerate(meme_cues):
            inputs += ["-i", str(meme_files[j])]
            meme_input[j] = 1 + j
        memes_after: dict[int, list[int]] = {}
        for j, cue in enumerate(meme_cues):
            memes_after.setdefault(cue.after_index, []).append(j)

        parts: list[str] = []
        labels: list[str] = []
        for i, clip in enumerate(plan.clips):
            s, e = clip.source_start_seconds, clip.source_end_seconds
            fx = chains.get(i, "")
            parts.append(f"[0:v]trim=start={s}:end={e},setpts=PTS-STARTPTS{fx}[v{i}]")
            atail = f",{anorm}" if norm else ""
            parts.append(f"[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS{atail}[a{i}]")
            labels.append(f"[v{i}][a{i}]")
            for j in memes_after.get(i, []):
                seg_parts, seg_label = self._meme_segment(
                    j, meme_cues[j], meme_input[j], width, height, fps, anorm
                )
                parts.extend(seg_parts)
                labels.append(seg_label)

        n = len(plan.clips) + len(meme_cues)
        audio_out = "[gamea]" if sfx_cues else "[outa]"
        parts.append("".join(labels) + f"concat=n={n}:v=1:a=1[outv]{audio_out}")

        if sfx_cues:
            # SFX positions are in the PRE-meme reel timeline; a meme spliced in
            # earlier pushes every later SFX back by its duration. Precompute the
            # reel time at each clip's end to know which side of a splice a cue is.
            clip_end_reel: list[float] = []
            acc = 0.0
            for c in plan.clips:
                acc += c.duration_seconds
                clip_end_reel.append(round(acc, 3))

            def meme_shift(pos: float) -> float:
                extra = 0.0
                for cue in meme_cues:
                    if pos >= clip_end_reel[cue.after_index] - 1e-6:
                        extra += cue.duration
                return extra

            # Each cue = one extra input, resampled to a common format, delayed to
            # its (shifted) reel position, and volume-scaled; then amix over the
            # game audio (normalize=0 keeps game audio full) with a limiter.
            parts.append(f"[gamea]{anorm}[game0]")
            mix_labels = ["[game0]"]
            sfx_start = 1 + len(meme_cues)
            for off, cue in enumerate(sfx_cues):
                idx = sfx_start + off
                inputs += ["-i", str(cue.file)]
                position = cue.position_seconds + meme_shift(cue.position_seconds)
                delay_ms = int(round(position * 1000))
                parts.append(
                    f"[{idx}:a]{anorm},"
                    f"volume={cue.volume:.2f},adelay={delay_ms}|{delay_ms}[s{idx}]"
                )
                mix_labels.append(f"[s{idx}]")
            parts.append(
                "".join(mix_labels)
                + f"amix=inputs={len(mix_labels)}:normalize=0:duration=first,"
                "alimiter=limit=0.95[outa]"
            )

        filtergraph = ";".join(parts)
        return [
            self._settings.ffmpeg_path, "-y", *inputs,
            "-filter_complex", filtergraph,
            "-map", "[outv]", "-map", "[outa]",
            "-c:v", "libx264", "-crf", str(_CRF), "-preset", "veryfast",
            "-c:a", "aac", "-b:a", "192k",
            str(dest),
        ]

    def _meme_segment(
        self,
        j: int,
        cue: Any,
        midx: int,
        width: int,
        height: int,
        fps: float,
        anorm: str,
    ) -> tuple[list[str], str]:
        """FFmpeg parts for one meme interrupt; returns (parts, "[vmj][amj]").

        ``subject`` overlays a pre-matted alpha video (AI background removal) over
        a frozen game frame; ``overlay`` chroma-keys the subject over the frozen
        frame; ``cutaway`` scales the meme to fill the canvas (letterboxed). The
        meme's own audio plays during the interrupt.
        """
        d = cue.duration
        vlabel, alabel = f"[vm{j}]", f"[am{j}]"
        parts: list[str] = []
        if cue.mode in ("subject", "overlay"):
            ft = cue.freeze_at_seconds
            # Hold a single game frame for the meme's length (the freeze).
            parts.append(
                f"[0:v]trim=start={ft:.3f}:end={ft + 0.05:.3f},setpts=PTS-STARTPTS,"
                f"loop=loop=-1:size=1:start=0,fps={fps:g},"
                f"trim=duration={d:.3f},setpts=PTS-STARTPTS[mbg{j}]"
            )
            if cue.mode == "subject":
                # Input already carries alpha (background removed); just scale.
                parts.append(
                    f"[{midx}:v]trim=duration={d:.3f},setpts=PTS-STARTPTS,fps={fps:g},"
                    f"scale={width}:-2[mfg{j}]"
                )
            else:  # overlay — key out the background live.
                parts.append(
                    f"[{midx}:v]trim=duration={d:.3f},setpts=PTS-STARTPTS,fps={fps:g},"
                    f"scale={width}:-2,"
                    f"colorkey=color={cue.key_color}:similarity={cue.similarity:.3f}"
                    f":blend={cue.blend:.3f},despill=type=green:mix=1[mfg{j}]"
                )
            parts.append(f"[mbg{j}][mfg{j}]overlay=(W-w)/2:(H-h)/2,setsar=1{vlabel}")
        else:  # cutaway — full-frame takeover, letterboxed to the canvas.
            parts.append(
                f"[{midx}:v]trim=duration={d:.3f},setpts=PTS-STARTPTS,fps={fps:g},"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1{vlabel}"
            )
        parts.append(
            f"[{midx}:a]atrim=duration={d:.3f},asetpts=PTS-STARTPTS,{anorm},"
            f"volume={cue.volume:.2f}{alabel}"
        )
        return parts, f"{vlabel}{alabel}"

    def _probe_video(self, video: Path) -> tuple[int, int, float]:
        """Source width, height, fps via ffprobe (needed by effects + memes)."""
        import json as _json

        completed = subprocess.run(
            [
                self._settings.ffprobe_path, "-v", "quiet", "-print_format", "json",
                "-show_streams", "-select_streams", "v", str(video),
            ],
            capture_output=True, text=True,
        )
        try:
            stream = _json.loads(completed.stdout)["streams"][0]
            num, _, den = str(stream.get("r_frame_rate", "60/1")).partition("/")
            fps = float(num) / float(den) if den and float(den) else float(num)
            return int(stream["width"]), int(stream["height"]), fps
        except (ValueError, KeyError, IndexError, ZeroDivisionError) as exc:
            raise HighlightError(f"could not probe video: {video}") from exc


# --------------------------------------------------------------------------- #
# Story construction (pure)
# --------------------------------------------------------------------------- #
# A phase/multiplier change only counts when SUSTAINED this many consecutive
# timeline states (~seconds). Real phases last minutes; the match-intro screen
# can misread as "overtime" for a couple of unreadable frames (seen in game_01
# at t=2-3s, timer confidence 0.0) and must not become a flash.
_SUSTAIN_STATES = 5

# Battle-window recovery, all measured against the reference sessions.
_MATCH_CLOCK_S = 180.0      # a match opens on 3:00
_CLOCK_LEAD_MAX_S = 10.0    # how far back the opening clock may be extrapolated
_CLOCK_DRIFT_S = 2.0        # tolerated wobble between the clock and wall time
_MIN_CORROBORATING_PLAYS = 2  # a card seen played only once needs the deck to vouch


def _trusted_cards(analysis: dict[str, Any]) -> set[str]:
    """Cards whose detected plays the reel is willing to act on.

    Play detection occasionally fires on a card the player does not even hold --
    measured: a ``golem`` at match score 15 in a Miner cycle deck, on the second
    the arena faded in, and a ``poison`` at 17 during a loading screen. Because
    the HOOK is by definition the FIRST play, one such phantom decides where the
    whole short opens, which is how reels came to start on the match intro.

    A play needs one of two corroborations, either of which a single bad frame
    match cannot fake:

    * **The detected deck.** Built from ~100-200 observations per card, so it is
      far more trustworthy than any one frame. It cannot vouch for a card it
      missed, though: the read comes back 7-of-8 often enough to matter.
    * **A repeat.** Across the reference sessions every phantom was played
      exactly once, while real cards recur -- so a second play covers the card
      the deck read dropped, and the two signals together leave no gap.

    With neither available (no deck, nothing played twice) nothing is vetoed --
    a reel with unverifiable timings still beats no reel at all.
    """
    trusted = {
        c["slug"]
        for c in ((analysis.get("player_deck") or {}).get("cards") or [])
        if c.get("slug")
    }
    counts = Counter(
        e["card"] for e in (analysis.get("events") or []) if e.get("card")
    )
    trusted |= {c for c, n in counts.items() if n >= _MIN_CORROBORATING_PLAYS}
    return trusted or set(counts)


def _battle_window(analysis: dict[str, Any], duration: float) -> tuple[float, float]:
    """``(start, end)`` of the actual battle inside a match clip.

    A match clip deliberately opens on the loading screen and runs past the
    crowns banner -- that pre/post-roll is what makes the long-form watchable --
    so a clip's ``[0, duration]`` is NOT the battle. Measured on the reference
    sessions the clips carry 2-5s of intro and 5-14s of result screen. A 40s reel
    has no room for either, and both were showing up: reels opened on the arena
    fading in and closed on the app returning to the lobby.

    The boundary is the match clock -- the same signal the splitter uses to find
    matches in the first place. Two properties of that signal shape the rules:

    * It is only legible once the arena is up (first reading is 2:57/2:58, never
      3:00), so the start extrapolates back to a full clock.
    * It does not stop when the match does. It FREEZES on screen (measured: held
      at 1:05 for 5s over the result screen) and misreads over the confetti (an
      impossible "6:00"). So the end is the last reading still ticking down in
      step with wall time, and readings are chained against a fixed anchor rather
      than their predecessor so a frozen clock cannot creep forward.
    """
    clock = [
        (float(s["timestamp_seconds"]), float(s["time_remaining_seconds"]), s.get("phase"))
        for s in (analysis.get("match_states") or [])
        if s.get("time_remaining_seconds") is not None
        # A Clash Royale clock never exceeds 3:00; anything above is a misread.
        and 0.0 <= float(s["time_remaining_seconds"]) <= _MATCH_CLOCK_S
    ]
    if not clock:
        # No readable clock -- an older analysis, or an uncalibrated profile.
        # Nothing to bound the reel with, so fall back to the whole clip.
        return 0.0, duration if duration else float("inf")

    first_ts, first_sec, _ = clock[0]
    start = max(0.0, first_ts - min(max(_MATCH_CLOCK_S - first_sec, 0.0), _CLOCK_LEAD_MAX_S))

    anchor_ts, anchor_sec, anchor_phase = clock[0]
    end = first_ts
    for ts, sec, phase in clock[1:]:
        if abs(sec - (anchor_sec - (ts - anchor_ts))) <= _CLOCK_DRIFT_S:
            end = ts
        elif phase == "overtime" and anchor_phase != "overtime":
            # Overtime restarts the clock, and it is the ONLY legitimate reset:
            # a jump back to "regulation" is the result screen misreading, which
            # is exactly what used to drag the window to the end of the clip.
            anchor_ts, anchor_sec, anchor_phase = ts, sec, phase
            end = ts

    # A card cannot be played after the match is over, so a play past the clock
    # means the clock read failed, not that the play is spurious -- trust the
    # play. (Seen on a clip where the splitter fused two matches into one: the
    # clock restarts mid-clip, and without this the reel would stop halfway.)
    trusted = _trusted_cards(analysis)
    last_play = max(
        (
            float(e.get("timestamp_seconds") or 0.0)
            for e in analysis.get("events") or []
            if e.get("card") in trusted
        ),
        default=0.0,
    )
    end = max(end, last_play)
    return start, min(end, duration) if duration else end


def _phase_changes(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """First sustained Double-Elixir switch + Overtime start, from the 2G timeline."""
    states = analysis.get("match_states") or []

    def first_sustained(pred) -> float | None:
        run_start: float | None = None
        run_len = 0
        for state in states:
            if pred(state):
                if run_len == 0:
                    run_start = float(state.get("timestamp_seconds") or 0.0)
                run_len += 1
                if run_len >= _SUSTAIN_STATES:
                    return run_start
            else:
                run_len = 0
        return None

    changes: list[dict[str, Any]] = []
    double_ts = first_sustained(
        lambda s: s.get("phase") == "regulation" and s.get("elixir_multiplier") == 2
    )
    if double_ts is not None:
        changes.append({"ts": double_ts, "label": "DOUBLE ELIXIR", "phase": "regulation"})
    overtime_ts = first_sustained(lambda s: s.get("phase") == "overtime")
    if overtime_ts is not None:
        changes.append({"ts": overtime_ts, "label": "OVERTIME", "phase": "overtime"})
    return changes


def _story_windows(
    plays: list[tuple[float, str]],
    phase_changes: list[dict[str, Any]],
    duration: float,
    battle: tuple[float, float],
) -> list[dict[str, Any]]:
    """Arrange hook/beats/hero/victory + phase flashes into merged windows.

    ``plays`` is ``(timestamp, card)`` so a reel can span several cards; each
    window is labelled with the card that was actually played at that moment.

    ``battle`` bounds every window (see :func:`_battle_window`). Windows lead and
    trail their event by seconds, so without it the opening beat reaches back
    into the loading screen and the closing one runs on into the lobby -- the
    clip has both, on purpose, but a short cannot afford either.
    """
    battle_start, battle_end = battle
    # The reel may run just past the final second -- the tower falling and
    # "Match Over" are the payoff -- but no further.
    limit = battle_end + _VICTORY_TAIL_S
    if duration:
        limit = min(duration, limit)

    raw: list[dict[str, Any]] = []

    # Hook = first play, tight. Hero = last play, longer. Middles = beats.
    for i, (ts, card) in enumerate(plays):
        label = _card_label(card)
        if i == 0:
            role, pre, post, lab = HighlightRole.HOOK, _HOOK_PRE_S, _HOOK_POST_S, label
        elif i == len(plays) - 1:
            role, pre, post, lab = HighlightRole.HERO, _HERO_PRE_S, _HERO_POST_S, f"FINAL {label}"
        else:
            role, pre, post, lab = HighlightRole.BEAT, _BEAT_PRE_S, _BEAT_POST_S, label
        raw.append(
            {"ts": ts, "role": role, "card": card, "phase": None, "label": lab,
             "start": max(battle_start, ts - pre), "end": min(limit, ts + post)}
        )

    # Merge overlapping/near-adjacent play windows (keeps the earlier clip's
    # label/role; a fused hook+beat still opens the reel correctly).
    raw.sort(key=lambda w: w["start"])
    merged: list[dict[str, Any]] = []
    for w in raw:
        if merged and w["start"] <= merged[-1]["end"] + _MERGE_GAP_S:
            merged[-1]["end"] = max(merged[-1]["end"], w["end"])
            # A hero folded into the previous window keeps the payoff role.
            if w["role"] == HighlightRole.HERO:
                merged[-1]["role"] = HighlightRole.HERO
                merged[-1]["label"] = w["label"]
            continue
        merged.append(w)

    # Phase flashes: only when the change lands BETWEEN reel windows (never
    # before the hook or inside a play window) — a blink insert, not a clip.
    first_start, last_end = merged[0]["start"], merged[-1]["end"]
    for change in phase_changes:
        ts = change["ts"]
        if not (first_start < ts < last_end):
            continue
        if any(w["start"] - _FLASH_PRE_S <= ts <= w["end"] + _FLASH_PRE_S for w in merged):
            continue
        merged.append(
            {"ts": ts, "role": HighlightRole.FLASH, "card": None,
             "phase": change["phase"], "label": change["label"],
             "start": max(battle_start, ts - _FLASH_PRE_S),
             "end": min(limit, ts + _FLASH_POST_S)}
        )

    # The ending closes the reel: the last second of play into the result. It is
    # anchored to the CLOCK, not to the clip -- the clip's final seconds are the
    # app fading back to the lobby, which is what made every reel end on a wait.
    # Starting at last_end keeps it contiguous when the hero already runs into
    # the ending, so the payoff flows straight through instead of replaying.
    victory_start = max(last_end, battle_end - _VICTORY_LEAD_S)
    if limit - victory_start >= _MIN_CLIP_S:
        merged.append(
            {"ts": battle_end, "role": HighlightRole.VICTORY, "card": None,
             "phase": None, "label": "VICTORY",
             "start": victory_start, "end": limit}
        )

    merged.sort(key=lambda w: w["start"])

    # Shorts budget: if over, trim middle BEATs first (hook/hero/victory stay).
    def total() -> float:
        return sum(w["end"] - w["start"] for w in merged)

    while total() > _MAX_REEL_S:
        beats = [w for w in merged if w["role"] == HighlightRole.BEAT]
        if not beats:
            break
        merged.remove(beats[len(beats) // 2])  # drop from the middle outward
    return merged
