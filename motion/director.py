"""The editorial brain: gameplay_analysis.json -> EditDecisionList.

Story grammar for a Clash Royale Short - a FAST WHOLE-MATCH REPLAY, hooked:

  COLD OPEN  slow-mo of the match's biggest late moment + a hook line (text +
             voice, word-synced), then a glitch-rewind to the start.
  DECK       the reconstructed player deck pops in.
  SUMMARY    every key moment of the match in order (motion.moments: plays of
             every kind, fights labelled attack/defense, Double Elixir, final 10s,
             Overtime, opponent out of elixir), each at 1x with its own camera
             punch, caption, card pop and sound; the stretches BETWEEN them are
             fast-forwarded on a speed ramp so the whole game is covered.
  CLIMAX     the final key play, speed-ramped into a letterboxed slow-mo.
  RESULT     the game's own result screen + GG.

Every creative choice (caption wording, text style, transition, sound, voice
line) comes from motion/library via the Picker: data-driven, never repeated
within a video, rotated per video. Honesty: nothing claims a winner or anything
the analyzer did not measure; cards the analyzer flags `needs_review` are never
named or shown.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from motion import camera as cam_mod
from motion import graphics as gfx
from motion import moments as M
from motion.config import MotionSettings, get_settings
from motion.library import Picker
from motion.media import probe
from motion.music import solve_bpm
from motion.timeline import EditDecisionList, Overlay, Piece, Shot, SoundCue, Transition
from motion.voice import VoiceOver, VoiceUnavailable

WIN_CONDITIONS = {
    "hog-rider", "royal-giant", "giant", "golem", "electro-giant", "goblin-giant", "miner",
    "graveyard", "balloon", "lava-hound", "x-bow", "mortar", "goblin-barrel", "skeleton-barrel",
    "ram-rider", "battle-ram", "wall-breakers", "elixir-golem", "goblin-drill", "royal-hogs",
    "three-musketeers", "goblinstein", "rune-giant", "boss-bandit",
}
HEAVY_SPELLS = {"rocket", "lightning", "fireball", "poison", "earthquake", "freeze", "graveyard"}
BIG_UNITS = {"pekka", "mega-knight", "sparky", "electro-dragon", "inferno-dragon", "executioner",
             "giant-skeleton", "golden-knight", "archer-queen", "monk", "mighty-miner", "hunter",
             "fisherman", "dark-prince", "prince", "bowler"}

_KENNEY_BOOM = "audio/explosion/kenney_sci-fi-sounds_explosioncrunch_000.ogg"
_MAX_FF_OUT = 1.1      # longest fast-forward stretch on screen before we cut instead
_FF_SPEED = (5.0, 14.0)


def card_weight(card: str, variant: str) -> float:
    w = 3.0 if card in WIN_CONDITIONS else 2.2 if card in HEAVY_SPELLS else 1.6 if card in BIG_UNITS else 0.7
    return w + (0.8 if variant in ("evolution", "hero") else 0.0)


# Champions (same list as analyzer/completeness.py - kept in sync by hand: packages stay isolated)
CHAMPIONS = frozenset({"archer-queen", "golden-knight", "skeleton-king", "mighty-miner", "monk",
                       "phoenix", "little-prince", "goblinstein", "boss-bandit"})


def display_deck(analysis: dict, session: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """Deck to SHOW, laid out by the official Clash Royale slot rules (March 2026 update).

        slot 1  EVOLUTION slot  - evolutions only
        slot 2  HERO slot       - heroes and champions
        slot 3  WILD slot       - an evolution, a hero or a champion
        4-8     normal cards

    Only trusted cards (never a bare needs_review guess). A card the analyzer flagged is still
    shown when it is CORROBORATED: played >= 2 times in this match (each play is its own
    detection), or confirmed unflagged in another match of the same recording session (same
    player, same deck - flags come from GREYED-OUT hand art when elixir is short, which matches
    its template badly). Forms (evo/hero) are pooled across the session. A card ever played as a hero shows
    hero art, one ever played as an evolution shows evo art. Rules are ENFORCED: at most
    3 special cards, 2 evolutions, 2 heroes/champions, 1 champion - a detection that would
    break them is shown in normal art rather than presenting an impossible deck.
    """
    deck = (analysis.get("player_deck") or {}).get("cards", [])
    others = [o for o in (session or []) if o is not analysis]
    confirmed = {c["slug"] for o in others for c in (o.get("player_deck") or {}).get("cards", [])
                 if not c.get("needs_review")}
    played = {}
    for e in analysis.get("events", []):
        played[e.get("card")] = played.get(e.get("card"), 0) + 1
    slugs = [c["slug"] for c in deck
             if not c.get("needs_review") or c["slug"] in confirmed or played.get(c["slug"], 0) >= 2]
    seen: dict[str, set] = {}
    for a in [analysis, *others]:  # forms pooled across the session (same deck)
        for e in a.get("events", []):
            if e.get("card") in slugs:
                seen.setdefault(e.get("card"), set()).add(e.get("variant", "base"))
    plays = {s: sum(1 for e in analysis.get("events", []) if e.get("card") == s) for s in slugs}

    def form(slug: str) -> str:
        v = seen.get(slug, set())
        if "hero" in v:
            return "hero"
        if "evolution" in v:
            return "evolution"
        return "champion" if slug in CHAMPIONS else "base"

    by_use = sorted(slugs, key=lambda x: -plays.get(x, 0))  # most-used special takes the fixed slot
    evos = [x for x in by_use if form(x) == "evolution"]
    heroes = [x for x in by_use if form(x) == "hero"]
    champs = [x for x in by_use if form(x) == "champion"][:1]  # one champion per deck
    slot1 = evos[0] if evos else None
    hero_side = heroes + champs
    slot2 = hero_side[0] if hero_side else None
    wild_pool = [x for x in evos[1:] + hero_side[1:]]
    slot3 = wild_pool[0] if wild_pool else None
    special = [x for x in (slot1, slot2, slot3) if x]
    rest = [x for x in slugs if x not in special]
    ordered: list[str] = []
    for card in (slot1, slot2, slot3):  # slots keep their positions; an empty one holds a normal card
        ordered.append(card if card else (rest.pop(0) if rest else None))
    ordered = [x for x in ordered if x] + rest
    show = {x: ("evolution" if form(x) == "evolution" else "hero" if form(x) == "hero" else "base")
            for x in special}
    return ordered, [show.get(x, "base") for x in ordered]


def play_tag(card: str, variant: str) -> str:
    if variant == "hero":
        return "play_hero"
    if variant == "evolution":
        return "play_evo"
    return "play_wincon" if card in WIN_CONDITIONS else "play_spell" if card in HEAVY_SPELLS else "play_unit"


def card_name(card: str, variant: str = "base") -> str:
    name = card.replace("-", " ").upper().replace("PEKKA", "P.E.K.K.A")
    return ("EVO " + name) if variant == "evolution" else ("HERO " + name) if variant == "hero" else name


def _states(analysis: dict) -> list[dict]:
    return analysis.get("match_states") or []


def _battle_start(analysis: dict) -> float:
    for s in _states(analysis):
        if s.get("time_remaining_seconds") and s.get("timer_confidence", 0) > 0.5:
            return max(0.0, float(s["timestamp_seconds"]) - 1.0)
    return 3.0


def _result_piece(start: float, end: float, show: float = 3.5) -> Piece:
    """The end sequence (Match Over -> crowns -> result screen): real time when short, else an
    eased fast-forward that slows INTO the game's own result screen."""
    span = max(0.1, end - start)
    if span <= show + 0.3:
        return Piece(start, end, span)
    return Piece(start, end, show, curve="out_cubic", gain=0.3)


