"""Template catalog: complete, coherent edit identities, chosen at random per video.

A TEMPLATE fixes everything that makes an edit feel designed rather than decorated:
format (replay / top5 / speedrun / longform), colour look, fonts + palette + text
animations, the transition families it cuts with, the effect presets it may use in
every context (impact, slow-mo, pause, rewind, replay, fast-forward, overtime,
finish, hook, intro), the narrator, and the music seed.

16 hand-authored THEMES x formats x variants:
    shorts    16 themes x 3 formats x 3 variants = 144 templates
    longform  16 themes x 2 variants             =  32 templates
Inside a template the Picker still rotates (so two videos on the same template differ),
but only within that template's palette - which is what keeps each edit coherent.
"""

from __future__ import annotations

import fnmatch
import random
import zlib

FORMATS = ("replay", "top5", "speedrun")

Y, W, R, C, P, G, O, PU, GO = ((255, 214, 0), (255, 255, 255), (255, 60, 60), (60, 225, 255), (255, 70, 200),
                               (80, 255, 120), (255, 150, 30), (190, 110, 255), (255, 200, 60))

# fonts: punch (Luckiest Guy) comic (Bangers) tall (Anton) round (Titan One) block (Bungee)
THEMES: dict[str, dict] = {
    "neon_arcade": dict(
        label="Neon Arcade", looks=["neon_night", "royal_purple"], fonts=["block", "comic"], palette=[C, P, W],
        anims=["slam", "pop"], glow=True,
        transitions=["glitch", "glitchmix", "pixelate", "pixeldissolve", "squares", "push", "wipe", "shake"],
        fx=dict(impact=["rgbsplit_*", "glitch_blocks", "flash_blue", "edges_neon_*"],
                slowmo=["edges_neon_*", "vignette_purple", "scanlines_light", "echo_*"],
                speed=["pixelate_*", "motionblur_*"], pause=["duo_cyber", "duo_vapor", "edges_neon_*"],
                rewind=["vhs_*", "glitch_blocks*", "static_*"], replay=["scanlines_*", "duo_cyber", "map_plasma"],
                overtime=["tint_red"], finish=["flash_blue", "rgbsplit_wide", "speedlines_cyan"],
                hook=["rgbsplit_*", "lens_bulge_*"], intro=["swirl_*", "leak_violet"]),
        narrators=[("am_puck", "caster"), ("af_nova", "radio"), ("am_echo", "stadium")]),
    "cinematic_gold": dict(
        label="Cinematic Gold", looks=["teal_orange", "golden_hour", "warm_gold"], fonts=["tall", "punch"],
        palette=[GO, W, Y], anims=["rise", "words"], glow=True,
        transitions=["dissolve", "dip", "crosszoom", "blurdissolve", "wipe", "iris", "reveal", "zoomout"],
        fx=dict(impact=["bloom_*", "flash_gold", "sharpen_*"],
                slowmo=["vignette_black", "vignette_deep", "leak_gold", "tiltshift_*", "bloom_dream", "echo_soft"],
                speed=["radialblur_*", "motionblur_x"], pause=["drain_*", "sepia_light", "vignette_deep"],
                rewind=["scan_sweep_*", "grain_film"], replay=["grain_film", "leak_*", "vignette_*"],
                overtime=["vignette_red"], finish=["flash_gold", "bloom_hot", "speedlines_gold"],
                hook=["bloom_*", "lens_bulge_soft"], intro=["leak_*"]),
        narrators=[("am_michael", "natural"), ("bm_george", "stadium"), ("am_onyx", "deep")]),
    "comic_book": dict(
        label="Comic Book", looks=["vibrant_pop", "punchy_red"], fonts=["comic", "round"], palette=[Y, R, C],
        anims=["pop", "slam"], glow=False,
        transitions=["shape", "iris", "squeeze", "flip", "spin", "zoomin", "stretch", "checker"],
        fx=dict(impact=["edges_comic", "speedlines_black", "lens_bulge_*", "flash_white"],
                slowmo=["posterize_*", "edges_comic", "speedlines_black"], speed=["speedlines_*", "motionblur_*"],
                pause=["posterize_*", "duo_noir", "edges_comic"], rewind=["wave_*", "swirl_*"],
                replay=["posterize_6", "edges_chalk"], overtime=["tint_red"],
                finish=["impact_frame_ink", "speedlines_black"], hook=["lens_bulge_big", "speedlines_black"],
                intro=["lens_*"]),
        narrators=[("am_fenrir", "caster"), ("af_bella", "natural"), ("am_puck", "natural")]),
    "retro_vhs": dict(
        label="Retro VHS", looks=["faded_film", "matte_black"], fonts=["tall", "block"], palette=[W, C, Y],
        anims=["rise", "slam"], glow=False,
        transitions=["glitch", "glitchmix", "blinds", "pixeldissolve", "dip", "waves", "pixelate"],
        fx=dict(impact=["rgbsplit_*", "glitch_blocks", "static_light"], slowmo=["scanlines_*", "grain_*", "vhs_soft"],
                speed=["pixelate_*", "motionblur_x"], pause=["vhs_soft", "scanlines_crt", "sepia_light"],
                rewind=["vhs_full", "static_*", "glitch_blocks_heavy"], replay=["vhs_soft", "scanlines_*", "grain_*"],
                overtime=["tint_red"], finish=["rgbsplit_wide", "static_heavy"],
                hook=["rgbsplit_*", "vhs_soft"], intro=["scan_sweep_*"]),
        narrators=[("am_adam", "radio"), ("bm_fable", "radio"), ("af_sky", "natural")]),
    "ice_cold": dict(
        label="Ice Cold", looks=["ice", "cool_blue", "night_blue"], fonts=["round", "punch"],
        palette=[(190, 240, 255), W, C], anims=["pop", "rise"], glow=True,
        transitions=["dissolve", "blurdissolve", "iris", "wipe", "noise", "ripple", "zoomout"],
        fx=dict(impact=["flash_blue", "bloom_soft", "sharpen_crisp"],
                slowmo=["duo_ice", "vignette_*", "soften_dream", "tiltshift_*"], speed=["radialblur_*"],
                pause=["duo_ice", "map_ocean", "drain_*"], rewind=["wave_ripple_*", "scan_sweep_*"],
                replay=["map_cool", "duo_ocean", "leak_cool"], overtime=["vignette_red"],
                finish=["flash_blue", "bloom_mid"], hook=["bloom_soft", "lens_pinch_soft"], intro=["leak_cool"]),
        narrators=[("am_liam", "natural"), ("bf_emma", "natural"), ("am_eric", "caster")]),
    "inferno": dict(
        label="Inferno", looks=["punchy_red", "desert", "warm_gold"], fonts=["punch", "block"], palette=[O, R, Y],
        anims=["slam"], glow=True,
        transitions=["crosszoom", "zoomin", "shake", "dip", "push", "stretch", "spin"],
        fx=dict(impact=["flash_red", "bloom_hot", "rgbsplit_wide", "lens_bulge_big"],
                slowmo=["map_inferno", "map_magma", "echo_trails", "leak_sunset"],
                speed=["radialblur_warp", "speedlines_gold"], pause=["map_inferno", "duo_ember", "duo_blood"],
                rewind=["wave_heat_x", "glitch_blocks"], replay=["map_hot", "leak_sunset"],
                overtime=["vignette_red", "tint_red"],
                finish=["impact_frame", "flash_red", "speedlines_gold"], hook=["bloom_hot", "rgbsplit_wide"],
                intro=["leak_sunset"]),
        narrators=[("am_fenrir", "stadium"), ("am_onyx", "deep"), ("am_michael", "caster")]),
    "royal_lux": dict(
        label="Royal Lux", looks=["royal_purple", "warm_gold"], fonts=["tall", "round"], palette=[GO, PU, W],
        anims=["rise", "pop"], glow=True,
        transitions=["shape", "iris", "clock", "dissolve", "swirlmix", "barn"],
        fx=dict(impact=["flash_gold", "bloom_mid", "spotlight_*"],
                slowmo=["duo_royal", "duo_grape", "leak_violet", "vignette_gold"], speed=["radialblur_light"],
                pause=["duo_royal", "duo_gold", "sepia_light"], rewind=["swirl_soft", "scan_sweep_slow"],
                replay=["leak_violet", "map_twilight", "vignette_purple"], overtime=["vignette_red"],
                finish=["flash_gold", "speedlines_gold", "bloom_dream"], hook=["bloom_mid"],
                intro=["leak_gold", "swirl_soft"]),
        narrators=[("bm_george", "caster"), ("af_heart", "natural"), ("bm_lewis", "stadium")]),
    "esports_clean": dict(
        label="Esports Clean", looks=["crisp_contrast", "arena_warm", "vibrant_pop"], fonts=["punch", "tall"],
        palette=[W, Y, C], anims=["pop", "rise", "words"], glow=False,
        transitions=["push", "slide", "wipe", "whip", "zoom", "reveal"],
        fx=dict(impact=["sharpen_*", "flash_white", "spotlight_*"],
                slowmo=["spotlight_*", "vignette_black", "tiltshift_mini"], speed=["motionblur_*", "radialblur_light"],
                pause=["drain_*"], rewind=["scan_sweep_fast", "rgbsplit_jitter"],
                replay=["vignette_black", "sharpen_crisp", "spotlight_*"],
                overtime=["vignette_red"], finish=["flash_white", "speedlines_white"],
                hook=["sharpen_max", "lens_bulge_soft"], intro=["radialblur_light"]),
        narrators=[("am_michael", "caster"), ("am_eric", "caster"), ("af_sarah", "caster")]),
    "manga_impact": dict(
        label="Manga Impact", looks=["bleach_bypass", "crisp_contrast"], fonts=["comic", "punch"], palette=[W, R, Y],
        anims=["slam"], glow=False,
        transitions=["stretch", "shake", "flip", "split", "squeeze", "wipe"],
        fx=dict(impact=["speedlines_black", "speedlines_white", "edges_comic", "lens_bulge_big"],
                slowmo=["duo_noir", "posterize_3", "speedlines_white"], speed=["speedlines_*"],
                pause=["duo_noir", "sepia_full", "edges_chalk"], rewind=["wave_drunk_y", "glitch_blocks"],
                replay=["duo_noir", "posterize_4"], overtime=["tint_red"],
                finish=["impact_frame", "impact_frame_ink", "speedlines_black"],
                hook=["speedlines_black", "lens_bulge_big"], intro=["swirl_mid"]),
        narrators=[("am_puck", "caster"), ("am_fenrir", "natural"), ("af_kore", "natural")]),
    "dreamy_pastel": dict(
        label="Dreamy Pastel", looks=["pastel", "faded_film"], fonts=["round"], palette=[(255, 160, 220), (180, 255, 210), W],
        anims=["pop", "rise"], glow=True,
        transitions=["dissolve", "blurdissolve", "noise", "ripple", "swirlmix", "iris", "waves"],
        fx=dict(impact=["bloom_soft", "flash_white", "leak_*"],
                slowmo=["soften_dream", "bloom_dream", "leak_violet", "echo_soft"], speed=["radialblur_light"],
                pause=["duo_vapor", "duo_mint", "soften_haze"], rewind=["swirl_soft", "wave_ripple_*"],
                replay=["leak_*", "soften_dream"], overtime=["vignette_red"], finish=["bloom_dream", "flash_white"],
                hook=["bloom_soft"], intro=["leak_violet"]),
        narrators=[("af_bella", "natural"), ("af_nicole", "natural"), ("bf_lily", "natural")]),
    "noir_drama": dict(
        label="Noir Drama", looks=["bleach_bypass", "matte_black", "night_blue"], fonts=["tall"], palette=[W, R],
        anims=["rise", "words"], glow=False,
        transitions=["dip", "dissolve", "iris", "barn", "wipe", "blinds"],
        fx=dict(impact=["vignette_deep", "spotlight_28", "flash_white"], slowmo=["duo_noir", "vignette_deep", "grain_film"],
                speed=["motionblur_x"], pause=["drain_fast", "duo_noir", "sepia_full"],
                rewind=["grain_heavy", "scan_sweep_slow", "static_light"], replay=["duo_noir", "grain_film", "vignette_black"],
                overtime=["vignette_red", "tint_red"], finish=["impact_frame_ink", "flash_red"],
                hook=["spotlight_28", "vignette_deep"], intro=["grain_film"]),
        narrators=[("am_onyx", "deep"), ("bm_daniel", "natural"), ("am_adam", "deep")]),
    "toxic_green": dict(
        label="Toxic Green", looks=["moody_green", "crisp_contrast"], fonts=["block", "comic"], palette=[G, Y, W],
        anims=["slam", "pop"], glow=True,
        transitions=["glitchmix", "squares", "noise", "wipe", "pixeldissolve", "spiral"],
        fx=dict(impact=["flash_white", "rgbsplit_pulse", "edges_neon_gold"],
                slowmo=["duo_toxic", "duo_matrix", "map_viridis"], speed=["pixelate_*", "motionblur_*"],
                pause=["duo_matrix", "duo_toxic", "map_summer"], rewind=["glitch_blocks*", "static_*"],
                replay=["map_viridis", "duo_mint", "scanlines_light"], overtime=["tint_red"],
                finish=["speedlines_white", "rgbsplit_wide"], hook=["rgbsplit_*"], intro=["swirl_*"]),
        narrators=[("am_echo", "radio"), ("am_puck", "caster"), ("af_jessica", "natural")]),
    "sunset_hype": dict(
        label="Sunset Hype", looks=["golden_hour", "desert", "punchy_red"], fonts=["punch", "comic"], palette=[O, P, Y],
        anims=["pop", "slam"], glow=True,
        transitions=["crosszoom", "zoomin", "slide", "spin", "iris", "wipe"],
        fx=dict(impact=["flash_gold", "bloom_mid", "speedlines_gold"],
                slowmo=["leak_sunset", "duo_sunset", "bloom_dream"], speed=["speedlines_gold", "radialblur_*"],
                pause=["duo_sunset", "duo_ember"], rewind=["wave_heat_x", "swirl_soft"],
                replay=["leak_sunset", "leak_warm", "map_autumn"], overtime=["vignette_red"],
                finish=["flash_gold", "bloom_hot"], hook=["bloom_mid", "lens_bulge_soft"], intro=["leak_sunset"]),
        narrators=[("am_michael", "stadium"), ("af_bella", "caster"), ("am_liam", "caster")]),
    "ocean_wave": dict(
        label="Ocean Wave", looks=["cool_blue", "ice"], fonts=["round", "tall"], palette=[C, W, (80, 220, 255)],
        anims=["rise", "pop"], glow=True,
        transitions=["ripple", "waves", "swirlmix", "wipe", "blurdissolve", "reveal"],
        fx=dict(impact=["flash_blue", "bloom_soft", "wave_ripple_x"],
                slowmo=["duo_ocean", "map_ocean", "leak_cool"], speed=["radialblur_*", "motionblur_y"],
                pause=["duo_ocean", "duo_ice"], rewind=["wave_*", "swirl_soft"], replay=["map_ocean", "leak_cool"],
                overtime=["vignette_red"], finish=["flash_blue", "bloom_mid"],
                hook=["wave_ripple_y", "bloom_soft"], intro=["leak_cool", "wave_ripple_x"]),
        narrators=[("am_liam", "natural"), ("bf_isabella", "natural"), ("am_eric", "natural")]),
    "thermal_vision": dict(
        label="Thermal Vision", looks=["night_blue", "crisp_contrast"], fonts=["block"], palette=[O, W, C],
        anims=["slam", "rise"], glow=False,
        transitions=["pixeldissolve", "squares", "glitch", "wipe", "push", "checker"],
        fx=dict(impact=["map_hot", "flash_red", "sharpen_max"],
                slowmo=["map_inferno", "map_turbo", "scanlines_light"], speed=["pixelate_*", "motionblur_*"],
                pause=["map_turbo", "map_jet", "map_inferno"], rewind=["scanlines_bold", "static_*"],
                replay=["map_inferno", "map_plasma", "scanlines_*"], overtime=["tint_red"],
                finish=["map_hot", "flash_red", "speedlines_white"], hook=["map_inferno", "sharpen_max"],
                intro=["scan_sweep_*"]),
        narrators=[("am_adam", "radio"), ("bm_lewis", "radio"), ("am_echo", "caster")]),
    "hyper_tiktok": dict(
        label="Hyper TikTok", looks=["vibrant_pop", "neon_night", "punchy_red"], fonts=["punch", "comic", "block"],
        palette=[Y, C, P, G], anims=["slam", "pop"], glow=True,
        transitions=["whip", "zoom", "spin", "flip", "squeeze", "shake", "push", "slide", "crosszoom", "zoomin",
                     "stretch", "glitchmix"],
        fx=dict(impact=["*"], slowmo=["*"], speed=["*"], pause=["*"], rewind=["*"], replay=["*"], overtime=["*"],
                finish=["*"], hook=["*"], intro=["*"]),
        narrators=[("am_puck", "caster"), ("am_fenrir", "caster"), ("af_nova", "caster")]),
}



