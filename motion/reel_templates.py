"""CapCut / VN-style templates: drop clips in, the template's beat-timed slots do the rest.

A template (library/reel_templates.json) is SLOTS measured in BEATS. The song decides the
seconds: slot boundaries sit on the song's real beat times, and the music window is chosen
so the drop lands exactly on the template's ``drop_slot``. Each slot has a speed mode, a
zoom, effects, a transition and optional text; clips fill slots in the order given (like
CapCut) or by best moment. Everything compiles to the normal EDL -> normal compositor.
"""

from __future__ import annotations

import json
import zlib
from functools import lru_cache
from pathlib import Path

import numpy as np

from motion import quality
from motion.config import MotionSettings, get_settings
from motion.reel import OUT_H, OUT_W, Prep, Song, _GL_SKIP, _scenes, _source_energy, _windows
from motion.timeline import EditDecisionList, Overlay, Piece, Shot, Transition

_LIB = Path(__file__).resolve().parent / "library" / "reel_templates.json"


@lru_cache(maxsize=1)
def templates() -> dict[str, dict]:
    return {t["id"]: t for t in json.loads(_LIB.read_text(encoding="utf-8"))["templates"]}


def _slots(tpl: dict, total_beats: int) -> list[dict]:
    """intro once, loop repeated, outro last - trimmed/filled to ``total_beats``."""
    intro, loop, outro = tpl.get("intro", []), tpl.get("loop", []), tpl.get("outro", [])
    out = list(intro)
    used = sum(s["beats"] for s in out)
    tail = sum(s["beats"] for s in outro)
    k = 0
    while loop and used + tail < total_beats:
        s = loop[k % len(loop)]
        if used + tail + s["beats"] > total_beats:
            s = {**s, "beats": total_beats - used - tail}
        out.append(s)
        used += s["beats"]
        k += 1
    return out + list(outro)


def _pieces(mode: str, D: float, w: dict, gain: float) -> list[Piece]:
    """Source pieces for one slot of D seconds in window w (peak aligned to the beat)."""
    p, a, b = w["peak"], w["a"], w["b"]

    def clamp(s0, need):
        return max(a, min(s0, b - need))
    if mode == "velocity" and D >= 0.5:
        so, fo = 0.38 * D, 0.62 * D
        s0 = clamp(p - 0.04, so * 0.32 + fo * 2.8 * 0.6)
        s1 = s0 + so * 0.32
        s2 = min(b, s1 + fo * 2.8)
        return [Piece(s0, s1, so, gain=gain), Piece(s1, max(s2, s1 + 0.05), fo, curve="in_cubic", gain=gain)]
    if mode == "ramp_in" and D >= 0.5:  # fast, braking into the next beat
        fo, so = 0.6 * D, 0.4 * D
        s0 = clamp(p - fo * 2.6 - so * 0.35, fo * 2.6 + so * 0.35)
        s1 = s0 + fo * 2.6
        return [Piece(s0, s1, fo, curve="out_cubic", gain=gain), Piece(s1, s1 + so * 0.35, so, gain=gain)]
    if mode in ("slowmo", "teaser"):
        s0 = clamp(p - 0.35 * D * 0.4, D * 0.4)
        return [Piece(s0, s0 + D * 0.4, D, gain=gain)]
    if mode == "fast":
        s0 = clamp(p - D * 0.8, D * 2.4)
        return [Piece(s0, min(b, s0 + D * 2.4), D, gain=gain)]
    s0 = clamp(p - 0.15 * D, D)
    return [Piece(s0, min(b, s0 + D) if b - s0 >= D else s0 + D, D, gain=gain)]


_ZOOM = {"punch": lambda D, k: [(0.0, 1.0 + 0.14 * k), (min(0.3, D * 0.4), 1.04), (D, 1.0)],
         "push": lambda D, k: [(0.0, 1.0), (D, 1.1)],
         "drift": lambda D, k: [(0.0, 1.07), (D, 1.0)],
         "gentle": lambda D, k: [(0.0, 1.0), (D, 1.0 + 0.015 * D)],  # one push RATE for every shot (1.5 %/s)
         "none": lambda D, k: [(0.0, 1.0)]}


TRANSITION_STYLES = ("reference", "smooth", "trendy")


