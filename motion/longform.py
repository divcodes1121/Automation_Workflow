"""Long-form session video: the PURE gameplay screen, full frame, effects ON the game.

No side panels, no designed backgrounds: the canvas is the game's own screen
(portrait, 1080 x ~2346 - the source aspect), and every effect happens on it:
zoom-ins that follow the action, card pops + captions on key plays, phase
banners, and instant replays built the way a creator edits them by hand:

    PAUSE   the frame freezes (pause symbol, soft dim)
    REWIND  the footage really plays BACKWARDS at 8x (VHS glitch, "<< REWIND")
    REPLAY  the moment again at 0.5x, zoomed in and followed, caption + voice
    ...then a glitch jump back to live, exactly where we left it.

Rendered as CHUNKS (intro snippets, one per match, outro), each an ordinary
EditDecisionList with its own source clip, then concatenated losslessly and
given a final audio-only safety limiter. Chunks keep memory small on a 7-8 GB
machine and let a long render resume.
"""

from __future__ import annotations

import json
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from motion import graphics as gfx
from motion import moments as M
from motion.config import MotionSettings, get_settings
from motion.director import (Director, banner_layer, battle_end, _VoiceJob, _battle_start, card_name, card_weight, clip_end,
                             display_deck, load_track, play_tag)
from motion.library import Picker
from motion.media import probe
from motion.timeline import EditDecisionList, Overlay, Piece, Shot, SoundCue, Transition
from motion.voice import VoiceOver, VoiceUnavailable

FPS = 30
WIDTH = 1080
LAYOUT_VERSION = 5          # bump when the look changes: forces chunk re-render
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}
REWIND_SPEED = 8.0
PAUSE_S = 0.7


@dataclass
class MatchInput:
    clip: Path
    analysis_path: Path

    @property
    def analysis(self) -> dict:
        return json.loads(self.analysis_path.read_text(encoding="utf-8"))


@dataclass
class Chunk:
    name: str
    edl: EditDecisionList
    jobs: list = field(default_factory=list)
    chapter: str | None = None


def _music(seed: int, start: float, end: float, levels: list[tuple[float, float, int]], level: float,
           anchor: float | None = None) -> dict:
    """A music segment (composed independently) for EditDecisionList.music['segments']."""
    secs = [{"start": a - start, "end": b - start, "level": lv} for a, b, lv in levels]
    plan = {"seed": seed, "bpm": 140, "anchor": (anchor - start) if anchor else 0.0, "sections": secs}
    return {"start": start, "end": end, "level": level, "plan": plan}


