# youtube_dataset -- Clash Royale title intelligence

A large local dataset of Clash Royale YouTube videos, and an **offline** lab
that turns it into title intelligence: which lengths, words, formats and
formulas the videos people actually watch are using.

Built because the publisher's titles were guesses. `backend/recipes/title_templates.json`
is a hand-written list; nothing in it is measured. This subsystem produces the
measurements.

## The offline rule

The whole point is **not to be online**. Collection is a thing you do; analysis
is a thing that runs.

| Command | Network | When it runs |
| --- | --- | --- |
| `collect.py` | yes | only when you type it |
| `update.py` | yes | only when you type it |
| `analyze.py` | **blocked** | any time, offline |
| `export.py` | **blocked** | any time, offline |

"Blocked" is literal, not a promise. `analyze.py` and `export.py` call
`youtube_dataset.offline.enforce_offline()` before importing anything else,
which replaces `socket.socket` for the whole process. Any accidental HTTP call
raises `OfflineViolation` instead of quietly going out to the internet.

Nothing here is scheduled, polled or triggered by the automated pipeline. The
daily publish job (`scripts/daily_publish.bat`) does not touch this subsystem
at all. If you want to be certain, set `YTD_OFFLINE_ONLY=true` in `.env`: then
even `collect` and `update` refuse to run until you unset it.

This subsystem is isolated the same way `analyzer/` and `asset_manager/` are:
it never imports `backend`, and `backend` never imports it. The only handoff is
a file.

## Setup

Dependencies are already in `requirements.txt`:

```
pip install -r requirements.txt
```

(`SQLAlchemy`, `pandas`, `scikit-learn`, `openpyxl`, `pyarrow`, `nltk`, `tqdm`,
plus `google-api-python-client` which the uploader already needed.)

### Getting a YouTube Data API key

1. Open <https://console.cloud.google.com/> and create a project.
2. **APIs and Services -> Library -> YouTube Data API v3 -> Enable.**
3. **APIs and Services -> Credentials -> Create credentials -> API key.**
4. Restrict the key (recommended): *API restrictions -> YouTube Data API v3*.
5. Put it in the repo's `.env`:

```
YOUTUBE_API_KEY=AIza...
```

An API key is enough. This subsystem only reads public data, so no OAuth
consent screen and no token file are involved -- unlike the uploader.

### Read this before your first run: the quota is shared

The API quota is **10,000 units per day per Google Cloud project**, and it
resets at midnight US/Pacific. This repo's daily upload job spends about
**1,600 units per video** (`videos.insert`), so four uploads a day is ~6,400
units of that same allowance.

If you put the collector key in the **same** Cloud project as the uploader, a
collection run can eat the day's publishing budget and your uploads will fail
with `quotaExceeded`.

Two options:

* **Recommended:** create a *second* Cloud project for the collector, enable
  the API there, use that key, and set `YTD_DAILY_QUOTA=9500`.
* **Otherwise:** leave `YTD_DAILY_QUOTA` at its default of `3000`, which is
  deliberately below the 3,600 units left over after four uploads.

The collector tracks every unit it spends in a per-day ledger inside the
database, refuses to start a call it cannot pay for, and stops cleanly when the
budget is gone.

## Quick start

```
python youtube_dataset/collect.py            # collect (online, manual)
python youtube_dataset/analyze.py            # analyse (offline)
python youtube_dataset/export.py             # export files (offline)
python youtube_dataset/update.py             # refresh later (online, manual)
```

Each also works as a module: `python -m youtube_dataset.collect`.

Check what you have without spending anything:

```
python youtube_dataset/collect.py --status
```

## How collection reaches 20,000+ videos

The single most important fact about this API:

| Endpoint | Cost | Videos per call |
| --- | --- | --- |
| `search.list` | **100 units** | 50 |
| `playlistItems.list` | 1 unit | 50 |
| `videos.list` | 1 unit | 50 |