def battle_end(analysis: dict, end: float) -> float:
    """When the fighting stops: the game FREEZES its clock at the final tower (then plays
    'Match Over', the crowns and the result screen - ~20 s after an overtime kill), and the
    clock vanishes when time runs out. So: the start of the final frozen run of clock readings
    (>= 3 s), else just after the last reading; never later than the old end - 3.4 s guess."""
    st = [s for s in _states(analysis)
          if s.get("time_remaining") and (s.get("timer_confidence") or 0) >= 0.5]
    fallback = end - 3.4
    if not st:
        return fallback
    last = st[-1]["time_remaining"]
    i = len(st) - 1
    while i > 0 and st[i - 1]["time_remaining"] == last:
        i -= 1
    run_from, run_to = float(st[i]["timestamp_seconds"]), float(st[-1]["timestamp_seconds"])
    if run_to - run_from >= 3.0:
        return min(fallback, run_from + 0.3)  # the crowns sequence starts within ~0.5 s
    return min(fallback, run_to + 1.5)


def load_track(info, settings: MotionSettings, cache: Path | None = None) -> cam_mod.ActionTrack:
    """Whole-clip action track, cached next to the motion package."""
    cache = cache or settings.cache_dir / f"{info.path.stem}.track.npz"
    if cache.is_file():
        z = np.load(cache)
        return cam_mod.ActionTrack(z["t"], z["x"], z["y"], z["e"])
    tr = cam_mod.track_action(info, 0.0, info.duration, settings)
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, t=tr.times, x=tr.xs, y=tr.ys, e=tr.energy)
    return tr