THEMES.update({
    "electric_storm": dict(
        label="Electric Storm", looks=["cool_blue", "night_blue", "crisp_contrast"], fonts=["block", "punch"],
        palette=[(255, 240, 80), C, W], anims=["slam"], glow=True,
        transitions=["shake", "glitchmix", "zoomin", "whip", "wipe", "crosszoom"],
        fx=dict(impact=["flash_blue*", "flash_white*", "rgbsplit_*"], slowmo=["duo_ice*", "map_cool*", "vignette_*"],
                speed=["radialblur_*", "speedlines_cyan*"], pause=["duo_ocean*", "drain_mid*"],
                rewind=["static_*", "glitch_blocks*"], replay=["map_cool*", "scanlines_*"],
                overtime=["vignette_red*"], finish=["flash_white*", "speedlines_cyan*", "rgbsplit_wide*"],
                hook=["rgbsplit_*", "flash_blue*"], intro=["scan_sweep_*"]),
        narrators=[("am_fenrir", "caster"), ("am_echo", "stadium"), ("af_kore", "caster")]),
    "candy_pop": dict(
        label="Candy Pop", looks=["vibrant_pop", "pastel"], fonts=["round", "comic"], palette=[P, Y, (120, 255, 230)],
        anims=["pop"], glow=True, transitions=["shape", "iris", "zoomin", "squeeze", "spin", "checker"],
        fx=dict(impact=["flash_white*", "lens_bulge_*", "bloom_soft*"], slowmo=["duo_vapor*", "leak_violet*", "soften_dream*"],
                speed=["radialblur_light*", "speedlines_white*"], pause=["duo_vapor*", "duo_mint*"],
                rewind=["swirl_*", "wave_ripple_*"], replay=["leak_*", "tint_pink*"], overtime=["vignette_red*"],
                finish=["flash_white*", "bloom_dream*"], hook=["lens_bulge_soft*", "bloom_soft*"], intro=["swirl_soft*"]),
        narrators=[("af_bella", "natural"), ("af_sky", "natural"), ("af_nicole", "caster")]),
    "midnight": dict(
        label="Midnight", looks=["night_blue", "royal_purple", "matte_black"], fonts=["tall", "block"], palette=[PU, C, W],
        anims=["rise"], glow=True, transitions=["dissolve", "iris", "blurdissolve", "barn", "clock", "wipe"],
        fx=dict(impact=["bloom_mid*", "spotlight_*", "flash_blue*"], slowmo=["vignette_deep*", "duo_grape*", "map_twilight*"],
                speed=["motionblur_*"], pause=["duo_grape*", "drain_slow*"], rewind=["scan_sweep_slow*", "grain_film*"],
                replay=["map_twilight*", "vignette_purple*"], overtime=["vignette_red*"],
                finish=["bloom_hot*", "flash_blue*"], hook=["spotlight_*", "bloom_mid*"], intro=["leak_violet*"]),
        narrators=[("am_onyx", "deep"), ("bm_daniel", "stadium"), ("af_heart", "natural")]),
    "desert_sand": dict(
        label="Desert Sand", looks=["desert", "warm_gold", "faded_film"], fonts=["tall", "punch"],
        palette=[O, (255, 230, 170), W], anims=["rise", "slam"], glow=False,
        transitions=["wipe", "reveal", "push", "dip", "crosszoom", "waves"],
        fx=dict(impact=["flash_gold*", "bloom_soft*", "wave_heat_x*"], slowmo=["leak_sunset*", "sepia_light*", "tiltshift_*"],
                speed=["motionblur_x*", "radialblur_light*"], pause=["sepia_full*", "duo_ember*"],
                rewind=["wave_heat_x*", "grain_film*"], replay=["sepia_light*", "leak_gold*", "grain_fine*"],
                overtime=["vignette_red*"], finish=["flash_gold*", "speedlines_gold*"],
                hook=["bloom_soft*", "wave_heat_x*"], intro=["leak_gold*"]),
        narrators=[("bm_george", "natural"), ("am_adam", "stadium"), ("am_michael", "natural")]),
    "emerald_luxe": dict(
        label="Emerald Luxe", looks=["moody_green", "warm_gold"], fonts=["tall", "round"], palette=[G, GO, W],
        anims=["rise", "pop"], glow=True, transitions=["shape", "iris", "dissolve", "clock", "swirlmix", "reveal"],
        fx=dict(impact=["flash_gold*", "bloom_mid*", "spotlight_*"], slowmo=["duo_mint*", "leak_gold*", "vignette_gold*"],
                speed=["radialblur_light*"], pause=["duo_gold*", "duo_mint*"], rewind=["swirl_soft*", "scan_sweep_slow*"],
                replay=["leak_gold*", "map_summer*", "vignette_gold*"], overtime=["vignette_red*"],
                finish=["flash_gold*", "bloom_dream*"], hook=["bloom_mid*"], intro=["leak_gold*"]),
        narrators=[("bm_lewis", "caster"), ("bf_isabella", "natural"), ("am_liam", "natural")]),
    "blood_moon": dict(
        label="Blood Moon", looks=["punchy_red", "matte_black", "bleach_bypass"], fonts=["tall", "punch"],
        palette=[R, W, (255, 120, 120)], anims=["slam", "rise"], glow=True,
        transitions=["dip", "crosszoom", "shake", "stretch", "glitchmix", "iris"],
        fx=dict(impact=["flash_red*", "rgbsplit_wide*", "vignette_red*"], slowmo=["duo_blood*", "map_hot*", "vignette_deep*"],
                speed=["radialblur_warp*", "motionblur_*"], pause=["duo_blood*", "drain_fast*"],
                rewind=["glitch_blocks*", "static_*"], replay=["duo_blood*", "grain_film*", "vignette_red*"],
                overtime=["tint_red*"], finish=["impact_frame", "flash_red*"],
                hook=["flash_red*", "rgbsplit_wide*"], intro=["leak_sunset*"]),
        narrators=[("am_onyx", "deep"), ("am_fenrir", "stadium"), ("bm_george", "deep")]),
    "arcade_8bit": dict(
        label="Arcade 8-Bit", looks=["vibrant_pop", "neon_night"], fonts=["block"], palette=[G, Y, C, P],
        anims=["pop", "slam"], glow=False, transitions=["pixelate", "pixeldissolve", "squares", "checker", "blinds", "glitch"],
        fx=dict(impact=["pixelate_soft*", "flash_white*", "posterize_*"], slowmo=["posterize_*", "scanlines_*"],
                speed=["pixelate_*"], pause=["posterize_3*", "duo_matrix*"], rewind=["pixelate_big*", "static_*", "glitch_blocks*"],
                replay=["posterize_6*", "scanlines_bold*"], overtime=["tint_red*"],
                finish=["pixelate_mid*", "flash_white*"], hook=["pixelate_soft*", "rgbsplit_jitter*"],
                intro=["scan_sweep_fast*"]),
        narrators=[("am_puck", "radio"), ("am_echo", "radio"), ("af_jessica", "radio")]),
    "film_trailer": dict(
        label="Film Trailer", looks=["teal_orange", "bleach_bypass", "matte_black"], fonts=["tall"], palette=[W, GO],
        anims=["rise", "words"], glow=False, transitions=["dip", "dissolve", "crosszoom", "blurdissolve", "barn", "zoomout"],
        fx=dict(impact=["flash_white*", "bloom_mid*", "vignette_deep*"], slowmo=["vignette_deep*", "tiltshift_*", "grain_film*", "echo_soft*"],
                speed=["motionblur_x*"], pause=["drain_*", "vignette_deep*"], rewind=["grain_heavy*", "scan_sweep_slow*"],
                replay=["grain_film*", "vignette_black*", "leak_warm*"], overtime=["vignette_red*"],
                finish=["flash_white*", "bloom_hot*", "impact_frame_ink"], hook=["vignette_deep*", "bloom_mid*"],
                intro=["leak_warm*"]),
        narrators=[("am_onyx", "deep"), ("bm_george", "stadium"), ("am_michael", "deep")]),
})