def _speed_curve(D: float, base: float, land: bool, ramp: bool, beat: float) -> list[tuple[float, float]]:
    """One shot's playback speed over time, as short constant-speed steps (~0.1 s; the source is
    frame-interpolated so slow steps glide): ``base`` throughout, a LAND (opens at 0.55x and
    eases up over ~0.6 s) after a strong cut, a RAMP (accelerates to ~1.7x over the last beat)
    into the next strong cut. Eased with smoothstep / quadratic so speed never jumps."""
    n = max(4, int(round(D / 0.1)))
    ts = np.linspace(0.0, D, n + 1)
    mids = (ts[:-1] + ts[1:]) / 2
    sp = np.full(n, float(base))
    if land:
        L = min(0.6, D * 0.35)
        k = mids < L
        x = mids[k] / L
        sp[k] = 0.55 + (base - 0.55) * (x * x * (3 - 2 * x))
    if ramp:
        R = min(beat, D * 0.3)
        k = mids > D - R
        x = (mids[k] - (D - R)) / R
        sp[k] = np.maximum(sp[k], base + (1.7 - base) * x * x)
    return [(float(dt), float(v)) for dt, v in zip(np.diff(ts), sp)]


def _music_weight(why: str) -> float:
    """How much a cut point deserves a transition, from what the MUSIC does there: transitions
    belong on phrase starts and section changes (the drop, the chorus), not on a passing beat."""
    if "phrase" in why or "section" in why:
        return 1.8
    if "downbeat" in why or "lyric" in why or "reference" in why:
        return 1.2
    return 0.6


