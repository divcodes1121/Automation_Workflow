# Your additions (merged automatically)

Anything you put here is merged into the built-in library the next time a video is made. You don't need to change any code or rebuild anything. Files are plain JSON, and you can add as many as you like (they're read in alphabetical order). Keys starting with `_` are ignored, so you can use them for notes.

```
user/
  captions/     *.json   on-screen text (and hook fragments)
  lines/        *.json   narrator voice lines
  effects/      *.json   effect presets
  transitions/  *.json   transitions
  styles/       *.json   text styles
  themes/       *.json   whole new template themes (each theme adds 36 templates)
  clips/        <name>/index.html   animated overlays from any web/JS/Remotion tool (see Clips)
```

Check what's loaded with `.venv\Scripts\python.exe -m motion.main library`.

## Captions: `user/captions/my_captions.json`

```json
{
  "fight": ["ABSOLUTE CINEMA", "WHAT JUST HAPPENED"],
  "play_wincon": ["{card} SPEEDRUN"],
  "hook_overtime@grammar": {
    "top": ["THE LONGEST GAME"],
    "bottom": ["WHO HOLDS ON?"]
  }
}
```

- **Lists add to the existing ones.** Placeholders you can use: `{card}`, `{deck}`, `{n}`, `{x}`, `{k}`, `{s}`.
- **Hook grammars** pair every top line with every bottom line. Adding 1 top line to the overtime hooks creates 26 new hooks.
- **Moment types:** `play_wincon`, `play_spell`, `play_unit`, `play_evo`, `play_hero`, `attack`, `defense`, `fight`, `double`, `final10`, `overtime`, `opp_no_elixir`, `climax_overtime`, `climax_regular`, `result`, `ff`, `rewind`, `deck_title`.
- **Hook types:** `hook_overtime`, `hook_regular`, `hook_top5`, `hook_speedrun`.

## Voice lines: `user/lines/my_lines.json`

```json
{ "attack": [["Send it all!", "shout"]], "fight": [["[laugh] This is crazy!", "hype"]] }
```

- **Emotions:** `hype`, `shout`, `dramatic`, `tense`, `cool`.
- **Turbo tags:** `[laugh]`, `[gasp]`, `[chuckle]` and `[sigh]` work with the default Turbo voice.

## Effects: `user/effects/my_effects.json`

```json
{ "presets": {
    "my_gold_burst": { "fx": "bloom", "params": {"threshold": 215, "radius": 12, "amount": 0.8},
                       "intensity": 1.0, "contexts": ["impact", "finish"] }
} }
```

Available `fx` functions and their parameters are in `motion/fxlib.py`:
- **Colour:** grade, duotone, colormap, drain, invert, sepia, posterize, tint
- **Light:** bloom, vignette, spotlight, flash, leak, scan_sweep
- **Texture:** grain, scanlines, vhs, static, pixelate, edges, sharpen, soften, tiltshift
- **Distortion:** lens, wave, swirl, mirror, rgbsplit, glitchblocks, radialblur, motionblur, echo (`pulse`, the heartbeat zoom-throb, exists but was removed from the library on request)
- **Comic:** speedlines, impactframe

**Contexts** (where a preset may be used): `look`, `hook`, `intro`, `impact`, `slowmo`, `speed`, `pause`, `rewind`, `replay`, `overtime`, `finish`, `stylized`.

**Rules:**
- Keep bloom thresholds at or above 205; the arena floor is bright and lower values wash the frame out.
- Never make strobes.

## Transitions: `user/transitions/my_transitions.json`

```json
{ "mix": [ {"mix": "wipe", "params": {"angle": 30, "soft": 0.05}, "dur": 0.22,
            "sfx": "whoosh", "energy": "hard", "kind": "mix"} ] }
```

The `mix` functions are in `motion/mixlib.py`: dissolve, dip, wipe, iris, shape, clock, barn, blinds, checker, squares, noise, spiral, waves, push, slide, reveal, crosszoom, spin, squeeze, split, flip, zoomin, zoomout, ripple, swirlmix, blurdissolve, pixeldissolve, glitchmix.

## Themes: `user/themes/my_theme.json` (adds 36 templates)

```json
{ "galaxy": {
    "label": "Galaxy",
    "looks": ["neon_night", "night_blue"],
    "fonts": ["round", "block"],
    "palette": [[180, 120, 255], [80, 220, 255], [255, 255, 255]],
    "anims": ["pop", "rise"],
    "glow": true,
    "transitions": ["swirlmix", "iris", "spiral", "dissolve", "zoomout"],
    "fx": { "impact": ["bloom_*", "flash_purple*"], "slowmo": ["duo_plum_*", "leak_violet*"],
            "speed": ["radialblur_*"], "pause": ["duo_plum_*"], "rewind": ["swirl_*"],
            "replay": ["map_twilight*"], "overtime": ["vignette_red*"], "finish": ["flash_purple*"],
            "hook": ["lens_bulge_*"], "intro": ["leak_violet*"] },
    "narrators": [["af_nova", "stadium"], ["am_echo", "caster"]]
} }
```

**Field values:**
- **looks:** the names after `look_` in `effects.json`
- **fonts:** `punch`, `comic`, `tall`, `round`, `block`
- **fx patterns:** wildcards over preset names; an exact name also covers its `__lo` and `__hi` tiers
- **narrators:** pairs of a voice from `voices.json` and an FX (`natural`, `caster`, `stadium`, `radio`, `deep`)

A new theme becomes 27 short templates (3 formats × 9 variants) and 9 long-form templates. Browse them with `motion.main templates --theme galaxy`.

**Optional `clips`:** add `"clips": {"hook": "hook_kinetic"}` to a theme and its Shorts draw the hook with that animated clip instead of plain text (see Clips below).

## Clips: `user/clips/<name>/index.html` (animations from HTML, GSAP, Lottie, Remotion…)

A clip is a short transparent animation the editor lays over the gameplay. Make one as a web page in its own folder (`user/clips/my_title/index.html`, plus any scripts or fonts next to it). It's rendered frame by frame in your Chrome, cached, and composited in sync with everything else.

The page must be **seekable**, so every frame comes out the same. Use one of:
- a GSAP timeline registered as `window.__timelines = { root: tl }`
- CSS `@keyframes`
- your own `window.__seek = (t) => { ... }`

It reads its data from `window.__props` (text, colours, `word_times` of the narrator's words) and its size and length from `window.__MOTION`. Copy `motion/library/clips/hook_kinetic/` as a starting point.

```
.venv\Scripts\python.exe -m motion.main clip                       # list clips
.venv\Scripts\python.exe -m motion.main clip my_title --props "{\"top\": \"HELLO\"}"   # contact sheet
```

The first time, run `npm install` in `motion\bridge`. Tools that aren't web pages (Remotion, Blender, Manim) plug in through the `command` engine; see `.claude/skills/cr-video-editor/SKILL.md`.