def clip_end(info, settings: MotionSettings) -> float:
    """Where the match clip REALLY ends: before any phone UI after the result screen.

    A recording can end with the creator pulling down iOS Control Center to stop
    the capture. Measured: the result screen holds saturation 128-137 while Control
    Center drops it to ~78 (-40%). The first sample under 75% of the result screen's
    median saturation ends the clip.
    """
    import cv2

    from motion.media import FrameReader

    start = max(0.0, info.duration - 3.5)
    r = FrameReader(info, start, info.duration, 15, settings, width=148)
    sats = [(t, float(cv2.cvtColor(f, cv2.COLOR_BGR2HSV)[..., 1].mean())) for t, f in r.frames()]
    r.close()
    if len(sats) < 10:
        return info.duration - 0.05
    ref = float(np.median([v for _, v in sats[: len(sats) // 2]]))
    for t, v in sats[len(sats) // 3:]:
        if v < 0.75 * ref:
            return max(start, t - 0.12)
    return info.duration - 0.05


def _peak(track: cam_mod.ActionTrack, t0: float, t1: float) -> float:
    return M._peak_in(track, t0, t1)[0]


class _VoiceJob:
    def __init__(self, text: str, emotion: str, at: float, latest: float, sync=None, gain: float = 1.0):
        self.text, self.emotion, self.at, self.latest, self.sync, self.gain = text, emotion, at, latest, sync, gain


class Director:
    def __init__(self, settings: MotionSettings | None = None) -> None:
        self.s = settings or get_settings()

    def direct(self, analysis: dict[str, Any], video: Path, *, target: float = 45.0,
               title: str | None = None, voice: str | None = "chatterbox-turbo",
               voice_ref: Path | None = None, timbre: str | None = "am_michael", fx: str = "natural",
               music: bool = True, style: str = "replay", variant: int = 0,
               shared_hooks: set[str] | None = None, template: dict | None = None,
               clips: dict | None = None, session: list[dict] | None = None) -> EditDecisionList:
        """style: replay (cold open + whole-match summary) | top5 (ranked countdown) |
        speedrun (one continuous take, ramps between moments). ``variant`` re-rolls every
        creative choice (captions, styles, transitions, sounds, music) on the same footage.
        ``clips`` maps a slot to an external motion clip (renderer bridge, motion/clips.py),
        e.g. {"hook": "hook_kinetic"}; it overrides the template's own ``clips``."""
        s = self.s
        self._clips = {**((template or {}).get("clips") or {}), **(clips or {})}
        info = probe(video, s)
        track = load_track(info, s)
        dur = info.duration
        if template:  # a template fixes format, narrator and seeds; the rest flows through the Picker
            style = template["format"]
            timbre, fx = template["timbre"], template["voice_fx"]
        seed_text = video.stem if (style == "replay" and variant == 0 and not template) else \
            f"{video.stem}|{style}|{variant}|{template['id'] if template else ''}"
        seed = zlib.crc32(seed_text.encode()) ^ (template["music_seed"] if template else 0)
        pick = Picker(seed_text, s.assets, turbo=voice == "chatterbox-turbo", shared=shared_hooks,
                      template=template)
        self._pick = pick
        vo = VoiceOver(s, voice, 1.1, voice_ref, timbre, fx) if voice else None
        jobs: list[_VoiceJob] = []
        bstart = _battle_start(analysis)
        end = clip_end(info, s)              # never show phone UI after the result
        self._end = end
        if end < dur - 0.1:
            dur = end
        victory_start = battle_end(analysis, dur)   # the fight's real end (frozen clock)
        deck = (analysis.get("player_deck") or {}).get("cards", [])
        deck_slugs, deck_variants = display_deck(analysis, session)  # verified / corroborated cards only
        trusted = set(deck_slugs)

        moments = M.mine(analysis, track, trusted, lambda c, v: (card_weight(c, v), play_tag(c, v)),
                         (bstart, victory_start), info.height)
        if variant:
            rng = np.random.default_rng(seed)
            for m in moments:
                m.score += float(rng.uniform(-0.6, 0.6))  # a different, still-strong selection
        plays = [m for m in moments if m.kind == "play"]
        if not plays:
            raise ValueError("no trusted player plays inside the battle - nothing to edit")
        overtime = any(m.tag == "overtime" for m in moments)

        # -- climax: the last high-value play before the result; cold open = its peak
        key = [m for m in plays if card_weight(m.card, m.variant) >= 2.0] or plays
        climax = ([m for m in key if m.t >= victory_start - 30] or key)[-1]
        peak = _peak(track, max(climax.t + 0.5, victory_start - 14), victory_start - 0.3)
        deck_name = self._deck_name(deck_slugs, plays)
        minutes = max(1, round((peak - bstart) / 60))
        facts = {"deck": deck_name, "card": card_name(climax.card), "n": minutes}

        edl = EditDecisionList(source=str(video), width=s.width, height=s.height, fps=s.fps,
                               shots=[], title=title or "")
        look = pick.effect("look")
        if look:
            edl.look = {"preset": look, "intensity": 0.5}
        if style == "top5":
            return self._style_top5(edl, analysis, info, track, pick, vo, moments, climax, peak, facts,
                                    overtime, bstart, victory_start, seed, music, target)
        speedrun = style == "speedrun"
        cold = None

        if not speedrun:
            # ---------------- COLD OPEN ----------------
            co_lo, co_hi = peak - 0.9, peak + 0.35
            co_hit = (peak - co_lo) * 2.25 / (co_hi - co_lo)
            cold = Shot(pieces=[Piece(co_lo, co_hi, 2.25, gain=0.9), Piece(co_hi, co_hi, 0.3, gain=0.0)],
                        zoom=[(0, 1.75), (co_hit, 1.6), (co_hit + 0.1, 1.85), (2.55, 1.62)], follow=0.9,
                        tilt=[(0, -2.5), (2.5, 1.5)], shakes=[(co_hit, 0.75)], aberration=[co_hit],
                        trans_out=Transition("glitch", 0.22), label="cold_open")
            rew = Shot(pieces=[Piece(co_hi, max(bstart + 8, co_hi - 9.0), 0.55, gain=0.0)],
                       zoom=[(0, 1.45), (0.55, 1.05)], trans_in=Transition("glitch", 0.25),
                       trans_out=Transition("zoom", 0.18), label="rewind")
            edl.shots += [cold, rew]
            self._fx(cold, pick, "hook", co_hit - 0.08, co_hit + 0.55)
            self._fx(cold, pick, "slowmo", 0.0, cold.duration, 0.6)
            self._fx(rew, pick, "rewind", 0.0, rew.duration, attack=0.02, release=0.05)
            hook_tag = "hook_overtime" if overtime else "hook_regular"
            top, bottom = pick.caption(hook_tag, facts)
            top_ov = Overlay("text", 0.05, 2.55, {"text": top, "max_lines": 1, "size": 132, "y": 0.17, "anim": "slam", "angle": -4,
                                                  "max_width": 1060, "style": pick.font(),
                                                  "color": gfx.RED if overtime else pick.color(0)})
            bot_ov = Overlay("text", 0.55, 2.55, {"text": bottom, "size": 96, "y": 0.255, "anim": "words",
                                                  "stagger": 0.14, "angle": -4, "max_width": 1040,
                                                  "style": pick.font(), "color": pick.color(1),
                                                  "highlight": {"TOWER": pick.color(0), "WINS": pick.color(0),
                                                                "END": pick.color(0)}})
            hook_ovs, hook_sync = self._hook_layer(top_ov, bot_ov)
            edl.overlays += [*hook_ovs, Overlay("letterbox", 0.0, 2.55, {"size": 130})]
            jobs.append(_VoiceJob(f"{top.capitalize()}! {bottom.capitalize()}!", "dramatic", 0.12, 2.3,
                                  sync=hook_sync))
            self._sfx(edl, pick, "impact", co_hit - 0.02, 0.8)
            self._sfx(edl, pick, "whoosh", 0.0, 0.35)
            self._sfx(edl, pick, "rewind", 2.35, 0.55, hit=cold.duration + rew.duration)
            line = pick.line("rewind", self._spoken(facts))
            if line:
                jobs.append(_VoiceJob(line[0], line[1], 2.45, 3.4))

            # ---------------- DECK ----------------
            t = cold.duration + rew.duration
            deck_at = t
            intro_lo = bstart + 0.2
            intro = Shot(pieces=[Piece(intro_lo, intro_lo + 2.6, 2.6)], zoom=[(0, 1.0), (2.6, 1.12)],
                         trans_in=Transition("zoom", 0.2), label="deck")
            edl.shots.append(intro)
            edl.overlays.append(Overlay("tag", t + 0.05, t + 1.3, {"text": pick.caption("rewind", facts),
                                                                    "size": 62, "y": 0.13}))
            edl.overlays.append(Overlay("deck", t + 0.2, t + 2.55, {"cards": deck_slugs[:8],
                                                                     "variants": deck_variants[:8],
                                                                     "color": pick.color(0), "style": pick.font(),
                                                                     "title": pick.caption("deck_title", facts)}))
            line = pick.line("deck_title", self._spoken(facts))
            if line:
                jobs.append(_VoiceJob(line[0], line[1], t + 0.75, t + 2.4))
            for j in range(min(8, len(deck_slugs))):
                self._sfx(edl, pick, "pop", t + 0.32 + 0.06 * j, 0.28)
            edl.sounds.append(SoundCue("riser", t + 0.2, 0.45, {"dur": intro.duration - 0.15}))
            self._sfx(edl, pick, "impact", t + 0.25, 0.3)
            t += intro.duration
            body_from = t

        else:
            # SPEEDRUN hook: the match start, a promise and a go
            intro_lo = bstart - 0.4
            intro = Shot(pieces=[Piece(intro_lo, intro_lo + 2.6, 2.6)], zoom=[(0, 1.0), (2.6, 1.06)],
                         label="hook")
            edl.shots.append(intro)
            top, bottom = pick.caption("hook_speedrun", {**facts, "s": int(round(target))})
            top_ov = Overlay("text", 0.05, 2.6, {"text": top, "max_lines": 1, "size": 128, "y": 0.2, "anim": "slam",
                                                 "angle": -4, "max_width": 1040, "color": pick.color(0), "style": pick.font()})
            bot_ov = Overlay("text", 0.6, 2.6, {"text": bottom, "size": 100, "y": 0.29, "anim": "words",
                                                "angle": -4, "max_width": 1000, "color": pick.color(1), "style": pick.font()})
            hook_ovs, hook_sync = self._hook_layer(top_ov, bot_ov)
            edl.overlays += [Overlay("defocus", 0.0, 2.45, {"amount": 0.85}), *hook_ovs]
            jobs.append(_VoiceJob(f"{top.capitalize()}! {bottom.capitalize()}!", "hype", 0.1, 2.0,
                                  sync=hook_sync))
            self._sfx(edl, pick, "impact", 0.05, 0.6)
            edl.sounds.append(SoundCue("riser", 0.3, 0.5, {"dur": 2.2}))
            deck_at = 0.0
            t = intro.duration
            body_from = t

        # ---------------- SUMMARY ----------------
        # BEAT LOCK: the tempo is fixed up front (seeded per video) and the edit is cut TO it:
        # every moment arrives on a beat and the climax hit lands on a bar line, by resizing
        # the flexible fast-forward lead-ins. Music is composed on the same grid afterwards.
        bpm = 132.0 + (seed % 73) * 0.25
        grid = (deck_at, 60.0 / bpm)        # origin (deck restart / speedrun start), beat
        on_beat = 0
        c_marks_len = self._climax_len(climax.t, peak)
        fixed = sum(x.duration for x in edl.shots) + c_marks_len + 3.4
        remaining = max(10.0, target - fixed)
        ff_budget = float(np.clip((0.4 if speedrun else 0.2) * remaining, 2.5, 14.0 if speedrun else 6.0))
        max_ff = 1e9 if speedrun else _MAX_FF_OUT          # speedrun never cuts
        ff_bounds = (4.0, 30.0) if speedrun else _FF_SPEED
        chosen = M.select([m for m in moments if m is not climax], remaining - ff_budget,
                          (intro_lo + 3.0, climax.t - 2.1 - 1.0),
                          bins=(None if not variant else 4 + variant % 4))
        gaps = []
        prev_hi = intro_lo + 2.6
        for m in chosen + [None]:
            lo = (m.lo if m else climax.t - 2.1)
            gaps.append(max(0.0, lo - prev_hi))
            prev_hi = m.hi if m else prev_hi
        speed = float(np.clip(sum(gaps) / ff_budget, *ff_bounds)) if sum(gaps) > 0 else ff_bounds[0]

        prev = intro
        side = 0
        ff_tags = 0
        vo_moments = 0
        last_vo = 0.0
        ot_banner_at = None
        for idx, m in enumerate(chosen + [None]):
            lo = m.lo if m else climax.t - 2.1
            gap = max(0.0, lo - prev.src_span[1])
            lead_src = min(gap, max_ff * speed)
            cut = gap - lead_src > 0.3 or prev.label == "deck"
            pieces: list[Piece] = []
            if lead_src > 0.3:
                pieces.append(Piece(lo - lead_src, lo, lead_src / speed, curve="out_cubic", gain=0.12))
                d = self._snap(t, pieces[0].out_dur, grid[0], grid[1], lead_src)
                if d is not None:
                    pieces[0] = Piece(lo - lead_src, lo, d, curve="out_cubic", gain=0.12)
                    on_beat += m is not None
            ff_out = pieces[0].out_dur if pieces else 0.0
            energy = "hard" if (m is None or m.intensity > 1.6 or m.kind == "play") else "calm"
            if cut:
                tr = pick.transition(energy)
                prev.trans_out = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
                tin = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
                self._sfx(edl, pick, tr["sfx"], t - tr["dur"] - 0.05, 0.45, hit=t)
            else:
                tin = Transition()
            if ff_out >= (0.4 if speedrun else 0.8) and (speedrun or ff_tags < 3):  # replay: a few only
                ff_tags += 1
                edl.overlays.append(Overlay("tag", t + 0.02, t + ff_out, {
                    **pick.style("ff"),
                    "text": f">> {int(round(speed))}X" if speedrun else pick.caption("ff", {"x": int(round(speed))}),
                    "size": 58, "x": 0.5, "y": 0.1}))  # top-right collides with the game's clock box
            if m is None:
                climax_lead = pieces
                climax_tin = tin
                break
            shot, notes = self._moment_shot(m, pieces, ff_out, track, edl, pick, t, side, facts,
                                            ff_zoom=1.0 if speedrun else 1.15)
            shot.trans_in = tin
            if m.kind == "play":
                side ^= 1
            edl.shots.append(shot)
            if m.tag == "overtime":
                ot_banner_at = t + ff_out
            # commentary: phases always; other moments sparsely (max 4, >= 4.5s apart)
            vtag = m.tag if m.kind != "play" else m.tag
            wants = m.kind in ("phase", "clock") or (
                vo_moments < 4 and m.tag in ("attack", "defense", "fight", "opp_no_elixir", "play_wincon",
                                             "play_evo", "play_hero", "play_spell") and (t + ff_out) - last_vo > 4.5)
            if wants:
                line = pick.line(vtag, self._spoken({**facts, "card": card_name(m.card) if m.card else None}))
                if line:
                    at = t + ff_out + (0.15 if m.kind in ("phase", "clock") else max(0.0, notes["place"]))
                    jobs.append(_VoiceJob(line[0], line[1], at, t + shot.duration - 0.2))
                    last_vo = at
                    if m.kind not in ("phase", "clock"):
                        vo_moments += 1
            t += shot.duration
            prev = shot

        # ---------------- CLIMAX ----------------
        c_shot, c_marks = self._climax_shot(climax, peak, victory_start, climax_lead)
        locked = False
        if climax_lead:
            p0 = climax_lead[0]
            src_len = p0.src_end - p0.src_start
            d = self._snap(t + c_marks["hit"] - p0.out_dur, p0.out_dur, grid[0], 4 * grid[1], src_len)
            if d is not None:
                climax_lead = [Piece(p0.src_start, p0.src_end, d, curve=p0.curve, gain=p0.gain)]
                c_shot, c_marks = self._climax_shot(climax, peak, victory_start, climax_lead)
                locked = True
        c_shot.trans_in = climax_tin
        self._climax_fx(c_shot, c_marks, pick, sum(p.out_dur for p in climax_lead))
        tail_end = c_shot.src_span[1]
        if speedrun and victory_start - tail_end > 0.05:  # "nothing skipped" must stay true
            rest = victory_start - tail_end
            c_shot.pieces.append(Piece(tail_end, victory_start, rest / max(1.0, min(speed, rest / 0.6)),
                                       curve="in_out_sine", gain=0.3))
        edl.shots.append(c_shot)
        lead = sum(p.out_dur for p in climax_lead)
        edl.overlays.append(Overlay("card", t + lead + 0.55, t + lead + 2.1, {
            "slug": climax.card, "variant": climax.variant, "side": "left" if side == 0 else "right",
            "y": 0.68, "label": card_name(climax.card, climax.variant) + "!", "glow": pick.color(0),
            "label_color": pick.color(0)}))
        self._sfx(edl, pick, "pop", t + lead + 0.6, 0.5)
        slow_at = t + c_marks["slow_start"]
        hit_at = t + c_marks["hit"]
        edl.overlays.append(Overlay("letterbox", slow_at - 0.1, t + c_marks["slow_end"] + 0.15, {"size": 170}))
        cl_text = pick.caption("climax_overtime" if overtime else "climax_regular", facts)
        cl_ov = Overlay("text", slow_at + 0.1, t + c_marks["slow_end"], {
            "text": cl_text, "size": 140, "y": 0.2, "anim": "words", "angle": -3, "color": pick.color(0),
            "style": pick.font()})
        edl.overlays.append(cl_ov)
        jobs.append(_VoiceJob(cl_text.capitalize() + "...", "tense", slow_at + 0.1, hit_at + 0.6,
                              sync=[(cl_ov, 0, len(cl_text.split()), "words")]))
        edl.sounds.append(SoundCue("riser", hit_at - 1.4, 0.55, {"dur": 1.4}))
        self._sfx(edl, pick, "impact", hit_at - 0.01, 0.95)
        edl.sounds.append(SoundCue(str(s.assets / _KENNEY_BOOM), hit_at, 0.35))
        if overtime:
            edl.overlays.append(Overlay("vignette", ot_banner_at or t, slow_at, {"amount": 0.3, "rate": 5.0}))
        t += c_shot.duration

        # ---------------- RESULT ----------------
        res = Shot(pieces=[_result_piece(victory_start, dur - 0.05)], zoom=[(0, 1.12), (1.2, 1.0)], label="result")
        edl.shots.append(res)
        edl.overlays.append(Overlay("text", t + 1.3, t + res.duration, {
            "text": pick.caption("result", facts), "size": 190, "y": 0.17, "anim": "pop", "angle": -6,
            "color": pick.color(0), "glow": pick.color(0), "style": pick.font()}))
        self._sfx(edl, pick, "pop", t + 1.3, 0.5)
        line = pick.line("result", self._spoken(facts))
        if line:
            jobs.append(_VoiceJob(line[0], line[1], t + 1.25, t + res.duration))
        result_at = t

        # ---------------- VOICE (one batch, then placement) ----------------
        if vo is not None and jobs:
            try:
                clips = vo.lines([(j.text, j.emotion) for j in jobs])
                self._place_voice(edl, jobs, clips)
            except VoiceUnavailable as exc:
                edl.notes.append(f"voice disabled: {exc}")

        # ---------------- MUSIC ----------------
        if music:
            sections = [
                {"start": 0.0, "end": cold.duration, "level": 1},
                {"start": cold.duration + 0.3, "end": deck_at, "level": 0},
                {"start": deck_at, "end": body_from, "level": 2},
            ] if cold else [{"start": 0.0, "end": body_from, "level": 2}]
            sections += [
                {"start": body_from, "end": min(ot_banner_at or slow_at, slow_at), "level": 3},
                {"start": min(ot_banner_at or slow_at, slow_at), "end": slow_at, "level": 4},
                {"start": slow_at, "end": hit_at, "level": 0},
                {"start": hit_at, "end": result_at, "level": 4},
                {"start": result_at, "end": result_at + res.duration + 0.5, "level": 5},
            ]
            edl.music = {"seed": seed, "bpm": bpm if locked else solve_bpm(hit_at, deck_at if cold else None),
                         "anchor": round(hit_at, 4),
                         "sections": [x for x in sections if x["end"] > x["start"]], "level": 0.3,
                         **({"tapestop": [cold.duration - 0.3, cold.duration + 0.3]} if cold else {})}
        edl.notes.append(f"beat lock: {bpm:.2f} bpm, {on_beat}/{len(chosen)} moments on the beat, "
                         f"climax hit {'on a bar' if locked else 'NOT locked (tempo solved instead)'}")

        edl.overlays.insert(0, Overlay("progress", 0.0, edl.duration + 1, {}))
        clock_states = [[round(float(st["timestamp_seconds"]), 2), st["time_remaining"], st.get("phase")]
                        for st in _states(analysis)
                        if st.get("time_remaining") and (st.get("timer_confidence") or 0) >= 0.5]
        if clock_states:
            edl.overlays.insert(1, Overlay("clock", body_from, result_at, {"states": clock_states}))
        edl.notes = [f"moments mined: {len(moments)}; selected {len(chosen)}; ff speed {speed:.1f}x",
                     f"summary: {[(round(m.t), m.tag, m.card or m.side) for m in chosen]}",
                     f"climax {climax.card} @ {climax.t:.1f}s, peak {peak:.1f}s"] + edl.notes
        return edl

    # -- TOP 5 ------------------------------------------------------------------ #

    def _style_top5(self, edl, analysis, info, track, pick, vo, moments, climax, peak, facts,
                    overtime, bstart, victory_start, seed, music, target) -> EditDecisionList:
        """Ranked countdown: #5 -> #2 by score + measured intensity, #1 = the match-ending push.

        Honest framing: ranks are labelled with the real match clock (the chip), so the
        out-of-order sequence never pretends to be chronological.
        """
        jobs: list[_VoiceJob] = []
        words = {5: "five", 4: "four", 3: "three", 2: "two", 1: "one"}
        cands = sorted((m for m in moments if m.kind in ("play", "fight") and m.t < climax.t - 5),
                       key=lambda m: -(m.score + 0.5 * m.intensity))
        picked, per_card = [], {}
        for cap in (1, 2):  # variety first: one entry per card, relax only if short
            for m in cands:
                if len(picked) == 4:
                    break
                if m in picked or any(abs(m.t - p.t) < 7 for p in picked) or (
                        m.card and per_card.get(m.card, 0) >= cap):
                    continue
                picked.append(m)
                per_card[m.card] = per_card.get(m.card, 0) + 1
        for m in picked:  # countdown entries breathe: let the aftermath land
            m.hi = min(m.hi + 0.7, victory_start - 1)
        picked.sort(key=lambda m: m.score + 0.5 * m.intensity)  # weakest first: #5 ... #2
        n = len(picked) + 1
        facts = {**facts, "k": n}

        # HOOK: a flash of #1
        co_lo, co_hi = peak - 0.7, peak + 0.3
        co_hit = (peak - co_lo) * 2.0 / (co_hi - co_lo)
        hook = Shot(pieces=[Piece(co_lo, co_hi, 2.0, gain=0.9)], follow=0.9,
                    zoom=[(0, 1.8), (co_hit, 1.65), (co_hit + 0.1, 1.9), (2.0, 1.7)],
                    shakes=[(co_hit, 0.7)], aberration=[co_hit], label="hook")
        edl.shots.append(hook)
        self._fx(hook, pick, "hook", co_hit - 0.08, co_hit + 0.5)
        top, bottom = pick.caption("hook_top5", facts)
        top_ov = Overlay("text", 0.05, 2.0, {"text": top, "max_lines": 1, "size": 130, "y": 0.18, "anim": "slam", "angle": -4,
                                             "max_width": 1040, "color": pick.color(0), "glow": pick.color(0),
                                             "style": pick.font()})
        bot_ov = Overlay("text", 0.5, 2.0, {"text": bottom, "size": 98, "y": 0.27, "anim": "words",
                                            "angle": -4, "max_width": 1000})
        hook_ovs, hook_sync = self._hook_layer(top_ov, bot_ov)
        edl.overlays += [*hook_ovs, Overlay("letterbox", 0.0, 2.0, {"size": 120})]
        jobs.append(_VoiceJob(f"{top.capitalize()}! {bottom.capitalize()}!", "hype", 0.1, 1.9,
                              sync=hook_sync))
        self._sfx(edl, pick, "impact", co_hit - 0.02, 0.75)
        t = hook.duration
        prev = hook
        side = 0
        rank_starts = []

        def transition_in(energy: str) -> Transition:
            tr = pick.transition(energy)
            prev.trans_out = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
            self._sfx(edl, pick, tr["sfx"], t - tr["dur"] - 0.05, 0.45, hit=t)
            return Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])

        def badge(rank: int, at: float, until: float) -> None:
            st = pick.style("rank")
            edl.overlays.append(Overlay("text", at, until, {**st, "text": f"#{rank}", "size": 260, "x": 0.2,
                                                            "y": 0.14, "anim": "slam", "angle": -8}))
            self._sfx(edl, pick, "impact", at + 0.05, 0.5)
            line = pick.line("rank", {"rank_word": words[rank]})
            if line:
                jobs.append(_VoiceJob(line[0], line[1], at + 0.05, at + 1.4))

        # BEAT LOCK (top5): each entry's real-time tail gains or loses a little SOURCE footage
        # (still 1x) so the next cut lands on a beat, and the last one so the #1 hit lands on a bar.
        bpm = 132.0 + (seed % 73) * 0.25
        beat, origin = 60.0 / bpm, t
        c_hit_off = self._climax_shot(climax, peak, victory_start, [])[1]["hit"]
        on_beat, locked = 0, False
        for i, m in enumerate(picked):
            rank = n - i
            # every ranked entry gets its hit in slow-mo (the countdown's signature)
            shot, notes = self._moment_shot(m, [], 0.0, track, edl, pick, t, side, facts, ff_zoom=1.3,
                                            slowmo=True, cap_y=0.275)  # clear of the rank badge
            shot.trans_in = transition_in("hard")
            if m.kind == "play":
                side ^= 1
            tail = shot.pieces[-1]
            if abs(tail.speed - 1.0) < 1e-6:
                last = i == len(picked) - 1
                t0 = t + shot.duration - tail.out_dur
                off = c_hit_off if last else 0.0
                d = self._snap(t0 + off, tail.out_dur, origin, 4 * beat if last else beat, 1.0,
                               min_dur=0.35, min_speed=0.0,
                               max_dur=tail.out_dur + (4 * beat + 0.05 if last else 1.0))
                if d is not None:
                    shot.pieces[-1] = Piece(tail.src_start, tail.src_start + d, d, tail.curve, tail.gain)
                    on_beat += 1
                    locked = locked or last
            edl.shots.append(shot)
            rank_starts.append(t)
            badge(rank, t + 0.05, t + shot.duration)
            t += shot.duration
            prev = shot

        # #1: the match-ending push, full climax treatment
        c_shot, c_marks = self._climax_shot(climax, peak, victory_start, [])
        c_shot.trans_in = transition_in("hard")
        self._climax_fx(c_shot, c_marks, pick, 0.0)
        edl.shots.append(c_shot)
        badge(1, t + 0.05, t + c_marks["slow_start"])
        edl.overlays.append(Overlay("card", t + 0.55, t + 2.1, {
            "slug": climax.card, "variant": climax.variant, "side": "left" if side == 0 else "right",
            "y": 0.68, "label": card_name(climax.card, climax.variant) + "!", "glow": pick.color(0),
            "label_color": pick.color(0)}))
        slow_at, hit_at = t + c_marks["slow_start"], t + c_marks["hit"]
        edl.overlays.append(Overlay("letterbox", slow_at - 0.1, t + c_marks["slow_end"] + 0.15, {"size": 170}))
        cl_text = pick.caption("climax_overtime" if overtime else "climax_regular", facts)
        cl_ov = Overlay("text", slow_at + 0.1, t + c_marks["slow_end"], {
            "text": cl_text, "size": 140, "y": 0.2, "anim": "words", "angle": -3, "color": pick.color(0),
            "style": pick.font()})
        edl.overlays.append(cl_ov)
        jobs.append(_VoiceJob(cl_text.capitalize() + "...", "tense", slow_at + 0.1, hit_at + 0.6,
                              sync=[(cl_ov, 0, len(cl_text.split()), "words")]))
        edl.sounds.append(SoundCue("riser", hit_at - 1.4, 0.55, {"dur": 1.4}))
        self._sfx(edl, pick, "impact", hit_at - 0.01, 0.95)
        t += c_shot.duration

        res = Shot(pieces=[_result_piece(victory_start, self._end)], zoom=[(0, 1.12), (1.2, 1.0)], label="result")
        edl.shots.append(res)
        edl.overlays.append(Overlay("text", t + 1.3, t + res.duration, {
            "text": pick.caption("result", facts), "size": 190, "y": 0.17, "anim": "pop", "angle": -6,
            "color": pick.color(0), "glow": pick.color(0), "style": pick.font()}))
        line = pick.line("result", self._spoken(facts))
        if line:
            jobs.append(_VoiceJob(line[0], line[1], t + 1.25, t + res.duration))
        result_at = t

        if vo is not None:
            try:
                self._place_voice(edl, jobs, vo.lines([(j.text, j.emotion) for j in jobs]))
            except VoiceUnavailable as exc:
                edl.notes.append(f"voice disabled: {exc}")
        if music:
            body_from = hook.duration
            two_at = rank_starts[-1] if rank_starts else body_from
            sections = [{"start": 0.0, "end": body_from, "level": 1},
                        {"start": body_from, "end": two_at, "level": 3},
                        {"start": two_at, "end": slow_at, "level": 4},
                        {"start": slow_at, "end": hit_at, "level": 0},
                        {"start": hit_at, "end": result_at, "level": 4},
                        {"start": result_at, "end": result_at + res.duration + 0.5, "level": 5}]
            edl.music = {"seed": seed, "bpm": bpm if locked else solve_bpm(hit_at, body_from),
                         "anchor": round(hit_at, 4),
                         "sections": [x for x in sections if x["end"] > x["start"]], "level": 0.3}
        edl.overlays.insert(0, Overlay("progress", 0.0, edl.duration + 1, {}))
        clock_states = [[round(float(st["timestamp_seconds"]), 2), st["time_remaining"], st.get("phase")]
                        for st in _states(analysis)
                        if st.get("time_remaining") and (st.get("timer_confidence") or 0) >= 0.5]
        if clock_states:
            edl.overlays.insert(1, Overlay("clock", hook.duration, result_at, {"states": clock_states}))
        edl.notes = [f"TOP {n}: " + ", ".join(f"#{n - i} {m.tag}:{m.card or m.side} @{m.t:.0f}s"
                                             for i, m in enumerate(picked)) + f", #1 {climax.card} @{climax.t:.0f}s",
                     f"beat lock: {bpm:.2f} bpm, {on_beat}/{len(picked)} cuts on the beat, "
                     f"#1 hit {'on a bar' if locked else 'NOT locked (tempo solved instead)'}"]
        return edl

    # -- moments --------------------------------------------------------------- #

    def _moment_shot(self, m: M.Moment, lead: list[Piece], ff_out: float, track, edl: EditDecisionList,
                     pick: Picker, t: float, side: int, facts: dict,
                     ff_zoom: float = 1.15, slowmo: bool = False, cap_y: float = 0.2) -> tuple[Shot, dict]:
        g = t + ff_out  # global time where the moment itself starts
        pieces = list(lead)
        hit_local = None
        if (m.kind in ("play", "fight") and m.peak and (m.intensity > 2.2 or slowmo)
                and m.lo + 0.4 < m.peak < m.hi - 0.3):
            a, b = m.peak - 0.22, m.peak + 0.22  # micro slow-mo on the big hits
            pieces += [Piece(m.lo, a, a - m.lo), Piece(a, b, (b - a) / 0.45, gain=0.9), Piece(b, m.hi, m.hi - b)]
            hit_local = ff_out + (a - m.lo) + 0.22 / 0.45
        else:
            pieces.append(Piece(m.lo, m.hi, m.dur))
        shot = Shot(pieces=pieces, label=f"{m.kind}:{m.tag}")
        total = shot.duration
        if ff_out > 0.3:
            self._fx(shot, pick, "speed", 0.0, ff_out, 0.7, attack=0.05, release=0.1)
        if hit_local is not None:  # micro slow-mo window
            a_out = ff_out + (m.peak - 0.22 - m.lo)
            self._fx(shot, pick, "slowmo", a_out, a_out + 0.44 / 0.45, 0.8)
        if m.phase == "overtime":
            self._fx(shot, pick, "overtime", ff_out, total, 0.45)
        if hit_local is None and m.peak:
            hit_local = ff_out + min(m.dur - 0.15, max(0.3, m.peak - m.lo))
        place = max(0.0, (m.t - 1.0) - m.lo) if m.kind == "play" else 0.1
        notes = {"place": place}

        if m.kind in ("phase", "clock", "elixir"):
            shot.zoom = [(0, ff_zoom), (ff_out, 1.0), (total, 1.08)]
            shot.follow = 0.3
            text = pick.caption(m.tag, facts)
            if m.kind == "phase":
                color = (225, 30, 50) if m.tag == "overtime" else gfx.PURPLE
                edl.overlays.append(banner_layer(Overlay("banner", g, g + 1.6, {
                    "text": text, "color": color, "y": 0.16,
                    **({"icon": "elixer/elixir.png"} if m.tag == "double" else {})}),
                    self._clips.get("banner"), pick.font(), self.s.width, self.s))
                self._sfx(edl, pick, "whoosh", g - 0.05, 0.4)
                self._sfx(edl, pick, "impact", g + 0.12, 0.3)
            else:
                st = pick.style(m.tag)
                edl.overlays.append(Overlay("text", g + 0.05, g + m.dur, {**st, "text": text, "size": 112,
                                                                         "y": 0.2, "max_width": 980}))
                for k in range(2 if m.kind == "clock" else 1):
                    self._sfx(edl, pick, "tick" if m.kind == "clock" else "pop", g + 0.05 + 0.5 * k, 0.5)
            return shot, notes

        # play / fight: punch in and follow the action
        shot.follow = 0.85
        hit = hit_local if hit_local is not None else ff_out + m.dur * 0.6
        self._fx(shot, pick, "impact", hit - 0.05, hit + 0.4, attack=0.03, release=0.2)
        if m.kind == "play":
            shot.zoom = [(0, ff_zoom), (ff_out, 1.3), (ff_out + place, 1.42), (ff_out + place + 0.35, 1.62),
                         (hit, 1.62), (hit + 0.12, 1.78), (total, 1.6)]
            spell = m.card in HEAVY_SPELLS
            shot.shakes = [(hit, 0.55 if spell else 0.4)]
            shot.aberration = [hit] if spell or m.variant != "base" else []
            label = pick.caption(m.tag, {**facts, "card": card_name(m.card)})
            edl.overlays.append(Overlay("card", g + place, g + min(m.dur, place + 1.6), {
                "slug": m.card, "variant": m.variant, "side": "left" if side == 0 else "right",
                "y": 0.70, "label": label, "label_max_width": 560, "label_color": pick.color(0),
                "label_style": pick.font(),
                "glow": gfx.CYAN if spell else gfx.WHITE}))
            self._sfx(edl, pick, "pop", g + place + 0.05, 0.45)
            self._sfx(edl, pick, "impact", t + hit - 0.01, 0.5 if spell else 0.35)
            if m.side in ("attack", "defense") and m.intensity > 1.8:
                st = pick.style(m.side)
                end = t + total
                edl.overlays.append(Overlay("text", min(t + hit - 0.1, end - 1.0), end, {
                    **st, "text": pick.caption(m.side, facts), "size": 96, "y": cap_y, "max_width": 940}))
        else:  # fight
            shot.zoom = [(0, ff_zoom), (ff_out, 1.45), (hit, 1.7), (hit + 0.12, 1.85), (total, 1.7)]
            shot.shakes = [(hit, 0.5)]
            shot.aberration = [hit] if m.intensity > 2.5 else []
            tag = m.side or "fight"
            st = pick.style(tag)
            edl.overlays.append(Overlay("text", g + 0.1, g + m.dur, {
                **st, "text": pick.caption(tag, facts), "size": 112, "y": cap_y, "max_width": 960}))
            self._sfx(edl, pick, "impact", t + hit - 0.01, 0.45)
        return shot, notes

    # -- voice ----------------------------------------------------------------- #

    @staticmethod
    def _place_voice(edl: EditDecisionList, jobs: list[_VoiceJob], clips) -> None:
        busy_until = -1.0
        for job, clip in sorted(zip(jobs, clips), key=lambda jc: jc[0].at):
            at = max(job.at, busy_until + 0.05)
            if at > job.latest:
                edl.notes.append(f"voice line dropped (no room): {job.text!r}")
                continue
            edl.sounds.append(SoundCue(str(clip.path), at, job.gain, {"role": "voice"}))
            busy_until = at + clip.duration
            for ov, first, count, mode in job.sync or []:
                words = clip.words[first:first + count]
                if len(clip.words) < first + count or not words:
                    continue  # word split didn't match the caption: keep the timed default
                start = at + max(0.0, words[0][1])
                ov.end = max(ov.end, start + 0.6)
                ov.start = start
                if mode == "words":
                    ov.params["word_times"] = [round(w[1] - words[0][1], 3) for w in words]

    @staticmethod
    def _snap(t0: float, dur: float, origin: float, step: float, src_len: float,
              min_dur: float = 0.25, min_speed: float = 2.0, max_dur: float = 1e9) -> float | None:
        """A duration near ``dur`` so that ``t0 + dur`` falls on ``origin + n*step``, while the
        piece stays a real fast-forward (>= min_speed over ``src_len`` of source). None = no fit."""
        k = round((t0 + dur - origin) / step)
        best = None
        for kk in (k, k - 1, k + 1):
            d = origin + kk * step - t0
            if (min_dur <= d <= max_dur and src_len / d >= min_speed
                    and (best is None or abs(d - dur) < abs(best - dur))):
                best = d
        return best

    def _hook_layer(self, top_ov: Overlay, bot_ov: Overlay):
        """The hook's two text lines, or ONE external clip drawing both when the template
        (or ``clips=``) names a hook clip. Returns (overlays, voice sync). The clip receives
        every spoken-word onset, so its type still lands on the narrator's words."""
        n_top, n_bot = len(top_ov.params["text"].split()), len(bot_ov.params["text"].split())
        name = self._clips.get("hook")
        if not name:
            return [top_ov, bot_ov], [(top_ov, 0, n_top, "start"), (bot_ov, n_top, n_bot, "words")]
        box_h, cy = 700, (top_ov.params.get("y", 0.17) + bot_ov.params.get("y", 0.255)) / 2
        box_top = cy * self.s.height - box_h / 2
        tp, bp = top_ov.params, bot_ov.params
        font = gfx.FONTS.get(tp.get("style", "punch"), tp.get("style", "punch"))
        font_path = self.s.fonts_dir / font
        props = {"top": tp["text"], "bottom": bp["text"],
                 "c0": list(tp.get("color", gfx.WHITE)), "c1": list(bp.get("color", gfx.WHITE)),
                 "font_url": font_path.resolve().as_uri() if font_path.is_file() else "",
                 "top_y": round(tp.get("y", 0.17) * self.s.height - box_top),
                 "bot_y": round(bp.get("y", 0.255) * self.s.height - box_top),
                 "top_size": tp.get("size", 130), "bot_size": bp.get("size", 96),
                 "angle": tp.get("angle", -4), "highlight": sorted(bp.get("highlight", {}))}
        ov = Overlay("clip", top_ov.start, max(top_ov.end, bot_ov.end),
                     {"clip": {"engine": "html", "page": name, "size": [self.s.width, box_h], "props": props},
                      "x": 0.5, "y": cy})
        return [ov], [(ov, 0, n_top + n_bot, "words")]

    @staticmethod
    def _spoken(facts: dict) -> dict:
        """Facts for SPOKEN lines: 'ROYAL GIANT DECK' -> 'Royal Giant deck' (TTS reads caps oddly)."""
        out = {}
        for k, v in facts.items():
            out[k] = v.title().replace(" Deck", " deck").replace("Evo ", "evo ") if isinstance(v, str) else v
        return out

    @staticmethod
    def _fx(shot: Shot, pick: Picker, context: str, start: float, end: float, intensity: float | None = None,
            attack: float = 0.08, release: float = 0.15) -> None:
        """Attach an effect preset chosen for `context` to a shot window (local seconds)."""
        name = pick.effect(context)
        if not name or end - start < 0.03:
            return
        if name.startswith("impact_frame"):  # manga impact frames are a beat, never a strobe
            end = min(end, start + 0.1)
            attack = release = 0.0
        inst = {"preset": name, "start": round(max(0.0, start), 3), "end": round(end, 3),
                "attack": attack, "release": release}
        if intensity is not None:
            inst["intensity"] = intensity
        shot.fx.append(inst)

    @staticmethod
    def _sfx(edl: EditDecisionList, pick: Picker, role: str, at: float, gain: float,
             hit: float | None = None) -> None:
        """``at`` = start time for a synthesized sound; a peak-aligned FILE (a whoosh) is cued
        on ``hit`` instead - the cut it belongs to - so its loudest moment lands there."""
        what, params = pick.sound(role)
        if params.get("align") == "peak":
            at = hit if hit is not None else at + 0.12
        edl.sounds.append(SoundCue(what, at, gain, params))

    # -- climax / helpers ------------------------------------------------------ #

    def _climax_fx(self, shot: Shot, marks: dict, pick: Picker, lead_out: float) -> None:
        if lead_out > 0.3:
            self._fx(shot, pick, "speed", 0.0, lead_out, 0.7)
        self._fx(shot, pick, "slowmo", marks["slow_start"], marks["slow_end"], 0.85)
        self._fx(shot, pick, "finish", marks["hit"] - 0.02, marks["hit"] + 0.45, attack=0.0, release=0.25)

    @staticmethod
    def _climax_len(t: float, peak: float) -> float:
        approach = max(0.0, (peak - 0.45) - (t + 1.6))
        return 3.7 + approach / 3.0 + 0.9 / 0.35 + 0.8

    def _climax_shot(self, climax: M.Moment, peak: float, victory_start: float,
                     lead: list[Piece]) -> tuple[Shot, dict]:
        t = climax.t
        lo = t - 2.1
        b = max(peak - 0.45, lo + 1.2)
        a = min(t + 1.6, b)
        pieces = list(lead) + [Piece(lo, a, a - lo)]
        if b - a > 0.4:
            pieces.append(Piece(a, b, (b - a) / 3.0, curve="in_out_sine", gain=0.3))
        elif b > a:
            pieces[-1] = Piece(lo, b, b - lo)
        slow_lo, slow_hi = b, max(peak, b) + 0.45
        pieces.append(Piece(slow_lo, slow_hi, (slow_hi - slow_lo) / 0.35, gain=1.0))
        tail_hi = min(victory_start, slow_hi + 0.8)
        if tail_hi > slow_hi + 0.1:
            pieces.append(Piece(slow_hi, tail_hi, tail_hi - slow_hi))
        shot = Shot(pieces=pieces, follow=0.9, label="climax")
        acc, marks = 0.0, {}
        for p in pieces:
            if abs(p.src_start - slow_lo) < 1e-6 and 0 < p.speed < 0.5:
                marks["slow_start"] = acc
                marks["hit"] = acc + max(0.15, (peak - slow_lo) / 0.35)
                marks["slow_end"] = acc + p.out_dur
            acc += p.out_dur
        lead_out = sum(p.out_dur for p in lead)
        hit = marks["hit"]
        shot.zoom = [(0, 1.15), (lead_out, 1.2), (lead_out + 1.6, 1.55), (marks["slow_start"], 1.5),
                     (hit, 1.95), (marks["slow_end"], 1.7), (acc, 1.25)]
        shot.tilt = [(marks["slow_start"], 0.0), (hit, -3.0), (marks["slow_end"], 0.0)]
        shot.shakes = [(lead_out + 1.55, 0.35), (hit, 1.0)]
        shot.aberration = [hit]
        return shot, marks

    @staticmethod
    def _deck_name(deck: list[str], plays: list[M.Moment]) -> str:
        wcs = [c for c in deck if c in WIN_CONDITIONS]
        if wcs:
            counts = {c: sum(1 for p in plays if p.card == c) for c in wcs}
            return card_name(max(wcs, key=lambda c: counts[c])) + " DECK"
        return "MY DECK"


def banner_layer(ov: Overlay, clip: str | None, font_style: str, width: int,
                 settings: MotionSettings) -> Overlay:
    """A phase banner, or the same banner drawn by an external clip (renderer bridge) when the
    template names one. The colour stays semantic (game colour); the type is the theme's."""
    if not clip:
        return ov
    p = ov.params
    font = settings.fonts_dir / gfx.FONTS.get(font_style, font_style)
    icon = settings.assets / p["icon"] if p.get("icon") else None
    props = {"text": p["text"], "color": list(p.get("color", gfx.PURPLE)),
             "font_url": font.resolve().as_uri() if font.is_file() else "",
             "icon_url": icon.resolve().as_uri() if icon and icon.is_file() else "", "angle": -4}
    return Overlay("clip", ov.start, ov.end, {"clip": {"engine": "html", "page": clip, "size": [width, 400],
                                                       "props": props}, "x": 0.5, "y": p.get("y", 0.2)})


def session_analyses(analysis_path: Path) -> list[dict]:
    """The other matches of the same recording (<name>_game_NN.gameplay_analysis.json)."""
    stem = analysis_path.name.split("_game_")[0]
    if "_game_" not in analysis_path.name:
        return []
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(analysis_path.parent.glob(f"{stem}_game_*.gameplay_analysis.json"))
            if p.resolve() != analysis_path.resolve()]


def direct_file(analysis_path: Path, video: Path, **kw) -> EditDecisionList:
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    kw.setdefault("session", session_analyses(analysis_path))
    return Director().direct(analysis, video, **kw)