Search is a hundred times more expensive for the same number of videos, and it
caps out at roughly 500 results per query no matter how you paginate. So search
is used as a **discovery instrument**, not a collection instrument:

1. **seeds** -- resolve the curated channel names (`collector/seed_channels.py`)
   to channel ids.
2. **queries** -- materialise the work list: 559 search terms (the curated list,
   plus terms generated from the card art in `assets/cards` and
   `assets/Evolutions`, plus archetype and meta combinations) crossed with
   90-day published-at windows back to 2016. Date slicing is what gets past the
   ~500-result ceiling.
3. **search** -- spend the search share of the budget (30% by default) on the
   highest-priority slices, recording every video and, more importantly, every
   *channel* it sees.
4. **channels** -- any channel seen 3+ times gets its entire uploads playlist
   crawled at 1 unit per 50 videos. This is where the volume comes from.
5. **hydrate** -- fill in duration, statistics, tags and topics for everything
   discovered, 50 ids per unit.

At 1 unit per 50 videos, a 9,500-unit day can in principle pull hundreds of
thousands of video records. In practice the ceiling is how many Clash Royale
channels exist and how many uploads they have.

### Resuming

Interrupt it whenever you like -- Ctrl-C, a reboot, a dead connection. Every
cursor is committed as work completes:

* each search slice keeps its `next_page_token` and an `exhausted` flag,
* each channel keeps its playlist page token and `crawl_state`,
* ids awaiting hydration stay flagged until a run fills them in,
* the quota ledger is per day, so a resumed run knows what is left.

Running out of quota is a normal ending, not an error. The command reports
`stopped on the quota budget` and exits 0. Just run it again the next day.

### Useful options

```
# only the curated seed queries, no generated combinations
python youtube_dataset/collect.py --no-generated

# crawl channels only (cheapest path to bulk)
python youtube_dataset/collect.py --phases seeds,channels,hydrate

# hard limits for a cautious first run
python youtube_dataset/collect.py --budget 500 --max-search-pages 2 --max-channels 1

# thumbnails too (no quota cost -- images come from i.ytimg.com, not the API)
python youtube_dataset/collect.py --thumbnails --thumbnail-limit 500
```

### Keeping it fresh

```
python youtube_dataset/update.py
```

Picks up uploads published since each channel was last crawled (the uploads
playlist is newest-first, so this is usually one 1-unit call per channel), then
refreshes view/like/comment counts on rows older than `YTD_REFRESH_AFTER_DAYS`
(14). Statistics really do drift -- a video keeps accruing views for months --
so an occasional refresh is what keeps "median views" meaningful.

## What gets collected

Per video: `video_id`, title, description, tags, channel, channel id, published
date, duration (ISO and seconds), views, likes, comments, thumbnail URLs,
category, language, audio language, topic categories, URL, definition,
dimension, caption flag, licensed flag, whether it is a Short, which rule said
so, whether it is on topic, how it was discovered, and which search query found
it.

**Shorts detection** (`collector/shorts.py`) uses three independent signals:
duration at or under `YTD_SHORTS_MAX_SECONDS` (default 60), a `#shorts` hashtag
in title/description/tags, or a `youtube.com/shorts/` URL. A known duration
above the ceiling wins over a hashtag, so a long video that merely mentions
`#shorts` in its description is not misfiled. The rule that fired is stored in
`short_signal`.

Note the default of 60 seconds is the *historical* Shorts limit; YouTube now
allows 180. 60 is kept so the series stays comparable over time -- set
`YTD_SHORTS_MAX_SECONDS=180` for the modern definition.

## Database

SQLite (WAL mode), at `youtube_dataset/data/youtube_dataset.db`.

| Table | Holds |
| --- | --- |
| `videos` | the dataset itself, one row per video |
| `channels` | channel metadata plus its crawl cursor |
| `search_queries` | one row per (query, time window) with its resume token |
| `api_progress` | generic cursors, seed-channel resolutions |
| `quota_usage` | units spent per Pacific quota day |
| `thumbnails` | downloaded image metadata (+ reserved CV columns) |