VARIANTS = 9  # per theme per format: look x narrator x palette/font rotations


def _load_user_themes() -> None:
    """Merge themes dropped into motion/library/user/themes/*.json (no code change needed)."""
    import json
    from pathlib import Path

    d = Path(__file__).resolve().parent / "library" / "user" / "themes"
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        for key, t in json.loads(f.read_text(encoding="utf-8")).items():
            if key.startswith("_"):
                continue
            t.setdefault("label", key.replace("_", " ").title())
            t["palette"] = [tuple(c) for c in t.get("palette", [Y, W])]
            t["narrators"] = [tuple(n) for n in t.get("narrators", [("am_michael", "natural")])]
            t.setdefault("anims", ["pop"])
            t.setdefault("glow", False)
            THEMES[key] = t


_load_user_themes()


# Hook clip per theme REGISTER (renderer-bridge clips, motion/library/clips): the hook's motion
# matches the theme's look, so a video stays one coherent piece. Two of every three variants use
# the clip, the third keeps the classic text hook. A theme's own "clips" key overrides this
# ({} switches clips off for that theme).
HOOK_CLIPS = {
    "hook_glitch": ("neon_arcade", "retro_vhs", "toxic_green", "thermal_vision", "electric_storm",
                    "arcade_8bit", "midnight"),
    "hook_stamp": ("comic_book", "manga_impact", "candy_pop", "hyper_tiktok", "sunset_hype"),
    "hook_kinetic": ("cinematic_gold", "ice_cold", "inferno", "royal_lux", "esports_clean",
                     "dreamy_pastel", "noir_drama", "ocean_wave", "desert_sand", "emerald_luxe",
                     "blood_moon", "film_trailer"),
}
_THEME_HOOK = {theme: clip for clip, themes in HOOK_CLIPS.items() for theme in themes}