def _motion_transitions(edl, qtr, shot_clip: list[int], style: str, pick, rng, bounds,
                        cut_why: list[str] | None = None, minimal: bool = False) -> None:
    """Per cut, how the camera moves at the end of the outgoing shot and the start of the
    incoming one (motion/quality.motion_at) picks the transition - what an editor does by eye:

      same clip twice in a row  -> punch-in jump cut (the 2nd part starts 15 % tighter)
      reference                 -> otherwise keep the reference's own cut / dissolve
      smooth                    -> a pan or tilt carries on as a WHIP in the same direction,
                                   a walk forward as a ZOOM-THROUGH, still shots cut on the beat
      trendy                    -> the same, and still shots get a CapCut-style accent
                                   (flash dip / spin / soft blur) in rotation
    """
    from motion.director import Director

    log = []
    accents = ["flashdip", "blur", "spin", "flashdip", "blur"]
    k_acc = 0
    cands = []  # (strength, i, kind, direction, dur, m_out, m_in)
    for i in range(1, len(edl.shots)):
        prev, cur = edl.shots[i - 1], edl.shots[i]
        a_cut = bounds[i] if i < len(bounds) else sum(s.duration for s in edl.shots[:i])
        if shot_clip[i] == shot_clip[i - 1] and minimal:
            # the 30 % rule: a cut inside one clip reads as INTENDED only when the framing changes a
            # lot - wide -> a 1.32x close-up (like a second camera), then back to wide. A 14 %
            # punch reads as a mistake, the same framing as a glitch.
            close = bool(prev.zoom) and prev.zoom[0][1] >= 1.25
            z0 = 1.0 if close else 1.32
            cur.zoom = [(0.0, z0), (cur.duration, z0 + 0.015 * cur.duration)]
            cur.follow = 0.0 if close else 0.6  # the close-up keeps the action in frame
            log.append(f"{a_cut:.2f}s {'back to wide' if close else 'close-up 1.32x'} (same clip, 30 % rule)")
            continue
        if shot_clip[i] == shot_clip[i - 1]:  # a beat jump cut inside one clip: alternate the framing
            punched = bool(prev.zoom) and prev.zoom[0][1] >= 1.1
            cur.zoom = [(0.0, 1.0), (cur.duration, 1.04)] if punched else [(0.0, 1.14), (cur.duration, 1.17)]
            log.append(f"{a_cut:.2f}s {'pull-out' if punched else 'punch-in'} (same clip, beat jump cut)")
            continue
        if cur.trans_in.kind != "cut" or style == "reference":
            continue
        out_end = prev.pieces[-1].src_end
        m_out = quality.motion_at(qtr, out_end - 0.35, out_end)
        m_in = quality.motion_at(qtr, cur.pieces[0].src_start, cur.pieces[0].src_start + 0.35)
        why = cut_why[i] if cut_why and i < len(cut_why) else ""
        if minimal and not ("phrase" in why or "section" in why):
            continue  # minimal: a camera-move transition only where the SONG opens a new phrase
        mw = _music_weight(why) if cut_why else 1.0
        for mo in (m_out, m_in):  # the outgoing shot's move leads; else the incoming one's
            if mo["kind"] in ("pan", "tilt"):
                cands.append((mw * (abs(mo["dx"]) + abs(mo["dy"])), i, "whip", mo["direction"], 0.15, m_out, m_in))
                break
            if mo["kind"] == "forward":
                cands.append((mw * mo["div"] * 3.0, i, "zoom", "", 0.18, m_out, m_in))
                break
        else:
            if style == "trendy":
                cands.append((0.5 * mw, i, "accent", "", 0.0, m_out, m_in))
            elif "section" in why:  # a new part of the song over still pictures: a soft dissolve
                cands.append((1.0 * mw, i, "dissolve", "", 0.35, m_out, m_in))
    # An editor spends transitions sparingly: the strongest camera moves get one (about a third
    # of the cuts for smooth, two thirds for trendy), never the same kind on two cuts in a row -
    # four zoom-throughs in 24 s read as a preset, not as editing. The rest stay cuts on the beat.
    n_cuts = len(edl.shots) - 1  # fast cutting needs FEWER transitions per cut, not more
    budget = max(1, int(round(min(n_cuts * (0.35 if style == "smooth" else 0.65),
                                  (2 if style == "smooth" else 4) + 0.12 * n_cuts))))
    if minimal:
        budget = min(budget, 2)
    chosen: dict[int, tuple] = {}
    for c in sorted(cands, key=lambda c: -c[0]):
        if len(chosen) >= budget:
            break
        near = [chosen.get(c[1] - 1), chosen.get(c[1] + 1)]
        if any(n is not None and n[2] == c[2] for n in near):
            continue
        chosen[c[1]] = c
    for i in sorted(chosen):
        _s, _i, kind, direction, dur, m_out, m_in = chosen[i]
        prev, cur = edl.shots[i - 1], edl.shots[i]
        a_cut = bounds[i] if i < len(bounds) else sum(s.duration for s in edl.shots[:i])
        if kind == "accent":
            kind = accents[k_acc % len(accents)]
            direction = "cw" if k_acc % 2 else "ccw"
            dur = {"flashdip": 0.1, "blur": 0.14, "spin": 0.16}[kind]
            k_acc += 1
        dur = min(dur, prev.duration * 0.4, cur.duration * 0.4)
        if kind == "dissolve":
            tr = Transition("mix", dur, "", {"mix": "dissolve"})
            prev.trans_out, cur.trans_in = tr, Transition(tr.kind, tr.dur, tr.direction, dict(tr.params))
        elif kind == "whip":  # both shots travel together, smeared (mixlib.whippan)
            tr = Transition("mix", dur * 0.85, "", {"mix": "whippan", "params": {"dir": direction}})
            prev.trans_out, cur.trans_in = tr, Transition(tr.kind, tr.dur, tr.direction, dict(tr.params))
        else:
            prev.trans_out = Transition(kind, dur, direction, {})
            cur.trans_in = Transition(kind, dur, direction, {})
        if kind in ("whip", "zoom", "spin"):  # whoosh peaks ON the cut (= on the beat)
            Director._sfx(edl, pick, "whoosh", a_cut - dur, 0.2 if style == "smooth" else 0.28, hit=a_cut)
        why = cut_why[i] if cut_why and i < len(cut_why) else ""
        log.append(f"{a_cut:.2f}s {kind}{(' ' + direction) if direction else ''} "
                   f"(camera: {m_out['kind']} -> {m_in['kind']}{'; music: ' + why if why else ''})")
    edl.notes.append("TRANSITIONS " + style + ": " + ("; ".join(log) or "hard cuts"))


