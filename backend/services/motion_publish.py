"""Edited sessions -> YouTube: the `auto` path that uses the motion/ editor.

    recording -> motion.main session (N template Shorts per match + long-form)
              -> publish.json queue (titles/descriptions fixed once, from detected facts)
              -> uploads, long-form first, then Shorts round-robin across matches
              -> archive + optional cleanup once EVERY video of the session is up

**Why a queue.** One session is ~10 videos, but ``videos.insert`` costs ~1,600 quota
units against a 10,000/day project allowance, so about 6 fit in a day. Uploads
stop cleanly at ``max_uploads`` or at YouTube's quota/upload-limit error and the
rest stay ``pending`` in ``edited/sessions/<name>/publish.json``; the next run
uploads them first. Nothing is lost and nothing is uploaded twice.

**Why a subprocess.** motion/ and backend/ do not import each other (same rule as
the analyzer). The editor reports progress as ``@@progress <0..1> <message>``
lines on stdout, which this module turns into the run's overall percentage.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.config import Settings

logger = logging.getLogger(__name__)

PUBLISH_FILE = "publish.json"
SCHEDULE_FILE = "publish_schedule.json"
_QUOTA_MARKERS = ("quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded", "exceeded your quota")
_MAX_ATTEMPTS = 3

ProgressFn = Callable[[float, str], None]


class EditorError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# 1. Make the videos (motion editor, subprocess)
# --------------------------------------------------------------------------- #

def run_editor(settings: Settings, recording: Path, *, profile: str | None, per_game: int,
               on_progress: ProgressFn, log: Callable[[str], None]) -> Path:
    """Run ``motion.main session`` and return the session folder (holds session.json)."""
    cmd = [sys.executable, "-u", "-m", "motion.main", "session", str(recording),
           "--shorts-per-game", str(per_game)]
    if profile:
        cmd += ["--profile", profile]
    env = {**os.environ, "MOTION_PROGRESS": "machine", "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, cwd=str(settings.project_root), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
    tail: list[str] = []
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.rstrip("\n")
        if line.startswith("@@progress "):
            _, frac, *msg = line.split(" ", 2)
            try:
                on_progress(float(frac), msg[0] if msg else "")
            except ValueError:
                pass
            continue
        if line.strip():
            tail = (tail + [line])[-40:]
            log(line)
    code = proc.wait()
    if code != 0:
        raise EditorError(f"video editor exited {code}:\n" + "\n".join(tail[-15:]))
    sdir = settings.edited_dir / "sessions" / recording.stem
    if not (sdir / "session.json").is_file():
        raise EditorError(f"editor finished but wrote no {sdir / 'session.json'}")
    return sdir


# --------------------------------------------------------------------------- #
# 2. Upload queue
# --------------------------------------------------------------------------- #

def _read_chapters(path: Path) -> list[tuple[float, str]]:
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            stamp, _, name = line.strip().partition(" ")
            if ":" in stamp and name:
                m, _, s = stamp.partition(":")
                out.append((int(m) * 60 + int(s), name))
    return out


def build_queue(sdir: Path, recording: Path) -> dict[str, Any]:
    """Create (or extend) the session's publish.json. Metadata is written ONCE, so a
    video keeps its title even if its upload happens days later."""
    from backend.services.publish_metadata import (
        edited_longform_metadata,
        edited_short_metadata,
        load_analysis,
    )

    qpath = sdir / PUBLISH_FILE
    queue = json.loads(qpath.read_text(encoding="utf-8")) if qpath.is_file() else {
        "session": sdir.name, "recording": str(recording), "created_at": _now(), "items": []}
    queue["recording"] = str(recording)
    have = {it["video"] for it in queue["items"]}
    man = json.loads((sdir / "session.json").read_text(encoding="utf-8"))
    analyses = [load_analysis(m.get("analysis")) for m in man.get("matches", [])]
    titles = {it["title"] for it in queue["items"]}

    new: list[dict[str, Any]] = []
    lf = man.get("longform") or {}
    lf_video = lf.get("output")
    if lf.get("status") == "done" and lf_video and Path(lf_video).is_file() and lf_video not in have:
        chapters = Path(lf.get("chapters_file") or Path(lf_video).with_suffix(".chapters.txt"))
        meta = edited_longform_metadata(analyses, _read_chapters(chapters),
                                        float(lf.get("duration") or 0))
        new.append(_item("long", lf_video, meta, game=None, fmt="longform", template=lf.get("template")))
        titles.add(meta.title)

    shorts = [s for s in man.get("shorts", []) if s.get("status") == "done" and Path(s["output"]).is_file()]
    # round-robin across matches: every match gets a Short out before any gets a second
    by_game: dict[int, list[dict]] = {}
    for s in shorts:
        by_game.setdefault(int(s["game"]), []).append(s)
    ordered = []
    for k in range(max((len(v) for v in by_game.values()), default=0)):
        for g in sorted(by_game):
            if k < len(by_game[g]):
                ordered.append(by_game[g][k])
    for j, s in enumerate(ordered):
        if s["output"] in have:
            continue
        analysis = analyses[s["game"] - 1] if s["game"] - 1 < len(analyses) else {}
        meta = edited_short_metadata(analysis, fmt=s.get("format", ""), index=j * 3 + s["game"], avoid=titles)
        titles.add(meta.title)
        new.append(_item("short", s["output"], meta, game=s["game"], fmt=s.get("format"),
                         template=s.get("template")))
    # long-form first, then shorts in round-robin order (append keeps earlier order)
    queue["items"] += sorted(new, key=lambda it: it["kind"] != "long")
    save_queue(sdir, queue)
    return queue


def _item(kind: str, video: str, meta, *, game, fmt, template) -> dict[str, Any]:
    return {"kind": kind, "game": game, "format": fmt, "template": template, "video": video,
            "title": meta.title, "description": meta.description, "tags": meta.tags,
            "status": "pending", "attempts": 0, "error": None, "url": None, "video_id": None,
            "privacy": None, "publish_at": None, "uploaded_at": None}


def save_queue(sdir: Path, queue: dict[str, Any]) -> None:
    tmp = sdir / (PUBLISH_FILE + ".tmp")
    tmp.write_text(json.dumps(queue, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(sdir / PUBLISH_FILE)


def open_queues(settings: Settings) -> list[Path]:
    """Session folders that still have videos waiting to upload, oldest first."""
    root = settings.edited_dir / "sessions"
    out = []
    for q in sorted(root.glob(f"*/{PUBLISH_FILE}"), key=lambda p: p.stat().st_mtime) if root.is_dir() else []:
        data = json.loads(q.read_text(encoding="utf-8"))
        if any(it["status"] == "pending" for it in data["items"]):
            out.append(q.parent)
    return out


def queue_complete(sdir: Path) -> bool:
    q = sdir / PUBLISH_FILE
    if not q.is_file():
        return False
    items = json.loads(q.read_text(encoding="utf-8"))["items"]
    return bool(items) and all(it["status"] == "uploaded" for it in items)


@dataclass
class UploadSummary:
    uploaded: list[dict]
    failed: list[dict]
    remaining: int
    stopped_for_quota: bool


def upload_pending(settings: Settings, sessions: list[Path], *, privacy: str | None, schedule: bool,
                   max_uploads: int, on_progress: ProgressFn, log: Callable[[str], None]) -> UploadSummary:
    """Upload pending videos across sessions (oldest first) until done, the per-run cap,
    or YouTube's daily quota. Progress is by bytes."""
    from backend.services.publish_metadata import IST, find_thumbnail, parse_slots, slot_after
    from backend.services.uploader import UploadAuthError, UploadError, UploadRequestError, YouTubeUploader

    uploader = YouTubeUploader(settings)
    if not uploader.credentials_present():
        raise UploadAuthError("no YouTube credentials: put your OAuth desktop client JSON at "
                              f"{settings.youtube_client_secret_file}")

    work: list[tuple[Path, dict, dict]] = []
    for sdir in sessions:
        queue = json.loads((sdir / PUBLISH_FILE).read_text(encoding="utf-8"))
        work += [(sdir, queue, it) for it in queue["items"] if it["status"] == "pending"]
    batch = work[:max_uploads]
    sizes = [Path(it["video"]).stat().st_size if Path(it["video"]).is_file() else 1 for _, _, it in batch]
    total = float(sum(sizes)) or 1.0
    done_bytes = 0.0

    sched_path = settings.edited_dir / SCHEDULE_FILE
    sched = json.loads(sched_path.read_text(encoding="utf-8")) if sched_path.is_file() else {}

    uploaded, failed, stopped = [], [], False
    for n, ((sdir, queue, it), size) in enumerate(zip(batch, sizes), 1):
        label = f"uploading {n}/{len(batch)}: {it['kind']}" + (f" (game {it['game']})" if it["game"] else "")
        on_progress(done_bytes / total, label)
        publish_at = None
        if schedule:
            kind = "long" if it["kind"] == "long" else "short"
            slots = parse_slots(settings.publish_long_at if kind == "long" else settings.publish_shorts_at)
            last = datetime.fromisoformat(sched[kind]) if sched.get(kind) else datetime.now(IST)
            publish_at = slot_after(slots, last)
        try:
            request = uploader.prepare_video(Path(it["video"]), title=it["title"], description=it["description"],
                                             tags=it["tags"], thumbnail=find_thumbnail(Path(it["video"])),
                                             privacy=privacy, publish_at=publish_at)
            result = uploader.upload_request(
                request, on_progress=lambda f, b=done_bytes, s=size: on_progress((b + f * s) / total, label))
            uploader.save(result, destination=sdir / f"{Path(it['video']).stem}.upload_result.json")
        except UploadAuthError:
            raise
        except (UploadRequestError, UploadError) as exc:
            msg = str(exc)
            if any(m in msg for m in _QUOTA_MARKERS):
                log("YouTube's daily upload quota is used up: the rest stay queued for the next run.")
                stopped = True
                break
            it["attempts"] += 1
            it["error"] = msg[:500]
            if it["attempts"] >= _MAX_ATTEMPTS:
                it["status"] = "failed"
            failed.append(it)
            log(f"upload failed ({it['attempts']}/{_MAX_ATTEMPTS}): {it['title']}: {msg[:200]}")
        else:
            it.update(status="uploaded", url=result.url, video_id=result.video_id, privacy=result.privacy,
                      uploaded_at=_now(), error=None,
                      publish_at=publish_at.isoformat() if publish_at else None)
            uploaded.append(it)
            if publish_at:
                sched["long" if it["kind"] == "long" else "short"] = publish_at.isoformat()
                sched_path.write_text(json.dumps(sched, indent=2), encoding="utf-8")
            log(f"uploaded {it['kind']:5} {result.url}  {it['title']}"
                + (f"  (goes public {publish_at.strftime('%d %b %H:%M')} IST)" if publish_at else ""))
        finally:
            save_queue(sdir, queue)
        done_bytes += size
    on_progress(1.0, "uploads finished")
    remaining = sum(1 for sdir in sessions
                    for it in json.loads((sdir / PUBLISH_FILE).read_text(encoding="utf-8"))["items"]
                    if it["status"] == "pending")
    return UploadSummary(uploaded, failed, remaining, stopped)


