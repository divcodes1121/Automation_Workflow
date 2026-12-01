---
name: cr-video-editor
description: Edit Clash Royale gameplay into high-retention YouTube Shorts with the motion/ compositor - action-following camera, speed ramps, slow-mo, card-art pops, kinetic captions, phase banners, transitions and synthesized sound design. Use when asked to edit, re-edit, restyle or produce a Clash Royale short/video, to fetch footage from the channel, or to tune the editing style.
---

# Clash Royale Shorts editor

The `motion/` package turns `gameplay_analysis.json` + a match clip into a finished
1080x1920/60fps Short. The edit is DATA (an EDL JSON); the compositor renders it frame
by frame (numpy/OpenCV/Pillow -> FFmpeg pipe). Video and audio share ONE time-map, so
speed ramps, slow-mo, freezes and rewinds can never drift out of sync.

## Pipeline (one match)

```bash
# 0. footage (already-published channel videos are public at 1440p60 = 1178x2560)
.venv-edit/Scripts/yt-dlp.exe --js-runtimes node -f "308+bestaudio[ext=m4a]" --merge-output-format mp4 \
  --ffmpeg-location "<FFmpeg bin from .env>" -o "gameplay/downloads/<id>/source.%(ext)s" https://youtu.be/<id>
# 1. split the session into matches, 2. analyze each (1 fps is enough)
.venv/Scripts/python.exe -m analyzer.main split gameplay/downloads/<id>/source.mp4 --profile iphone_16_pro_max -o gameplay/downloads/<id>/matches
.venv/Scripts/python.exe -m analyzer.main analyze <match.mp4> --profile iphone_16_pro_max --sample-fps 1.0
# 3. direct -> EDL, 4. look-dev stills (seconds, not minutes), 5. render
.venv/Scripts/python.exe -m motion.main plan   gameplay/analysis/<match>.gameplay_analysis.json <match.mp4>
.venv/Scripts/python.exe -m motion.main stills edited/<match>.motion_edl.json --at 0.4,1.8,4.5,9,20,30
.venv/Scripts/python.exe -m motion.main render edited/<match>.motion_edl.json      # --draft = 30fps ultrafast
```

The analyzer's calibration ROIs are fractional, so the YouTube re-encode (1178x2560, same 0.46
aspect as the 1320x2868 iPhone capture) analyzes fine (~82% card ID).

ALWAYS review stills (build a contact sheet) before a full render, and extract frames from
the final mp4 afterwards. A wrong-looking frame is cheaper to catch in a still.

## Whole-match summary (current default) - moments + library

`motion/moments.py` mines EVERY key beat (not just win conditions): every trusted play (tagged
play_wincon / play_spell / play_unit / play_evo), motion-energy FIGHTS no play explains, the
SIDE of the action (centroid above the river at y=0.55 -> attack, below -> defense, else
neutral), Double Elixir, final 10 seconds, Overtime, opponent at 0 elixir. `select()` = phase/clock
beats first, then the best moment per TIME BIN (coverage of early/mid/late game), then by score
with a same-card penalty. Between moments the match is FAST-FORWARDED (5-14x, `out_cubic` ramp
into the moment, game audio at 0.12); a gap longer than 1.1s on screen is partly CUT on a library
transition. Big hits (intensity > 2.2) get a 0.45x micro slow-mo. Match 1: 43 moments mined,
8 selected covering 0:36 -> 3:34 + climax, 46s.

`motion/library/*.json` holds ALL creative variety; `Picker` picks per moment (only templates whose
{card}/{deck}/{n}/{x} are known, never twice per video, seeded rotation per video, transition energy
calm|hard). `python -m motion.main library` prints counts: 135 captions, 77 voice lines, 18 text
styles, 22 transitions (10 kinds: whip zoom glitch flashdip spin pixelate blur stretch shake iris),
79 sound variants (+ unlimited synth seeds), 420 narrator profiles (28 timbres x 3 engines x 5 FX).
Add content = edit JSON, never code. Spoken lines get title-cased facts (`_spoken`) - all-caps
names read badly in TTS.

**Formats (`--style`)** - same engine, different storytelling:
- `replay` (default): cold open -> rewind -> deck -> whole-match summary w/ fast-forward -> climax -> GG.
- `top5`: flash of #1 -> #5..#2 ranked by score + measured intensity (one entry per card first),
  every entry in slow-mo, slammed `#N` badge + "Number N!" voice, captions at y=0.275 to clear the
  badge; #1 = the match-ending push; the clock chip keeps the out-of-order ranking honest. ~28s.