def direct_template(prep: Prep, song: Song, tpl: dict, *, title: str | None = None, subtitle: str | None = None,
                    lines: list[str] | None = None, bars: int | None = None, fps: int = 30, keep_audio: float = 0.0,
                    order: str | None = None, mute: bool = False, settings: MotionSettings | None = None,
                    cuts: list[float] | None = None, song_from: float | None = None,
                    assign: list[int] | None = None, transition_style: str | None = None,
                    cut_why: list[str] | None = None, speeds: list[dict] | None = None) -> EditDecisionList:
    """``cuts`` (shot boundaries in seconds, 0 .. end) + ``song_from`` replace the beat grid: the
    edit cuts EXACTLY where a reference edit cut, on the same song from the same moment.
    ``assign`` names the clip for each slot (a clip given two slots shows two moments of it)."""
    from motion import gltrans
    from motion.director import Director
    from motion.library import Picker, load
    from motion.templates import catalog

    s = settings or get_settings()
    theme = catalog().get(f"{tpl.get('theme', 'hyper_tiktok')}.replay.1")
    seed_text = f"tpl|{tpl['id']}|{Path(song.path).stem}|{prep.source}"
    pick = Picker(seed_text, s.assets, template=theme)
    rng = np.random.default_rng(zlib.crc32(seed_text.encode()))
    presets = load("effects")["presets"]

    # -- slots in beats, then the music window: the drop lands on drop_slot's first beat
    total_beats = 4 * int(bars or tpl.get("bars", 8))
    slots = _slots(tpl, total_beats)
    starts_b = np.cumsum([0] + [sl["beats"] for sl in slots])
    drop_beat = float(starts_b[min(int(tpl.get("drop_slot", 0)), len(slots) - 1)])
    beats = song.beats
    if song.drop is not None:
        i_drop = int(np.argmin(np.abs(beats - song.drop)))
        i0 = i_drop - int(round(drop_beat))
    else:
        i0 = song.downbeat_phase
    i0 = int(min(max(i0, 0), max(0, len(beats) - total_beats - 1)))
    beat_dt = 60.0 / song.bpm

    def beat_time(k: float) -> float:  # song time of (fractional) beat k from i0, on the real beat grid
        j = i0 + k
        lo = int(np.floor(j))
        if lo + 1 < len(beats):
            return float(beats[lo] + (j - lo) * (beats[lo + 1] - beats[lo]))
        return float(beats[-1] + (j - (len(beats) - 1)) * beat_dt)

    t_song = beat_time(0)
    bounds = [beat_time(k) - t_song for k in starts_b]
    if cuts:  # the reference's own cut points on its own song
        slots = [dict(sl) for sl in tpl["loop"]][:len(cuts) - 1]
        bounds = [float(c) for c in cuts]
        t_song = float(song_from or 0.0)
        starts_b = np.array([(c + t_song - (beats[0] if len(beats) else 0.0)) / beat_dt for c in bounds])

    # -- clip windows: in the GIVEN order (CapCut) or best moment first, never the same clip twice in a row
    info, track = _source_energy(prep, s)
    try:  # measured shot quality: which moments are worth keeping (motion/quality.py)
        qtr = quality.analyze(prep.source, s, log=lambda *a: None, bounds=[sp.start for sp in prep.spans])
    except Exception:  # noqa: BLE001 - quality only refines the picks
        qtr = None
    pool = _windows(_scenes(prep), track, 1.5)
    # the LAST clip starting at/before the window (scene starts are rounded to 1 ms, so a
    # half-open end test would hand a clip's first scene to the clip before it)
    clip_of = lambda w: max((k for k, sp in enumerate(prep.spans)  # noqa: E731
                             if sp.start - 2e-3 <= w["a"]), default=0)
    by_clip: dict[int, list[dict]] = {}
    for w in sorted(pool, key=lambda w: -w["energy"]):
        by_clip.setdefault(clip_of(w), []).append(w)
    mode_order = order or tpl.get("order", "best" if tpl.get("media") != "photo" else "given")
    used = {k: 0 for k in by_clip}
    best = max(pool, key=lambda w: w["energy"]) if pool else None

    def window_for(i: int, prev: int | None) -> dict:
        n = len(prep.spans)
        if assign:
            c = assign[i]
        elif mode_order == "given":
            c = i % n
        else:  # best: the most dynamic clip not used much, never the previous one
            c = max(by_clip, key=lambda c: (by_clip[c][min(used[c], len(by_clip[c]) - 1)]["energy"]
                                             - 0.35 * used[c] * max(w["energy"] for w in pool)
                                             - (9e9 if c == prev and n > 1 else 0)))
        ws = by_clip.get(c) or [best]
        w = ws[used.get(c, 0) % len(ws)]
        used[c] = used.get(c, 0) + 1
        return w

    edl = EditDecisionList(source=prep.source, width=OUT_W, height=OUT_H, fps=fps, shots=[],
                           title=title or "", layout={"center_y": 0.5})
    look = tpl.get("look")
    if look in presets:
        edl.look = {"preset": look, "intensity": 0.5}
    gl_names = [n for n in gltrans.catalog() if n not in _GL_SKIP] if gltrans.available() else []
    rng.shuffle(gl_names)
    gl_i, prev_clip, text_i = 0, None, 0
    shot_clip: list[int] = []
    texts = {"title": title, "subtitle": subtitle}
    line_list = list(lines or [])
    gain = 0.0 if not keep_audio else keep_audio
    hk0 = tpl.get("hook") or {}
    hook_texts = {texts.get(hk0.get("text", "title"))} | ({subtitle} if hk0.get("clip", "text") != "text" else set())
    hook_end = hk0.get("beats", 0) * beat_dt if hk0 else 0.0
    people = any(sp.faces for sp in prep.spans)
    drop_t = bounds[min(int(tpl.get("drop_slot", 0)), len(slots) - 1)]

    def add_fx(shot: Shot, name: str, start: float, end: float, k: float = 1.0) -> None:
        if name.startswith("@"):
            ctx = name[1:]
            if ctx == "subject" and not people:
                return
            Director._fx(shot, pick, ctx, start, end, k, attack=0.03, release=0.1)
        elif name in presets:
            shot.fx.append({"preset": name, "start": round(start, 3), "end": round(end, 3), "intensity": k,
                            "attack": 0.03, "release": 0.1})

    for i, sl in enumerate(slots):
        a, b = bounds[i], bounds[i + 1]
        D = b - a
        if D < 0.12:
            continue
        mode = sl.get("mode", "normal")
        w = best if (mode == "teaser" and best) else window_for(i, prev_clip)
        prev_clip = clip_of(w)
        calm = tpl.get("calm") or tpl.get("id") == "vlog_clean"
        if assign:
            prev_clip = assign[i]
        if (qtr is not None and mode == "normal" and prep.spans and not prep.spans[prev_clip].still
                and (calm or assign or mode_order == "given")):
            # THE BEST MOMENT by measured quality (sharp, steady, well exposed, no whip inside,
            # calm in/out points) - not the motion peak, which on a handheld phone clip is
            # usually a swing. A clip filling several slots is split in time order.
            sp = prep.spans[prev_clip]
            k_tot = assign.count(prev_clip) if assign else 1
            k_idx = assign[:i].count(prev_clip) if assign else 0
            part = sp.duration / k_tot
            lo, hi = sp.start + part * k_idx + 0.05, sp.start + part * (k_idx + 1) - 0.05
            spd = speeds[i] if speeds and i < len(speeds) else None
            if spd:
                # SPEED FROM THE SONG: a curve per shot (quiet = soft slow motion, busy = a touch
                # faster, ramp into a strong cut, land slowly after one); the clip stretch it needs
                # is picked for quality AND for movement that matches the music's energy
                segs = _speed_curve(D, spd["base"], spd.get("land", False), spd.get("ramp", False), beat_dt)
                need = sum(dt * v for dt, v in segs)
                if need > hi - lo:  # not enough clip: slow the whole curve down (never below 0.5x)
                    if hi - lo < need * 0.6:
                        lo, hi = sp.start + 0.05, sp.start + sp.duration - 0.05
                    k = max(0.5 / max(v for _dt, v in segs), min(1.0, (hi - lo) / need))
                    segs = [(dt, v * k) for dt, v in segs]
                    need = sum(dt * v for dt, v in segs)
                    if need > hi - lo:  # still too short: fit exactly, never run into the next clip
                        segs = [(dt, v * (hi - lo) / need) for dt, v in segs]
                        need = hi - lo
                a0, _sc = quality.best_window(qtr, lo, max(lo + need, hi), need, energy=spd.get("energy"))
                w = {"a": a0, "b": a0 + need, "peak": a0, "energy": 0.0, "segs": segs}
            elif hi - lo >= D:
                a0, _sc = quality.best_window(qtr, lo, hi, D)
                w = {"a": a0, "b": a0 + D, "peak": a0 + 0.15 * D, "energy": 0.0}
            else:
                # not enough clip for the slot: the best stretch of at least 60 % of it, slowed to
                # fit (never slower than 0.6x) - the good part, not the whole clip floor and all
                L = max(D * 0.6, min(hi - lo, D))
                if hi - lo < L:
                    lo, hi = sp.start + 0.05, sp.start + sp.duration - 0.05
                L = min(L, hi - lo)
                a0, _sc = quality.best_window(qtr, lo, hi, L)
                w = {"a": a0, "b": a0 + L, "peak": a0, "energy": 0.0, "slow": True}
        if w.get("slow") or w.get("segs"):
            pass
        elif prep.spans and w["b"] - w["a"] < D * (2.4 if mode == "fast" else 1.0):
            # the scene is shorter than the slot: use the whole clip rather than run past the
            # scene into the NEXT clip (a cut inside one phone clip beats a stray clip)
            sp = prep.spans[prev_clip]
            w = {**w, "a": sp.start, "b": sp.start + sp.duration}
        still = prep.spans[prev_clip].still if prep.spans else False
        if still or mode == "photo3d":
            shot = Shot(pieces=[Piece(w["a"] + 0.2, w["a"] + 0.2, D, gain=0.0)], label=f"slot{i}:photo")
            if still:
                add_fx(shot, "@still3d", 0.0, D)
        elif w.get("segs"):
            pieces, cur = [], w["a"]
            for dt, v in w["segs"]:
                pieces.append(Piece(cur, cur + dt * v, dt, gain=gain))
                cur += dt * v
            shot = Shot(pieces=pieces, label=f"slot{i}:music-speed")
        elif w.get("slow"):
            shot = Shot(pieces=[Piece(w["a"], w["b"], D, gain=gain)], label=f"slot{i}:slow")
        elif prep.spans and mode == "normal" and w["b"] - w["a"] < D:
            # the whole clip is shorter than the slot: play it all, gently slowed, never
            # running on into the next clip
            sp = prep.spans[prev_clip]
            a0, b0 = sp.start + 0.05, sp.start + sp.duration - 0.05
            shot = Shot(pieces=[Piece(a0, max(b0, a0 + 0.1), D, gain=gain)], label=f"slot{i}:stretch")
        else:
            shot = Shot(pieces=_pieces(mode, D, w, gain), label=f"slot{i}:{mode}")
        down = abs(((starts_b[i]) % 4)) < 1e-6
        punch_k = 1.6 if abs(a - drop_t) < 1e-3 else (1.0 if down else 0.5)
        shot.zoom = _ZOOM.get("none" if (still or mode == "photo3d") else sl.get("zoom", "none"),
                              _ZOOM["none"])(D, punch_k)
        shake = float(sl.get("shake", 0.0)) or (tpl.get("accents", {}).get("downbeat_shake", 0.0) if down else 0.0)
        if shake:
            shot.shakes = [(0.0, shake)]
        for f in sl.get("fx", []):
            add_fx(shot, f, 0.0, D, 0.8)
        for f in tpl.get("fx_all", []):
            add_fx(shot, f, 0.0, D, 0.6)
        if abs(a - drop_t) < 1e-3:  # THE DROP
            for f in tpl.get("accents", {}).get("drop", []):
                add_fx(shot, f, 0.0, min(D, 0.45) if not f.startswith("@subject") else D, 1.0)
            shot.aberration = [0.0]
            if not calm:  # a soft vlog has no impact hit
                Director._sfx(edl, pick, "impact", a, 0.45)
        tr = sl.get("transition", "cut")
        if i > 0 and tr != "cut":
            t = None
            if tr == "flash":
                add_fx(shot, "flash_white", 0.0, 0.14, 0.85)
            elif tr == "theme":
                t = pick.transition("hard")
            elif tr.startswith("gl") and gl_names:
                name = tr.split(":", 1)[1] if ":" in tr else gl_names[gl_i % len(gl_names)]
                gl_i += 0 if ":" in tr else 1
                t = {"kind": "mix", "dur": 0.2, "direction": "", "sfx": "whoosh",
                     "params": {"mix": "gl", "params": {"name": name}}}
            elif tr == "dissolve":  # a soft crossfade (measured from the reference)
                t = {"kind": "mix", "dur": float(sl.get("trans_dur") or 0.3), "direction": "", "sfx": None,
                     "params": {"mix": "dissolve"}}
            elif tr in ("whip", "zoom", "glitch", "spin"):
                t = {"kind": tr, "dur": 0.16, "direction": "left" if i % 2 else "right", "sfx": "whoosh", "params": {}}
            if t:
                edl.shots[-1].trans_out = Transition(t["kind"], t["dur"], t["direction"], t["params"])
                shot.trans_in = Transition(t["kind"], t["dur"], t["direction"], t["params"])
                if t.get("sfx"):
                    Director._sfx(edl, pick, t["sfx"], a - t["dur"], 0.28, hit=a)
        key = sl.get("text")
        if key:
            txt = (line_list[text_i % len(line_list)] if line_list else None) if key == "line" else texts.get(key)
            text_i += key == "line"
            if txt and txt in hook_texts and a < hook_end:  # the hook already shows it right now
                txt = None
            if txt:
                edl.overlays.append(Overlay("text", round(a + 0.05, 3), round(b - 0.02, 3), {
                    "text": txt.upper(), "size": 110, "y": 0.42 if key == "line" else 0.3, "anim": "words",
                    "stagger": min(0.22, max(0.08, D / max(2, len(txt.split())) / 2)), "angle": -3,
                    "max_width": 960, "style": pick.font(), "color": pick.color(1), "behind": people}))
        edl.shots.append(shot)
        shot_clip.append(prev_clip)

    # -- cuts that FOLLOW THE CAMERA: measured motion at each cut decides its transition
    style = transition_style or tpl.get("transition_style", "reference")
    minimal = style == "minimal"
    if minimal:
        style = "smooth"
    if qtr is not None and prep.spans:
        _motion_transitions(edl, qtr, shot_clip, style, pick, rng, bounds, cut_why, minimal=minimal)

    # -- hook / title (the theme's clip or plain text), the letterbox, the song
    hk = tpl.get("hook")
    if hk and texts.get(hk.get("text", "title")):
        end = min(edl.duration, bounds[min(len(bounds) - 1, 0)] + hk.get("beats", 4) * beat_dt)
        top = Overlay("text", 0.05, end, {"text": texts[hk.get("text", "title")].upper(), "max_lines": 1, "size": 128,
                                         "y": 0.2, "anim": "slam", "angle": -4, "max_width": 1000,
                                         "color": pick.color(0), "style": pick.font()})
        if hk.get("clip", "text") == "text":
            ovs = [top]
        else:
            d = Director(s)
            d._clips = {"hook": hk["clip"]}
            bot = Overlay("text", 0.45, end, {"text": (subtitle or " ").upper(), "size": 88, "y": 0.29,
                                              "anim": "words", "angle": -4, "max_width": 960,
                                              "color": pick.color(1), "style": pick.font()})
            ovs = d._hook_layer(top, bot)[0]
        for ov in ovs:
            ov.params["behind"] = people
        edl.overlays += ovs
    if (tpl.get("calm") or tpl.get("id") == "vlog_clean") and edl.shots:
        # a calm edit ENDS - it does not stop: the last picture eases to black with the music's fade
        last = edl.shots[-1]
        last.trans_out = Transition("fadeblack", round(min(0.6, last.duration * 0.4), 3), "", {})
    if tpl.get("letterbox"):
        edl.overlays.append(Overlay("letterbox", 0.0, edl.duration, {"size": 150}))
    if not mute:
        edl.music = {"file": song.path, "from": round(t_song, 4), "target_lufs": -14.0, "fade_out": 0.5}
    edl.notes.append(f"template {tpl['id']}: {len(edl.shots)} slots on the beat, {song.bpm:.1f} bpm, song "
                     f"{t_song:.2f}-{t_song + edl.duration:.2f}s, drop on slot {tpl.get('drop_slot', 0)} "
                     f"({'at %.2fs' % drop_t if song.drop is not None else 'no drop found'}), clips {mode_order}")
    edl.notes.append(f"SONG SECTION {int(t_song // 60)}:{t_song % 60:05.2f} -> "
                     f"{int((t_song + edl.duration) // 60)}:{(t_song + edl.duration) % 60:05.2f}")
    return edl