# --------------------------------------------------------------------------- #
# 3. Cleanup (only once a session is completely on YouTube)
# --------------------------------------------------------------------------- #

def cleanup_session(settings: Settings, sdir: Path, *, raw: bool) -> tuple[int, int]:
    """Delete a fully uploaded session's media; keep every JSON record."""
    if not queue_complete(sdir):
        raise EditorError(f"{sdir.name}: not every video is uploaded yet - keeping the footage")
    queue = json.loads((sdir / PUBLISH_FILE).read_text(encoding="utf-8"))
    targets = [p for p in sdir.rglob("*.mp4")]
    for clip in (sdir / "matches").glob("*.mp4"):
        targets.append(settings.project_root / "analyzer" / "cache" / "frames" / "v1" / clip.stem)
    if raw and queue.get("recording"):
        targets.append(Path(queue["recording"]))
    count = freed = 0
    for t in targets:
        try:
            if t.is_dir():
                size = sum(f.stat().st_size for f in t.rglob("*") if f.is_file())
                shutil.rmtree(t)
            elif t.is_file():
                size = t.stat().st_size
                t.unlink()
            else:
                continue
        except OSError as exc:
            logger.warning("Could not delete %s: %s", t, exc)
            continue
        count += 1
        freed += size
    queue["cleaned_at"] = _now()
    save_queue(sdir, queue)
    return count, freed


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Overall progress line (terminal: live; log file: one line per percent)
# --------------------------------------------------------------------------- #

