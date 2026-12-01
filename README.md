# CR AI Workflow

Turns raw Clash Royale screen recordings into edited, published YouTube videos, automatically.

Record a session on your phone, drop the file in a folder, run one command. The
system finds each match in the recording and makes **3 edited Shorts per match**
plus **one full-screen long-form video**, each from a random template. It then
uploads them to YouTube and shows the completion percentage as it goes.

The same editor also makes **Instagram Reels / TikToks from any footage**. Put your
clips in `studio/input/`, describe the edit in one sentence, and optionally add a
reel to copy. The studio cuts to the song's beats and lyrics, picks the best-looking
moments, and copies the reference's style, down to its lyric text. See
[*Reels from any footage*](#reels-from-any-footage-the-studio-studio) below.

---

## Quick start

```bash
# 1. Drop your recording (3-4 matches) here
gameplay/incoming/

# 2. Run: edit everything, then upload
.venv\Scripts\python.exe -m backend.main auto --profile iphone_16_pro_max --upload
```

While it runs you see one live line:

```
[###########-------------]  45.2%  game 2/3 short 2/3 [Neon Arcade - Top5 2]: rendering  | 1h12m elapsed, ~1h28m left
```

| Output | Where |
|---|---|
| 3 edited Shorts per match, each from a different random template | `edited/sessions/<name>/shorts/` |
| Full-screen long-form of every match + YouTube chapters | `edited/sessions/<name>/<name>.longform.mp4` |
| The upload queue: every title, description and YouTube link | `edited/sessions/<name>/publish.json` |

**Common flags:**
- Leave out `--upload` to only make the videos. They stay queued, and the next `auto --upload` sends them.
- `--shorts-per-game 2` changes how many Shorts each match gets.
- `--schedule` publishes at the IST slots instead of staying private.
- `--cleanup-raw` deletes the footage once everything is uploaded.
- `--editor basic` brings back the old raw cut-and-merge (one plain Short per match plus a merged video).

**Quota.** YouTube's default quota allows about 6 uploads a day, and a 3-match
session makes 10 videos (9 Shorts + 1 long-form). `auto` uploads the long-form
first, then Shorts round-robin across matches. It stops cleanly at the quota (or
at `--max-uploads`, default 6) and uploads the rest first on the next run. A
video is never uploaded twice, and footage is never deleted before every video
of its session is up.

To process one specific file instead of the whole inbox:

```bash
.venv\Scripts\python.exe -m backend.main auto path/to/recording.mp4 --profile iphone_16_pro_max --upload
```

> **`--profile` matters.** It tells the analyzer where the match clock, hand
> cards and elixir bars sit on screen, which depends on your capture device and
> resolution. A profile calibrated for iPhone 16 Pro Max (1320×2868) ships as
> `iphone_16_pro_max`. For a different device, see *Calibration* below.

---

## Edited videos: Shorts + long-form (`motion/`)

`motion/` is the editor `auto` uses. It produces fully edited videos instead of
plain cut-and-merge clips. To make the videos without uploading, you can also run
it directly; it shows the same live percentage:

```bash
.venv/Scripts/python.exe -m motion.main session gameplay/incoming/recording.mp4
```

| Output | Where |
|---|---|
| 3 edited Shorts per match, each from a random template | `edited/sessions/<name>/shorts/` |
| Full-screen long-form of every match + YouTube chapters | `edited/sessions/<name>/<name>.longform.mp4`, `.chapters.txt` |
| What was made, with which template | `edited/sessions/<name>/session.json` |

Re-running is cheap: each video is only remade if its input or plan changed.

**What's in it:**

- **864 templates in 24 themes** (648 Shorts, 216 long-form). Themes include Neon Arcade, Cinematic Gold, Comic Book, Retro VHS and Film Trailer. Each template fixes a colour look, fonts, palette, text animations, transition families, effects for every moment type, a narrator and a music seed.
- **Shorts formats:**
  - *replay*: cold open → rewind → deck → whole-match summary → climax → result
  - *top 5*: ranked countdown with slow-motion
  - *speedrun*: one continuous take with fast-forward
- **Long-form:** pure gameplay, full screen. Pause → rewind → slow-motion replays, card call-outs, phase banners and a "THE FINISH" moment are all drawn on the gameplay itself. Music, game audio and on-screen text, no narrator.
- **Library:**
  - 1,469 effect presets
  - 306 transitions, plus 123 GPU transitions (gl-transitions)
  - 4 HTML/GSAP motion clips (kinetic hooks, banners), rendered through headless Chrome
  - 1,646 captions, plus 12,480 card-specific captions
  - 145 voice lines
  - 420 narrator profiles

  Captions, effects and transitions are shuffled per video with no repeats and no back-to-back families. Hooks and looks don't repeat within a session.
- **Original music** is synthesized per video (no copyright). The **narrator voice** in Shorts is local, expressive TTS (Chatterbox Turbo, with Kokoro as fallback), run in its own virtual environment (`tts_worker/`).
- **Deck display** follows the official slot rules (slot 1 Evolution, slot 2 Hero/Champion, slot 3 Wild) and shows evo/hero art. Cards still marked `needs_review` are never shown.
- **Honesty rules:** on-screen text never states who won, and nothing strobes.

**To add your own captions, voice lines, effects, transitions or whole themes,** drop
JSON files into `motion/library/user/`. They are picked up automatically, and each new
theme adds 36 templates. See `motion/library/user/README.md`.

**Docs:**
- Full command list and edit types: [`docs/MOTION_MANUAL.md`](docs/MOTION_MANUAL.md)
- Editing playbook: `.claude/skills/cr-video-editor/SKILL.md`
- What was built, where things stand, what's next: [`docs/WORKLOG.md`](docs/WORKLOG.md)

---

## Reels from any footage: the studio (`studio/`)

```bash
.venv\Scripts\python.exe -m motion.main studio "copy the reference, same song, keep the lighting normal, day in my life vlog, in order, title: Day in my life"
```

| Folder | What goes in it |
|---|---|
| `studio/input/` | Your clips and photos. Optional `captions.txt` sets the story order and per-shot captions. |
| `studio/reference/newest/` | The one edit to copy for this video: its look, its on-screen text style, and with `same song` its soundtrack. |
| `studio/reference/learning/` | As many reels as you like. It learns what they have in common. Use one sub-folder per style and pick it with `learn from <style>`. |
| `studio/music/` | The song (a file you have the rights to). |
| `studio/output/` | The finished `.mp4`, the edit (`.edl.json`), a report of every decision (`.report.json`) and which part of the song (`.sound.txt`). |

**Who decides:** your brief, then the newest reference, then the learning folder, then defaults.

**What it does on its own:**

- **Picks footage like an editor.** Every moment is scored for sharpness, shake, exposure, whip pans and how good it looks (LAION aesthetic model). Weak clips are dropped, and each shot uses the best stretch of its clip.
- **Cleans it up.** It reads phone rotation, stabilizes clips only where that helps, matches colour casts between clips, and makes slow motion glide with optical-flow in-between frames.
- **Cuts to the music.** It maps beats, bars, phrases, sections, chord changes and every sung syllable and lyric line. Cuts follow bar patterns, faster where the song is busier or wordier, with a new clip on each phrase start. On the reference song, 100 % of cuts land on a beat and 81 % on a sung syllable.
- **Uses transitions that follow the camera and the song.** A pan becomes a whip pan and a walk forward becomes a zoom-through. They go on phrase starts only, and sparingly.
- **Copies a reference.** It copies cuts or rhythm, colour, black bars, the song, and **on-screen text** (read with OCR). A lyric reel becomes kinetic lyric words timed to the singing, spelled the way the creator wrote them. End cards and watermarks are skipped.
- **Places words like a designer.** Words never cover a face or the shot's main object, sit on calm areas of the frame, and can go behind people with a clean cut-out.
- **Gives a minimal, sophisticated finish by default for vlogs.** Shots last 2 or 4 beats at one steady speed, the type is refined (DM Serif Display, Poppins, Bebas Neue), it fades to black at the end, and audio is mixed to -14 LUFS.

Every word the brief understands is listed in [`studio/README.md`](studio/README.md), and how each step works is in [`docs/MOTION_MANUAL.md`](docs/MOTION_MANUAL.md) section 10. The lower-level reel commands (`reel`, `template`, `caption`, `lut-export`) are in section 9.

---

## Publishing to YouTube

One command produces and publishes a session: **1 long-form video + 3 Shorts
per match** (see *Quick start* for the upload queue and quota).

```bash
.venv\Scripts\python.exe -m backend.main auto --profile iphone_16_pro_max --upload
```

Titles come from the curated title library and are filled only with detected
facts. Descriptions say what the video really is: edited with music and
voice-over for the Shorts; replays and slow-motion, no commentary for the
long-form. Each Short's description names its format, and the long-form carries
chapters (an intro or recap under 10 s is folded into its neighbour, as YouTube
requires). The sections below describe the shared upload machinery; the
`--editor basic` path still uses `session_result.json`.

Uploads land **private and stay private** -- nothing is auto-published. You
make videos public yourself in YouTube Studio. Add `--schedule` to hand that
decision to the IST slots below, or `--privacy public` to publish immediately.

### See what would be posted first

```bash
python -m backend.main publish-preview edited/<name>.session_result.json
```

Prints the exact title, description and tags for every video. Reads local files
only — no credentials, no API calls, nothing uploaded.

### Metadata is generated from what was actually detected

Titles and descriptions are built from the analyzer's real output: both
reconstructed decks, the win conditions and spells played, and whether the match
genuinely reached overtime. The long-form description carries **chapter markers**
computed from the real clip durations, so each match is seekable.

**Nothing claims a result.** Crown/winner detection is not implemented, so
`winner` is always null — no title says "win", "comeback" or "destroyed",
because there is no signal behind it. Cards the analyzer flagged as
low-confidence are dropped from published deck lists rather than risk naming the
wrong card.

### One-time credential setup

```
1. console.cloud.google.com -> new project
2. Enable "YouTube Data API v3"
3. Credentials -> Create -> OAuth client ID -> Desktop app
4. Download the JSON -> save as config/youtube_client_secret.json
```

The first upload opens a browser once for consent; the token then caches to
`config/youtube_token.json` and later runs are non-interactive.

Two limits worth knowing:

- **Quota.** `videos.insert` costs ~1600 units against a default 10,000/day.
  So about 6 uploads fit in a day. A 3-match session is 10 videos, so `auto`
  uploads 6 (`--max-uploads`) and queues the rest for the next run. To upload
  everything at once, request a quota increase.
- **Unverified apps.** A fresh Google Cloud project can upload, but videos stay
  locked to private until the OAuth app passes verification. Plan on reviewing
  and flipping visibility by hand at first.

### Scheduled publishing (IST)

Uploading and *publishing* are separate. Videos upload private whenever the
machine is free, and YouTube flips them public at a set time via `publishAt`:

| Video | Publish slot (IST) |
|---|---|
| Short 1 | 13:00 |
| Short 2 | 18:00 |
| Long-form | 20:00 |
| Short 3 | 21:30 |

Change them in `.env`:

```
PUBLISH_LONG_AT=20:00
PUBLISH_SHORTS_AT=13:00,18:00,21:30
```

Scheduling is **off by default**; `--schedule` turns it on.

Times are IST (UTC+5:30, fixed — India has no DST, so no `tzdata` dependency).
A slot less than 30 minutes away rolls to the next day, because YouTube rejects
a `publishAt` in the past.

**These slots are a starting hypothesis, not a measured optimum.** They assume an
India-centric gaming audience (evening peak) and deliberately stagger the batch
so four videos don't compete for one browsing session. Replace them with real
data once you have 2-4 weeks of public uploads: **YouTube Studio -> Analytics ->
Audience -> "When your viewers are on YouTube."**

### Disk cleanup

One session costs roughly **6.8 GB**:

| Item | Size |
|---|---|
| Split clips (3) | ~1.4 GB |
| Merged long-form | ~1.5 GB |
| Shorts (3) | ~80 MB |
| Analyzer frame cache | ~2.2 GB |
| Original recording | ~1.6 GB |

Daily, that is ~200 GB/month, so the pipeline can delete it after publishing:

```bash
python -m backend.main auto --upload --cleanup       # keeps the original recording
python -m backend.main auto --upload --cleanup-raw   # deletes that too
```

**Cleanup only runs when every video uploaded.** If any upload failed it is
skipped with a warning, because the footage is the only copy of anything that
did not publish.

**The daily cycle is net-zero on disk.** Everything a run creates, it removes:

| Artifact | Size | After the cycle |
|---|---|---|
| Raw recording | ~1.6 GB | deleted (`--cleanup-raw`) |
| Split clips | ~1.4 GB | deleted |
| Merged long-form | ~1.5 GB | deleted |
| Shorts | ~80 MB | deleted |
| Analyzer frame cache | ~2.2 GB | deleted |
| JSON records | ~20 KB | kept |
| Log file | ~5 KB | kept, pruned after 30 days |

So disk peaks ~6.8 GB mid-run and returns to baseline, growing only ~25 KB a day
(~9 MB a year) in records. What stays permanently is the ~1.4 GB of regression
fixtures (`gameplay/raw/game_01|02|03.mp4`) and the ~12 MB template cache.

> Running `python -m analyzer.main regression` regenerates ~2.2 GB of frame cache
> for those fixtures. Delete `analyzer/cache/frames/v1/*` afterwards to return to
> baseline; it is rebuilt on demand.

`--cleanup-raw` is separate from `--cleanup` on purpose: the original recording
is the one file nothing can rebuild. Every other artifact is derived from it, so
losing it means a video can never be re-cut or re-rendered.

JSON artifacts (split plan, analyses, upload results) are always kept — they are
kilobytes and are the only surviving record of what was published and where.

### Daily automation (Windows Task Scheduler)

`scripts/daily_publish.bat` processes the whole inbox and uploads. Register it:

```bat
schtasks /Create /TN "CR Daily Publish" ^
  /TR "\"C:\path\to\CR AI Workflow\scripts\daily_publish.bat\"" ^
  /SC DAILY /ST 09:00 /RL LIMITED /F
```

Each run logs to `logs/daily_publish_<timestamp>.log` and exits non-zero on
failure. Recordings processed **from the inbox** are moved to
`gameplay/archive/` afterwards, so the next day's run cannot republish the same
session. A recording named explicitly on the command line is left where it is.

The daily job always uploads videos still queued from earlier runs first. After
that it only has work if a recording is waiting: drop one session (3 matches)
into `gameplay/incoming/` and it yields 1 long-form + 9 Shorts, spread over
about two days of uploads.

---

## How the splitting works

The hard part is knowing where each match starts and ends. The trick is that
**Clash Royale only draws the countdown clock during a battle** — so the timer
detector doubles as an "am I in a match?" signal. No new detector, and no
expensive card matching: only the small timer region is decoded.

Three rules turn that raw signal into boundaries, each measured against a real
14.8-minute, 3-match recording:

1. **Gap-merge.** In the final minute the clock reads only every *other* second,
   which would otherwise shatter one match into ~15 fragments. Runs fuse across
   short gaps — but only when the clock actually ticked down by about the elapsed
   time, so an accidentally-opened replay sitting 9s before a real match is *not*
   absorbed.
2. **Minimum duration.** Real matches ran 177–268s; accidental captures were 2s
   and 15s. Anything under 60s is discarded as a replay or abandoned match.
3. **Scene snapping.** The clock marks the battle, but a watchable clip starts on
   the loading screen and ends after the crowns banner. Each boundary extends
   outward to a real screen transition found by a short, windowed FFmpeg
   scene-detect pass.

Cutting is stream-copy — no re-encode, so splitting a session takes seconds.

**Accuracy.** Against hand-cut reference clips the detected boundaries land
within ~1s, and every clip starts on the match intro with no lobby frames and
ends on the winner banner.

---

## Commands

All commands run from the project folder with the project venv: `.venv\Scripts\python.exe -m <module> <command> --help` shows every option.

### Daily use

```bash
# Clash Royale: recording in gameplay/incoming/ -> 3 Shorts per match + long-form -> YouTube
.venv\Scripts\python.exe -m backend.main auto --profile iphone_16_pro_max --upload --cleanup-raw
.venv\Scripts\python.exe -m backend.main publish-preview          # the titles/descriptions it would post

# Reels from any footage: clips in studio/input/, optional reference in studio/reference/newest/
.venv\Scripts\python.exe -m motion.main studio "copy the reference, same song, keep the lighting normal, day in my life vlog, in order, title: Day in my life"
.venv\Scripts\python.exe -m motion.main studio "..." --dry-run    # only show how the brief was read
```

### Editor (`motion.main`)

| Command | What it does |
|---|---|
| `session <recording>` | One command: split, analyze, N Shorts per match, long-form, `session.json` (what `auto` runs) |
| `short`, `plan`, `render` | One Short: direct and render in one go, or plan an EDL first and render it later |
| `longform <matches_dir>` | Full-screen long-form from already split and analysed matches (`--template` picks a theme) |
| `stills <edl>` | Single frames of an edit, for a fast visual check |
| `studio "<brief>"` | The Reels studio: footage + one sentence (+ a reference) -> finished edit |
| `reel <clips...> --song` | Beat-cut 9:16 reel from any clips and photos (`--style velocity\|beatcut`) |
| `template-list`, `template <id> <clips...> --song` | CapCut/VN-style templates (13): your clips fill beat-timed slots |
| `caption <video>` | Word-timed auto-captions burned in (karaoke, pop, bold) |
| `lut-export` | Our colour looks as `.cube` LUTs for CapCut, VN, Premiere, DaVinci |
| `clip [name]` | Render an HTML/GSAP motion clip (renderer bridge) and a contact sheet |
| `gallery` | Contact sheets of every effect and transition on real gameplay |
| `templates`, `library` | The template catalog (864) and the size of the creative library |
| `voices`, `music-preview`, `sfx` | Audition narrator voices, the procedural score, single sounds |

### Analyzer and pipeline stages

Each stage is independently runnable; `auto` just chains them.

```bash
# Find the matches in a recording (add --plan-only to inspect without cutting)
python -m analyzer.main split <recording.mp4> --profile <device>

# Concatenate a plan's clips into one gameplay-only video
python -m analyzer.main merge <split_plan.json> -o merged.mp4

# Analyze one match -> gameplay_analysis.json (decks, plays, clock, elixir)
python -m analyzer.main analyze <match.mp4> --profile <device> --sample-fps 1

# Cut a highlight reel from an analysis
python -m backend.main highlight <analysis.json> <match.mp4> --no-effects --no-memes

# Protect the frozen deck engine after any analyzer change
python -m analyzer.main regression
```

---

## Architecture

Three packages that deliberately do not import each other. Their only contract is
JSON on disk, so each can evolve without breaking the others.

```
analyzer/       Computer vision (classical, no ML). Reads footage, writes JSON.
                Never imports backend.
backend/        Pipeline + editing. Reads the analyzer's JSON as plain dicts.
asset_manager/  Standalone asset library. Editor resolves assets by symbolic
                name (bass_thud, emoji_fire), never by filename.
motion/         Template-driven editor for Shorts and the long-form, and the Reels
                studio. It reads the analyzer's JSON and runs the analyzer CLI;
                it never imports backend or analyzer.
                  studio.py      brief -> reference -> learned style -> edit
                  reference.py   reads example edits (cuts, colour, OCR text, end cards)
                  songmap.py     song map (beats, phrases, lyrics) + cut planner
                  quality.py     per-moment shot quality (+ aesthetic model)
                  reel.py        clip prep (upright, reframe, stabilize, colour match, flow frames)
                  reel_templates.py  the reel edit (windows, speed, motion transitions)
                  subject.py     person / object cut-outs (text behind the subject)
                  music.py       procedural music for the Clash Royale edits (not the studio)
tts_worker/     Text-to-speech scripts that run in their own virtual
                environments (Chatterbox, Kokoro).
ai_worker/      Model sidecars that also run in .venv-chatterbox: depth
                (Depth Anything V2 Small) and aesthetic score (LAION on CLIP).
studio/         The studio's folders (media gitignored, README tracked).
```

`auto` drives the analyzer through its CLI rather than importing it, which keeps
that boundary intact.

**What the analyzer extracts:** both players' decks (reconstructed across the
match with confidence scores), every card the player played with a timestamp, and
a ~1/sec match-state timeline (clock, phase, elixir, 1×/2× multiplier).

