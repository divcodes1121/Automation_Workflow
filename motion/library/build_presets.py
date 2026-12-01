"""Regenerate effects.json and the "mix" transitions from parameter grids.

    python -m motion.library.build_presets

Every family is a GRID (colours x amounts x shapes ...), and every effect also gets a subtle
(`__lo`) and strong (`__hi`) intensity tier - that is how the library reaches thousands of
presets without hand-writing each one. Base names (e.g. `bloom_mid`) never change, so
templates that reference them keep working; patterns like `bloom_*` pick up the tiers too.

Add your own without touching this file: drop JSON into motion/library/user/ (see README there).
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

COLORS = {
    "white": (255, 255, 255), "gold": (255, 210, 60), "yellow": (255, 236, 80), "orange": (255, 140, 30),
    "red": (255, 60, 60), "crimson": (200, 20, 50), "pink": (255, 80, 190), "magenta": (230, 60, 255),
    "purple": (160, 70, 255), "violet": (120, 80, 255), "blue": (60, 120, 255), "sky": (110, 200, 255),
    "cyan": (0, 235, 255), "teal": (0, 200, 170), "mint": (140, 255, 200), "green": (70, 255, 110),
    "lime": (190, 255, 60), "black": (0, 0, 0),
}
DARKS = {"ink": (5, 5, 15), "navy": (5, 15, 60), "plum": (45, 0, 60), "wine": (60, 0, 20), "forest": (0, 35, 15),
         "cocoa": (40, 20, 5), "slate": (20, 30, 45), "teal": (0, 40, 45)}
LIGHTS = {k: COLORS[k] for k in ("white", "gold", "yellow", "orange", "pink", "magenta", "cyan", "mint", "lime", "sky")}


def effects() -> dict:
    P: dict[str, dict] = {}

    def add(name, fx, params=None, intensity=1.0, contexts=()):
        P[name] = {"fx": fx, "params": params or {}, "intensity": intensity, "contexts": list(contexts)}

    # ---- LOOKS: 18 named grades + a 54-look grid (temperature x contrast x saturation) ----
    looks = {
        "teal_orange": dict(r=(1.08, 1.0, 0.02), g=(1.0, 1.0, 0.0), b=(0.92, 1.05, 0.06), contrast=1.08, sat=1.1),
        "warm_gold": dict(r=(1.1, 1.05, 0.03), g=(1.04, 1.0, 0.02), b=(0.88, 0.95, 0.0), contrast=1.05, sat=1.08),
        "cool_blue": dict(r=(0.92, 1.0, 0.0), g=(1.0, 1.0, 0.01), b=(1.1, 1.05, 0.04), contrast=1.06, sat=1.0),
        "vibrant_pop": dict(contrast=1.12, sat=1.35),
        "faded_film": dict(r=(0.95, 1.0, 0.08), g=(0.95, 1.0, 0.07), b=(0.92, 1.0, 0.1), contrast=0.88, sat=0.85),
        "bleach_bypass": dict(contrast=1.25, sat=0.55),
        "crisp_contrast": dict(contrast=1.2, sat=1.12),
        "golden_hour": dict(r=(1.15, 1.08, 0.04), g=(1.05, 1.02, 0.02), b=(0.8, 0.95, 0.0), contrast=1.04, sat=1.15),
        "night_blue": dict(r=(0.85, 0.95, 0.0), g=(0.92, 0.97, 0.0), b=(1.12, 1.0, 0.05), contrast=1.1, sat=0.9),
        "moody_green": dict(r=(0.95, 1.0, 0.0), g=(1.06, 1.02, 0.02), b=(0.94, 1.0, 0.03), contrast=1.12, sat=0.9),
        "pastel": dict(r=(0.96, 1.05, 0.08), g=(0.96, 1.05, 0.08), b=(0.98, 1.05, 0.1), contrast=0.9, sat=1.05),
        "neon_night": dict(r=(1.05, 1.0, 0.02), g=(0.9, 1.0, 0.0), b=(1.15, 1.05, 0.06), contrast=1.15, sat=1.3),
        "arena_warm": dict(r=(1.06, 1.0, 0.0), g=(1.02, 1.0, 0.0), b=(0.94, 1.0, 0.0), contrast=1.06, sat=1.18),
        "desert": dict(r=(1.12, 1.05, 0.05), g=(1.03, 1.0, 0.04), b=(0.85, 1.0, 0.02), contrast=1.0, sat=0.95),
        "ice": dict(r=(0.9, 1.0, 0.05), g=(1.0, 1.03, 0.06), b=(1.12, 1.05, 0.1), contrast=1.04, sat=0.9),
        "royal_purple": dict(r=(1.05, 1.0, 0.03), g=(0.92, 1.0, 0.0), b=(1.1, 1.02, 0.05), contrast=1.08, sat=1.15),
        "matte_black": dict(r=(1, 1, 0.06), g=(1, 1, 0.06), b=(1, 1, 0.06), contrast=1.1, sat=1.0),
        "punchy_red": dict(r=(1.12, 1.0, 0.02), g=(0.97, 1.0, 0.0), b=(0.95, 1.0, 0.0), contrast=1.12, sat=1.2),
    }
    for n, prm in looks.items():
        add(f"look_{n}", "grade", prm, 0.55, ("look",))
    temps = {"icy": (0.9, 1.12), "cool": (0.95, 1.06), "neutral": (1.0, 1.0), "warm": (1.06, 0.94),
             "hot": (1.12, 0.88), "magenta": (1.06, 1.06)}
    for tn, (rg, bg) in temps.items():
        for cn, con in (("soft", 0.94), ("std", 1.06), ("punch", 1.18)):
            for sn, sat in (("muted", 0.8), ("std", 1.08), ("vivid", 1.3)):
                gg = 0.94 if tn == "magenta" else 1.0
                add(f"look_grid_{tn}_{cn}_{sn}", "grade",
                    dict(r=(rg, 1.0, 0.0), g=(gg, 1.0, 0.0), b=(bg, 1.0, 0.0), contrast=con, sat=sat), 0.5, ("look",))

    # ---- colour treatments ----
    for dn, dc in DARKS.items():
        for ln, lc in LIGHTS.items():
            add(f"duo_{dn}_{ln}", "duotone", {"lo": dc, "hi": lc}, 0.85, ("pause", "replay", "stylized"))
    named_duos = {"cyber": ((20, 0, 60), (0, 255, 230)), "sunset": ((60, 0, 40), (255, 190, 60)),
                  "blood": ((15, 0, 0), (255, 60, 60)), "toxic": ((0, 30, 0), (170, 255, 60)),
                  "royal": ((25, 0, 70), (255, 215, 0)), "ice": ((0, 20, 60), (190, 240, 255)),
                  "noir": ((0, 0, 0), (255, 255, 255)), "vapor": ((60, 0, 90), (255, 120, 220)),
                  "ocean": ((0, 20, 50), (80, 220, 255)), "ember": ((30, 5, 0), (255, 140, 30)),
                  "mint": ((10, 40, 30), (180, 255, 210)), "grape": ((30, 0, 50), (210, 140, 255)),
                  "gold": ((40, 25, 0), (255, 230, 140)), "matrix": ((0, 10, 0), (60, 255, 90))}
    for n, (lo, hi) in named_duos.items():
        add(f"duo_{n}", "duotone", {"lo": lo, "hi": hi}, 0.85, ("pause", "replay", "stylized"))
    for m in ("inferno", "magma", "plasma", "viridis", "turbo", "jet", "hot", "ocean", "twilight", "cool",
              "spring", "summer", "autumn", "winter", "bone", "pink", "rainbow", "cividis"):
        add(f"map_{m}", "colormap", {"map": m}, 0.6, ("replay", "stylized", "pause") if m in (
            "inferno", "magma", "plasma", "turbo", "twilight", "ocean", "cool") else ("stylized",))
    for n, rate in (("slow", 1.0), ("mid", 2.0), ("fast", 4.0)):
        add(f"drain_{n}", "drain", {"rate": rate}, 1.0, ("pause",))
    add("sepia_light", "sepia", {}, 0.5, ("pause", "replay"))
    add("sepia_full", "sepia", {}, 0.95, ("pause",))
    add("invert_hit", "invert", {}, 1.0, ("finish",))
    for lv in (2, 3, 4, 5, 6, 8):
        add(f"posterize_{lv}", "posterize", {"levels": lv}, 0.9, ("pause", "stylized"))
    for cn, c in COLORS.items():
        if cn == "black":
            continue
        for an, amt in (("soft", 0.2), ("mid", 0.35), ("bold", 0.5)):
            name = f"tint_{cn}" if an == "mid" else f"tint_{cn}_{an}"
            add(name, "tint", {"color": c, "amount": amt}, 1.0,
                ("overtime",) if cn in ("red", "crimson") else ("replay", "stylized"))

    # ---- light ----
    for n, (thr, rad, amt) in (("soft", (230, 10, 0.55)), ("mid", (220, 8, 0.75)), ("hot", (210, 7, 0.95)),
                                ("dream", (215, 14, 0.65))):
        add(f"bloom_{n}", "bloom", {"threshold": thr, "radius": rad, "amount": amt}, 1.0,
            ("impact", "slowmo", "finish", "intro", "hook"))
    for thr in (205, 215, 225, 235):  # bloom grid (always >= 205: the arena floor is bright sand)
        for rad in (6, 10, 16):
            add(f"bloom_t{thr}_r{rad}", "bloom", {"threshold": thr, "radius": rad, "amount": 0.7}, 1.0,
                ("impact", "slowmo", "finish"))
    for n, (c, size, amt) in (("black", ((0, 0, 0), 0.5, 0.8)), ("deep", ((0, 0, 0), 0.35, 0.95)),
                              ("red", ((200, 0, 0), 0.45, 0.7)), ("purple", ((90, 0, 160), 0.45, 0.6)),
                              ("gold", ((150, 110, 0), 0.5, 0.5))):
        add(f"vignette_{n}", "vignette", {"color": c, "size": size, "amount": amt}, 1.0,
            ("overtime",) if n == "red" else ("slowmo", "replay", "pause"))
    for cn in ("blue", "teal", "crimson", "violet", "navy", "forest", "wine", "plum"):
        c = COLORS.get(cn) or DARKS.get(cn)
        for size in (0.35, 0.5, 0.65):
            add(f"vignette_{cn}_{int(size * 100)}", "vignette", {"color": c, "size": size, "amount": 0.7}, 1.0,
                ("slowmo", "replay", "pause"))
    for r in (0.22, 0.28, 0.32, 0.36, 0.4, 0.45):
        for amt in (0.5, 0.75):
            name = f"spotlight_{int(r * 100)}" if amt == 0.75 and r in (0.28, 0.36, 0.45) else \
                f"spotlight_{int(r * 100)}_{int(amt * 100)}"
            add(name, "spotlight", {"radius": r, "amount": amt if name.count("_") > 1 else 0.65}, 1.0,
                ("slowmo", "impact", "replay"))
    for cn, c in COLORS.items():
        if cn == "black":
            continue
        for an, (amt, dec) in (("std", (0.32, 7)), ("long", (0.22, 3.5))):
            add(f"flash_{cn}" if an == "std" else f"flash_{cn}_long", "flash",
                {"color": c, "amount": amt, "decay": dec}, 1.0, ("impact", "finish"))
    leak_pairs = {"warm": ["orange", "pink"], "cool": ["blue", "mint"], "sunset": ["orange", "magenta"],
                  "gold": ["gold", "orange"], "violet": ["purple", "pink"], "aqua": ["cyan", "teal"],
                  "candy": ["pink", "yellow"], "fire": ["red", "orange"], "lime": ["lime", "yellow"],
                  "dusk": ["violet", "orange"], "ocean": ["blue", "cyan"], "rose": ["pink", "white"]}
    for n, pair in leak_pairs.items():
        cols = [COLORS[pair[0]], COLORS[pair[1]]]
        add(f"leak_{n}", "leak", {"colors": cols, "amount": 0.55}, 1.0, ("intro", "slowmo", "replay", "finish"))
        add(f"leak_{n}_strong", "leak", {"colors": cols, "amount": 0.8}, 1.0, ("intro", "replay"))
    for sp in (0.4, 0.6, 1.0, 1.6, 2.4):
        name = {0.6: "scan_sweep_slow", 1.6: "scan_sweep_fast"}.get(sp, f"scan_sweep_{int(sp * 10)}")
        add(name, "scan_sweep", {"speed": sp}, 1.0, ("replay", "rewind", "intro"))

    # ---- texture ----
    for n, a in (("fine", 10), ("film", 18), ("heavy", 30), ("micro", 6), ("rough", 40)):
        add(f"grain_{n}", "grain", {"amount": a}, 1.0, ("replay", "pause", "rewind"))
    for per in (2, 3, 4, 5):
        for dk in (0.3, 0.5):
            name = {(4, 0.3): "scanlines_light", (3, 0.5): "scanlines_crt", (2, 0.3): "scanlines_bold"}.get(
                (per, dk), f"scanlines_p{per}_d{int(dk * 10)}")
            add(name, "scanlines", {"period": per, "dark": dk}, 1.0, ("rewind", "replay"))
    add("vhs_soft", "vhs", {}, 0.6, ("rewind", "replay"))
    add("vhs_full", "vhs", {}, 1.0, ("rewind",))
    for a in (0.12, 0.2, 0.3, 0.45):
        add({0.2: "static_light", 0.45: "static_heavy"}.get(a, f"static_{int(a * 100)}"), "static",
            {"amount": a}, 1.0, ("rewind",))
    for b in (6, 10, 16, 22, 30, 40):
        add({10: "pixelate_soft", 22: "pixelate_mid", 40: "pixelate_big"}.get(b, f"pixelate_{b}"), "pixelate",
            {"block": b}, 1.0, ("speed", "rewind", "stylized"))
    add("edges_comic", "edges", {"color": (0, 0, 0), "glow": False}, 0.9, ("pause", "stylized", "replay"))
    add("edges_chalk", "edges", {"color": (255, 255, 255), "glow": False}, 0.9, ("pause", "stylized", "replay"))
    for cn in ("cyan", "pink", "gold", "green", "purple", "orange", "red", "blue", "lime", "magenta"):
        add(f"edges_neon_{cn}", "edges", {"color": COLORS[cn], "glow": True}, 0.9, ("pause", "stylized", "replay"))
        add(f"edges_ink_{cn}", "edges", {"color": COLORS[cn], "glow": False}, 0.9, ("pause", "stylized"))
    add("sharpen_crisp", "sharpen", {}, 0.6, ("impact", "replay"))
    add("sharpen_max", "sharpen", {}, 1.0, ("impact",))
    add("soften_dream", "soften", {}, 0.6, ("slowmo", "intro"))
    add("soften_haze", "soften", {}, 1.0, ("pause",))
    for band in (0.14, 0.18, 0.24, 0.3, 0.36):
        add({0.18: "tiltshift_mini", 0.3: "tiltshift_wide"}.get(band, f"tiltshift_{int(band * 100)}"),
            "tiltshift", {"band": band}, 1.0, ("slowmo", "replay"))

    # ---- distortion ----
    for s in (-0.35, -0.3, -0.22, -0.15, -0.08, 0.1, 0.18, 0.28, 0.4, 0.5):
        name = {0.18: "lens_bulge_soft", 0.4: "lens_bulge_big", -0.15: "lens_pinch_soft",
                -0.3: "lens_pinch_big"}.get(s, f"lens_{'bulge' if s > 0 else 'pinch'}_{int(abs(s) * 100)}")
        add(name, "lens", {"strength": s}, 1.0, ("impact", "hook", "intro"))
    for ax in ("x", "y"):
        for amp in (5, 10, 16, 24):
            for fr in (2, 6, 14):
                name = {("x", 10, 6): "wave_ripple_x", ("y", 10, 6): "wave_ripple_y", ("x", 5, 14): "wave_heat_x",
                        ("y", 24, 2): "wave_drunk_y"}.get((ax, amp, fr), f"wave_{ax}_a{amp}_f{fr}")
                add(name, "wave", {"axis": ax, "amp": amp, "freq": fr}, 1.0, ("rewind", "stylized", "pause"))
    for tr in (0.5, 0.7, 1.0, 1.4, 1.9, 2.4):
        add({0.7: "swirl_soft", 1.4: "swirl_mid", 2.4: "swirl_vortex"}.get(tr, f"swirl_{int(tr * 10)}"), "swirl",
            {"turns": tr}, 1.0, ("intro", "stylized", "rewind"))
    for m in ("h", "v", "quad"):
        add(f"mirror_{m}", "mirror", {"mode": m}, 1.0, ("stylized",))
    for amt in (6, 12, 18, 24):
        for rate in (6, 10, 30):
            name = {(12, 10): "rgbsplit_pulse", (24, 6): "rgbsplit_wide", (8, 30): "rgbsplit_jitter"}.get(
                (amt, rate), f"rgbsplit_a{amt}_r{rate}")
            add(name, "rgbsplit", {"amount": amt, "rate": rate}, 1.0, ("impact", "rewind", "hook"))
    add("rgbsplit_jitter", "rgbsplit", {"amount": 8, "rate": 30}, 1.0, ("impact", "rewind", "hook"))
    add("glitch_blocks", "glitchblocks", {}, 0.7, ("rewind", "impact"))
    add("glitch_blocks_heavy", "glitchblocks", {}, 1.0, ("rewind",))
    add("glitch_blocks_light", "glitchblocks", {}, 0.4, ("rewind", "impact"))
    for s in (0.05, 0.07, 0.1, 0.12, 0.16, 0.2):
        add({0.07: "radialblur_light", 0.12: "radialblur_mid", 0.2: "radialblur_warp"}.get(s, f"radialblur_{int(s * 100)}"),
            "radialblur", {"strength": s}, 1.0, ("speed", "impact", "intro"))
    for ax in ("x", "y"):
        for ln in (24, 40, 64):
            add(f"motionblur_{ax}" if ln == 40 else f"motionblur_{ax}_{ln}", "motionblur", {"axis": ax, "length": ln},
                1.0, ("speed",))
    # no pulse presets: the heartbeat zoom-throb was removed at the user's request (fxlib.pulse still exists)
    add("echo_soft", "echo", {}, 0.6, ("slowmo",))
    add("echo_trails", "echo", {}, 1.0, ("slowmo", "replay"))
    add("echo_light", "echo", {}, 0.4, ("slowmo",))
    for cn in ("white", "gold", "black", "cyan", "pink", "red", "purple", "lime", "orange", "sky"):
        for cnt in (45, 70, 110):
            add(f"speedlines_{cn}" if cnt == 70 else f"speedlines_{cn}_{cnt}", "speedlines",
                {"color": COLORS[cn], "count": cnt}, 1.0, ("speed", "impact", "finish", "slowmo"))
    add("impact_frame", "impactframe", {"invert": True}, 1.0, ("finish",))
    add("impact_frame_ink", "impactframe", {"invert": False}, 1.0, ("finish",))

    # ---- subject effects (person masks, motion/subject.py). Their OWN context: templates never
    #      run segmentation on gameplay; the Reel director uses them on people footage only.
    for mode in ("blur", "mono", "dim"):
        add(f"subject_{mode}", "subject_pop", {"mode": mode}, 1.0, ("subject",))
    for cn in ("white", "gold", "cyan", "pink"):
        add(f"subject_glow_{cn}", "subject_pop", {"mode": "glow", "color": COLORS[cn]}, 0.9, ("subject",))

    # ---- 3D zoom on stills / freezes (depth model via motion/depth.py). Own context too.
    add("zoom3d_in", "zoom3d", {"dir": "in", "zoom": 0.22, "dur": 2.0}, 1.0, ("still3d",))
    add("zoom3d_out", "zoom3d", {"dir": "out", "zoom": 0.2, "dur": 2.0}, 1.0, ("still3d",))
    add("zoom3d_pan", "zoom3d", {"dir": "in", "zoom": 0.12, "pan": 0.04, "dur": 2.0}, 1.0, ("still3d",))

    # ---- intensity tiers for everything except looks / impact frames ----
    for name, pre in list(P.items()):
        if pre["fx"] in ("grade", "impactframe"):
            continue
        base = pre["intensity"]
        P[f"{name}__lo"] = {**pre, "intensity": round(base * 0.55, 3)}
        P[f"{name}__hi"] = {**pre, "intensity": round(min(1.0, base * 1.35), 3) if base < 1 else 1.0,
                            "params": _stronger(pre["fx"], pre["params"])}
    return P


def _stronger(fx: str, params: dict) -> dict:
    """The __hi tier pushes the main parameter, not just the blend (so it is a different look)."""
    p = dict(params)
    for k, mul in (("amount", 1.3), ("strength", 1.25), ("amp", 1.4), ("turns", 1.3), ("count", 1.4),
                   ("block", 1.4), ("length", 1.4), ("radius", 1.2)):
        if k in p and isinstance(p[k], (int, float)):
            v = p[k] * mul
            p[k] = round(v, 3) if isinstance(p[k], float) else int(v)
    if fx == "bloom":  # never let bloom drop below the bright-sand threshold
        p["threshold"] = max(205, int(p.get("threshold", 220)))
        p["amount"] = min(1.1, float(p.get("amount", 0.7)))
    if fx == "flash":
        p["amount"] = min(0.45, float(p.get("amount", 0.32)))  # never a full-frame flash
    if fx == "lens":
        p["strength"] = max(-0.4, min(0.6, float(p.get("strength", 0.2))))
    return p


def mixes() -> list[dict]:
    T: list[dict] = []

    def add(mix, params, dur, sfx, energy):
        T.append({"mix": mix, "params": params, "dur": dur, "sfx": sfx, "energy": energy, "kind": "mix"})

    add("dissolve", {}, 0.22, "whoosh", "calm")
    add("dissolve", {}, 0.32, "whoosh", "calm")
    for cn in ("black", "white", "gold", "purple", "red", "cyan", "pink", "orange"):
        add("dip", {"color": COLORS.get(cn, (120, 40, 200)) if cn != "purple" else (120, 40, 200)},
            0.22 if cn != "black" else 0.25, "impact" if cn in ("white", "gold", "red") else "whoosh",
            "hard" if cn in ("white", "gold", "red", "orange") else "calm")
    for ang in range(0, 360, 22):
        for soft, dur, en in ((0.01, 0.2, "hard"), (0.08, 0.22, "hard"), (0.18, 0.26, "calm")):
            add("wipe", {"angle": ang, "soft": soft}, dur, "whoosh", en)
    for d in ("left", "right", "up", "down"):
        for dur in (0.16, 0.2, 0.26):
            add("push", {"dir": d}, dur, "whoosh", "hard")
            add("slide", {"dir": d}, dur, "whoosh", "hard")
            add("reveal", {"dir": d}, dur, "whoosh", "calm")
    for c in ((0.5, 0.5), (0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (0.5, 0.0), (0.5, 1.0), (0.0, 0.5),
              (1.0, 0.5), (0.5, 0.35), (0.5, 0.65)):
        for mode in ("open", "close"):
            for soft in (0.02, 0.12):
                add("iris", {"center": c, "mode": mode, "soft": soft}, 0.24, "pop", "calm")
    for k in ("diamond", "box", "plus", "star", "heart", "hex"):
        for mode in ("open", "close"):
            for dur in (0.22, 0.3):
                add("shape", {"kind": k, "mode": mode}, dur, "pop", "calm")
    for st in (-90, -45, 0, 45, 90, 135, 180, 225):
        for cw in (True, False):
            add("clock", {"start": st, "cw": cw}, 0.26, "tick", "calm")
    for ax in ("x", "y"):
        for mode in ("open", "close"):
            for dur in (0.2, 0.28):
                add("barn", {"axis": ax, "mode": mode}, dur, "whoosh", "calm")
        for n in (4, 6, 8, 12, 16, 24):
            add("blinds", {"axis": ax, "count": n}, 0.24, "tick", "calm")
        for dur in (0.18, 0.24):
            add("squeeze", {"axis": ax}, dur, "whoosh", "hard")
            add("split", {"axis": ax}, dur, "whoosh", "hard")
            add("flip", {"axis": ax}, dur, "whoosh", "hard")
        for fr in (2, 3, 5, 8):
            add("waves", {"axis": ax, "freq": fr}, 0.24, "whoosh", "calm")
    for n in (3, 4, 6, 8, 12, 16):
        add("checker", {"count": n}, 0.26, "tick", "calm")
    for cells in (8, 12, 20, 28, 36, 48):
        for seed in (1, 2):
            add("squares", {"cells": cells, "seed": seed}, 0.24, "tick", "calm")
    for cells in (3, 4, 6, 8, 12):
        for seed in (4, 5):
            add("noise", {"cells": cells, "seed": seed}, 0.26, "whoosh", "calm")
    for turns in (1, 2, 3, 4, 6):
        add("spiral", {"turns": turns}, 0.3, "whoosh", "calm")
    for d in ("in", "out"):
        for dur in (0.18, 0.24):
            add("crosszoom", {"dir": d}, dur, "whoosh", "hard")
    for d in ("cw", "ccw"):
        for dur in (0.2, 0.26):
            add("spin", {"dir": d}, dur, "whoosh", "hard")
        add("swirlmix", {"dir": d}, 0.28, "whoosh", "calm")
        add("swirlmix", {"dir": d}, 0.36, "whoosh", "calm")
    for dur in (0.18, 0.24):
        add("zoomin", {}, dur, "impact", "hard")
        add("zoomout", {}, dur, "whoosh", "hard")
    for amp, wl in ((14, 30), (22, 40), (30, 55), (40, 70)):
        add("ripple", {"amp": amp, "wavelength": wl}, 0.3, "whoosh", "calm")
    add("blurdissolve", {}, 0.26, "whoosh", "calm")
    add("blurdissolve", {}, 0.34, "whoosh", "calm")
    for blk in (24, 48, 72, 96):
        add("pixeldissolve", {"block": blk}, 0.24, "tick", "hard" if blk >= 72 else "calm")
    for seed in (3, 5, 9, 13):
        add("glitchmix", {"seed": seed}, 0.2, "rewind", "hard")
    return T


def main() -> None:
    fx = effects()
    by_ctx: dict[str, list[str]] = {}
    for name, pre in fx.items():
        for c in pre["contexts"]:
            by_ctx.setdefault(c, []).append(name)
    (HERE / "effects.json").write_text(json.dumps({
        "_doc": "Effect presets for motion/fxlib.py (generated by build_presets.py - edit the grids there, or add "
                "your own in motion/library/user/effects/*.json). contexts = where the director may use a preset: "
                "look, hook, intro, impact, slowmo, speed, pause, rewind, replay, overtime, finish, stylized. "
                "Every effect has __lo (subtle) and __hi (strong) tiers.",
        "presets": fx, "by_context": by_ctx}, indent=0), encoding="utf-8")
    tp = HERE / "transitions.json"
    t = json.loads(tp.read_text(encoding="utf-8"))
    t["mix"] = mixes()
    tp.write_text(json.dumps(t, indent=1), encoding="utf-8")
    print(f"effects: {len(fx)} presets in {len(by_ctx)} contexts; mix transitions: {len(t['mix'])}; "
          f"single-shot transitions: {len(t['variants'])}")


if __name__ == "__main__":
    main()
