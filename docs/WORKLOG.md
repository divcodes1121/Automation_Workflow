# Work log: where the project stands

Read this first when you come back to the project. Last updated **2026-12-01**.

---

## Where things stand

Everything is committed and pushed to `master` (2026-12-01):
- **Clash Royale pipeline**, recording to Shorts and long-form on YouTube: `backend.main auto`.
- **Reels tools, the Studio, music-synced editing, the quality model, lyric-text copying** (commit `e07ed6e`) and their docs (`79ef2f7`).

To pick up:

```bash
cd "C:\Users\singh\OneDrive\Desktop\CR AI Workflow"
.venv\Scripts\python.exe -m motion.main studio "copy the reference, same song, keep the lighting normal, day in my life vlog, in order, title: Day in my life"
```

The latest finished edit is `studio\output\day_in_my_life_lyrics.mp4`. It is your office clips in the style of the newest reference: kinetic lyric words on the song, refined Bebas Neue type, words off faces and objects, and text behind people.

---

## Open decisions

| Item | State |
|---|---|
| Commit and push all the uncommitted work | Done 2026-12-01 (`e07ed6e`, `79ef2f7`) |
| Old test renders in `studio\output\` | Done 2026-12-01: the 36 timestamped `.mp4` files were deleted (915 MB). The `.edl.json` / `.report.json` / `.sound.txt` records were kept (1.6 MB), because the milestones' own edits are among them. `_look\` and the `_*.jpg` contact sheets are look-dev scratch (12 MB). |
| RIFE frame interpolation (`motion\cache\tools`) | Downloaded but never run (the run was blocked). Optical-flow in-between frames are built in instead. |
| More references for `studio\reference\learning\` | Waiting for you. Drop 5–15 reels per style folder. |

---

## What was built (2026-11-30 to 2026-12-01)

Dates are when each part was built; the details are in `docs\MOTION_MANUAL.md` (sections 9–10) and `.claude\skills\cr-video-editor\SKILL.md`.

1. **Skills installed** (provenance in `.claude\skills\THIRD_PARTY.md`):
   - editing-videos, short-form-video, caption-animation, kinetic-typography, motion-designer, video-design, photo-composition-critic
   - Reviewed and not installed: browser-use/video-use, social-media-skills, 6missedcalls, appariciojunior, ecliptic-ai beat-sync (no licence), erichowens video-processing and colour-theory
2. **Renderer bridge.** HTML/GSAP motion clips rendered through headless Chrome (`motion\clips.py`, `motion\bridge\`), with 4 clips: kinetic hooks and a banner.
3. **Shorts upgrades:**
   - beat lock
   - CC0 sound alignment
   - 1.85× faster renders
   - full 8-card deck display with corroboration (committed)
4. **Reels tools:**
   - `reel`, `template` (13 CapCut/VN-style templates), `caption` (faster-whisper)
   - subject effects (rembg), 123 GPU transitions (gl-transitions)
   - LUT export, 3D photo zoom (Depth Anything V2)
5. **Studio** (`studio\`, `motion\studio.py`): one-sentence briefs, copying a reference (`motion\reference.py`), learning styles, and story order with captions (`input\captions.txt`).
6. **Fixes found on real footage:**
   - rotated phone clips
   - clip/window rounding
   - steadiest moments instead of whips
   - emoji file names
   - letterboxed references (crop to the picture)
   - calm-edit cut threshold 27
   - dissolve detection
7. **Music sync** (`motion\songmap.py`):
   - beats, bars, phrases, sections, chord changes, vocal syllables, lyric lines
   - a bar-pattern cut planner (100 % of cuts on beats, 81 % on sung syllables, against the reference editor's 8 % / 67 %)
   - cuts lead the beat by one frame
8. **Shot quality** (`motion\quality.py`): per-moment sharpness, wobble, whips, exposure and interest, plus the LAION aesthetic model (`ai_worker\aesthetic_worker.py`). Weak clips are dropped and the best window is used.
9. **Clean-up:**
   - per-clip stabilization (only where it helps)
   - shot colour matching
   - optical-flow in-between frames (smooth slow motion)
   - neighbour-frame blending (no 2-3-2 judder; cadence jitter 0.40 back to 0.07)
10. **Transitions:**
    - motion-matched: a pan becomes a whip pan, a walk forward a zoom-through, a new section a dissolve
    - weighted by the music, used sparingly
    - the `whippan` mix and the `fadeblack` ending
11. **Styles:**
    - minimal (default for vlogs): 2- or 4-beat shots, one speed, the 30 % rule for repeats
    - smooth, trendy, hard cuts; faster and slower
12. **Reference folders:**
    - `reference\newest\` is the one to copy; `reference\learning\[style]\` is learned with medians
    - precedence: brief > newest > learning > defaults
13. **Lyric references:**
    - on-screen text read with RapidOCR (size, case, colour, side, timing; watermarks and end cards ignored)
    - kinetic lyrics timed to the singing, spelled the way the creator wrote them
14. **Text behind the subject:**
    - a clean person cut-out (hardened, guided-filter edges, recomputed on cuts)
    - words never over faces or the main object, placed on calm areas, ≤30 % behind people
    - refined type (Bebas Neue, letter-spacing, about 55 % size)
15. **Docs:** `README.md`, `docs\MOTION_MANUAL.md` section 10, `studio\README.md` (generated, lists every brief word), and this log.

### Milestone edits (in `studio\output\`)

| File | What it shows |
|---|---|
| `day_in_my_life_music_sync.mp4` | Cuts on the song's beats and lyric lines |
| `day_in_my_life_harmony.mp4` | Speed from the song, aesthetic picks, colour matching |
| `day_in_my_life_rhythm.mp4` | Faster bar-pattern rhythm driven by the vocals |
| `day_in_my_life_minimal.mp4` | Minimal style, judder fixed |
| `day_in_my_life_smooth` / `_trendy` / `_hard.mp4` | The three transition styles |
| `day_in_my_life_lyrics.mp4` | **Latest**: in the style of the lyric reference |

---

## Known limits

- **Fonts and wording:** a reference's exact font isn't copied (OCR reads the words and their style, not the typeface file).
- **Repeating footage:** a fast learned style is capped at about 1.7 shots per usable clip, so more raw clips allow faster cutting.
- **Speed habits:** these can't be learned across reels (the fast/slow labels are relative within each reel); only ramps are learned.
- **Downloading references:** Instagram, CapCut and VN can't be downloaded from here. You add the reels to `studio\reference\` yourself.
- **Render time:** about 30 s per 15 s of video, and 2–3 minutes when words go behind people.

## Housekeeping notes (for the assistant)

- **Shell:** heredocs mangle backslashes and quotes in code. Write code with the Write/Edit tools; never inline regexes through bash.
- **Module names:** `motion\music.py` is the procedural score for the Clash Royale edits. The studio's song analysis is `motion\songmap.py`, so never overwrite `music.py`.
- **Environment:** the main `.venv` keeps `numpy==2.4.6` and only `opencv-python-headless`. RapidOCR is installed with `--no-deps`.
- **Model sidecars:** depth, aesthetic score and TTS run in `.venv-chatterbox` (Python 3.11).