class LongformDirector:
    def __init__(self, settings: MotionSettings | None = None) -> None:
        self.s = settings or get_settings()
        self.d = Director(self.s)
        self._look: dict | None = None

    # -- planning -------------------------------------------------------------- #

    def plan(self, matches: list[MatchInput], work_dir: Path, *, voice: str | None = None,
             timbre: str = "am_michael", fx: str = "caster", session_name: str = "session",
             template: dict | None = None) -> list[Chunk]:
        if template:  # a long-form template: look, typography, transitions, effects, narrator
            timbre, fx = template["timbre"], template["voice_fx"]
        self.tpl = template
        work_dir.mkdir(parents=True, exist_ok=True)
        pick = Picker(f"{session_name}|longform|{template['id'] if template else ''}", self.s.assets,
                      turbo=voice == "chatterbox-turbo", template=template)
        self.pick = pick
        seed = zlib.crc32(session_name.encode())
        look = pick.effect("look")  # one colour identity for the whole long-form
        self._look = {"preset": look, "intensity": 0.45} if look else None
        prepared = []
        for mi in matches:
            info = probe(mi.clip, self.s)
            a = mi.analysis
            deck, deck_vars = display_deck(a, [m.analysis for m in matches])  # corroborated across the session
            track = load_track(info, self.s)
            end = clip_end(info, self.s)
            bstart = _battle_start(a)
            vstart = battle_end(a, end)  # the fight's real end, not the end screens
            moments = M.mine(a, track, set(deck), lambda c, v: (card_weight(c, v), play_tag(c, v)),
                             (bstart, vstart), info.height)
            plays = [m for m in moments if m.kind == "play"]
            key = [m for m in plays if card_weight(m.card, m.variant) >= 2.0] or plays
            climax = ([m for m in key if m.t >= vstart - 30] or key or [None])[-1]
            peak = M._peak_in(track, max((climax.t if climax else vstart - 14) + 0.5, vstart - 14),
                              vstart - 0.3)[0]
            prepared.append(dict(info=info, a=a, deck=deck, deck_vars=deck_vars, track=track, end=end,
                                 bstart=bstart, vstart=vstart, moments=moments, plays=plays, climax=climax,
                                 peak=peak, mi=mi))
        names = [self.d._deck_name(p["deck"], p["plays"]) for p in prepared]
        deck_name = max(set(names), key=names.count)
        n = len(prepared)
        chunks: list[Chunk] = []
        chunks += self._intro(prepared, pick, seed, deck_name, n)
        for k, p in enumerate(prepared, 1):
            chunks.append(self._match(p, k, n, pick, seed + k, deck_name))
        chunks.append(self._outro(prepared, pick, seed, deck_name))
        if voice:  # ONE synthesis batch for the whole video, then per-chunk placement
            vo = VoiceOver(self.s, voice, 1.1, None, timbre, fx)
            alljobs = [j for c in chunks for j in c.jobs]
            if alljobs:
                try:
                    clips = vo.lines([(j.text, j.emotion) for j in alljobs])
                    i = 0
                    for c in chunks:
                        self.d._place_voice(c.edl, c.jobs, clips[i:i + len(c.jobs)])
                        i += len(c.jobs)
                except VoiceUnavailable as exc:
                    for c in chunks:
                        c.edl.notes.append(f"voice disabled: {exc}")
        for c in chunks:
            c.edl.save(work_dir / f"{c.name}.edl.json")
        return chunks

    def _base_edl(self, clip: Path, info) -> EditDecisionList:
        h = int(round(WIDTH * info.height / info.width / 2)) * 2  # the game's own screen shape
        return EditDecisionList(source=str(clip), width=WIDTH, height=h, fps=FPS, shots=[],
                                layout={"center_y": 0.5, "v": LAYOUT_VERSION},  # zoom 1.0 = whole screen
                                encode={"crf": 19, "preset": "veryfast"},
                                look=dict(self._look) if self._look else {})

    # -- intro ----------------------------------------------------------------- #

    def _intro(self, prepared, pick, seed, deck_name, n) -> list[Chunk]:
        chunks = []
        snippet = 2.6
        total = snippet * n
        for k, p in enumerate(prepared, 1):
            cands = [m for m in p["moments"] if m.kind in ("play", "fight") and m.peak]
            best = max(cands, key=lambda m: m.intensity) if cands else None
            pk = best.peak if best else p["peak"]
            edl = self._base_edl(p["mi"].clip, p["info"])
            lo, hi = pk - 0.8, pk + 0.6
            hit = snippet * 0.55
            edl.shots.append(Shot(pieces=[Piece(lo, hi, snippet, gain=0.8)], follow=0.9,
                                  zoom=[(0, 1.55), (hit, 1.7), (hit + 0.1, 1.85), (snippet, 1.7)],
                                  shakes=[(hit, 0.55)], aberration=[hit],
                                  trans_in=Transition("whip", 0.12, "left" if k % 2 else "right")
                                  if k > 1 else Transition(), label=f"intro_{k}"))
            jobs = []
            if k == 1:
                edl.overlays += [
                    Overlay("letterbox", 0.0, total + 1, {"size": 150}),
                    Overlay("text", 0.05, snippet, {"text": f"{n} MATCHES", "size": 160, "y": 0.2,
                                                    "anim": "slam", "angle": -4, "color": pick.color(0),
                                                    "glow": pick.color(0), "style": pick.font()}),
                    Overlay("text", 0.5, snippet, {"text": deck_name, "size": 96, "y": 0.29, "anim": "words",
                                                   "angle": -4, "max_width": 1000})]
                jobs.append(_VoiceJob(f"{WORDS.get(n, n)} matches. {deck_name.title().replace(' Deck', ' deck')}."
                                      " Let's go!", "hype", 0.1, snippet - 0.2))
            else:
                edl.overlays.append(Overlay("letterbox", 0.0, snippet + 1, {"size": 150}))
            edl.overlays.append(Overlay("tag", 0.1, snippet, {"text": f"MATCH {k}", "size": 72, "x": 0.5,
                                                               "y": 0.8, "color": gfx.WHITE}))
            Director._sfx(edl, pick, "whoosh", 0.0, 0.4)
            Director._sfx(edl, pick, "impact", hit - 0.02, 0.6)
            seg = _music(seed, 0.0, snippet, [(0.0, total, 3)], 0.35)
            seg["plan"]["offset"] = (k - 1) * snippet  # one continuous intro track, sliced per snippet
            seg["plan"]["total"] = total
            edl.music = {"segments": [seg]}
            chunks.append(Chunk(f"00_intro_{k}", edl, jobs, "Intro" if k == 1 else None))
        return chunks

    # -- one match ------------------------------------------------------------- #

    def _match(self, p, k, n, pick, seed, deck_name) -> Chunk:
        info, track = p["info"], p["track"]
        edl = self._base_edl(p["mi"].clip, info)
        jobs: list[_VoiceJob] = []
        facts = {"deck": deck_name, "n": 3, "card": card_name(p["climax"].card) if p["climax"] else None}
        bstart, vstart, end = p["bstart"], p["vstart"], p["end"]
        music_segs = []

        # MATCH N title over the pre-battle seconds
        title_len = 3.2
        t0 = max(0.0, bstart - title_len)
        edl.shots.append(Shot(pieces=[Piece(t0, t0 + title_len, title_len, gain=0.5)],
                              zoom=[(0, 1.0), (title_len, 1.06)], trans_out=Transition("zoom", 0.2),
                              label="title"))
        edl.overlays.append(Overlay("titlecard", 0.0, title_len, {
            "title": f"MATCH {k}", "subtitle": f"OF {n}  |  {deck_name}", "cards": p["deck"][:8],
            "color": pick.color(0),
            "variants": p["deck_vars"][:8]}))
        jobs.append(_VoiceJob(f"Match {WORDS.get(k, k)}!", "hype", 0.35, 1.6))
        Director._sfx(edl, pick, "impact", 0.1, 0.5)
        music_segs.append(_music(seed, 0.0, title_len, [(0.0, title_len, 2)], 0.35))
        t = title_len

        # replay moments: the biggest, spread out, never the finish
        cands = sorted((m for m in p["moments"] if m.kind in ("play", "fight") and m.peak
                        and m.peak < vstart - 18), key=lambda m: -m.intensity)
        replays: list[M.Moment] = []
        for m in cands:
            if len(replays) == 3:
                break
            if all(abs(m.peak - r.peak) > 30 for r in replays) and m.intensity > 1.4:
                replays.append(m)
        replays.sort(key=lambda m: m.peak)
        cuts = []
        for r in replays:  # pause right after the moment, but never over a phase banner
            cut = r.peak + 1.4
            for m in p["moments"]:
                if m.kind in ("phase", "clock") and cut - 2.6 <= m.t <= cut:
                    cut = m.t + 2.6
            cuts.append(min(cut, vstart - 3))

        edges = [bstart] + cuts + [vstart]
        phase_moms = [m for m in p["moments"] if m.kind in ("phase", "clock")]
        key_plays = [m for m in p["plays"] if card_weight(m.card, m.variant) >= 2.0]
        side = 0
        for i in range(len(edges) - 1):
            a0, a1 = edges[i], edges[i + 1]
            live = Shot(pieces=[Piece(a0, a1, a1 - a0)], follow=0.6, label=f"live_{i}")
            zoom = [(0.0, 1.0)]
            for m in key_plays:  # punch in and follow around each key play
                if a0 + 1.5 < m.t < a1 - 2.5:
                    lt = m.t - a0
                    zoom += [(lt - 1.4, 1.0), (lt - 0.6, 1.3), (lt + 2.0, 1.3), (lt + 2.7, 1.0)]
                    edl.overlays.append(Overlay("card", t + lt - 1.0, t + lt + 0.9, {
                        "slug": m.card, "variant": m.variant, "side": "left" if side == 0 else "right",
                        "y": 0.6, "height": 270, "label": pick.caption(m.tag, {**facts, "card": card_name(m.card)}),
                        "label_size": 66, "label_max_width": 520, "glow": gfx.WHITE}))
                    Director._sfx(edl, pick, "pop", t + lt - 0.95, 0.3)
                    Director._fx(live, pick, "impact", lt - 0.2, lt + 0.3, 0.7, attack=0.03, release=0.2)
                    side ^= 1
            live.zoom = _clean_keys(zoom)
            for m in phase_moms:  # overtime: a tense colour from the moment it starts
                if m.tag == "overtime" and m.t < a1:
                    Director._fx(live, pick, "overtime", max(0.0, m.t - a0), a1 - a0, 0.4, attack=1.0, release=0.3)
            if i > 0:
                tr = pick.transition("hard")  # back to live on the template's own transition
                live.trans_in = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
                edl.shots[-1].trans_out = Transition(tr["kind"], tr["dur"], tr["direction"], tr["params"])
            for m in phase_moms:
                if a0 <= m.t < a1:
                    at = t + (m.t - a0)
                    text = pick.caption(m.tag, facts)
                    if m.kind == "phase":
                        edl.overlays.append(banner_layer(Overlay("banner", at, at + 2.0, {
                            "text": text, "y": 0.2, "color": (225, 30, 50) if m.tag == "overtime" else gfx.PURPLE,
                            **({"icon": "elixer/elixir.png"} if m.tag == "double" else {})}),
                            (self.tpl or {}).get("clips", {}).get("banner"), pick.font(), edl.width, self.s))
                    else:
                        edl.overlays.append(Overlay("text", at, at + 2.0, {**pick.style(m.tag), "text": text,
                                                                           "size": 110, "y": 0.22, "max_width": 960}))
                    line = pick.line(m.tag, Director._spoken(facts))
                    if line:
                        jobs.append(_VoiceJob(line[0], line[1], at + 0.15, at + 2.5))
                    Director._sfx(edl, pick, "whoosh" if m.kind == "phase" else "tick", at - 0.05, 0.4)
            edl.shots.append(live)
            bed = _music(seed + 31 * (i + 1), t, t + live.duration, [(t, t + live.duration, 2)], 0.14)
            bed["plan"]["loop"] = round(16 * 240 / 140, 3)  # quiet bed: replays have no game music
            music_segs.append(bed)
            t += live.duration
            if i < len(replays):
                live.trans_out = Transition("glitch", 0.12)
                t = self._pause_rewind_replay(edl, replays[i], a1, t, pick, facts, jobs, music_segs, seed,
                                              caption=True)

        # THE FINISH: pause, rewind, the match-ending push in slow-mo
        if p["climax"] is not None:
            pk = p["peak"]
            edl.shots[-1].trans_out = Transition("glitch", 0.12)
            fin = Moment_like(peak=pk, lo=pk - 1.6, hi=min(pk + 0.8, vstart))
            t = self._pause_rewind_replay(edl, fin, vstart, t, pick, facts, jobs, music_segs, seed,
                                          caption=False, speed=0.4, finish=True,
                                          overtime=any(m.tag == "overtime" for m in p["moments"]))
        res = Shot(pieces=[Piece(vstart, end, end - vstart)], zoom=[(0, 1.12), (1.2, 1.0)],
                   trans_in=Transition("zoom", 0.18), label="result")
        edl.shots[-1].trans_out = Transition("zoom", 0.18)
        edl.shots.append(res)
        edl.overlays.append(Overlay("text", t + 1.2, t + res.duration, {
            "text": pick.caption("result", facts), "size": 190, "y": 0.17, "anim": "pop", "angle": -6,
            "color": pick.color(0), "glow": pick.color(0), "style": pick.font()}))
        line = pick.line("result", Director._spoken(facts))
        if line:
            jobs.append(_VoiceJob(line[0], line[1], t + 1.2, t + res.duration))
        music_segs.append(_music(seed + 9, t, t + res.duration, [(t, t + res.duration, 5)], 0.3))
        edl.music = {"segments": music_segs}
        edl.notes = [f"match {k}: replays at {[round(r.peak) for r in replays]}, finish peak {p['peak']:.0f}s"]
        return Chunk(f"{k:02d}_match", edl, jobs, f"Match {k}")

    def _pause_rewind_replay(self, edl, r, cut: float, t: float, pick, facts, jobs, music_segs, seed, *,
                             caption: bool, speed: float = 0.5, finish: bool = False,
                             overtime: bool = False) -> float:
        """PAUSE (freeze) -> REWIND (real reverse playback) -> REPLAY (slow-mo) as ONE shot."""
        lo, hi = r.lo if finish else r.peak - 1.8, r.hi if finish else r.peak + 0.9
        rew_src = max(0.5, cut - lo)
        rew_out = max(0.35, rew_src / REWIND_SPEED)
        slow_out = (hi - lo) / speed
        hit = PAUSE_S + rew_out + (r.peak - lo) / speed
        shot = Shot(pieces=[Piece(cut, cut, PAUSE_S, gain=0.0),           # PAUSE
                            Piece(cut, lo, rew_out, gain=0.0),             # REWIND (backwards)
                            Piece(lo, hi, slow_out, gain=0.85)],           # REPLAY
                    follow=0.85, label="finish" if finish else "replay",
                    trans_in=Transition("glitch", 0.12), trans_out=Transition("glitch", 0.14))
        d = PAUSE_S + rew_out + slow_out
        shot.zoom = [(0, 1.0), (PAUSE_S, 1.06), (PAUSE_S + rew_out, 1.35), (PAUSE_S + rew_out + 0.4, 1.45),
                     (hit, 1.75 if not finish else 1.9), (hit + 0.15, 1.9 if not finish else 2.05), (d, 1.7)]
        shot.shakes = [(hit, 0.8 if finish else 0.6)]
        shot.aberration = [PAUSE_S + 0.05, hit]
        edl.shots.append(shot)
        Director._fx(shot, pick, "pause", 0.0, PAUSE_S, attack=0.05, release=0.0)
        Director._fx(shot, pick, "rewind", PAUSE_S, PAUSE_S + rew_out, attack=0.0, release=0.05)
        Director._fx(shot, pick, "replay", PAUSE_S + rew_out, d, 0.75)          # the replay's look
        Director._fx(shot, pick, "slowmo", hit - 0.6, hit + 0.8, 0.8)
        if finish:  # the finish effect lands ON the match-ending hit, not at the replay start
            Director._fx(shot, pick, "finish", hit - 0.02, hit + 0.45, attack=0.0, release=0.25)
        else:
            Director._fx(shot, pick, "impact", hit - 0.05, hit + 0.4, attack=0.03, release=0.2)
        # on-screen: pause symbol, rewind tag, replay bug, caption
        edl.overlays += [Overlay("pause", t, t + PAUSE_S + 0.05, {}),
                         Overlay("tag", t + PAUSE_S, t + PAUSE_S + rew_out, {"text": "<< REWIND", "size": 84,
                                                                              "x": 0.5, "y": 0.2,
                                                                              "color": gfx.WHITE}),
                         Overlay("replay", t + PAUSE_S + rew_out, t + d, {})]
        # the pause must SOUND like a stop, not dead air: thud + tape warble through pause and rewind
        Director._sfx(edl, pick, "tick", t + 0.02, 0.6)
        Director._sfx(edl, pick, "impact", t + 0.02, 0.35)
        edl.sounds.append(SoundCue("rewind", t + 0.05, 0.55, {"dur": PAUSE_S + rew_out + 0.1, "seed": int(t) % 97}))
        start_rp = t + PAUSE_S + rew_out
        if finish:
            edl.overlays.append(Overlay("text", start_rp + 0.1, t + d, {
                "text": "THE FINISH", "size": 140, "y": 0.18, "anim": "slam", "angle": -3,
                "color": pick.color(0), "glow": pick.color(0), "style": pick.font()}))
            edl.overlays.append(Overlay("letterbox", start_rp, t + d + 0.1, {"size": 150}))
            cl = pick.caption("climax_overtime" if overtime else "climax_regular", facts)
            jobs.append(_VoiceJob(cl.capitalize() + "...", "tense", start_rp + 0.3, t + hit))
            edl.sounds.append(SoundCue("riser", t + hit - 1.4, 0.5, {"dur": 1.4}))
        elif caption:
            tag = (r.side or "fight") if r.kind == "fight" else r.tag
            cap = pick.caption(tag, {**facts, "card": card_name(r.card) if r.card else None}) or "LOOK AT THIS"
            style = pick.style(tag if tag in ("attack", "defense", "fight") else "default")
            edl.overlays.append(Overlay("text", start_rp + 0.2, t + d, {**style, "text": cap, "size": 110,
                                                                       "y": 0.2, "max_width": 960}))
            line = pick.line(tag if tag in ("attack", "defense", "fight") else "fight", Director._spoken(facts))
            if line:
                jobs.append(_VoiceJob(line[0], line[1], start_rp + 0.2, t + d - 0.3))
        Director._sfx(edl, pick, "impact", t + hit - 0.01, 0.9 if finish else 0.6)
        music_segs.append(_music(seed + int(t), start_rp, t + d,
                                 [(start_rp, t + hit, 1 if finish else 2), (t + hit, t + d, 4)],
                                 0.3 if finish else 0.22, anchor=t + hit))
        return t + d

    # -- outro ----------------------------------------------------------------- #

    def _outro(self, prepared, pick, seed, deck_name) -> Chunk:
        last = prepared[-1]
        edl = self._base_edl(last["mi"].clip, last["info"])
        vstart, end = last["vstart"], last["end"]
        dur = 7.5
        edl.shots.append(Shot(pieces=[Piece(vstart, end, dur, gain=0.3)], zoom=[(0, 1.0), (dur, 1.12)],
                              trans_in=Transition("blur", 0.2), label="outro"))
        all_plays = [m for p in prepared for m in p["plays"]]
        counts: dict[str, int] = {}
        for m in all_plays:
            counts[m.card] = counts.get(m.card, 0) + 1
        top = max(counts, key=counts.get) if counts else None
        ot = sum(1 for p in prepared if any(m.tag == "overtime" for m in p["moments"]))
        rows = [("MATCHES", len(prepared)), ("WENT TO OVERTIME", ot), ("CARDS PLAYED", len(all_plays))]
        if top:
            rows.append(("MOST PLAYED", card_name(top)))
        edl.overlays.append(Overlay("stats", 0.0, dur, {"title": "SESSION RECAP", "rows": rows,
                                                          "cta": "SUBSCRIBE FOR MORE"}))
        jobs = [_VoiceJob("That's the session. G G, see you in the next one!", "hype", 1.0, dur - 0.5)]
        Director._sfx(edl, pick, "impact", 0.1, 0.4)
        edl.music = {"segments": [_music(seed + 99, 0.0, dur, [(0.0, dur * 0.6, 3), (dur * 0.6, dur, 5)], 0.4)]}
        return Chunk("99_outro", edl, jobs, "Recap")

    # -- render + join ----------------------------------------------------------- #

    def render(self, chunks: list[Chunk], work_dir: Path, dest: Path, log=print, on_fraction=None) -> dict:
        """`on_fraction(0..1)` reports progress across all chunks, weighted by duration."""
        import hashlib

        from motion.compositor import Compositor

        comp = Compositor(self.s)
        parts, chapters, acc = [], [], 0.0
        total = sum(c.edl.duration for c in chunks) or 1.0
        before = 0.0  # seconds of the video already rendered or reused
        for c in chunks:
            out = work_dir / f"{c.name}.mp4"
            edl_file = work_dir / f"{c.name}.edl.json"
            key = hashlib.sha1(edl_file.read_bytes()).hexdigest()[:16] if edl_file.is_file() else "x"
            kf = out.with_name(out.name + ".key")
            if not (out.is_file() and kf.is_file() and kf.read_text(encoding="utf-8").strip() == key):
                log(f"  rendering {c.name} ({c.edl.duration:.1f}s)")  # new or changed chunk
                done_before = before
                comp.render(c.edl, Path(c.edl.source), out,
                            on_fraction=(lambda f: on_fraction((done_before + f * c.edl.duration) / total))
                            if on_fraction else None)
                kf.write_text(key, encoding="utf-8")
            before += c.edl.duration
            if on_fraction:
                on_fraction(before / total)
            parts.append(out)
            if c.chapter:
                chapters.append((acc, c.chapter))
            acc += probe(out, self.s).duration
        lst = work_dir / "concat.txt"
        lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)
        joined = work_dir / "joined.mp4"
        proc = subprocess.run([self.s.ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                               "-c", "copy", str(joined)], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"concat failed: {proc.stderr[-400:]}")
        limit_audio(joined, dest, self.s)  # whole-video true-peak safety; video stream copied
        chap_txt = "\n".join(f"{int(s // 60)}:{int(s % 60):02d} {name}" for s, name in chapters)
        dest.with_suffix(".chapters.txt").write_text(chap_txt + "\n", encoding="utf-8")
        return {"output": str(dest), "duration": round(acc, 1), "chapters": chap_txt}


@dataclass
class Moment_like:
    peak: float
    lo: float
    hi: float
    kind: str = "finish"
    side: str | None = None
    tag: str = "finish"
    card: str | None = None


def limit_audio(src: Path, dest: Path, s: MotionSettings) -> None:
    """Re-limit only the audio of a finished video to -1.5 dBFS (4x oversampled true-peak
    limiter), copying the video stream untouched - seconds, not a re-render."""
    proc = subprocess.run([s.ffmpeg, "-v", "error", "-y", "-i", str(src), "-c:v", "copy",
                           "-af", "aresample=192000,alimiter=limit=0.84:attack=2:release=60:level=false,"
                                  "aresample=48000",
                           "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(dest)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"audio limit failed: {proc.stderr[-400:]}")


def _clean_keys(keys: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for k in sorted(keys):
        if k[0] < 0:
            continue
        if out and k[0] - out[-1][0] < 0.05:
            out[-1] = k
        else:
            out.append(k)
    return out or [(0.0, 1.0)]