---

## Calibration

A device profile maps screen regions (timer, hand slots, elixir bars) as
fractions of frame size. Profiles live in `analyzer/calibration/profiles/`.

```bash
# Draw the current profile's regions over a real frame to check the fit
python -m analyzer.main calibrate <frame-or-video> --profile <device>
```

If the split finds no matches, the timer region is almost certainly misaligned —
start there.

---

## Setup

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
python -m analyzer.main build-templates    # one-time card template cache
```

FFmpeg is required. For stabilization it must include vid.stab: check with `ffmpeg -filters | findstr vidstab`. If FFmpeg is not on `PATH`, set both in `.env`:

```
FFMPEG_PATH=C:/path/to/ffmpeg.exe
FFPROBE_PATH=C:/path/to/ffprobe.exe
```

**Extra pieces for the editor, studio and Reels:**

```bash
# reading on-screen text in references (OCR). Use --no-deps: it would otherwise pull a second
# OpenCV that breaks the headless one the project uses
.venv/Scripts/pip install --no-deps rapidocr-onnxruntime
.venv/Scripts/pip install pyclipper shapely six PyYAML

# HTML/GSAP motion clips (needs Node.js and Chrome or Edge; set CHROME_PATH in .env if not found)
cd motion/bridge && npm install
```

- **Pinned versions:** keep `numpy==2.4.6` and only `opencv-python-headless`. If a package pulls `opencv-python`, uninstall it and reinstall the headless one.
- **`.venv-chatterbox`** (Python 3.11, torch and transformers) runs the narrator voice, depth, and the aesthetic score. The aesthetic head goes in `motion/cache/models/sa_0_4_vit_b_32_linear.pth` (LAION-AI/aesthetic-predictor, MIT); CLIP downloads itself on first use (~600 MB).
- **Downloaded on first use:** Whisper, rembg and RapidOCR models.
- **Fonts and licences:** `assets/fonts/` (OFL, with `assets/fonts/licenses/`).
- **Third-party skills and models:** listed in `.claude/skills/THIRD_PARTY.md`.

---

## Notes

- Shorts made by `backend.main auto` are still raw event-synced cuts with no
  effects. For fully edited Shorts and the long-form, use `motion.main session`
  (see above).
- `motion/cache/` and `gameplay/downloads/` are gitignored, along with `edited/`.
- Studio media (`studio/input`, `reference`, `music`, `output`, `templates`) is gitignored; only `studio/README.md` is tracked.
- Reference reels you download are for private study of the style. Don't repost their footage, and use songs you have the rights to (or the platform's licensed sound, started where `.sound.txt` says).
- Gameplay footage, the asset library and `Memes/` are gitignored (size and
  third-party licensing); everything under them is regenerable or local.
- The narrated long-form pipeline (TTS → subtitles → thumbnail → YouTube upload)
  still exists and is unchanged; see `python -m backend.main --help`.