Every write goes through `database/repository.py`, which is also where the
de-duplication rule lives: a thin `search.list` sighting of a video we already
have may only fill blanks -- it can never overwrite a full record's description
or reset it to un-hydrated.

## Analysis

```
python youtube_dataset/analyze.py
```

Writes three files to `youtube_dataset/exports/`:

* **`analysis_report.md`** -- the human read. Dataset shape, Shorts vs
  long-form, title length curve, top channels, top titles, category
  performance, formulas, mined openings, word frequency, style signals, upload
  trends, and TF-IDF clusters.
* **`analytics.json`** -- every computed statistic, machine-readable.
* **`title_intelligence.json`** -- the compact, actionable artifact (below).

What it computes: top 100 by views, top channels, average title length, word /
bigram / trigram frequency, emoji / punctuation / ALL-CAPS frequency, the
title categories (question, number, deck, evolution, funny, challenge, guide,
reaction, live, win-rate, ...), repeated title templates, upload frequency by
weekday / month / year / hour, average views bucketed by title length, emoji
count and caps count, TF-IDF keywords, KMeans clusters, and cosine similarity
search.

```
python youtube_dataset/analyze.py --similar "best hog rider deck"
python youtube_dataset/analyze.py --no-nlp          # skip TF-IDF/clustering
python youtube_dataset/analyze.py --min-support 50  # demand more evidence
```

### How to read the numbers

`view_index` is the median views of titles matching a pattern divided by the
dataset median. **It is a correlation over a self-selected sample, not proof of
cause.** Large channels have both distinctive title habits and large audiences;
copying the habit does not import the audience. Every row carries its support
count (`titles`) -- anything below `min_support` is decoration, not evidence.

NLTK is a listed dependency but the analysis does not require its corpora: the
downloader is a network call, which the offline guard blocks by design, so a
bundled stopword list (English + domain terms like "clash", "royale") is used
instead.

## Exports

```
python youtube_dataset/export.py
```

Writes `videos.csv`, `videos.parquet`, `videos.xlsx`, `channels.csv`,
`titles_only.txt`, `short_titles.txt`, `long_titles.txt`, and `thumbnails.csv`
when images exist.

Use **parquet** for real work: it keeps types, compresses well and loads far
faster. The xlsx export drops the description column, truncates long cells to
Excel's 32,767-character limit, and refuses politely above Excel's
1,048,576-row limit rather than writing a broken file.

## Thumbnails

`--thumbnails` downloads images to `youtube_dataset/thumbnails/<xx>/<id>.jpg`,
sharded by the first two characters of the video id so a hundred thousand files
do not land in one directory. Costs no API quota. The database records path,
source URL, dimensions, byte size and a SHA-256 hash; the `thumbnails` table
also reserves columns (`dominant_colors`, `face_count`, `text_area_ratio`,
`brightness`, `cv_analysis`) for a future computer-vision pass. Nothing writes
those yet -- they are the seam, honestly labelled.

## Using this in the publisher

`title_intelligence.json` is a file, not an import. The publisher is untouched
by this subsystem, on purpose.

When you do wire it in, the artifact is shaped for it:

* `length.overall.best_bucket` -- the length band that actually performs,
* `keywords.lift` / `keywords.drag` -- words to prefer and to avoid,
* `formulas[]` -- curated and mined patterns with support and view index,
* `style.emoji` / `style.all_caps` -- whether the decoration helps here,
* `categories[]` -- how each title genre performs.

Every formula and keyword carries **`requires_claim`**: true when its wording
asserts something this pipeline cannot verify -- a win, a rank, a win rate, a
"#1 in the meta". That flag exists because the publisher's standing rule is
that nothing may claim an outcome (match-winner detection is still deferred in
the analyzer, so `analysis.winner` is always null). A data-driven title
generator must keep obeying that rule; `requires_claim` is what lets it use the
rest of the intelligence without breaking it.