- `speedrun`: ONE continuous take, never cuts (uncapped fast-forward 4-30x between moments, full-view
  camera while fast, `>> 15X` readout every ramp), defocused hook "ONE MATCH / SPED UP, NOTHING
  SKIPPED" - so the climax also runs on into the result. Renders slower (decodes every source frame).
- `--variant N` re-rolls EVERYTHING on the same footage: picker/music seed AND moment selection
  (score jitter +-0.6, different time-bin count).
Narrator per video: `--timbre` (28 Kokoro timbres cloned into Turbo) + `--fx`. Demo set:
A=top5/am_fenrir/caster, B=speedrun/bm_george/stadium, C=replay v1/af_bella/natural.

**Clip end** (`director.clip_end`): recordings can end with iOS Control Center (creator stopping the
capture) - the splitter's `fixed_roll` end keeps it. Result screen saturation 128-137 vs Control
Center ~78: first sample < 75% of the result screen's median ends the clip. Found on game 3.

**Templates (the top-level creative unit):** `motion/templates.py` - 24 themes x (3 short formats + longform)
x 9 variants = 864 templates (648 shorts, 216 long-form). A template fixes format, look, fonts, palette,
text animations, transition families, effect patterns per context, narrator and music seed; the Picker
draws only within it. `session` picks 2 random templates per game + 1 long-form template.
`python -m motion.main templates [--theme X]`, `plan ... --template <id>`. Users extend everything by
dropping JSON in `motion/library/user/<captions|lines|effects|transitions|styles|themes>/` (README there).
Library now: 1439 effects (grids + __lo/__hi tiers), 306 transitions, 1646 captions (hook fragment
grammars `tag@grammar`), 12k card captions. Text auto-fits (`max_lines`).

**Effects & transitions (engine):** `motion/fxlib.py` (35 functions) +
`motion/mixlib.py` (28 two-frame A->B functions); presets in `library/effects.json` and
`library/transitions.json` ("variants" = single-shot halves, "mix" = two-frame), regenerated by
`python -m motion.library.build_presets`. Directors attach effects by CONTEXT via `Director._fx`
(look on every frame; hook, impact, slowmo, speed, pause, rewind, replay, overtime, finish). Browse
everything: `python -m motion.main gallery` (contact sheets + per-preset speed check). Rules: bloom
threshold >= 205 (bright arena), no black voids behind shrinking frames, bright dips <= 85%, impact
frames <= 0.1s, never strobe.

Tower-kill detection was SPIKED and parked (`motion/towers.py`, unwired): HP-bar presence works
on some arenas, but bar colour/position varies by arena/skin and the result screen's red/blue
panels pollute the end; don't build on it without per-arena calibration.

## Story grammar (motion/director.py)

| Section | What | Why |
|---|---|---|
| Cold open 0-2.5s | slow-mo (0.56x) of the biggest late motion peak, letterbox, slam hook text | open on the payoff; decides the 3-second hold |
| Rewind 0.55s | reversed 16x with glitch + tape-rewind SFX | pays off the flash-forward |
| Deck reveal 2.6s | 8 card arts spring in over a blurred, darkened match start + "N MINUTES EARLIER" | context in one glance; blur hides replay UI |
| Beats ~3.7s each | key plays (win conditions 3.0, heavy spells 2.2, big units 1.6, +0.8 evo/hero, + phase + measured motion), spaced >=5s, chronological | honest story, highest-value moments |
| Bridges | gap <=7s -> fast-forward 4x on an eased ramp with a "4X >>" tag | momentum instead of a jump cut |
| Phase banners | DOUBLE ELIXIR / OVERTIME at the SUSTAINED (5-state) phase change | real game beats, misread-proof |
| Climax | real-time approach -> 3x ramp -> 0.35x slow-mo bracketing the peak, letterbox, riser -> sub boom, zoom 1.95, tilt | the payoff breathes |
| Result | the game's own result screen + "GG" pop | ends on truth, loops into the cold open |