class RunProgress:
    """Weighted phases -> one overall percentage for the whole `auto` run."""

    def __init__(self, phases: dict[str, float], stream=None) -> None:
        self.out = stream or sys.stdout
        self.tty = self.out.isatty()
        self.w = phases
        self.f = {k: 0.0 for k in phases}
        self.msg = ""
        self.t0 = time.time()
        self.shown = 0.0
        self.last = (-1, "")

    def update(self, phase: str, frac: float, msg: str = "") -> None:
        if phase in self.f:
            self.f[phase] = max(self.f[phase], min(1.0, frac))
        self.msg = msg or self.msg
        total = sum(self.w.values()) or 1.0
        self.shown = max(self.shown, sum(self.w[k] * self.f[k] for k in self.w) / total)
        self._draw()

    def note(self, text: str) -> None:
        if self.tty:
            self.out.write("\r" + " " * 110 + "\r")
        self.out.write(text + "\n")
        self.out.flush()
        self._draw(force=True)

    def _draw(self, force: bool = False) -> None:
        frac = self.shown
        el = time.time() - self.t0
        eta = f", ~{_dur(el / frac - el)} left" if 0.03 < frac < 1 else ""
        bar = "#" * int(round(frac * 24))
        line = f"[{bar:-<24}] {frac * 100:5.1f}%  {self.msg}  | {_dur(el)} elapsed{eta}"
        if self.tty:
            self.out.write("\r" + line[:110].ljust(110))
            self.out.flush()
        elif force or (int(frac * 100), self.msg) != self.last:
            self.last = (int(frac * 100), self.msg)
            self.out.write(line + "\n")
            self.out.flush()

    def done(self) -> None:
        if self.tty:
            self.out.write("\n")
            self.out.flush()


def _dur(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m // 60}h{m % 60:02d}m" if m >= 60 else f"{m}m"
