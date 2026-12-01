# Studio: finished Reels from your own footage

Drop footage in a folder, describe the edit in one sentence, get a finished 9:16 Reel / Short.
This file is regenerated on every run (source: `motion/studio.py`, `STUDIO_README`).

## Folders

| Folder | What goes in it |
|---|---|
| `input/` | Your raw clips and photos (any phone, any orientation, 24/30/60 fps). Optional `captions.txt`: one line per clip, `file name \| caption` - the LINE ORDER is the story order. |
| `reference/newest/` | THE edit to copy for this video: its look, its on-screen text style (lyric words), and with `same song` its soundtrack. Only the newest file counts. |
| `reference/learning/` | As many reels / shorts as you like. The studio learns what they have in COMMON (pace in beats, quick cuts, transitions, ramps, punch-ins). One style per sub-folder (`learning/aesthetic/`, `learning/hype/`), picked with `learn from aesthetic`. Each reel is analysed once and cached. |
| `music/` | The song (a file you have the rights to). Without one: the reference's song (`same song`) or a royalty-free track. |
| `output/` | Finished edits: `.mp4`, `.edl.json` (the edit), `.report.json` (everything decided and why), `.sound.txt` (which part of the song). |
| `templates/` | What was learned: `learned*.json` (from `learning/`), `<reference>.json` + `.profile.json` (from a reference). |

## Run

    .venv\Scripts\python.exe -m motion.main studio "copy the reference, same song, keep the lighting normal, day in my life vlog, in order, title: Day in my life"

Add `--dry-run` to only see how the brief was understood.

**Who decides:** your brief > the newest reference > what was learned from `learning/` > defaults.

## What it does on its own

- **Picks the footage:** every moment of every clip is scored (sharpness, shake, exposure, whip pans, how good it looks - LAION aesthetic model); clips with under 0.8 s of usable footage are left out, each shot takes the clip's best stretch. Phone clips with a rotation flag are read upright.
- **Cleans it up:** stabilization per clip only where it measurably helps, colour casts matched between clips (exposure untouched), optical-flow in-between frames so slow motion glides and speeds never judder.
- **Listens to the song:** beats, bars, 4-bar phrases, sections, chord changes, loudness, and every sung syllable / lyric line (Whisper word timings + the voice band).
- **Cuts to the music:** bar by bar with editor patterns (hold, 1, 2+2, 3+1, 2+1+1), faster where the song is busier or wordier, a new clip on every phrase start, cuts one frame before the beat.
- **Moves with it:** one steady speed in minimal style; ramps into strong cuts and slow landings in the livelier styles.
- **Transitions that follow the camera:** a pan carries on as a whip, a walk forward as a zoom-through, a new section over still pictures as a dissolve - on phrase starts, used sparingly.
- **Copies a reference:** its cuts or its rhythm, its song, its colour (unless `natural`), its on-screen text (read with OCR): a lyric reference becomes kinetic lyric words on the singing, in its learned size, case and placement; end cards and watermarks are ignored.
- **Places words like a designer:** never over a face or the shot's main object, at most 30 % behind a person (text-behind effect, people only), on the calmest part of the frame.
- **Finishes:** typography (DM Serif Display / Poppins titles and captions, Bebas Neue lyric words), fade to black at the end, loudness to -14 LUFS.

## Words the brief understands

| What | Words |
|---|---|
| Style | vlog, day in my life, clean, minimal / sophisticated / elegant, hype, velocity, speed ramp, photos, photo dump, phonk, car, night drive, sports, football, travel, cinematic, love, couple, glitch, gaming, lyrics / lyric video, reveal, before after, glow up, 3d |
| Look | warm, golden, cool, teal, orange, vintage, film, retro, contrast, punchy, vibrant, moody, pastel, night - or `natural` / `normal lighting` / `no grade` for the footage's own colour |
| Length, text | `20 seconds`, `title: ...`, `subtitle: ...` (stack with `/`: `title: A day at / the office`), `captions` / `no captions`, `no lyrics` |
| Order | `in order` (story order, `input/captions.txt`), `best moments` |
| Music | `same song` (the reference's soundtrack, from its start), `no music` |
| Reference | `copy the reference` / `ignore the reference`, `exact cuts` (the reference's own cut times), `learn from <style folder>`, `letterbox` |
| Rhythm | `faster` / `quick cuts`, `slower` / `calmer` |
| Transitions | `smooth transitions`, `trendy capcut transitions`, `hard cuts only`, `minimal` (default for vlogs) |
| Speed | `real speed` / `no slow mo` |
| Framing | `full screen` / `crop`, `framed` / `blur fill` |
| Clean-up | `no stabilization`, `no colour match` |

## Good to know

- 5-15 reels of ONE style per learning folder is plenty; mixing calm and hype averages into neither.
- Text in a reference is read (fonts and exact words are not copied), the creator's own lyric spelling corrects misheard lyrics.
- A song from a reference or your music folder is your responsibility; when posting, pick the same sound in Instagram's / TikTok's library and start it where `.sound.txt` says - the cuts stay on its beats.
- Rendering takes ~30 s per 15 s of video, ~2-3 min when words go behind people (person cut-outs).