Camera: zoom 1.0 = source width fills 1080 and the window is centred at y=0.53 (keeps clock
+ arena + player hand). Beats punch 1.3 -> 1.62 at placement -> 1.78 on the hit and FOLLOW the
action (low-res motion-energy centroid of the arena, zero-phase smoothed). Follow strength
scales with zoom so wide shots stay still. Impact accents (shake, RGB-split aberration, boom)
land on the MEASURED motion peak after a play, not a guessed offset. Detection lags real
placement by ~1s, so placement = event_t - 1.0.

## Audio: original music + emotional voice-over

Four buses mixed in `compositor.build_audio`: game bed (time-mapped) + music + SFX + voice.
Music sits at 0.3x the game's RMS ("subtle"); game ducks -6 dB and music ~-10 dB under voice.

**Music (`motion/music.py`)** - original by construction (oscillators + filtered noise, chord
grammar seeded per video; nothing sampled, so no Content ID risk). Arranged FROM THE EDIT:
level 1 dark intro under the hook -> tape-stop on the rewind -> 2 build (deck) -> 3 half-time trap
groove (beats) -> 4 intense (overtime) -> 0 DROPOUT during the slow-mo -> 4 on the hit -> 5 resolve
chord on GG. BPM (132-150) is solved so the deck restart AND the climax hit land on bar lines.
Audition: `python -m motion.main music-preview --seed 7`. Do NOT use MusicGen/AudioCraft weights
(CC-BY-NC = non-commercial, channel is monetized).