## Configuration

All optional, all in the repo's `.env`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `YOUTUBE_API_KEY` | (none) | Data API v3 key. Required to collect. |
| `YTD_OFFLINE_ONLY` | `false` | `true` disables collect and update entirely. |
| `YTD_DAILY_QUOTA` | `3000` | Units a day this subsystem may spend. |
| `YTD_SEARCH_BUDGET_SHARE` | `0.30` | Fraction of the budget search may use. |
| `YTD_SEARCH_WINDOW_DAYS` | `90` | Width of each published-at slice. |
| `YTD_SEARCH_START_YEAR` | `2016` | How far back to slice. |
| `YTD_CHANNEL_DISCOVERY_THRESHOLD` | `3` | Hits before a channel is crawled. |
| `YTD_MAX_VIDEOS_PER_CHANNEL` | `0` | Per-channel cap (0 = no cap). |
| `YTD_SHORTS_MAX_SECONDS` | `60` | Duration ceiling for "Short". |
| `YTD_REFRESH_AFTER_DAYS` | `14` | Staleness window for stat refresh. |
| `YTD_THUMBNAIL_MAX` | `2000` | Default download cap per run. |
| `YTD_KMEANS_CLUSTERS` | `12` | Title clusters. |
| `YTD_MIN_TEMPLATE_SUPPORT` | `5` | Minimum titles behind a mined template. |
| `YTD_DATA_DIR` / `YTD_EXPORTS_DIR` / `YTD_THUMBNAILS_DIR` / `YTD_LOGS_DIR` | under `youtube_dataset/` | Output locations. |

## Extending it

* **More search terms:** `collector/queries.py`. `SEED_QUERIES` is the curated
  list; the generated tiers are built from the card art plus archetype and meta
  word lists, so adding a card PNG to `assets/` adds queries for free.
* **More seed channels:** `collector/seed_channels.py`. Give a name and, if you
  know it, an `@handle`. Both routes are gated on title similarity -- a
  candidate that does not look like the name is recorded as unresolved rather
  than crawled, because one wrong channel's entire back catalogue would poison
  the dataset far more than a missing one. Check the log for
  `seed channel ... unresolved` and add the handle.
* **More title formulas:** `CURATED_FORMULAS` in `analysis/formulas.py`.
* **More categories:** `CATEGORY_PATTERNS` in `analysis/stats.py`.
* **Thumbnail CV:** the `thumbnails` table already has the columns; add a pass
  that fills them and a section to the report.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | finished (including a clean stop on the quota budget) |
| 2 | configuration problem, or no usable dataset yet |
| 3 | `YTD_OFFLINE_ONLY` is set and you asked to go online |
| 4 | an API failure that retrying did not fix |
| 5 | offline analysis attempted a network call (should never happen) |

## Troubleshooting

**`quotaExceeded` immediately.** Something else already spent the project's
10,000 units today -- most likely the uploader. Check
`python youtube_dataset/collect.py --status`, which prints the last five quota
days. Use a separate Cloud project.

**Search finds nothing new.** Slices get marked `exhausted` once the API stops
handing back page tokens. `--status` shows how many are done. When they are all
exhausted, widen the net: lower `YTD_SEARCH_WINDOW_DAYS`, or lower
`YTD_CHANNEL_DISCOVERY_THRESHOLD` so more discovered channels get crawled.

**A seed channel is unresolved.** Its name did not match any candidate closely
enough. Find the channel's `@handle` on YouTube and add it to `SEED_CHANNELS`.

**Analysis says the dataset is empty.** Rows exist but are not hydrated yet.
Run `python youtube_dataset/collect.py --phases hydrate` -- it is 1 unit per 50
videos.

**A title crashed the console.** It should not: everything that echoes
dataset-derived text goes through `youtube_dataset/console.py`, which drops
unsupported characters rather than dying on a cp1252 terminal. Log files are
UTF-8 and keep the original.