def _clips_for(theme: str, t: dict, v: int) -> dict:
    if "clips" in t:
        return dict(t["clips"] or {})
    hook = _THEME_HOOK.get(theme)
    return {"hook": hook, "banner": "banner_sweep"} if hook and v % 3 != 2 else {}


def _make(theme: str, fmt: str, v: int) -> dict:
    t = THEMES[theme]
    rot = lambda xs, k: list(xs[k % len(xs):]) + list(xs[:k % len(xs)])  # noqa: E731
    looks, voices = t["looks"], t["narrators"]
    timbre, fx = voices[(v // len(looks)) % len(voices)]
    return {
        "id": f"{theme}.{fmt}.{v + 1}",
        "name": f"{t['label']} - {fmt.title()} {v + 1}",
        "theme": theme, "format": fmt,
        "look": looks[v % len(looks)],
        "fonts": rot(t["fonts"], v // 2), "palette": rot(t["palette"], v), "anims": rot(t["anims"], v),
        "glow": t["glow"], "transitions": t["transitions"], "fx": t["fx"],
        "timbre": timbre, "voice_fx": fx,
        "music_seed": zlib.crc32(f"{theme}|{fmt}|{v}".encode()),
        "clips": _clips_for(theme, t, v),  # renderer-bridge clips by slot, e.g. {"hook": "hook_kinetic"}
    }


def catalog() -> dict[str, dict]:
    """Every template by id: themes x 3 short formats x 9 variants, plus themes x 9 long-form."""
    out = {}
    for theme in THEMES:
        for fmt in (*FORMATS, "longform"):
            for v in range(VARIANTS):
                tpl = _make(theme, fmt, v)
                out[tpl["id"]] = tpl
    return out


def choose_shorts(seed_text: str, n_games: int, per_game: int) -> list[list[dict]]:
    """Random templates per game: different formats within a game, no theme repeated in the
    session until every theme has been used."""
    rng = random.Random(zlib.crc32(seed_text.encode()))
    cat = catalog()
    themes = list(THEMES)
    rng.shuffle(themes)
    used: list[str] = []
    out = []
    for g in range(n_games):
        fmts = list(FORMATS)
        rng.shuffle(fmts)
        picks = []
        for j in range(per_game):
            fresh = [t for t in themes if t not in used] or themes
            theme = fresh[0]
            used.append(theme)
            picks.append(cat[f"{theme}.{fmts[j % len(fmts)]}.{rng.randint(1, VARIANTS)}"])
        out.append(picks)
    return out


def choose_longform(seed_text: str) -> dict:
    rng = random.Random(zlib.crc32(f"{seed_text}|longform".encode()))
    return catalog()[f"{rng.choice(list(THEMES))}.longform.{rng.randint(1, VARIANTS)}"]


def matches(name: str, patterns: list[str]) -> bool:
    """fnmatch, where an exact name also matches its intensity tiers (name__lo / name__hi)."""
    return any(fnmatch.fnmatch(name, p) or (not any(ch in p for ch in "*?[") and name.startswith(p + "__"))
               for p in patterns)