**Voice default = Chatterbox TURBO + a cloned Kokoro timbre** (`--voice chatterbox-turbo --timbre
am_michael --fx natural`). Kokoro voices are synthetic (Apache-2.0), so cloning them needs no consent;
a 12s reference per timbre is cached in motion/cache/voice/refs. Turbo: model load ~55s warm, 6-14s
per line (a 9-line batch = 2m50s) vs ~3 min PER LINE for standard Chatterbox on this laptop; one
consistent identity (median F0 128-169 Hz vs standard's 95-340 Hz drift); understands [gasp] [laugh]
[chuckle] [sigh]. Turbo IGNORES exaggeration/cfg_weight - emotion comes from the words, punctuation
and tags. FX characters: natural | caster | stadium | radio | deep.

**Voice (`motion/voice.py`)** - standard engine **Chatterbox** (Resemble AI, MIT): emotion presets
`hype / shout / dramatic / tense / cool` map to `exaggeration` + `cfg_weight` (lower cfg = slower,
more deliberate). Measured vs Kokoro on the same line: pitch range 14.4 vs 10.9 semitones, loudness
range 16.5 vs 11.5 dB = audibly performed, not read. Kokoro (Apache-2.0, flat) is the fallback
(`--voice am_michael`). Voice cloning: `--voice-ref my_voice_10s.wav` - ONLY a voice you own or have
consent for (the creator's own voice is ideal). Licence check before adding any TTS: F5-TTS and
XTTS-v2 weights are non-commercial - excluded. Lines are placed at section markers only (hook,
rewind, deck, Double Elixir, Overtime, climax, GG); captions pop word-by-word on the spoken onsets.
Audition emotions: `python -m motion.main voices --engine chatterbox`.

Chatterbox on this 7.4 GB laptop: `tts_worker/chatterbox_worker.py` streams safetensors INTO the
parameters (upstream load_file = copy-on-write mmap + second state-dict copy -> "paging file too
small", os error 1455). Needs `setuptools<81` in .venv-chatterbox (Perth watermarker imports
pkg_resources; if missing, `PerthImplicitWatermarker` is silently None). The director PREFETCHES
all lines in ONE worker run (model load ~40s). Generation is slow on CPU (RAM-bound); every line is
cached in motion/cache/voice by sha1(engine|voice|ref|text|emotion), so re-plans are instant.

## Honesty rules (non-negotiable, inherited from the publisher)
- Never claim a win/outcome in text (winner is not detected). Hooks state rules or facts:
  "SUDDEN DEATH / NEXT TOWER WINS" only when overtime was really reached.
- Never pop a card the analyzer flagged `needs_review` UNLESS it is corroborated: played >= 2
  times in that match, or confirmed unflagged in another match of the same session
  (`display_deck(analysis, session)`; `direct_file` loads `<name>_game_*` siblings). Flags mostly
  come from GREYED-OUT hand art (short on elixir). Verified 2026-11-30 on 1LgPqma1me8: match 1
  hid Mini P.E.K.K.A + Elixir Collector (played 3x/5x) -> a 6-card deck reveal; deck is always 8.
  Only cards in the reconstructed PLAYER deck; transient misreads (e.g. "evo musketeer") never show.
- Opponent deck on re-encodes can mirror the player's cards; do not name opponent cards unless verified.
- Opponent elixir tag ("OPPONENT: 0 ELIXIR") only from the analyzer's elixir reading.

## Editing knowledge (what makes CR shorts work)
- The channel's automated shorts were static full-frame cuts with no camera, text or SFX design.
  The channel's best performers (Larry 2.7-3.5k views, Monk) are TIGHT, ZOOMED, CAMERA-MOVING
  shots. The camera matters more than anything else.
- Cut or change something every 2-4s. Vary transitions (whip L/R/up, CrossZoom, glitch); no strobe
  flashes (photosensitivity). Accents come from aberration, shake and zoom punch instead.
- Sound sells motion: whoosh on every transition, pop on every card, sub boom on hits, a riser before
  the climax. Game audio stays the bed; slow-mo pitches down naturally (varispeed).
- Text is short, huge, outlined, slightly rotated (-3..-6 deg), spring-animated. One idea per line.
- Captions must survive the Shorts UI: keep text inside y 0.10-0.80 and away from the right-edge
  buttons. The bottom ~15% is covered by title/channel.

## Reels / TikTok / CapCut-style edits from ANY footage (`motion/reel.py`)

`python -m motion.main reel CLIPS... --song track.mp3 [--style velocity|beatcut] [--length 20]
[--theme X] [--title ".." --subtitle ".."] [--lut look.cube] [--fps 30] [--keep-audio 0.2]`
- **Prep** (cached by content): every clip/photo reframed to 1080x1920 (YuNet face track - faces
  >= 6% of frame width - else motion centroid; zero-phase smoothed), one fps, optional LUT, joined
  into ONE source -> every existing effect/transition/clip works unchanged.
- **Song** (librosa): beats, downbeats (bar phase with most low-band kick), energy per beat, the
  drop (biggest 2-bar loudness rise). Window = whole bars, drop ~1/3 in. Song is the music bus
  (`edl.music.file/from/target_db`, loudness-matched to -14.5 dB RMS ~ -13.5 LUFS).
- **Director**: cuts on beats (every beat when loud, 2 when mid, a bar when quiet); each clip's
  motion peak aligned to its beat; velocity = 0.32x slow-mo on the hit then accelerate (2.8x,
  in_cubic) into the next cut; zoom punch + shake on downbeats; flash/RGB split + subject fx on the
  drop; theme transitions and gl-transitions alternating on bar lines; title hook (theme clip).
- **People footage** (any span reframed on faces): title drawn BEHIND the subject; drop gets a
  `subject` preset (blur/mono/dim/glow background). **Photos** become still shots with `zoom3d`.
- Measured: 15 s reel of 3 clips = ~45-80 s render at 30 fps; -13.4 LUFS.

**CapCut/VN-style templates** (`motion/reel_templates.py`, data in `library/reel_templates.json`):
`motion.main template-list`, `motion.main template <id> CLIPS... --song f.mp3 --title .. [--subtitle ..]
[--text "lyric line" ...] [--order given|best] [--mute]`. A template = intro/loop/outro SLOTS in
BEATS (modes normal|velocity|slowmo|fast|ramp_in|photo3d|teaser; zoom punch|push|drift|none;
transition cut|flash|theme|gl|gl:<Name>|whip|zoom|glitch|spin; fx presets or @context; text keys),
`drop_slot` (music window chosen so the song's drop lands on that slot's first beat - verified to
the beat), look, fx_all, hook clip, accents. 12 templates modelled on the 2026 research categories
(velocity, photo reveal, photo dump, phonk/car, sports teaser, cinematic travel, soft montage,
glitch, lyric, big reveal, 3D story, clean cuts). Each render writes `<out>.sound.txt` with the
SONG SECTION, so the cut matches if the user attaches Instagram/TikTok's licensed sound instead
(`--mute` exports without music). Music policy: never download commercial songs - user-supplied
files (their licence), CC0 tracks, or the platform's licensed sound. Loudness: reels target
-14 LUFS measured on the WHOLE mix (EBU R128 via FFmpeg) with a transparent soft-knee limiter
(the Shorts' tanh limiter boosts quiet material ~3 dB when the peak is just over the ceiling).
Depth maps cached by content (`motion/cache/depth`); photo slots get no zoom punch (cache hits).
Wireframe board (artifact): https://claude.ai/artifact/Ck8rhkNDJnzFJB9vg8gtWw - regenerate from the
JSON when templates change.

**Studio** (`motion/studio.py`, `motion/reference.py`; user guide = `studio/README.md`, generated from
`studio.STUDIO_README` - keep it in step with parse_brief): folders `studio/input|reference/newest|
reference/learning|music|output|templates` (media gitignored, README tracked). Precedence: brief >
newest reference > learning folder > defaults. `motion.main studio "clean warm vlog, 20 seconds, title:
X"` -> keyword brief reader (whole words, plural-folded, phrases weigh 3, generic "edit" ignored; looks,
seconds, title/subtitle, in order/best moments, no music, copy/ignore the reference) -> built-in template
OR a template LEARNED from a reference edit: PySceneDetect ContentDetector threshold 40 with flashes, 27
for calm edits (measured on 3 reels with known cuts: 40 = precision 0.95, recall 0.77; 27 = 0.66/0.81;
AdaptiveDetector recall <= 0.32),
flash-pair cut cleanup, librosa bpm (exact on our renders) and shot lengths in beats, on-beat ratio,
motion energy/trend -> speed modes, flashes (luma spikes), shake (phase-correlation jitter), zoom punch,
letterbox, Lab colour -> Reinhard LUT clamped to tint + contrast (L shift <= 12, ratio 0.8-1.25: a
daylight reference blew night footage to white before). Learned styles saved in studio/templates/<name>
and reusable with `--template <name>`. Each run writes <stamp>_<template>.mp4 + .sound.txt +
.report.json (what was understood / measured, per-clip quality, why each cut sits where it does).
Brief `same song` = the reference's own soundtrack from 0:00 (the user supplies it; say to pick the same
licensed sound in-app when posting). Letterboxed references are measured on the picture only (bars
cropped), calm ones re-read at threshold 27, dissolves detected (middle frame = blend of its neighbours).

**Cut to the music** (`motion/songmap.py` - NOT motion/music.py, which is the procedural score):
beats/downbeats/phrases (4 bars)/sections (agglomerative chroma+MFCC)/chord changes (beat chroma
distance)/energy/lyric line starts (Whisper word TIMES, no VAD - the words themselves are unreliable
on singing) -> `plan_cuts` DP: candidate score phrase/section 1.0-1.6, lyric line 1.6, chord change
1.4x, downbeat 1.0, beats 2/4 -0.3; shot-length cost 4*ln(d/target)^2, target = reference avg shot
(or ~1 bar) x (1.3 - 0.6 energy), lengths in [max(0.7 s, 1 beat), min(4.5 s, 3 bars)], shot count <=
usable clips (a repeat is merged away, never across a phrase/section cut). Cuts lead the beat by 1
frame. Measured on the reference song: our cuts 4 ms from the beat, 100 % on beats, 78 % on bar lines,
67 % on lyric lines; the reference editor's own cuts: 108 ms, 8 %, 0 %, 8 %. `exact cuts` copies the
reference's cut times instead.

**Quality + transitions** (`motion/quality.py`): every moment scored (sharpness, wobble, global flow =
whip, exposure only when murky, interest); clips under 0.8 s usable are dropped and reported; each shot
takes the best window; vid.stab per clip only when it cuts wobble >= 20 %. Transitions follow the camera
(pan -> `whippan` mix, walk forward -> zoom-through, new section over still shots -> dissolve), weighted
by the music (phrase/section cuts first), ~35 % of cuts (smooth) / 65 % (trendy), never the same kind
twice in a row; `hard cuts only` = none. Typography: DM Serif Display title (cream, stacked, no
outline) + Poppins captions (OFL, assets/fonts/licenses).

**Speed from the song + harmony** (studio, story/sync modes): `_music_speeds` per shot - base 0.72x
(quiet) .. ~1.1x (busy) from the beat energy under it, RAMP to ~1.7x over the last beat into a strong
cut (phrase/section/lyric/chord), LAND at 0.55x easing up after a phrase/section cut
(`reel_templates._speed_curve`, 0.1 s constant-speed steps). Source is prepped at 2x fps with DIS
optical-flow in-between frames (`reel._midframe`, 85 ms/frame at 576 px; a plain blend ghosts) - 0 %
repeated frames at 0.75x. Window choice also matches the clip's MOVEMENT to the music's energy
(`quality.best_window(energy=)`). Shot matching (`reel._wb_luts`): colour cast moved half-way to the
group's gray-world white, gains capped +-8 %, exposure untouched. Aesthetics: LAION aesthetic head on
CLIP ViT-B/32 (`ai_worker/aesthetic_worker.py` in .venv-chatterbox) = 40 % of each moment's quality
(scale 3.6 dull / 4.6 average / 5.6 great); it under-rates signage/text, so never alone
(photo-composition-critic skill). Calm edits end with a 0.6 s `fadeblack`. Brief: `real speed`,
`no colour match`, `no stabilization` turn the parts off.

**Rhythm = bar patterns** (`songmap.plan_bars`, default in studio): each bar gets hold / 1 / 2+2 / 3+1 /
2+1+1 / 1111, density = song ACTIVITY (max of loudness and VOICE density: vocal-band HPSS onsets +
all Whisper word times, 6 syllables/s = full) x phrase lift (0.75, 1.0, 1.15, 1.45 over a 4-bar phrase),
each cut must earn its place (score - 1.3), never the same pattern twice in a row, shots <= 7 beats.
Whisper confidence on SINGING is low even when clear - a 0.25 floor dropped the whole sung intro and the
edit read it as "quiet, no words" (slow). Up to 1.7 shots per usable clip (beat jump cuts alternate
punch-in / pull-out), a phrase/section cut always brings a NEW clip (`assign_slots(must_change=)`),
transitions budget min(35 %, 2 + 12 % of cuts). Speed 0.92 + 0.3 x activity (~1.1-1.2x), ramps only
into phrase/section cuts. Brief `faster` / `slower` = pace 0.8 / 1.25. On the reference song: 17 shots,
avg 1.45 s, 100 % on beats, 81 % on a sung syllable/word.

**Minimal (default for vlogs; brief `minimal` / `sophisticated` / `elegant`)**: bars only hold / 1 / 2+2
(every shot 2 or 4 beats), one global speed for the piece, one push rate (1.5 %/s) on every shot, a clip
used twice back to back obeys the 30 % rule (wide <-> 1.32x close-up with follow; a 14 % punch reads as a
mistake), motion transitions only on phrase starts (max 2). Non-integer speeds are sampled with
`FrameReader.frame_blend` (neighbour blend on the 60 fps source) - nearest-frame picking judders
(cadence jitter 0.07 -> 0.40 measured; blended = 0.07, same as the original clip).

**Lyric references + text behind the subject**: RapidOCR reads a reference's on-screen text
(`reference.text_style`: share, changes/s, cap height per width + aspect, caps, colour, words on
screen, sides, timeline; small persistent text = watermark, ignored) -> kinetic lyrics
(`studio._lyric_overlays`, Whisper timings + `_fix_lyrics` with the creator's on-screen spelling,
size by the SHORT side, `slide` anim). Behind-the-person words use `subject.person_matte` (hardened
probability, person components only, guided-filter edges, recomputed on cuts) - a soft u2net map
used as alpha gave ghost text and blobs bigger than the person. Layout never covers the head (top
fifth of the matte), at most 30 % of a word behind the body, words of a screen move as one group;
a word >40 % hidden at draw time is drawn in front.

Other new tools:
- `motion.main caption VIDEO --style karaoke|pop|bold` - faster-whisper (CPU, no torch) word
  timings -> phrases (1-4 words, break at punctuation / 0.3 s pause, >= 0.35 s on screen) ->
  `karaoke` text anim (whole phrase, spoken word in the accent colour). Transcripts cached.
- `subject_pop` effect (`motion/subject.py`, rembg u2net_human_seg ~0.66 s/frame CPU, masks reused
  for 1/15 s) - context `subject` ONLY (templates never segment gameplay). Overlay param
  `"behind": true` = text behind the person.
- `zoom3d` effect (`motion/depth.py` -> `ai_worker/depth_worker.py` in .venv-chatterbox: Depth
  Anything V2 SMALL, Apache-2.0; ~50 s first call) - context `still3d` only.
- `mixlib.gl` = 123 gl-transitions (MIT/BSD, `library/gl_transitions.json`) on the GPU via moderngl
  (AMD iGPU, headless GL 3.3, ~51 ms/frame at 1080x1920). 6 pass through a blank frame at p=0.5 by
  design (skipped in reels).
- `motion.main lut-export` - 247 of our colour looks as .cube (CapCut/VN/Premiere/Resolve);
  FFmpeg lut3d of the export matches our grade to mean 0.4 levels. `reel --lut` applies any .cube.
- NOT yet wired: RIFE frame interpolation (rife-ncnn-vulkan downloaded to motion/cache/tools but
  running the binary needs the user's permission).
- Deps: main venv got librosa, scenedetect, moderngl, faster-whisper - keep `numpy==2.4.6`
  (numba) and ONLY `opencv-python-headless` (scenedetect pulls opencv-python; uninstall it).

## Harmony: beat lock, hit-on-the-frame sound, theme-matched hooks

- **Beat lock (replay + speedrun):** the tempo is fixed up front (seeded, 132-150 bpm) and the
  edit is cut TO it - each fast-forward lead-in is resized (staying >= 2x, never slow-mo) so every
  moment ARRIVES on a beat, and the climax lead-in so the HIT lands on a bar line. The score is
  composed on the same grid (`edl.music.bpm/anchor`). EDL note: `beat lock: 134.75 bpm, 8/8
  moments on the beat, climax hit on a bar`. Impacts still land on the MEASURED motion peak
  (honest), only arrivals are quantized. top5 still solves its tempo afterwards.
- **Sound on the frame:** sfx roles carry `align` - `attack` (transient lands on the cue) or
  `peak` (a whoosh's loudest 10 ms lands on the cut; transition whooshes are cued ON the cut via
  `_sfx(..., hit=t)`). CC0 files in `assets/audio/cc0/<role>/` (from the editing-videos skill) are
  NON-TONAL on purpose: tonal stingers would clash with the synthesized score's key, and "win"
  stingers would claim an outcome. Risers stay synthesized (exact length to the hit).
- **Hooks by register:** `templates.HOOK_CLIPS` maps every theme to a hook clip that matches its
  look - `hook_glitch` (neon/arcade/electric/thermal/VHS/midnight/toxic), `hook_stamp`
  (comic/manga/candy/tiktok/sunset), `hook_kinetic` (cinematic/luxe/ice/noir/trailer/...). 2 of
  every 3 variants use the clip, the third keeps the classic text hook (432 + 216 of 648).
- Colour follows the story (video-design skill): one look per video, overtime is the only turn.

## Renderer bridge: clips from any engine (`motion/clips.py`)

The compositor is Python, but a moment of the edit can be drawn by ANY renderer. Overlay kind
`clip` = a short transparent animation rendered once to RGBA PNG frames at the edit's fps,
cached by content in `motion/cache/clips/<key>/`, and blitted on the same time-map as
everything else. The EDL stores only the spec, so edits stay data.

| engine | What runs | Contract |
|---|---|---|
| `html` | a page in headless Chrome/Edge (`motion/bridge/render_html.mjs`, Node + puppeteer-core, uses the installed browser) | seekable: `window.__seek(t)`, or `window.__timelines` (GSAP / motion-kit / HyperFrames), or CSS keyframes. Gets `window.__props` + `window.__MOTION` {fps, duration, width, height}; may set `window.__ready` |
| `command` | any CLI: Remotion (`npx remotion render ... --sequence --image-format=png`), Blender, Manim, an FFmpeg graph | leave a PNG sequence or ONE alpha video (.mov qtrle/prores 4444, .webm vp9) in `{out}`; placeholders {out} {fps} {width} {height} {duration} {frames} {props_json} {props_file} |

- Clips live in `motion/library/clips/<name>/index.html` (+ their own scripts/fonts); users add
  theirs in `motion/library/user/clips/`. Editing any file in the folder re-renders (the key
  hashes the folder; sessions add it to the render key).
- Props get the overlay's `word_times` (voice sync), so a clip can land type on spoken words.
- Templates opt in per slot: a theme's `"clips": {"hook": "hook_kinetic"}`; one-off:
  `motion.main plan ... --hook-clip hook_kinetic`. Without it every template is unchanged.
- Preview any clip in seconds: `python -m motion.main clip hook_kinetic --props '{...}'` ->
  contact sheet (list clips: `motion.main clip`). Setup once: `npm install` in `motion/bridge`.
- Cost: ~13 s for a 2.5 s 1080x680 clip at 60 fps (screenshot per frame); cached forever.
- Shipped: `hook_kinetic` (cold-open hook as kinetic type, built with the motion-designer skill's
  motion-kit.js). Same honesty rules apply to anything a clip draws.

**Installed third-party skills** (`.claude/skills/THIRD_PARTY.md`) and how they plug in:
- `motion-designer` - curves, timing from distance, lead + uneven reactions. Author html clips
  with its `motion-kit.js` (vendor a copy into the clip folder).
- `kinetic-typography`, `caption-animation` - type and caption techniques -> html clips.
- `short-form-video` - retention grammar (hook by frame 1, interrupts every 2-4s, loop seam,
  9:16 safe box). Our captions/HUD rules above still win on the CR layout.
- `editing-videos` - editorial judgment with sourced numbers, review checklist, 113 CC0 SFX +
  15 CC0 music tracks (`library/`, usable as `SoundCue(path)`), CC0 HyperFrames graphics.
Their Remotion/HyperFrames code is not run as a separate pipeline: build the piece as a clip
and composite it here. This skill wins on anything Clash Royale specific.

## Building blocks (extend here, keep data-driven)
- `motion/easing.py`: curves + closed-form spring (`spring(t, stiffness, damping)`).
- `motion/camera.py`: `track_action`, `Camera.matrix`, trauma-model `shake_offset`.
- `motion/transitions.py`: `whip`, `zoom_blur` (CrossZoom), `glitch`, `aberration`, soft `dip`.
- `motion/overlays.py`: overlay kinds `text`(pop|slam|rise|words), `card`, `deck`, `banner`,
  `letterbox`, `progress`, `tag`, `vignette`. Add a kind = add `_draw_<kind>`.
- `motion/sfx.py`: synths `whoosh`, `riser`, `boom`, `pop`, `rewind`, `tick` (license-free).
  Audition: `python -m motion.main sfx boom`. Sampled files (Kenney CC0 in assets/audio) also work
  as `SoundCue(path)`.
- Fonts in assets/fonts: luckiest_guy (default "punch"), bangers, anton, titan_one, bungee.

## Render speed (measured 2026-11-30, same 14.7 s replay segment, idle CPU)
5.0 fps -> 9.25 fps (1.85x), SSIM 0.978 vs the old render. What mattered, in order:
- **Frame transport, not decoding.** VP9 decodes ~400 fps in software (d3d11va only 157 - keep
  software). The Windows pipe tops out ~230 MB/s: `FrameReader` sends YUV 4:2:0 (half of BGR) and
  converts with cv2; BT.709 sources get `colormatrix=bt709:bt601` in FFmpeg (cv2 is BT.601) -> mean
  1.1 / p99 3 levels from FFmpeg's own BGR.
- **Fast-forwards:** `FrameReader(select=...)` - `_ShotSource` precomputes every source frame the
  shot will request; FFmpeg drops the rest BEFORE conversion + pipe (pixel-identical). Keep `-t`
  BEFORE `-i` (input limit) + `-flush_packets 1`: as an output limit it never fired once `select`
  dropped the trailing frames, and FFmpeg decoded the rest of the match (35 s stall per moment).
- `graphics.blit`: crop to the alpha bounding box + cv2 8-bit blend (5-6x, <=2 levels).
- `fxlib.grade`: curves + intensity in ONE 3-channel cv2.LUT (<=1 level); `edges` glow at half res.
- x264 `veryfast` crf 17 (shorts) / crf 19 (long-form): 2x encode, SSIM -0.002, +5% size.
Remaining per frame: compose ~44 ms, overlays ~18 ms, decode wait ~22 ms, encode pipe ~4 ms.

## Gotchas
- Performance: see "Render speed". `--draft` for timing checks.
- `FrameReader` is forward-only per shot; reverse pieces use `BufferedFrames` (low count, cheap).
- Never edit analyzer code while an analyze runs (torn lazy imports).
- Keep code ASCII-only (cp1252 consoles).
- Downloaded footage lives in gameplay/downloads/ (gitignored); caches in motion/cache/ (gitignored).
