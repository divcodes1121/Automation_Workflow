# Motion Editor: Manual

How to turn your Clash Royale recordings into edited Shorts and a long-form video, and what each command produces.

All commands run from the project folder in PowerShell or Command Prompt:

```
cd "C:\Users\singh\OneDrive\Desktop\CR AI Workflow"
.venv\Scripts\python.exe -m motion.main <command> [options]
```

---

## 1. The one command (daily use)

1. Record your session: one screen recording containing 3–4 matches (replays or live, iPhone 16 Pro Max layout).
2. Drop the file into `gameplay\incoming\`.
3. Run this to edit everything **and upload to YouTube**:

```
.venv\Scripts\python.exe -m backend.main auto --profile iphone_16_pro_max --upload
```

That's it. It makes 3 Shorts per match and the long-form, then uploads them privately. The recording is moved to `gameplay\archive\`. A live line shows the overall percentage, the current step and the time left:

```
[###########-------------]  45.2%  game 2/3 short 2/3 [Neon Arcade - Top5 2]: rendering  | 1h12m elapsed, ~1h28m left
```

**Uploads and the daily quota.** YouTube allows about 6 uploads a day, and a 3-match session makes 10 videos. The long-form goes first, then the Shorts round-robin across matches. Whatever doesn't fit stays queued in `edited\sessions\<name>\publish.json`. The next `auto --upload` sends those first, even if `gameplay\incoming\` is empty. Each video's title, description and YouTube link are recorded in that file.

| Flag | Effect |
|---|---|
| (no `--upload`) | Make the videos only; they wait in the queue for a later `auto --upload` |
| `--shorts-per-game N` | Shorts per match (default 3) |
| `--max-uploads N` | Uploads per run (default 6, which fits the daily quota) |
| `--schedule` | Publish at the IST slots in `.env` (otherwise videos stay private) |
| `--cleanup` / `--cleanup-raw` | Delete the session's videos (and the recording) once **every** video is uploaded |
| `--editor basic` | The old raw cut-and-merge instead |

**To make the videos without uploading**, run the editor directly (same live percentage). With no file named, it takes the newest recording in `gameplay\incoming\`:

```
.venv\Scripts\python.exe -m motion.main session
.venv\Scripts\python.exe -m motion.main session "D:\recordings\today.mp4"
```

**What you get**, in `edited\sessions\<recording name>\`:

| Output | What it is |
|---|---|
| `matches\*.mp4` | Each match cut out of the recording, from the loading screen to the result screen |
| `shorts\game01_<template>.mp4` … | 3 Shorts per match, each made from a different **random template** (4 matches = 12 Shorts) |
| `<name>.longform.mp4` | The long-form video of the whole session |
| `<name>.longform.chapters.txt` | YouTube chapter timestamps, ready to paste into the description |
| `session.json` | Everything produced, the recipe used for each Short, and a suggested title for each |

**How long it takes** on this laptop: about 2.5–4 hours for 3 matches. That breaks down as splitting ~6 min, analysis ~2 min per match, each Short 3–11 min, and the long-form ~45–170 min depending on free RAM. Close Chrome to make it about 3× faster. It's meant to run unattended (overnight or scheduled).

**It resumes.** If it stops (power cut, laptop closed), run the same command again. Finished matches, analyses, Shorts and long-form chunks are kept and skipped.

### Options

| Option | Default | Effect |
|---|---|---|
| `--shorts-per-game N` | 3 | Shorts per match, each from a different random template |
| `--no-longform` | off | Skip the long-form video |
| `--plan-only` | off | Decide every edit (and record the voice lines) but render nothing. Fast check. |
| `--voice` | `chatterbox-turbo` | `chatterbox-turbo` (expressive, fast), `chatterbox` (most dramatic, slow), or `none` |
| `--profile` | `iphone_16_pro_max` | The analyzer's screen layout for your device |

### How the Shorts are chosen: templates

Every video is made from a **template**: a complete, coherent identity.

| A template fixes | Examples |
|---|---|
| Format | replay, top 5, speedrun, long-form |
| Colour look | teal-orange, neon night, bleach bypass, pastel… |
| Typography | 1–2 fonts, a colour palette, text animations |
| Transition families | e.g. Neon Arcade cuts only with glitch, pixel, block and push |
| Effects for every moment | impact, slow-mo, pause, rewind, replay, fast-forward, overtime, finish, hook, intro |
| Narrator | voice + character (natural, caster, stadium, radio, deep) |
| Music | its own seed |

**Catalog: 24 themes, 864 templates.** That's 648 short templates (24 themes × 3 formats × 9 variants) and 216 long-form templates.

Themes: Neon Arcade · Cinematic Gold · Comic Book · Retro VHS · Ice Cold · Inferno · Royal Lux · Esports Clean · Manga Impact · Dreamy Pastel · Noir Drama · Toxic Green · Sunset Hype · Ocean Wave · Thermal Vision · Hyper TikTok · Electric Storm · Candy Pop · Midnight · Desert Sand · Emerald Luxe · Blood Moon · Arcade 8-Bit · Film Trailer.

**How templates are picked:**
- Each match gets **2 random templates**, in different formats.
- A theme isn't repeated in a session until all 24 have been used.
- The long-form gets its own random long-form template.
- Inside a template, every caption, effect and transition is still picked at random from that template's palette. Two videos on the same template still differ, but each one stays coherent.

```
.venv\Scripts\python.exe -m motion.main templates                     # list all 864
.venv\Scripts\python.exe -m motion.main templates --theme neon_arcade # one theme
.venv\Scripts\python.exe -m motion.main plan <analysis> <match.mp4> --template cinematic_gold.top5.2
```

**Library totals** (`motion.main library`):

| | Count |
|---|---|
| Effect presets | 1,439 (every effect also has subtle `__lo` and strong `__hi` tiers) |
| Transitions | 306 (284 two-frame + 22 single-shot) |
| Captions | 1,646, including 1,393 hook combinations from fragment grammars |
| Card captions | 12,480 (104 templates × 120 cards) |
| Voice lines | 145 |
| Narrator profiles | 420 |

**Add your own any time:** drop JSON files into `motion\library\user\` (captions, voice lines, effects, transitions, styles, or whole themes). They're merged automatically, with no code changes. A new theme adds 36 templates. See `motion\library\user\README.md` for copy-paste examples.

**Animated clips from other tools:** an overlay can also be an animation made outside Python, such as a GSAP or CSS web page, Lottie, Remotion or Blender. The editor renders it once, caches it, and lays it over the gameplay in sync with the voice. A theme switches it on with `"clips": {"hook": "hook_kinetic"}`, or use `plan ... --hook-clip hook_kinetic` for a single edit. Preview any clip with `motion.main clip <name>`. One-time setup: `npm install` in `motion\bridge`.

---

## 2. The edit types

All edits use the same analysis of your match: every card you played, the match clock, both players' elixir, Double Elixir and Overtime, and where in the arena the action happens. The formats differ in how they tell the story.

### Short: `replay` (about 45 s)

A fast replay of the whole match.

- **Cold open:** the biggest moment near the end, in slow motion, with a hook line spoken and shown word by word (for example "SUDDEN DEATH / NEXT TOWER WINS").
- **Rewind:** a glitch rewind and "LET'S RUN IT BACK", then your 8-card deck pops in.
- **Summary:** the key moments in order (card plays, big fights labelled attack or defense, Double Elixir, last 10 seconds, Overtime). The camera zooms in and follows the action, card art pops in with a caption, and impacts land on the real hit.
- **Fast-forward:** everything between moments plays at up to 14x with a ">> 14X" tag.
- **Finish:** the final push slows right down with letterbox bars, then the result screen and "GG".

### Short: `top5` (about 28 s)

A ranked countdown.

- **Hook:** a flash of #1 with "TOP 5 MOMENTS / WAIT FOR #1".
- **Countdown:** #5 → #2, each moment in slow motion with a big slammed "#N" badge and "Number four!" from the narrator. Moments are ranked by how much happens on screen, with one per card where possible.
- **#1:** the match-ending push with the full slow-mo finish.
- **Clock:** the match clock is shown on every entry, so viewers know the ranking isn't chronological.

### Short: `speedrun` (about 45 s)

The entire match as one continuous take with no cuts.

- **Hook:** "ONE MATCH / SPED UP, NOTHING SKIPPED" over a blurred match start.
- **Speed:** the quiet parts race by at about 15x with a live ">> 15X" readout. It slows to normal speed on every key moment and to slow motion for the finish.
- **Promise kept:** nothing really is skipped, right up to the result screen.

### Long-form: full-screen gameplay (about 4 min per match)

The pure game screen, full frame (1080x2348, the game's own shape), with every effect on the gameplay itself. There are no side panels or extra backgrounds.

- **Intro:** a slow-motion highlight of each match with letterbox bars, under "3 MATCHES / ROYAL GIANT DECK" and a spoken hook.
- **Each match:**
  - a "MATCH N" title card over the blurred match start, with your deck in two rows of four in official slot order
  - the whole battle at normal speed on the game's own screen (its clock, hands and elixir are all visible)
  - zoom-ins that follow the action on key plays, with card pops and captions
  - Double Elixir, final-10-seconds and Overtime banners with voice
  - **instant replays** of the 3 biggest moments, edited like a creator does by hand:
    - **PAUSE:** the frame freezes with a pause symbol
    - **REWIND:** the footage really plays backwards at 8x with "<< REWIND"
    - **REPLAY:** the moment again in slow motion, zoomed in, with a caption and a voice line
    - then a glitch jump back to live
  - **THE FINISH:** the match-ending push gets the same pause, rewind and slow-motion treatment with letterbox bars
  - the result screen with "GG"
- **Outro:** "SESSION RECAP" (matches, how many went to overtime, cards played, most-played card) and "SUBSCRIBE FOR MORE", on the final screen.
- **Audio:** a very quiet original music bed sits under live play (replays have stretches with no game music). A final pass limits the whole video's audio to -1.5 dBFS without re-encoding the picture.
- **Chapters file:** `Intro / Match 1 / Match 2 / … / Recap`.

---

## 3. Making single edits by hand

You can make one edit at a time from a match that is already split and analysed.

```
# plan + render in one go
.venv\Scripts\python.exe -m motion.main short <analysis.json> <match.mp4> --style top5

# or in two steps (plan, check stills, then render)
.venv\Scripts\python.exe -m motion.main plan   <analysis.json> <match.mp4> --style speedrun --timbre bm_george --fx stadium
.venv\Scripts\python.exe -m motion.main stills edited\<match>.motion_edl.json --at 1,5,12,20
.venv\Scripts\python.exe -m motion.main render edited\<match>.motion_edl.json -o edited\my_short.mp4
```

| Option | Values | Effect |
|---|---|---|
| `--style` | `replay` `top5` `speedrun` | The format (section 2) |
| `--variant` | 0, 1, 2, … | Re-rolls everything on the same footage: moments, captions, transitions, music |
| `--timbre` | see below | Narrator voice |
| `--fx` | `natural` `caster` `stadium` `radio` `deep` | Voice character |
| `--voice` | `chatterbox-turbo` `chatterbox` `none` or a Kokoro id | Voice engine |
| `--voice-ref` | path to a 10–15 s WAV | **Use your own voice**: clones it for every line. Only use a voice you own or have permission for. |
| `--music / --no-music` | on | Original background music |
| `--target` | seconds | Target length (default 45) |
| `render --draft` | | Quick 30fps low-quality preview |

Long-form from matches that are already split:

```
.venv\Scripts\python.exe -m motion.main longform edited\sessions\<name>\matches -o edited\my_longform.mp4
```

The long-form has **no narrator**: just game sound, music and on-screen text. Only the Shorts are voiced. To bring the long-form narrator back, add `--voice chatterbox-turbo` to this command.

Utilities:

```
.venv\Scripts\python.exe -m motion.main library          # how much creative material is loaded
.venv\Scripts\python.exe -m motion.main voices           # hear every voice emotion side by side
.venv\Scripts\python.exe -m motion.main music-preview    # hear a sample of the generated music
.venv\Scripts\python.exe -m motion.main sfx boom         # hear one sound effect
```

---

## 4. Voices

The narrator is **Chatterbox Turbo** (Resemble AI, MIT licence) cloning one of 28 synthetic voices from Kokoro (Apache-2.0). These are not real people, so no permission is needed and they are safe for a monetized channel.

**Timbres** (`--timbre`):

- US male: am_michael, am_fenrir, am_puck, am_adam, am_echo, am_eric, am_liam, am_onyx, am_santa
- UK male: bm_daniel, bm_fable, bm_george, bm_lewis
- US female: af_heart, af_bella, af_nicole, af_sarah, af_nova, af_sky, af_river, af_jessica, af_kore, af_alloy, af_aoede
- UK female: bf_emma, bf_isabella, bf_alice, bf_lily

**Characters** (`--fx`):

| FX | Sound |
|---|---|
| `natural` | Light presence and a small room (most human) |
| `caster` | Broadcast presence and tighter compression |
| `stadium` | Big arena echo |
| `radio` | Walkie-talkie |
| `deep` | Two semitones down, trailer style |

**Most human option:** record 10–15 seconds of yourself talking excitedly about a match, save it as a WAV, and pass `--voice-ref myvoice.wav`.

Every line is cached, so the same line in the same voice is never generated twice. Turbo takes about 1 minute to load and 6–14 seconds per line.

---

## 5. The creative library (add your own)

Everything creative lives in editable JSON files in `motion\library\`. Edit a file and the next video uses it; no code changes are needed.

| File | Holds | Example |
|---|---|---|
| `captions.json` | On-screen text per moment type | `"defense": ["HOLD THE LINE", …]` |
| `lines.json` | Narrator lines and their emotion | `"overtime": [["Sudden death!", "shout"], …]` |
| `styles.json` | Text looks (font, colour, animation, glow) and which moments use them | `"glow_red"` |
| `transitions.json` | Transition variants (whip, zoom, glitch, spin, pixelate, blur, stretch, shake, iris, flashdip) | `{"kind": "spin", "dur": 0.18, …}` |
| `sfx.json` | Sound palette per role (whoosh, impact, pop, tick, rewind, riser) | Generated sounds and Kenney CC0 files |
| `voices.json` | Narrator timbres, engines and FX | |

**Placeholders** you can use in captions and lines: `{card}` (card name), `{deck}` (deck name), `{n}` (minutes), `{x}` (fast-forward speed), `{k}` (number of ranked moments), `{s}` (seconds).

**Rule:** a line is only used when all its placeholders are known. A line with `{card}` never appears on a fight with no card.

**Moment types** (the keys in `captions.json` and `lines.json`):

- hooks: `hook_overtime`, `hook_regular`, `hook_top5`, `hook_speedrun`
- intro: `rewind`, `deck_title`
- card plays: `play_wincon`, `play_spell`, `play_unit`, `play_evo`
- action: `attack`, `defense`, `fight`
- match events: `double`, `final10`, `overtime`, `opp_no_elixir`
- endings: `climax_overtime`, `climax_regular`, `result`
- other: `ff`, `rank`

Check the totals with `motion.main library`.

---

## 5b. Effects and transitions (149 effects, 129 transitions)

**Effects** (`motion\library\effects.json`, engine `motion\fxlib.py`) are real image operations with tuned presets:

| Family | Presets |
|---|---|
| Looks (whole-video colour grade) | 18: teal-orange, warm gold, cool blue, vibrant pop, faded film, bleach bypass, golden hour, night blue, neon night, royal purple, punchy red… |
| Duotones | 14: cyber, sunset, blood, toxic, royal, ice, noir, vapor, ocean, ember… |
| Colour maps (thermal / neon) | 18: inferno, magma, plasma, turbo… |
| Colour drain, sepia, posterize, invert, tints | 17 |
| Light | bloom, vignettes, spotlight, soft flashes, light leaks, scan sweep (23) |
| Texture | film grain, scanlines, VHS, TV static, pixelate, comic/neon edges, sharpen, soften, tilt-shift (23) |
| Distortion | lens bulge/pinch, waves, swirl, mirrors, RGB split, glitch blocks, radial/motion blur, echo trails, speed lines, manga impact frames (36) |

The editor places them by **context**:

| Context | Where |
|---|---|
| `look` | Every frame of the video (each video gets its own colour identity) |
| `hook` | The cold-open hit |
| `impact` | Every card or fight hit |
| `slowmo` | Inside slow motion |
| `speed` | Fast-forwards |
| `pause` | The long-form freeze |
| `rewind` | Rewinds |
| `replay` | Replays |
| `overtime` | From the moment overtime starts |
| `finish` | The match-ending hit |

**Transitions** (`motion\library	ransitions.json`):
- **107 two-frame A→B transitions**, engine `motion\mixlib.py`:
  - dissolve and dips
  - wipes at 8 angles (hard and soft)
  - push, slide and reveal in 4 directions
  - iris at 5 centres, open and close
  - shapes: diamond, box, plus, star, heart, hex
  - clock wipes, barn doors, blinds, checkerboards
  - block, noise and cloud dissolves, spirals, waves
  - cross-zoom, spin, squeeze, split, flip, zoom in/out, ripple, swirl, blur and pixel dissolves, glitch
- **22 single-shot transitions:** whip, zoom-blur, glitch, spin, pixelate, blur, stretch, shake, iris, soft flash

Each cut picks one that matches its energy (calm or hard) and never repeats within a video.

**See them all:**
```
.venv\Scripts\python.exe -m motion.main gallery
```
This renders two contact sheets (every effect and every transition, on your real gameplay) and flags any preset that's slow to render.

**Add your own:** edit the grids in `motion\library\build_presets.py` and run `python -m motion.library.build_presets`, or edit the JSON directly.

**Safety:** nothing strobes. Bright dips stop at 85%, impact frames last 0.1s, and bloom only catches true highlights (the arena floor is bright sand).

## 6. Honesty rules (built in)

- **No outcome claims.** Captions, voice lines and titles never claim you won, a rank, a win rate, or anything the analyzer did not measure. The game's own result screen shows the outcome.
- **No doubtful cards.** A card the analyzer is unsure about (`needs_review`) is never named or shown.
- **No opponent cards.** These aren't trusted on YouTube re-encodes.
- **Promises in hooks are kept.** For example, speedrun really skips nothing.

---

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `no matches found` | The recording has no readable match clock. Check `--profile` matches your device. |
| Voice missing, note says `voice disabled` | The Chatterbox venv (`.venv-chatterbox`) or Kokoro venv is missing. Re-run with `--voice none`, or reinstall (see the skill file `.claude\skills\cr-video-editor\SKILL.md`). |
| `paging file is too small` | Close Chrome or other big apps; voice models need about 3 GB free. |
| Phone UI at the end of a video | Handled automatically (clip-end detection). If it reappears, the recording ended in an unusual way. |
| Render is slow | Normal: replay ≈ 5–8 min, speedrun ≈ 9–11 min, long-form ≈ 45–60 min. Use `render --draft` for previews. |
| Want a different version of an edit | Add `--variant 1` (or 2, 3 …). |

## 8. Keeping card recognition right (new cards, heroes, evolutions)

The analyzer recognises cards by comparing your hand against the card art in `assets\`:

| Folder | Art | Used for |
|---|---|---|
| `assets\cards\` | Normal card art | Base cards |
| `assets\Evolutions\` | Pink-border evolution art | Evo cards |
| `assets\Heroes\` | Gold-border art, exactly as heroes look **in your hand** | Hero cards (for example Hero Berserker) |

**When you add new art** (a new card, hero or evo), rebuild the library once and re-analyze:

```
.venv\Scripts\python.exe -m analyzer.main build-templates
.venv\Scripts\python.exe -m analyzer.main completeness
```

`session` re-analyzes automatically only when a match has no analysis yet. To force a re-check of an old match, delete its `gameplay\analysis\<match>.gameplay_analysis.json` and run the session again.

**Symptom of missing art:** a deck card with few sightings and a low score, flagged for review. For example, Skeleton Barrel or Heal Spirit seen only 3–6 times showed up because Hero Berserker art had not been loaded yet. The editor never shows or names a flagged card, but it also can't show the real one until its art is in the library.

### How the deck is shown

Deck reveals, the long-form deck panel and match title cards follow the official slot layout (Supercell, March 2026 update):

| Slot | Holds | Shown as |
|---|---|---|
| 1 | Evolution slot (evolutions only) | Pink evo art |
| 2 | Hero slot (heroes or champions) | Gold hero art / champion art |
| 3 | Wild slot (an evolution, hero or champion) | Its special art |
| 4–8 | Normal cards | Normal art |

- A card the analyzer saw played as an evolution or hero is shown in that form.
- If two cards compete for a fixed slot, the more-played one takes it and the other goes Wild.
- The rules are enforced: at most 2 evolutions, at most 2 heroes and champions combined, 1 champion. A detection that would break them is shown in normal art instead of an impossible deck.
- An empty special slot holds a normal card.

**File names must match card names** (`hog-rider.png`, `berserker.png`). A typo like `furnance.png` is reported by `completeness`.

## Where things live

```
gameplay\incoming\          drop recordings here
edited\sessions\<name>\     everything produced for one recording
motion\library\             the creative library (editable)
motion\cache\               voice cache, action tracks, stills (safe to delete; rebuilt on demand)
docs\MOTION_MANUAL.md       this manual
```
