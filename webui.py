#!/usr/bin/env python3
"""
webui.py - local web interface for story_engine.py and video_stage.py (standard library only).

    python webui.py                # then open http://127.0.0.1:8000
    python webui.py --port 9000

Put it in the same folder as story_engine.py. It uses the same stories.db,
out/ and samples/ folders as the command line tool, so both can be used together.

It listens on 127.0.0.1 only, with no login. Do not expose it to the internet.
"""

import argparse
import contextlib
import io
import itertools
import json
import math
import time
from datetime import datetime
from collections import Counter
import log_events
import model_audit
import os
import re
import shutil
import threading
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import admin
import app_config
import naming
import publisher
import readiness
import story_engine as se
import video_stage as vs
import video_appearance
import video_preview
from live_output import LiveOutput

# ----------------------------------------------------------------- job state
class LogBuf(io.TextIOBase):
    """Captured job output: raw lines, parsed activity events, and an optional per-job log file.

    `generation` changes on every reset, so a page that polls with `snapshot()` can ask only for what is new
    and knows to start over when a new job (or a restarted server) has replaced the log."""

    def __init__(self):
        self.lines, self._partial, self.lock = [], "", threading.Lock()
        self.events, self.counts, self.sequence = [], Counter(), 0
        self.generation, self.total_lines, self.file = int(time.time() * 1000), 0, None

    def write(self, text):
        with self.lock:
            if self.file is not None:
                try:
                    self.file.write(text)
                except (OSError, ValueError):  # disk full or closed: keep the in-memory log going
                    self.file = None
            self._partial += text
            while "\n" in self._partial:
                line, self._partial = self._partial.split("\n", 1)
                se.audit_event("pipeline_log", line=line)
                self.lines.append(line)
                self.total_lines += 1
                if line.strip():
                    self.sequence += 1
                    event = log_events.parse_line(line)
                    event.update(id=self.sequence, time=datetime.now().astimezone().isoformat(timespec="seconds"))
                    self.events.append(event)
                    self.counts[event["kind"]] += 1
                    if event["stage"] == "Approved":
                        self.counts["approved"] += 1
                    if event["stage"] == "Video complete":
                        self.counts["videos"] += 1
                self.lines = self.lines[-2000:]
                self.events = self.events[-2000:]
        return len(text)

    def _close_file(self):
        if self.file is not None:
            with contextlib.suppress(OSError, ValueError):
                self.file.close()
            self.file = None

    def reset(self, file=None):
        with self.lock:
            self._close_file()
            self.lines, self._partial = [], ""
            self.events, self.counts, self.sequence = [], Counter(), 0
            self.generation += 1
            self.total_lines, self.file = 0, file

    def close_file(self):
        with self.lock:
            self._close_file()

    def tail(self, n=400):
        with self.lock:
            return list(self.lines[-n:])

    def activity(self):
        with self.lock:
            return {"events": list(self.events[-400:]), "counts": dict(self.counts)}

    def snapshot(self, generation=None, after=0, seen=0, limit=400):
        """What a polling page is missing: events after id `after` and raw lines after the first `seen`.

        Everything recent (as activity() and tail() would give) when `generation` is not the current one."""
        with self.lock:
            full = generation != self.generation
            if full:
                after, seen = 0, 0
            new = min(max(0, self.total_lines - seen), limit, len(self.lines))
            return {"generation": self.generation, "full": full, "line_total": self.total_lines,
                    "events": [e for e in self.events[-limit:] if e["id"] > after],
                    "counts": dict(self.counts), "lines": self.lines[-new:] if new else []}


LOG = LogBuf()
LIVE = LiveOutput()
JOB = {"running": False, "phase": "", "genre": "", "count": 0, "words": 0, "workers": 1, "made": 0, "error": "",
       "id": 0, "kind": "", "label": "", "log_file": ""}
JOB_LOCK = threading.Lock()
QUEUE = []          # job specs waiting to run, oldest first (guarded by JOB_LOCK)
QUEUE_MAX = 20
JOB_IDS = itertools.count(1)
JOB_THREAD = {"thread": None}
LOG_DIR = Path(os.environ.get("JOB_LOG_DIR", "logs"))
LOG_KEEP = 30       # newest per-job log files kept in LOG_DIR
LOG_NAME_RE = re.compile(r"^job-\d{8}-\d{6}-\d+-[a-z]+\.log$")


def job_label(spec):
    if spec["kind"] == "publish":
        return "Upload approved videos" + (" (dry run)" if spec.get("dry_run") else "")
    if spec["kind"] == "render":
        if spec.get("video_ids"):
            return "Render " + ", ".join(f"story #{i}" for i in spec["video_ids"][:3]) + f" ({spec.get('fmt', 'vertical')})"
        return f"Render missing videos ({spec.get('fmt', 'vertical')})"
    return f"{spec['count']} {spec['genre']} " + ("story" if spec["count"] == 1 else "stories") + (
        " + videos" if spec.get("render") else "")


def run_publish(spec):
    cfg = publisher.settings()
    con = publisher.open_db()
    try:
        # "[ok] ..." lines mean an approved story to the activity feed (log_events), so uploads are logged untagged.
        publisher.run_queue(con, publisher.upload_youtube, cfg, video_dir=vs.VIDEO_DIR, dry_run=bool(spec.get("dry_run")),
                            log=lambda msg: print(msg.replace("[ok] ", "", 1) if msg.startswith("[ok] ") else msg))
    finally:
        con.close()


def job_main(spec):
    """Run one job: write stories, render videos for every story that has none yet, or upload approved videos.

    When it ends, the next queued job (if any) starts."""
    previous_observer = se.LOCAL_STREAM_OBSERVER
    se.LOCAL_STREAM_OBSERVER = LIVE.update
    with contextlib.redirect_stdout(LOG), contextlib.redirect_stderr(LOG):
        print(f"--- {spec.get('label') or job_label(spec)} ---")
        try:
            se.audit_event("job_started", job_kind=spec["kind"], genre=spec.get("genre"), count=spec.get("count"),
                           words=spec.get("words"), render=spec.get("render"), format=spec.get("fmt"),
                           video_ids=spec.get("video_ids"))
            if spec["kind"] == "publish":
                JOB["phase"] = "upload"
                run_publish(spec)
            else:
                if spec.get("count"):
                    JOB["phase"] = "stories"
                    JOB["made"] = se.run(spec["genre"], spec["count"], spec["words"], db_path=se.DB_PATH,
                                         workers=spec["workers"], ask_style=spec.get("ask_style"))
                if spec.get("render") and not se.STOP.is_set():
                    JOB["phase"] = "videos"
                    print("\n--- rendering videos ---")
                    fmt = spec.get("fmt", "vertical")
                    video_ids = spec.get("video_ids")
                    split_minutes = spec.get("split_minutes") or 0
                    fit_to_short = spec.get("fit_to_short")
                    selection = ["--id", *map(str, video_ids)] if video_ids else ["--all"]
                    vs.main(selection + (["--youtube-pair"] if fmt == "youtube_pair" else ["--format", fmt])
                            + (["--split-minutes", str(split_minutes)] if split_minutes else [])
                            + (["--max-seconds", "178" if fit_to_short else "0"] if fit_to_short is not None else []))
        except SystemExit as e:  # the video stage exits with a message when footage or ffmpeg is missing
            if e.code not in (0, None):
                JOB["error"] = str(e.code)
                print(f"[error] {e.code}")
        except Exception as e:  # shown in the UI log
            JOB["error"] = str(e)
            print(f"[error] {e}")
    se.audit_event("job_finished", error=JOB["error"], stopped=se.STOP.is_set())
    se.LOCAL_STREAM_OBSERVER = previous_observer
    with JOB_LOCK:
        JOB["running"] = False
        JOB["finished"] = time.time()
        JOB["phase"] = ""
        LOG.close_file()
        if QUEUE:
            _launch(QUEUE.pop(0))
    auto_prune()


def auto_prune():
    """Apply the retention setting to rejected drafts. A failure here must never affect a job."""
    if not se.REJECT_RETENTION_DAYS:
        return
    try:
        admin.prune_rejected(se.REJECT_RETENTION_DAYS, admin.Locations(), log=lambda *_: None)
    except Exception as exc:
        se.audit_event("prune_failed", error=str(exc))


def _prune_logs():
    logs = sorted((p for p in LOG_DIR.iterdir() if LOG_NAME_RE.match(p.name) and p.is_file() and not p.is_symlink()),
                  key=lambda p: p.name, reverse=True)
    for old in logs[LOG_KEEP:]:
        with contextlib.suppress(OSError):
            old.unlink()


def _open_log(spec):
    """A new file in LOG_DIR for this job's output, or None if it cannot be written (the job still runs)."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / f"job-{datetime.now():%Y%m%d-%H%M%S}-{spec['id']}-{spec['kind']}.log"
        handle = open(path, "w", encoding="utf-8", buffering=1)
        _prune_logs()
        return handle
    except OSError:
        return None


def _launch(spec):
    """Start `spec` now. The caller holds JOB_LOCK and has checked that nothing is running."""
    handle = _open_log(spec)
    LOG.reset(handle)
    LIVE.reset()
    se.STOP.clear()
    JOB.update(started=time.time(), finished=None, stopping=False, running=True, phase="", genre=spec.get("genre", ""),
               count=spec.get("count", 0), words=spec.get("words", 0), workers=spec.get("workers", 1), made=0, error="",
               id=spec["id"], kind=spec["kind"], label=spec["label"], log_file=Path(handle.name).name if handle else "")
    thread = threading.Thread(target=job_main, args=(spec,), daemon=True)
    JOB_THREAD["thread"] = thread
    thread.start()


def enqueue(spec):
    """Start the job now, or queue it behind the running one. Returns its queue position (0 = started).

    A render or upload already waiting in the queue covers a second request for the same thing."""
    with JOB_LOCK:
        spec = {**spec, "id": next(JOB_IDS)}
        spec["label"] = job_label(spec)
        if not JOB["running"]:
            _launch(spec)
            return 0
        for position, waiting in enumerate(QUEUE, 1):
            if (spec["kind"] != "batch" and not spec.get("video_ids") and not waiting.get("video_ids")
                    and (waiting["kind"], waiting.get("fmt"), waiting.get("split_minutes")) == (spec["kind"], spec.get("fmt"), spec.get("split_minutes"))):
                return position
        if len(QUEUE) >= QUEUE_MAX:
            raise ValueError(f"The queue is full ({QUEUE_MAX} jobs). Wait for some to finish, or remove a few.")
        QUEUE.append(spec)
        return len(QUEUE)


def start_job(genre, count, words, workers, render=False, fmt="vertical", ask_style=None, split_minutes=0, video_ids=None, fit_to_short=None):
    split_minutes = float(split_minutes or 0)
    if not math.isfinite(split_minutes) or split_minutes < 0 or split_minutes > 40 or 0 < split_minutes < 0.5:
        raise ValueError("Part length must be between 0.5 and 40 minutes, or 0 to disable splitting.")
    if fmt == "youtube_pair" and split_minutes:
        raise ValueError("Choose either YouTube full video + Short or split story parts.")
    kind = "batch" if count else "render"
    return enqueue({"kind": kind, "genre": genre, "count": count, "words": words, "workers": workers,
                    "render": render, "fmt": fmt, "ask_style": ask_style, "split_minutes": split_minutes,
                    "video_ids": video_ids, "fit_to_short": fit_to_short})


def import_video_options(data):
    mode = data.get("video_mode", "single")
    if mode not in ("single", "split", "pair"):
        raise ValueError("Choose one full-length video, split parts, or a Short/full-video pair.")
    fmt = data.get("format", "vertical")
    if fmt not in vs.FORMATS:
        raise ValueError("Choose a vertical or landscape video.")
    allow_extra = data.get("allow_extra_speedup", False)
    if not isinstance(allow_extra, bool):
        raise ValueError("Additional speed-up must be true or false.")
    minutes = float(data.get("part_minutes", 2.9)) if mode == "split" else 0
    if not math.isfinite(minutes) or minutes < 0 or minutes > 40 or (mode == "split" and minutes < .5):
        raise ValueError("Part length must be between 0.5 and 40 minutes.")
    return {"fmt": "youtube_pair" if mode == "pair" else fmt,
            "split_minutes": minutes, "fit_to_short": mode == "single" and allow_extra}


def queue_view_unlocked():
    return [{"id": s["id"], "kind": s["kind"], "label": s["label"]} for s in QUEUE]


def queue_view():
    with JOB_LOCK:
        return queue_view_unlocked()


def remove_queued(job_id):
    with JOB_LOCK:
        before = len(QUEUE)
        QUEUE[:] = [s for s in QUEUE if s["id"] != job_id]
        return len(QUEUE) < before


def stop_all():
    """Stop the running job and drop everything still waiting."""
    with JOB_LOCK:
        QUEUE.clear()
    se.STOP.set()


def list_logs():
    if not LOG_DIR.is_dir():
        return []
    logs = sorted((p for p in LOG_DIR.iterdir() if LOG_NAME_RE.match(p.name) and p.is_file() and not p.is_symlink()),
                  key=lambda p: p.name, reverse=True)
    return [{"name": p.name, "bytes": p.stat().st_size} for p in logs]


def safe_log_path(name):
    if not LOG_NAME_RE.match(name or ""):
        raise ValueError("Bad log name.")
    path = LOG_DIR / name
    if path.is_symlink() or not path.is_file():
        raise ValueError("That log file no longer exists.")
    return path


# ----------------------------------------------------------------- data helpers
def db():
    return se.open_db(se.DB_PATH)


def model_mean(scores):
    v = [x for x in (scores or {}).values() if isinstance(x, (int, float)) and not isinstance(x, bool)]
    return round(sum(v) / len(v), 2) if v else None


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = sum((x - mx) ** 2 for x in xs) ** 0.5
    sy = sum((y - my) ** 2 for y in ys) ** 0.5
    if sx == 0 or sy == 0:
        return None
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy), 2)


def set_rating(sid, rating):
    if rating is not None:
        rating = float(rating)
        if not 1 <= rating <= 10:
            raise ValueError("Rating must be between 1 and 10.")
    con = db()
    con.execute("UPDATE stories SET human_rating=? WHERE id=?", (rating, sid))
    con.commit()
    con.close()


def calibration():
    """How far the automatic scores can be trusted: compare them with the user's own ratings."""
    rows = [r for r in list_stories() if r["human_rating"] is not None and r["model_mean"] is not None]
    con = db()
    rej = dict(con.execute("SELECT status, COUNT(*) FROM stories WHERE status LIKE 'rejected:%' GROUP BY status").fetchall())
    con.close()
    out = {"rated": len(rows), "rejected": {k.split(":", 1)[1]: v for k, v in rej.items()}}
    if rows:
        out["avg_human"] = round(sum(r["human_rating"] for r in rows) / len(rows), 2)
        out["avg_model"] = round(sum(r["model_mean"] for r in rows) / len(rows), 2)
        out["correlation"] = pearson([r["model_mean"] for r in rows], [r["human_rating"] for r in rows])
    return out


def video_path(sid):
    return naming.find(vs.VIDEO_DIR, sid, ".mp4")


WORDS = {}  # story id -> (body length, word count): saves re-reading every story body on each Library load


def _word_counts(con, rows):
    """rows are (id, body length). Fetches and counts only the bodies that are new or changed."""
    stale = [sid for sid, length in rows if WORDS.get(sid, (None,))[0] != length]
    for i in range(0, len(stale), 500):
        chunk = stale[i:i + 500]
        for sid, body in con.execute(f"SELECT id, body FROM stories WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            WORDS[sid] = (len(body or ""), len((body or "").split()))
    return {sid: WORDS[sid][1] for sid, _ in rows if sid in WORDS}


def list_stories(include_rejected=False):
    """Approved stories (and rejected drafts on request), newest first. One query and one scan of the video folder."""
    con = db()
    try:
        rows = con.execute("SELECT id, created, genre, title, length(body), scores, human_rating, status FROM stories "
                           "WHERE status='approved' OR (? AND status LIKE 'rejected:%') ORDER BY id DESC",
                           (include_rejected,)).fetchall()
        words = _word_counts(con, [(r[0], r[4]) for r in rows])
    finally:
        con.close()
    videos = naming.index(vs.VIDEO_DIR, ".mp4")
    out = []
    for i, created, genre, title, _, scores, rating, status in rows:
        sc = json.loads(scores or "{}")
        out.append({"id": i, "created": created, "genre": genre, "title": title, "words": words.get(i, 0),
                    "scores": sc, "model_mean": model_mean(sc), "human_rating": rating, "status": status,
                    "has_video": i in videos})
    return out


STORY_SORTS = ("id", "title", "genre", "words", "model_mean", "human_rating", "has_video", "status")


def query_stories(params):
    """One page of the Library: optional search text, genre and video filters, and a sort column."""
    rows = list_stories(include_rejected=True)
    if not params.get("show"):  # rejected drafts appear only when asked for ("all" or "rejected")
        rows = [r for r in rows if r["status"] == "approved"]
    everything = len(rows)
    counts = {"review": sum(r["status"] == "approved" and r["human_rating"] is None for r in rows),
              "render": sum(r["status"] == "approved" and not r["has_video"] for r in rows),
              "export": sum(bool(r["has_video"]) for r in rows)}
    text = str(params.get("q") or "").strip().lower()
    if text:
        rows = [r for r in rows if text in (r["title"] or "").lower() or text.lstrip("#") == str(r["id"])]
    if params.get("genre"):
        rows = [r for r in rows if r["genre"] == params["genre"]]
    show = params.get("show") or "all"
    tests = {"rejected": lambda r: r["status"].startswith("rejected:"), "approved": lambda r: r["status"] == "approved",
             "unrated": lambda r: r["status"] == "approved" and r["human_rating"] is None,
             "missing": lambda r: r["status"] == "approved" and not r["has_video"], "ready": lambda r: r["has_video"]}
    if show in tests:
        rows = [r for r in rows if tests[show](r)]
    if params.get("video") in ("yes", "no"):
        rows = [r for r in rows if r["has_video"] == (params["video"] == "yes")]
    key = params.get("sort") if params.get("sort") in STORY_SORTS else "id"
    descending = params.get("dir") != "asc"
    known = [r for r in rows if r[key] is not None]
    known.sort(key=lambda r: r[key].lower() if isinstance(r[key], str) else r[key], reverse=descending)
    rows = known + [r for r in rows if r[key] is None]  # unrated or unscored stories always go last
    per = min(200, max(10, int(params.get("per") or 50)))
    pages = max(1, math.ceil(len(rows) / per))
    page = min(pages, max(1, int(params.get("page") or 1)))
    return {"rows": rows[(page - 1) * per: page * per], "total": len(rows), "everything": everything,
            "page": page, "pages": pages, "per": per, "counts": counts, "sort": key, "dir": "desc" if descending else "asc"}


def get_story(sid):
    con = db()
    r = con.execute("SELECT id, genre, premise, twist, title, body, scores, human_rating, status FROM stories WHERE id=?", (sid,)).fetchone()
    con.close()
    if not r:
        return None
    video = video_path(sid)
    meta = None
    mp = naming.find(vs.VIDEO_DIR, sid, ".json") if video else None
    if mp:
        try:
            meta = json.loads(mp.read_text())
        except ValueError:
            pass
    return {"id": r[0], "genre": r[1], "premise": r[2], "twist": r[3], "title": r[4], "body": r[5],
            "scores": json.loads(r[6] or "{}"), "words": len(r[5].split()), "human_rating": r[7],
            "has_video": video is not None, "video_meta": meta,
            "video_file": video.name if video else None,
            "file_stem": naming.stem(r[0], r[1], r[4]), "status": r[8]}



def override_rejection(sid):
    """Approve the saved draft in place, keeping the machine's feedback as an audit trail."""
    with JOB_LOCK:
        if JOB["running"]:
            raise ValueError("Overriding a rejection is not possible while a job is running. Stop the job or wait for it to finish.")
        con = db()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT genre, title, body, premise, status, scores FROM stories WHERE id=?", (sid,)).fetchone()
            if not row:
                raise ValueError("Story not found.")
            genre, title, body, premise, status, raw_scores = row
            if not status.startswith("rejected:"):
                raise ValueError("Only rejected drafts can be overridden.")
            if not body or not body.strip():
                raise ValueError("This draft is empty. Generate another story.")
            scores = json.loads(raw_scores or "{}")
            scores["human_override"] = {"previous_status": status, "approved_at": time.time()}
            se.OUT_DIR.mkdir(parents=True, exist_ok=True)
            name = naming.stem(sid, genre, title)
            (se.OUT_DIR / f"{name}.json").write_text(json.dumps(
                {"id": sid, "genre": genre, "title": title, "body": body, "premise": premise, "scores": scores},
                indent=2), encoding="utf-8")
            (se.OUT_DIR / f"{name}.txt").write_text(body + "\n", encoding="utf-8")
            con.execute("UPDATE stories SET status='approved', scores=? WHERE id=?", (json.dumps(scores), sid))
            con.commit()
            se.audit_event("human_override", story_id=sid, previous_status=status, scores=scores)
        finally:
            con.close()


# ----------------------------------------------------------------- publishing
PUBLISH_ACTIONS = {  # action -> (new status, statuses it may change)
    "approve": ("approved", ("review", "skipped", "failed")),
    "skip": ("skipped", ("review", "failed", "approved")),
    "review": ("review", ("skipped", "failed", "approved")),
}


def publish_state(params=None):
    """The upload review queue (newly rendered videos are added first), one page at a time."""
    params = params or {}
    cfg = publisher.settings()
    con = publisher.open_db()
    try:
        publisher.sync_queue(con, cfg["require_review"], vs.VIDEO_DIR)
        rows = con.execute("SELECT u.story_id, u.status, u.attempts, u.remote_id, u.error, u.queued, u.uploaded, s.title, s.genre "
                           "FROM uploads u LEFT JOIN stories s ON s.id=u.story_id WHERE u.platform=? ORDER BY u.story_id DESC",
                           (publisher.PLATFORM,)).fetchall()
        recent = publisher.uploaded_recently(con, time.time())
    finally:
        con.close()
    counts = Counter(r[1] for r in rows)
    if params.get("status") in ("review", "approved", "uploaded", "failed", "skipped"):
        rows = [r for r in rows if r[1] == params["status"]]
    per = 50
    pages = max(1, math.ceil(len(rows) / per))
    page = min(pages, max(1, int(params.get("page") or 1)))
    videos = naming.index(vs.VIDEO_DIR, ".mp4")
    return {"rows": [{"id": sid, "status": status, "attempts": attempts, "remote_id": remote, "error": error,
                      "queued": queued, "uploaded": uploaded, "title": title or "(story deleted)", "genre": genre or "",
                      "has_video": sid in videos}
                     for sid, status, attempts, remote, error, queued, uploaded, title, genre
                     in rows[(page - 1) * per: page * per]],
            "counts": dict(counts), "total": len(rows), "page": page, "pages": pages,
            "uploaded_24h": recent, "max_per_day": cfg["max_per_day"], "require_review": cfg["require_review"],
            "privacy": cfg["youtube"]["privacy"], "max_attempts": publisher.MAX_ATTEMPTS,
            "signed_in": publisher.TOKEN_FILE.is_file(), "has_client": publisher.CLIENT_FILE.is_file()}


def publish_set(ids, action):
    if action not in PUBLISH_ACTIONS:
        raise ValueError("Unknown action.")
    status, only = PUBLISH_ACTIONS[action]
    con = publisher.open_db()
    try:
        if ids == "waiting":
            ids = [r[0] for r in con.execute("SELECT story_id FROM uploads WHERE platform=? AND status='review'",
                                             (publisher.PLATFORM,))]
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            raise ValueError("Choose which videos to change.")
        return publisher.set_status(con, ids, status, only)
    finally:
        con.close()


def delete_story(sid):
    con = db()
    con.execute("DELETE FROM stories WHERE id=?", (sid,))  # premise stays remembered
    try:
        con.execute("DELETE FROM videos WHERE story_id=?", (sid,))
    except Exception:  # no videos table yet: the video stage has never run
        pass
    con.commit()
    con.close()
    for path in naming.files_for(vs.VIDEO_DIR, sid) + naming.files_for(vs.VIDEO_DIR / "shorts", sid) + naming.files_for(vs.VIDEO_DIR / "parts", sid) + naming.files_for(se.OUT_DIR, sid):
        path.unlink(missing_ok=True)


SAMPLE_RE = re.compile(r"^([a-z]+)_(\d+)\.txt$")


def list_samples():
    result = {g: [] for g in se.GENRES}
    if se.SAMPLES_DIR.is_dir():
        for p in sorted(se.SAMPLES_DIR.iterdir(), key=lambda p: p.name):
            m = SAMPLE_RE.match(p.name.lower())
            if m and m.group(1) in result:
                text = p.read_text(encoding="utf-8", errors="ignore")
                result[m.group(1)].append({"name": p.name, "words": len(text.split()), "n": int(m.group(2))})
    for g in result:
        result[g].sort(key=lambda x: x["n"])
    return result


def safe_sample_path(name):
    if not SAMPLE_RE.match(name.lower()) or name.split("_")[0].lower() not in se.GENRES:
        raise ValueError("Bad sample name.")
    return se.SAMPLES_DIR / name


def add_sample(genre, text):
    if genre not in se.GENRES:
        raise ValueError("Unknown genre.")
    text = text.strip()
    if not text:
        raise ValueError("Sample is empty.")
    if len(text) > 200_000:
        raise ValueError("Sample is too long.")
    se.SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    nums = [s["n"] for s in list_samples()[genre]]
    name = f"{genre}_{(max(nums) + 1) if nums else 1}.txt"
    (se.SAMPLES_DIR / name).write_text(text + "\n", encoding="utf-8")
    return name


WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".js": "text/javascript; charset=utf-8", ".woff2": "font/woff2", ".svg": "image/svg+xml",
                ".txt": "text/plain; charset=utf-8", ".json": "application/json", ".ico": "image/x-icon", ".png": "image/png"}


def static_file(rel, root=None):
    """The file under web/ for a URL path like 'js/app.js', or None. Never leaves web/, never follows a symlink,
    and serves only known file types, so a request cannot read anything else on the machine."""
    root = Path(root or WEB_DIR).resolve()
    rel = unquote(rel or "").lstrip("/") or "index.html"
    if "\\" in rel or "\0" in rel or any(part in ("", ".", "..") or part.startswith(".") for part in rel.split("/")):
        return None
    path = root
    for part in rel.split("/"):  # check each step, so a symlinked folder is refused too
        path = path / part
        if path.is_symlink():
            return None
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError):
        return None
    if not resolved.is_file() or resolved.suffix.lower() not in STATIC_TYPES:
        return None
    return resolved


def run_state():
    """Just enough for the run indicator on every page: the job, the queue and the live counts."""
    with JOB_LOCK:
        job = dict(JOB)
        queue = queue_view_unlocked()
    return {"job": job, "queue": queue, "counts": dict(LOG.counts)}


def settings():
    return {
        "backend": se.BACKEND,
        "local": {"url": se.LOCAL_URL, "model": se.LOCAL_MODEL, "context": se.LOCAL_CONTEXT},
        "local_models": dict(se.LOCAL_MODELS),
        "narration": dict(vs.NARRATION),
        "video": dict(vs.APPEARANCE),
        "video_defaults": dict(video_appearance.DEFAULTS),
        "video_genres": {g: dict(v) for g, v in vs.GENRE_APPEARANCE.items()},
        "genres_list": list(se.GENRES),
        "footage_choices": [p.name for p in vs.list_files(vs.FOOTAGE_DIR, vs.VIDEO_EXT) if not p.is_symlink()],
        "local_voices": dict(vs.local_tts.VOICES),
        "kokoro_ready": probes()["kokoro_ready"],
        "pass_mean": se.PASS_MEAN,
        "reject_retention_days": se.REJECT_RETENTION_DAYS,
        "premise_sim": se.PREMISE_SIM_MAX,
        "samples_per_prompt": se.SAMPLES_PER_PROMPT,
        "workers": se.WORKERS,
        "minutes": se.DEFAULT_MINUTES,
        "ask_style": se.ASK_STYLE,
        "model": se.MODEL,
        "models": dict(se.MODELS),
        "pairwise_rounds": se.PAIRWISE_ROUNDS,
        "pairwise_min_wins": se.PAIRWISE_MIN_WINS,
        "continuity": se.CONTINUITY_CHECK,
        "engagement": se.ENGAGEMENT,
        "comment_bait": se.COMMENT_BAIT,
        "has_api_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "has_claude_cli": probes()["has_claude_cli"],
        "has_ffmpeg": probes()["has_ffmpeg"],
        "footage_files": probes()["footage_files"],
    }


PROBES = {"at": None, "value": None}
PROBE_SECONDS = 10


def probes():
    """Tool and folder checks for settings(). The status poll runs every 1.5 s, so they are cached briefly."""
    now = time.monotonic()
    if PROBES["value"] is None or now - PROBES["at"] > PROBE_SECONDS:
        PROBES.update(at=now, value={
            "kokoro_ready": vs.local_tts.ready(),
            "has_claude_cli": bool(shutil.which("claude")),
            "has_ffmpeg": bool(shutil.which("ffmpeg")),
            "footage_files": len(vs.list_files(vs.FOOTAGE_DIR, vs.VIDEO_EXT)),
        })
    return PROBES["value"]


def ensure_idle():
    # apply_settings() rebinds story_engine globals that a running pipeline reads.
    with JOB_LOCK:
        if JOB["running"]:
            raise ValueError("Settings cannot be changed while a job is running. Stop the job or wait for it to finish.")


def ensure_not_running(action):
    with JOB_LOCK:
        if JOB["running"]:
            raise ValueError(f"{action} is not possible while a job is running. Stop the job or wait for it to finish.")


def apply_settings(d):
    video = video_appearance.validate(d["video"], vs.APPEARANCE) if "video" in d else None
    genre_looks = None
    if "video_genres" in d:
        if not isinstance(d["video_genres"], dict):
            raise ValueError("Genre designs must be an object.")
        base = video or vs.APPEARANCE
        genre_looks = {}
        for genre, values in d["video_genres"].items():
            if genre not in se.GENRES:
                raise ValueError(f"Unknown genre: {genre}")
            if not isinstance(values, dict):
                raise ValueError(f"The design for {genre} must be an object.")
            full = video_appearance.validate(values, base)
            genre_looks[genre] = {k: v for k, v in full.items() if v != base[k]}  # empty = use the default design
    stage_models = None
    if "local_models" in d:
        if not isinstance(d["local_models"], dict):
            raise ValueError("Local task models must be an object.")
        stage_models = dict(se.LOCAL_MODELS)
        config = d.get("local") or {}
        for stage, value in d["local_models"].items():
            if stage not in se.LOCAL_STAGES:
                raise ValueError(f"Unknown local task: {stage}")
            if not isinstance(value, str):
                raise ValueError(f"Choose a model name for {stage}, or leave it blank.")
            value = value.strip()
            if value:
                se.local_story.validate_options(config.get("url", se.LOCAL_URL), value,
                                                int(config.get("context", se.LOCAL_CONTEXT)))
            stage_models[stage] = value
    if isinstance(d.get("local"), dict):
        config = d["local"]
        url, model, context = se.local_story.validate_options(
            config.get("url", se.LOCAL_URL), config.get("model", se.LOCAL_MODEL),
            int(config.get("context", se.LOCAL_CONTEXT)))
        se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_CONTEXT = url, model, context
    if stage_models is not None:
        se.LOCAL_MODELS.update(stage_models)
    narration = vs.narration_options(d["narration"]) if isinstance(d.get("narration"), dict) else None
    if video is not None:
        vs.APPEARANCE.update(video)
    if genre_looks is not None:
        vs.GENRE_APPEARANCE.update(genre_looks)
        for genre in [g for g, v in vs.GENRE_APPEARANCE.items() if not v]:
            del vs.GENRE_APPEARANCE[genre]
    if narration is not None:
        vs.NARRATION.update(narration)
    if d.get("backend") in ("api", "cli", "local", "hybrid"):
        se.BACKEND = d["backend"]
    if "reject_retention_days" in d:
        days = d["reject_retention_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 3650:
            raise ValueError("Keep rejected drafts for 0 (forever) to 3650 days.")
        se.REJECT_RETENTION_DAYS = days
    if "pass_mean" in d:
        se.PASS_MEAN = min(10.0, max(1.0, float(d["pass_mean"])))
    if "premise_sim" in d:
        se.PREMISE_SIM_MAX = min(0.99, max(0.3, float(d["premise_sim"])))
    if "workers" in d:
        se.WORKERS = min(8, max(1, int(d["workers"])))
    if "pairwise_rounds" in d:
        se.PAIRWISE_ROUNDS = min(5, max(0, int(d["pairwise_rounds"])))
    if "pairwise_min_wins" in d:
        se.PAIRWISE_MIN_WINS = min(max(1, se.PAIRWISE_ROUNDS), max(0, int(d["pairwise_min_wins"])))
    if isinstance(d.get("models"), dict):
        for k, v in d["models"].items():
            if k in se.MODELS and isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._:-]{3,80}", v.strip()):
                se.MODELS[k] = v.strip()
    if "continuity" in d:
        se.CONTINUITY_CHECK = bool(d["continuity"])
    if "engagement" in d:
        se.ENGAGEMENT = bool(d["engagement"])
    if "comment_bait" in d:
        se.COMMENT_BAIT = bool(d["comment_bait"])
    if "samples_per_prompt" in d:
        se.SAMPLES_PER_PROMPT = min(6, max(0, int(d["samples_per_prompt"])))


# ----------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    allowed_hosts = set()

    def log_message(self, *a):  # keep the terminal quiet
        pass

    def _host_ok(self):
        return self.headers.get("Host", "") in self.allowed_hosts  # blocks DNS-rebinding

    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj))

    def _file(self, path: Path, ctype: str):
        """Send a file with HTTP Range support, so the browser's video player can seek."""
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:  # suffix range: the last N bytes
                start = max(0, size - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):  # the player moved on to another range
            pass

    def _live_output(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        version, heartbeat, deadline = -1, 0, time.monotonic() + 120
        try:
            while time.monotonic() < deadline:
                snapshot = LIVE.wait(version, timeout=1)
                if snapshot["version"] != version:
                    message = "event: output\ndata: " + json.dumps(snapshot) + "\n\n"
                    self.wfile.write(message.encode("utf-8"))
                    self.wfile.flush()
                    version = snapshot["version"]
                    heartbeat = time.monotonic()
                    time.sleep(.15)  # Coalesce tiny model chunks without blocking generation.
                elif time.monotonic() - heartbeat >= 10:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    heartbeat = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "Bad host", "text/plain")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/legacy"):
                return self._send(200, PAGE, "text/html")
            if u.path == "/app":
                return self._send(301, "", "text/plain", {"Location": "/app/"})
            if u.path.startswith("/app/"):
                found = static_file(u.path[len("/app/"):])
                if not found:
                    return self._send(404, "Not found", "text/plain")
                data = found.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", STATIC_TYPES[found.suffix.lower()])
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                return self.wfile.write(data)
            if u.path == "/api/run":
                return self._json(run_state())
            if u.path == "/api/live":
                return self._live_output()
            if u.path == "/api/model-logs.zip":
                with tempfile.TemporaryDirectory(prefix="model-logs-export-") as folder:
                    target = Path(folder) / "model-logs.zip"
                    model_audit.export(se.OUT_DIR, target)
                    return self._file(target, "application/zip")
            if u.path == "/api/log.txt":
                if q.get("name"):  # a saved per-job log
                    path = safe_log_path(q["name"])
                    return self._send(200, path.read_bytes(), "text/plain",
                                      {"Content-Disposition": f'attachment; filename="{path.name}"'})
                return self._send(200, "\n".join(LOG.tail(2000)), "text/plain",
                                  {"Content-Disposition": 'attachment; filename="story-engine.log"'})
            if u.path == "/api/logs":
                return self._json({"logs": list_logs(), "folder": str(LOG_DIR)})
            if u.path == "/api/readiness":
                return self._json(readiness.check(se, vs))
            if u.path == "/api/local/models":
                url = q.get("url", se.LOCAL_URL)
                return self._json({"models": se.local_story.installed_models(url)})
            if u.path == "/api/status":
                # The page sends what it already has (gen, after, lines) and gets only what is new.
                gen = int(q["gen"]) if q.get("gen", "").isdigit() else None
                snap = LOG.snapshot(gen, int(q.get("after") or 0), int(q.get("lines") or 0))
                with JOB_LOCK:
                    job = dict(JOB)
                return self._json({"job": job, "queue": queue_view(), "log": snap.pop("lines"), "settings": settings(),
                                   "genres": list(se.GENRES), "wpm": se.WPM, "activity": snap,
                                   "model_activity": LIVE.snapshot(include_text=False)})
            if u.path == "/api/admin/retention":
                days = int(q.get("days") or se.REJECT_RETENTION_DAYS)
                return self._json({"days": days, **admin.prune_rejected(days, admin.Locations(), dry_run=True)})
            if u.path == "/api/admin/inventory":
                return self._json({"inventory": admin.inventory(admin.Locations()), "running": JOB["running"],
                                   "confirm": admin.CONFIRM_WORD})
            if u.path == "/api/calibration":
                return self._json(calibration())
            if u.path == "/api/stories":
                return self._json(query_stories(q))
            if u.path == "/api/publish":
                return self._json(publish_state(q))
            if u.path == "/api/story":
                s = get_story(int(q["id"]))
                return self._json(s) if s else self._json({"error": "Not found"}, 404)
            if u.path == "/api/story.txt":
                s = get_story(int(q["id"]))
                if not s:
                    return self._send(404, "Not found", "text/plain")
                return self._send(200, f"{s['title']}\n\n{s['body']}\n", "text/plain",
                                  {"Content-Disposition": f'attachment; filename="{s["file_stem"]}.txt"'})
            if u.path == "/api/video":
                sid = int(q["id"])
                p = video_path(sid)
                if p and q.get("variant") == "short":
                    p = naming.find(p.parent / "shorts", sid, ".mp4")
                elif p and q.get("part"):
                    story = get_story(sid)
                    parts = (story.get("video_meta") or {}).get("series_parts", [])
                    number = int(q["part"])
                    if not 1 <= number <= len(parts):
                        raise ValueError("Unknown story part.")
                    candidate = p.parent / parts[number - 1]["file"]
                    if candidate.is_symlink() or not candidate.resolve().is_relative_to(p.parent.resolve()):
                        raise ValueError("Invalid story part path.")
                    p = candidate if candidate.is_file() else None
                return self._file(p, "video/mp4") if p else self._send(404, "Not found", "text/plain")
            if u.path == "/api/samples":
                return self._json(list_samples())
            if u.path == "/api/sample":
                p = safe_sample_path(q["name"])
                return self._json({"name": p.name, "text": p.read_text(encoding="utf-8", errors="ignore")})
            return self._send(404, "Not found", "text/plain")
        except Exception as e:
            return self._json({"error": str(e)}, 400)

    def do_POST(self):
        if not self._host_ok() or "application/json" not in self.headers.get("Content-Type", ""):
            return self._send(403, "Forbidden", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", 0))
            d = json.loads(self.rfile.read(n) or b"{}")
            path = urlparse(self.path).path
            if path == "/api/local/check":
                config = d.get("local", {})
                url, model, _ = se.local_story.validate_options(
                    config.get("url", se.LOCAL_URL), config.get("model", se.LOCAL_MODEL),
                    int(config.get("context", se.LOCAL_CONTEXT)))
                models = se.local_story.installed_models(url)
                overrides = d.get("local_models", se.LOCAL_MODELS)
                if not isinstance(overrides, dict):
                    raise ValueError("Local task models must be an object.")
                assignments = {}
                for stage in se.LOCAL_STAGES:
                    if d.get("backend", se.BACKEND) == "hybrid" and stage in ("write", "repair"):
                        continue
                    selected = overrides.get(stage) or (overrides.get("write") if stage == "repair" else None) or model
                    se.local_story.validate_options(url, selected, se.LOCAL_CONTEXT)
                    assignments[stage] = selected
                missing = [selected for selected in dict.fromkeys(assignments.values())
                           if selected not in models and not (":" not in selected.rsplit("/", 1)[-1] and selected + ":latest" in models)]
                return self._json({"ok": True, "models": models, "installed": not missing,
                                   "assignments": assignments, "missing": missing,
                                   "message": "Ready: " + ", ".join(dict.fromkeys(assignments.values())) if not missing
                                   else "Models not installed. Run: " + "; ".join(f"ollama pull {selected}" for selected in missing)})
            if path == "/api/video/preview":
                return self._send(200, video_preview.render_preview(d), "image/png")
            if path == "/api/narration/preview":
                options = vs.narration_options(d.get("narration", {}))
                text = str(d.get("text") or "").strip()
                if not 10 <= len(text) <= 1500:
                    raise ValueError("Preview text must be between 10 and 1500 characters.")
                if JOB["running"]:
                    raise ValueError("Wait for the current job to finish before previewing a voice.")
                voice = options["local_voice" if options["backend"] == "kokoro" else "edge_voice"]
                with tempfile.TemporaryDirectory(prefix="voice_preview_") as tmp:
                    audio, _ = vs.voiced(text, Path(tmp) / "preview", options["backend"], voice, options["rate"],
                                         options["speed"], options["pitch"])
                    return self._send(200, audio.read_bytes(), "audio/wav")
            if path == "/api/start":
                genre = d.get("genre", "horror")
                if genre not in se.GENRES:
                    raise ValueError("Unknown genre.")
                count = min(50, max(1, int(d.get("count", 1))))
                words = int(d["words"]) if d.get("words") else int(float(d.get("minutes", 5)) * se.WPM)
                if d.get("format") == "youtube_pair":
                    words = 30 * se.WPM
                words = min(se.MAX_WORDS, max(60, words))
                workers = min(8, max(1, int(d.get("workers") or se.WORKERS)))
                fmt = d.get("format") if d.get("format") in (*vs.FORMATS, "youtube_pair") else "vertical"
                position = start_job(genre, count, words, workers, render=bool(d.get("render")), fmt=fmt,
                                     ask_style=d.get("ask_style") if d.get("ask_style") in se.ASK_STYLES else None,
                                     split_minutes=d.get("split_minutes", 0))
                return self._json({"ok": True, "queued": position})
            if path == "/api/story/import":
                options = import_video_options(d)
                title, body = str(d.get("title") or "").strip(), str(d.get("body") or "")
                if not title:  # allow pasting a whole file: headline on line one
                    title, body = se.parse_story_file(body)
                clean = d.get("clean", False)
                if not isinstance(clean, bool):
                    raise ValueError("Clean-up must be true or false.")
                sid, warn = se.import_story(d.get("genre", ""), title, body, clean=clean)
                con = db()
                try:
                    row = con.execute("SELECT scores FROM stories WHERE id=?", (sid,)).fetchone()
                    scores = json.loads(row[0] or "{}")
                    scores["render_options"] = options
                    con.execute("UPDATE stories SET scores=? WHERE id=?", (json.dumps(scores), sid))
                    con.commit()
                finally:
                    con.close()
                rendering = False
                if d.get("render"):
                    try:
                        if start_job("", 0, 0, 1, render=True, video_ids=[sid], **options):
                            warn.append("A job is already running, so the video will render when the queue reaches it.")
                        rendering = True
                    except ValueError as e:  # the queue is full: the story and render choices are saved
                        warn.append(f"{e} The story and render choices are saved. When the queue has room, open this story and click 'Render saved choices'.")
                return self._json({"ok": True, "id": sid, "warnings": warn, "rendering": rendering})
            if path == "/api/story/override":
                override_rejection(int(d["id"]))
                return self._json({"ok": True})
            if path == "/api/story/render":
                story = get_story(int(d["id"]))
                if not story:
                    raise ValueError("Story not found.")
                if story["status"] != "approved":
                    raise ValueError("Override the rejection before rendering this draft.")
                options = story["scores"].get("render_options") or {"fmt": "vertical"}
                return self._json({"ok": True, "queued": start_job("", 0, 0, 1, render=True, video_ids=[story["id"]], **options)})
            if path == "/api/render":
                fmt = d.get("format") if d.get("format") in (*vs.FORMATS, "youtube_pair") else "vertical"
                return self._json({"ok": True, "queued": start_job("", 0, 0, 1, render=True, fmt=fmt,
                                                                   split_minutes=d.get("split_minutes", 0))})
            if path == "/api/story/rating":
                set_rating(int(d["id"]), d.get("rating"))
                return self._json({"ok": True, "calibration": calibration()})
            if path == "/api/stop":
                stop_all()
                JOB["stopping"] = JOB.get("running", False)
                return self._json({"ok": True})
            if path == "/api/queue/remove":
                return self._json({"ok": remove_queued(int(d["id"])), "queue": queue_view()})
            if path == "/api/publish/set":
                ids = d.get("ids")
                return self._json({"ok": True, "changed": publish_set(ids if ids == "waiting" else list(ids or []), d.get("action"))})
            if path == "/api/publish/run":
                return self._json({"ok": True, "queued": enqueue({"kind": "publish", "dry_run": bool(d.get("dry_run"))})})
            if path == "/api/story/delete":
                ensure_not_running("Deleting a story")  # the job may be rendering or uploading it
                delete_story(int(d["id"]))
                return self._json({"ok": True})
            if path == "/api/sample":
                return self._json({"ok": True, "name": add_sample(d.get("genre", ""), d.get("text", ""))})
            if path == "/api/sample/delete":
                safe_sample_path(d["name"]).unlink(missing_ok=True)
                return self._json({"ok": True})
            if path == "/api/admin/prune":
                ensure_not_running("Removing old rejected drafts")
                return self._json({"ok": True, **admin.prune_rejected(d.get("days"), admin.Locations(), log=lambda *_: None)})
            if path == "/api/admin/wipe":
                ensure_not_running("Deleting data")
                chosen = d.get("categories")
                if not isinstance(chosen, list) or not all(isinstance(c, str) for c in chosen):
                    raise ValueError("Choose what to delete.")
                report = admin.wipe(chosen, admin.Locations(), d.get("confirm"), log=lambda *_: None)
                return self._json({"ok": True, "report": report, "inventory": admin.inventory(admin.Locations())})
            if path == "/api/settings":
                ensure_idle()
                apply_settings(d)
                keys = ("backend", "local", "local_models", "narration", "video", "video_genres", "pass_mean", "reject_retention_days", "premise_sim",
                        "samples_per_prompt", "workers", "models", "pairwise_rounds",
                        "pairwise_min_wins", "continuity", "engagement", "comment_bait")
                current = settings()
                to_save = {key: current[key] for key in keys}
                to_save["video_genres"] = {g: dict(vs.GENRE_APPEARANCE.get(g, {})) for g in se.GENRES}  # {} clears a saved design
                app_config.save(to_save)
                return self._json({"ok": True, "settings": settings()})
            return self._send(404, "Not found", "text/plain")
        except Exception as e:
            return self._json({"error": str(e)}, 400)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Create · Story Engine</title>
<style>
:root{--bg:#121518;--panel:#181c20;--line:#2c3137;--text:#e5e7e9;--dim:#959ea8;--acc:#aec4bd;--ok:#4cc38a;--bad:#ef6b6b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,Segoe UI,sans-serif}






label{display:block;color:var(--dim);font-size:13px;margin-bottom:4px}
select,input,textarea{background:#0f1115;color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font:inherit;width:100%}
textarea{min-height:200px;resize:vertical}
.row{display:flex;gap:14px;flex-wrap:wrap;align-items:flex-end}.row>div{flex:1;min-width:130px}
button.btn{background:var(--acc);color:#0b1020;border:0;padding:9px 18px;border-radius:8px;font:inherit;font-weight:600;cursor:pointer}
button.btn.sec{background:#262b36;color:var(--text)}button.btn.bad{background:var(--bad);color:#200}button:disabled{opacity:.5;cursor:default}
.bar{height:8px;background:#0b0d11;border-radius:99px;overflow:hidden;margin-top:12px}.bar i{display:block;height:100%;background:var(--acc);width:0;transition:width .3s}
.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;background:#262b36;color:var(--dim)}
table{width:100%;border-collapse:collapse}td,th{padding:9px 8px;border-bottom:1px solid var(--line);text-align:left}th{color:var(--dim);font-weight:500;font-size:13px}
tr.item{cursor:pointer}tr.item:hover{background:#1d212a}.dim{color:var(--dim)}.warn{color:#f0b429}
.story{white-space:pre-wrap;line-height:1.7;max-height:60vh;overflow:auto;padding:4px 2px}
.hidden{display:none}.gap{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}

header{padding:0 max(28px,calc((100vw - 1120px)/2));height:72px;justify-content:space-between;background:var(--bg)}
header h1{font-size:16px;letter-spacing:-.4px}nav{height:100%;gap:24px}nav button{padding:0 2px;border-radius:0;border-bottom:2px solid transparent;font-size:13px}nav button.on{background:none;border-bottom-color:var(--acc)}
main{max-width:1176px;padding:24px 28px 64px}.page-title{margin:32px 0 28px}h2{font-size:28px;font-weight:600;line-height:1.25;letter-spacing:-.8px;margin:0 0 8px}h3{font-size:16px;font-weight:600;margin:0 0 20px}.page-title p{margin:0;font-size:14px}.eyebrow{display:none}
.card{background:none;border:0;border-radius:0;box-shadow:none;padding:28px 0;margin:0;border-bottom:1px solid var(--line)}
.setup{padding:0 0 16px;font-size:13px}.setup summary{display:flex;align-items:center;gap:10px;cursor:pointer;color:var(--dim);list-style:none}.setup summary::-webkit-details-marker{display:none}.setup summary:before{content:'+';font-size:16px}.setup[open] summary:before{content:'−'}.setup summary span:first-of-type{flex:1}.setup[open] summary{margin-bottom:20px}.setup .pill{background:none;padding:0;color:var(--dim)}#ready-checks{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px 28px;margin-top:20px}#ready-checks>div{font-size:13px;padding:12px 0;border-top:1px solid var(--line)}
.batch-form{padding-top:0;padding-bottom:28px}.batch-form h3{font-size:13px;color:var(--dim);font-weight:500;margin-bottom:14px}.generate-grid{display:grid;grid-template-columns:1.1fr .65fr 1.3fr .75fr 1.2fr;gap:18px;align-items:start}.generate-grid>div{min-width:0}.generate-grid select,.generate-grid input{min-height:42px}select,input,textarea{border-radius:5px;background:#171a1e;border-color:#363b42}label{font-size:12px}#presets{gap:10px}#presets button{font-size:11px;padding:2px 0!important;background:none;color:var(--dim);font-weight:400;border-radius:0}#presets button:hover{color:var(--text)}.generate-grid+.gap{padding-top:8px;margin-top:16px;align-items:center}.generate-grid+.gap label{margin-right:auto!important;font-size:13px}#wordhint{font-size:12px;max-width:88ch;line-height:1.6}#warn{font-size:12px}.warn{color:#c3aa78}button.btn{border-radius:5px;font-size:13px;padding:10px 16px}button.btn.sec{background:#24292f;color:#c8cdd4}#renderonly{background:none;color:var(--dim);font-weight:400}button.btn.bad{background:#42282a;color:#f5a4a4}
.activity-card{border-bottom:0;padding-top:28px}.activity-heading{display:flex;justify-content:space-between;gap:16px;align-items:center}.activity-heading h3{margin:0 0 5px;font-size:18px;letter-spacing:-.3px}#job-detail{font-size:13px}.pill{background:#24292f;border-radius:4px;font-size:11px}.metrics{display:flex;gap:30px;flex-wrap:wrap;margin:22px 0 18px}.metrics>div{display:flex;gap:7px;align-items:baseline}.metrics strong{font-size:15px;font-weight:600;font-variant-numeric:tabular-nums}.metrics span{font-size:12px;color:var(--dim)}.metrics>div:last-child{margin-left:auto}.bar{height:2px;margin:0;background:#282d33;border-radius:0}.bar.busy i{width:24%!important;animation:working 2s ease-in-out infinite}@keyframes working{0%,100%{transform:translateX(0)}50%{transform:translateX(310%)}}
.log-tools{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin:16px 0 0;border-bottom:1px solid var(--line)}.log-tools .gap{margin:0}.log-filters{display:flex;gap:20px}.log-filters button{font:inherit;font-size:12px;color:var(--dim);border:0;border-bottom:2px solid transparent;background:none;border-radius:0;padding:10px 0;cursor:pointer}.log-filters button.on{border-bottom-color:var(--text);color:var(--text)}.inline-check{display:flex;align-items:center;gap:6px;margin:0;font-size:12px}.inline-check input{width:auto}.small{font-size:12px!important;padding:5px 8px!important}#log-download{background:none;font-weight:400;color:var(--dim)}
#log{max-height:520px;min-height:180px;overflow:auto;scrollbar-gutter:stable}.log-empty{padding:54px 0;color:var(--dim);font-size:13px}.log-entry{display:grid;grid-template-columns:64px 86px minmax(0,1fr);gap:12px;padding:16px 0;border-bottom:1px solid #252a30;font-size:13px}.log-entry time{font:11px/1.8 ui-monospace,monospace;color:#78828d}.log-entry .event-badge{font-size:10px;text-transform:uppercase;letter-spacing:.5px;font-weight:500;padding-top:2px;color:var(--dim)}.log-entry.success .event-badge{color:var(--ok)}.log-entry.retry .event-badge,.log-entry.warning .event-badge,.log-entry.repair .event-badge{color:#c3aa78}.log-entry.error .event-badge,.log-entry.dropped .event-badge{color:var(--bad)}.log-entry .event-title{overflow-wrap:anywhere;line-height:1.6}.log-entry details{margin-top:6px;color:var(--dim)}.log-entry summary{cursor:pointer;color:#a8b6c5;font-size:12px}.log-entry pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:1.7;margin:8px 0 0}.raw-log{margin-top:18px;font-size:12px;color:var(--dim)}.raw-log summary{cursor:pointer}.raw-log pre{max-height:300px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:11px/1.7 ui-monospace,monospace}
.section-heading{border-top:1px solid var(--line);margin-top:28px;padding-top:22px}input:focus-visible,select:focus-visible,textarea:focus-visible,button:focus-visible,summary:focus-visible{outline:2px solid var(--acc);outline-offset:3px}button.btn:hover:not(:disabled){filter:brightness(1.15)}table{display:block;overflow:auto}td:nth-child(2){min-width:220px}input[type=checkbox]{accent-color:var(--acc)}
@media(max-width:950px){.generate-grid{grid-template-columns:repeat(3,minmax(0,1fr))}}@media(max-width:620px){header{padding:16px 20px;height:auto;gap:14px;flex-wrap:wrap}nav{width:100%;gap:24px;height:36px}nav button{padding:4px 0}main{padding:20px}.page-title{margin:24px 0}h2{font-size:25px}.generate-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.generate-grid+.gap label{width:100%}.metrics{gap:12px 22px}.metrics>div:last-child{margin-left:0}#ready-checks{grid-template-columns:1fr}.log-entry{grid-template-columns:58px minmax(0,1fr);gap:6px;padding:12px 0}.log-entry .event-badge{grid-column:2;grid-row:1}.log-entry .event-content{grid-column:1/-1}.log-filters{gap:16px}.log-tools{padding-bottom:8px}.activity-heading{align-items:start}}
th.sort{cursor:pointer;user-select:none;white-space:nowrap}th.sort:hover{color:var(--text)}.queue-row{display:flex;gap:12px;align-items:center;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--line);font-size:13px}.btn.small{padding:4px 10px;font-size:12px}.pager{align-items:center}.pager span{align-self:center}.pub-actions{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}.status-failed{color:var(--bad)}.status-uploaded{color:var(--ok)}
@media(max-width:620px){nav{overflow-x:auto;scrollbar-width:none}nav button{flex:0 0 auto}}
@media(prefers-reduced-motion:reduce){.bar.busy i{animation:none}.bar i{transition:none}}

.video-editor{display:grid;grid-template-columns:minmax(0,1fr) minmax(300px,.85fr);gap:40px;align-items:start}.video-editor .card{padding:20px 0}.video-editor h3{margin-bottom:18px}.video-editor label{display:block;margin-top:14px}.video-editor .check,.live-tools .check{display:flex;align-items:center;gap:8px}.check input{width:auto}.video-editor output{float:right;color:var(--dim)}.video-editor input[type=color]{height:38px;padding:3px}.video-editor input[type=range]{padding:0;accent-color:var(--acc)}.video-preview-panel{position:sticky;top:24px}#vp-framebox{aspect-ratio:9/16;max-height:65vh;max-width:100%;margin:auto;background:#202a34;display:flex;align-items:center;justify-content:center;overflow:hidden;border:1px solid var(--line);border-radius:8px}#vp-image{width:100%;height:100%;object-fit:contain}.preview-toolbar{margin-top:0}.stage-strip{display:flex;gap:6px;margin:22px 0;flex-wrap:wrap}.stage-strip span{padding:6px 10px;border-bottom:2px solid var(--line);color:var(--dim);font-size:12px}.stage-strip .active{border-color:var(--acc);color:var(--text)}.live-panel{border:1px solid var(--line);border-radius:6px;margin:20px 0;padding:16px}.live-panel summary{cursor:pointer;display:flex;justify-content:space-between;align-items:center;font-weight:600}.live-tools{align-items:center;gap:12px}.live-tools .check{font-size:12px;white-space:nowrap}.live-tools>span{flex:1;font-size:12px}#live-text{min-height:130px;max-height:320px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7;font-size:13px;background:#101316;border-radius:4px;padding:16px}#live-note{font-size:12px}.live-tools .btn{padding:5px 10px}#vparts{display:flex;gap:8px;flex-wrap:wrap}@media(max-width:850px){.video-editor{grid-template-columns:1fr;gap:20px}.video-preview-panel{position:static;grid-row:1}header nav{overflow:auto;gap:14px}#vp-framebox{max-height:50vh}.live-tools{flex-wrap:wrap}.live-tools>span{flex-basis:100%}}

.video-editor textarea{min-height:84px;resize:vertical}.video-editor p{font-size:13px;line-height:1.6}.video-editor a.btn{display:inline-block;text-decoration:none;background:#24292f;color:#c8cdd4;border-radius:5px;padding:10px 16px;font-size:13px}.video-editor .gap{align-items:center}

.task-models{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px 24px}.task-models input{min-height:42px}@media(max-width:650px){.task-models{grid-template-columns:1fr}}
/* Production workspace: open sections, restrained surfaces and clear actions. */
body{font-size:16px}header{display:flex;align-items:center;gap:24px;border-bottom:1px solid var(--line);height:80px}
header h1{display:flex;align-items:center;gap:10px;margin:0;white-space:nowrap;font-size:17px}
.brand-mark{display:grid;place-items:center;width:29px;height:29px;background:var(--acc);color:var(--bg);border-radius:7px;font-size:17px;font-weight:750}
nav{display:flex;align-items:stretch}nav button{background:none;border-top:0;border-left:0;border-right:0;color:var(--dim);cursor:pointer;font:inherit;font-size:14px;white-space:nowrap}nav button:hover{color:var(--text)}nav button.on{background:none;color:var(--text)}
main{margin:0 auto;max-width:1240px;padding:0 40px 80px}
.workflow{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border-bottom:1px solid var(--line);margin-bottom:44px}
.workflow button{position:relative;text-align:left;cursor:pointer;border:0;border-bottom:2px solid transparent;background:none;color:var(--dim);padding:24px 12px 22px;font:inherit}
.workflow button:first-child{padding-left:0}.workflow button:hover,.workflow button.current{color:var(--text)}.workflow button.current{border-bottom-color:var(--acc)}
.workflow span{display:block;font-size:16px;font-weight:600}.workflow small{display:block;font-size:13px;color:var(--dim);margin-top:4px}.workflow b{font-size:12px;font-weight:500;margin-left:6px;color:var(--acc);font-variant-numeric:tabular-nums}
.page-title{margin:30px 0}h2{font-size:32px;letter-spacing:-1px}.page-title p{font-size:15px;max-width:70ch;line-height:1.7}
label{font-size:14px}select,input,textarea{font-size:15px;min-height:42px}input[type=checkbox]{min-height:0}button.btn{font-size:14px;min-height:40px}
select{appearance:none;padding-right:34px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath d='m1 1 5 5 5-5' fill='none' stroke='%23959ea8' stroke-width='1.5'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 12px center}
.card{border-radius:0;background:none;box-shadow:none}.generate-grid{grid-template-columns:1.1fr .65fr 1.2fr 1.4fr;gap:24px}.generate-grid:has(#askbox:not(.hidden)){grid-template-columns:repeat(5,minmax(0,1fr))}.generate-grid>.hidden{display:none}
.batch-form h3{font-size:14px}.batch-actions{align-items:center;gap:12px;margin-top:24px}.batch-actions label{margin-right:auto!important}.batch-form> .dim{font-size:13px;margin-top:16px}
.advanced{padding:18px 0;font-size:14px;color:var(--dim)}.advanced summary,.import-panel summary{cursor:pointer;font-weight:500}.advanced[open]>summary{margin-bottom:18px}.advanced .row{max-width:240px}.advanced .gap{align-items:center}.advanced .gap>span{flex-basis:100%;font-size:13px;max-width:80ch}.advanced input{min-height:0}.advanced input[type=number]{min-height:40px}
.activity-heading h3{font-size:22px}.metrics{gap:28px;margin:26px 0}.metrics>div{display:block}.metrics strong{display:block;font-size:26px;line-height:1.4;letter-spacing:-.5px}.metrics span{font-size:13px}.pill{font-size:12px}.stage-strip{gap:0}.stage-strip span{flex:1;padding:10px 0;font-size:13px}
.live-panel{border:0;border-top:1px solid var(--line);border-bottom:1px solid var(--line);border-radius:0;padding:16px 0;margin:24px 0}.live-panel summary{font-size:14px}.log-filters button{font-size:14px}.log-entry{font-size:14px}.log-entry .event-badge{font-size:11px}
.library-heading{display:flex;align-items:center;justify-content:space-between;gap:24px}.library-heading .btn{white-space:nowrap}.import-panel{padding:0;border:0}.import-panel>summary{display:none}.import-panel[open]{padding:24px 0 32px;border-bottom:1px solid var(--line)}
.library-tools{display:flex;gap:20px;align-items:end;padding:12px 0}.library-tools>div:first-child{flex:1}.library-tools>div:nth-child(2){width:210px}.library-tools .btn{white-space:nowrap}#library-count{font-size:13px;margin:10px 0 0}
#tab-library .card:has(table){padding-top:8px}table{display:table}th{font-size:13px;padding:14px 10px}td{font-size:14px;padding:18px 10px}td:nth-child(2){width:46%}.story-link{font:inherit;font-weight:500;text-align:left;color:var(--text);background:none;border:0;padding:0;cursor:pointer;line-height:1.6}.story-link:hover{color:var(--acc);text-decoration:underline}.production-status{font-size:12px;white-space:nowrap}.production-status.ready{color:var(--ok)}.production-status.pending{color:var(--dim)}
.viewer-heading{display:flex;justify-content:space-between;align-items:center;gap:20px}.viewer-heading h3{margin:0;font-size:22px}#viewer{scroll-margin-top:24px}#viewer>p{font-size:14px;max-width:75ch}#vtitle{font-size:20px}#vmeta{margin-top:8px}#viewer .story{max-width:76ch;margin-top:24px;font-size:16px;line-height:1.9}#cal{font-size:14px;line-height:1.8;padding:6px 0 20px}#tab-settings .section-heading{margin-top:40px;padding-top:30px}
@media(max-width:1000px){header{padding:0 24px;gap:20px}nav{gap:16px;overflow-x:auto}.generate-grid,.generate-grid:has(#askbox:not(.hidden)){grid-template-columns:repeat(3,minmax(0,1fr))}table{display:block}.library-tools{flex-wrap:wrap}.library-tools>div:first-child{min-width:220px}}
@media(max-width:650px){header{height:auto;padding:18px 20px;flex-wrap:wrap;gap:12px}nav{width:100%;height:40px;gap:22px}main{padding:0 20px 48px}.workflow{margin-bottom:28px}.workflow button{padding:18px 6px}.workflow span{font-size:14px}.workflow small{display:none}.workflow b{display:block;margin:4px 0 0}h2{font-size:27px}.generate-grid,.generate-grid:has(#askbox:not(.hidden)){grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.library-heading{align-items:start;flex-direction:column;gap:12px}.library-tools{gap:14px}.library-tools>div:first-child{min-width:100%}.library-tools>div:nth-child(2){flex:1;width:auto}.library-tools .btn{font-size:12px}.metrics{gap:22px}.metrics strong{font-size:22px}.metrics>div:last-child{margin-left:0}.stage-strip span{font-size:11px}.log-filters{gap:14px}.log-filters button{font-size:13px}.live-panel summary{gap:12px}.batch-actions label{flex-basis:100%}}
a.btn{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:9px 18px;background:var(--acc);color:#0b1020;border-radius:5px;text-decoration:none;font-size:14px;font-weight:600}a.btn.sec{background:#24292f;color:var(--text)}a.btn:focus-visible{outline:2px solid var(--acc);outline-offset:3px}.production-status.rejected{color:var(--bad)}#vfeedback{overflow-wrap:anywhere}#viewer .gap{align-items:center}@media(max-width:650px){#tab-library .card:has(table){max-width:100%;overflow-x:auto}#viewer .viewer-heading{flex-wrap:wrap}#viewer .pill{display:inline-block;max-width:100%;white-space:normal}}
/* accessibility: control edges at 3:1+, comfortable targets, workflow strip only where it applies */
:root{--edge:#7a8397}
select,input:not([type=checkbox]):not([type=radio]),textarea{border-color:var(--edge)}
#presets button{min-height:40px;min-width:44px;padding:4px 12px!important}
#pub-filters button,#pub-rows a,#slist a,.pub-actions button,.pub-actions a{display:inline-flex;align-items:center;min-height:32px}
#pub-filters button{padding-top:6px;padding-bottom:6px}
.workflow.hidden{display:none}
</style></head><body>
<header><h1><span class="brand-mark">S</span> Story Engine</h1><nav id="nav" aria-label="Main navigation"></nav></header>
<main>
<div class="workflow" aria-label="Production workflow">
 <button data-route="generate"><span>Create</span><small>Start a batch</small></button>
 <button data-route="library" data-library-filter="unrated"><span>Review <b id="workflow-review">—</b></span><small>Read and rate stories</small></button>
 <button data-route="library" data-library-filter="missing"><span>Render <b id="workflow-render">—</b></span><small>Finish missing videos</small></button>
 <button data-route="library" data-library-filter="ready"><span>Export <b id="workflow-export">—</b></span><small>Preview and download</small></button>
</div>
<section id="tab-generate">
 <details class="card setup" id="setup"><summary><span>Setup &amp; readiness</span><span class="pill" id="setup-badge">Checking…</span></summary><div class="row"><div><strong>Your setup</strong>
 <p class="dim" id="ready-summary" aria-live="polite">Checking your setup…</p></div>
 <button class="btn sec" id="ready-refresh">Check again</button>
 <button class="btn sec" id="ready-settings">Open settings</button></div>
 <div id="ready-checks" aria-live="polite"></div></details>
 <div class="page-title"><div><span class="eyebrow">CREATE</span><h2>What are we making?</h2><p class="dim">Choose a story style and length. We’ll handle the draft, quality checks and video.</p></div></div>
 <div class="card batch-form"><h3>Batch settings</h3><div class="generate-grid">
  <div><label for="genre">Genre</label><select id="genre"></select></div>
  <div id="askbox" class="hidden"><label for="askstyle">Answers</label><select id="askstyle"><option value="multi">Several shorter answers</option><option value="single">One long answer</option></select></div>
  <div><label for="count">How many</label><input id="count" type="number" min="1" max="50" value="3"></div>
  <div><label for="minutes">Length (minutes)</label><input id="minutes" type="number" min="0.5" max="40" step="0.1" value="2.7">
   <div class="gap" style="margin-top:6px" id="presets"></div></div>
  <div><label for="fmt">Video format</label><select id="fmt"><option value="vertical">Vertical · 9:16</option><option value="horizontal">Horizontal · 16:9</option><option value="youtube_pair">YouTube · 30m + Short</option></select></div>
 </div>
 <details class="advanced"><summary>Advanced batch options</summary><div class="row">  <div><label for="workers">In parallel</label><input id="workers" type="number" min="1" max="8" value="3"></div>
</div>
 <div class="gap"><label><input id="split" type="checkbox" style="width:auto"> Split long stories into parts</label>
 <label>Minutes per part <input id="partminutes" type="number" min="0.5" max="40" step="0.1" value="2.9" style="width:90px"></label>
 <span class="dim">Each part opens with the title. Later parts repeat ~10 seconds. Next-part caption appears for the last 3 seconds.</span></div>
 </details>
 <div class="gap batch-actions"><label style="align-self:center;margin:0;display:flex;gap:6px;align-items:center;color:var(--text)"><input id="render" type="checkbox" checked style="width:auto"> Render videos afterwards</label>
  <button class="btn" id="go">Create batch</button><button class="btn sec" id="renderonly">Render missing videos</button><button class="btn bad hidden" id="stop" title="Stops the running job and clears the queue">Stop</button></div>
 <div class="dim" id="wordhint" style="margin-top:8px"></div>
 <div id="warn" class="warn" style="margin-top:8px"></div>
 <div id="queue-box" class="hidden" style="margin-top:14px"><strong style="font-size:13px">Up next</strong> <span class="dim" style="font-size:13px">Queued jobs start in order when the current one ends.</span><div id="queue-list" aria-live="polite"></div></div>
 </div>
 <div class="card activity-card"><div class="activity-heading"><div><span class="eyebrow">ACTIVITY</span><h3 id="job-title">Ready when you are</h3><div class="dim" id="job-detail">Your batch progress will appear here.</div></div><span class="pill" id="job-state" role="status">Idle</span></div>
 <div class="metrics"><div><strong id="metric-videos">0</strong><span>Videos rendered</span></div><div><strong id="metric-approved">0</strong><span>Stories approved</span></div><div><strong id="metric-retries">0</strong><span>Drafts needing work</span></div><div><strong id="metric-dropped">0</strong><span>Premises dropped</span></div><div><strong id="metric-time">—</strong><span>Elapsed</span></div></div>
 <div class="bar" role="progressbar" aria-label="Stories approved" aria-valuemin="0" aria-valuemax="100" id="progress"><i id="prog"></i></div>
  <div class="stage-strip" id="stage-strip" aria-label="Current pipeline stage"></div>
 <details class="live-panel" id="live-panel"><summary><span>Live model output</span><span class="pill" id="live-state">Waiting for a batch</span></summary>
 <div class="gap live-tools"><span class="dim" id="live-meta" role="status">Local model answer text appears here as it is generated.</span><label class="check"><input id="live-follow" type="checkbox" checked> Follow output</label><label class="check"><input id="live-raw" type="checkbox"> Raw response</label><button class="btn sec" id="live-copy">Copy</button></div>
 <pre id="live-text" tabindex="0" aria-label="Live model answer">Start a batch to watch the local model write.</pre>
 <p class="dim" id="live-note">This is a draft in progress. It still needs to pass the quality checks.</p>
 </details>

<div class="log-tools"><div class="log-filters" role="group" aria-label="Activity filter"><button class="on" data-filter="activity">Activity</button><button data-filter="issues">Needs attention</button><button data-filter="all">All details</button></div><div class="gap"><label class="inline-check"><input type="checkbox" id="log-follow" checked> Follow latest</label><button class="btn sec small" id="log-download">Save activity log</button><a class="btn sec small" href="/api/model-logs.zip" download="model-logs.zip" title="Full saved prompts, responses, errors and review outcomes">Download model logs</a></div></div>
 <div id="log" aria-label="Batch activity"><div class="log-empty">No activity yet. Start a batch to follow its progress.</div></div>
 <details class="raw-log"><summary>Raw console output</summary><pre id="raw-log"></pre></details>
 <details class="raw-log" id="past-logs"><summary>Saved job logs</summary><div class="dim" id="logs-folder" style="font-size:13px"></div><div id="logs-list"></div></details></div>
</section>
<section id="tab-library" class="hidden"><div class="page-title library-heading"><div><h2>Your production library</h2><p class="dim">Review the story, check the video, then take it to your channel.</p></div><button class="btn sec" id="import-toggle" aria-controls="import-panel" aria-expanded="false">Add a story</button></div>
 <details class="card import-panel" id="import-panel"><summary>Add your own story</summary>
  <div class="row" style="margin-top:10px"><div style="flex:0 0 180px"><label for="igenre">Genre</label><select id="igenre"></select></div>
   <div><label for="ititle">Headline (shown on the opening card and read first)</label><input id="ititle" type="text" placeholder="When I Was Seventeen, My Family Moved Away Without Telling Me..."></div></div>
  <label for="ibody" style="margin-top:12px">Story (or load a .txt with the headline on line one)</label><textarea id="ibody"></textarea>
  <div class="gap"><input id="ifile" type="file" accept=".txt,text/plain" style="max-width:260px"><span class="dim" id="iwords" style="align-self:center"></span></div>
  <div class="row" style="margin-top:14px"><div><label for="imode">Video output</label><select id="imode"><option value="single">One full-length video</option><option value="split">Split into multiple videos</option><option value="pair">Full video + opening Short</option></select></div>
  <div><label for="iformat">Frame</label><select id="iformat"><option value="vertical">Vertical · 9:16</option><option value="horizontal">Landscape · 16:9</option></select></div>
  <div id="ipartbox" class="hidden"><label for="ipartminutes">Minutes per part</label><input id="ipartminutes" type="number" min="0.5" max="40" step="0.1" value="2.9"></div></div>
  <label class="inline-check" style="margin-top:14px"><input id="iclean" type="checkbox" checked> Clean up for advertisers: swap swear words and have the model soften anything advertiser-unfriendly (adds a few seconds to a minute)</label>
  <label class="inline-check" style="margin-top:8px"><input id="iextraspeed" type="checkbox"> Allow additional speed-up to fit a Short (single vertical video only)</label>
  <p class="dim" id="imodehint">Keeps your configured voice speed and the full story, with no time limit.</p>
  <div class="gap"><button class="btn" id="iadd">Add and render video</button><button class="btn sec" id="iaddonly">Add only</button><span id="imsg" class="dim" style="align-self:center"></span></div></details>
<div class="library-tools"><div><label for="library-search">Find a story</label><input id="library-search" type="search" placeholder="Search titles, genres or IDs…"></div><div><label for="library-filter">Show</label><select id="library-filter"><option value="all">All stories</option><option value="rejected">Rejected drafts</option><option value="approved">Approved stories</option><option value="unrated">Needs your review</option><option value="missing">Needs a video</option><option value="ready">Video ready</option></select></div><div><label for="lgenre">Genre</label><select id="lgenre"><option value="">All genres</option></select></div><button class="btn sec" id="library-render">Render missing videos</button></div>
 <p class="dim" id="library-count" role="status"></p>
 <div class="card"><table><thead><tr id="lhead"></tr></thead><tbody id="stories"></tbody></table>
 <div id="nostories" class="dim hidden" style="padding:12px 0">No stories yet. Create a batch or add your own story.</div>
 <div class="gap pager"><button class="btn sec small" id="lprev">Previous</button><span class="dim" id="lpage"></span><button class="btn sec small" id="lnext">Next</button></div></div>
 <details class="advanced"><summary>Scoring &amp; calibration</summary><div class="dim" id="cal"></div></details>
 <div class="card hidden" id="viewer"><div class="viewer-heading"><h3>Review &amp; export</h3><button class="btn sec" id="viewer-close">Close story</button></div><p class="dim">Check the story and playback before publishing. Download the video and copy its upload caption for your channel. Uploads are managed separately.</p><div class="row"><div><strong id="vtitle"></strong> <span class="pill" id="vmeta"></span></div></div>
  <div class="dim" id="vpremise" style="margin:6px 0 10px"></div>
  <div class="dim hidden" id="vbait" style="margin:-4px 0 10px"></div>
  <div id="vvidbox" class="hidden" style="margin-bottom:12px"><video id="vvid" controls preload="metadata" style="max-height:60vh;max-width:100%;border-radius:8px;background:#000"></video>
   <div class="gap"><a class="btn sec" id="vviddl" style="text-decoration:none" download>Download .mp4</a><a class="btn sec hidden" id="vshortdl" download>Download Short</a><span id="vparts"></span><button class="btn sec" id="vcap">Copy upload caption</button><span class="dim" id="vvmeta" style="align-self:center"></span></div></div>
  <div id="vfeedback" class="card hidden" role="status" style="white-space:pre-wrap"></div><div class="gap"><button class="btn hidden" id="voverride">Override rejection</button><span class="dim" id="voverride-msg" role="status"></span></div>
  <div class="story" id="vbody"></div>
  <div class="gap"><label for="vrate" style="align-self:center">Your rating (1-10)</label><input id="vrate" type="number" min="1" max="10" step="0.5" style="max-width:90px"><button class="btn sec" id="vrsave">Save rating</button><span class="dim" id="vrmsg" style="align-self:center"></span></div>
  <div class="gap"><button class="btn" id="vcopy">Copy text</button><a class="btn sec" id="vdl" style="text-decoration:none">Download .txt</a><button class="btn sec hidden" id="vrenderimport">Render saved choices</button><button class="btn sec" id="vdel">Delete</button></div></div>
</section>
<section id="tab-samples" class="hidden"><div class="page-title"><span class="eyebrow">STYLE REFERENCES</span><h2>Style samples</h2><p class="dim">Add examples to guide the voice and compare new drafts against.</p></div>
 <div class="card"><div class="row"><div style="flex:0 0 180px"><label for="sgenre">Genre</label><select id="sgenre"></select></div></div>
  <label for="stext" style="margin-top:12px">Paste a sample story (saved as the next <code>genre_N.txt</code>)</label><textarea id="stext"></textarea>
  <div class="gap"><button class="btn" id="sadd">Add sample</button><span id="smsg" class="dim" style="align-self:center"></span></div></div>
 <div class="card"><div id="slist"></div></div>
 <div class="card hidden" id="sview"><strong id="sname"></strong><div class="story dim" id="sbody" style="margin-top:8px;max-height:40vh"></div></div>
</section>
<section id="tab-video" class="hidden">
 <div class="page-title"><div><span class="eyebrow">VIDEO DESIGN</span><h2>Make it yours</h2><p class="dim">Edit the title card and captions. The preview uses the same renderer as your videos.</p></div></div>
 <div class="video-editor">
  <div id="appearance-controls">
   <div class="card"><h3>Design for</h3><select id="va-genre" aria-label="Which stories this design applies to"><option value="">All genres (default design)</option></select>
    <p class="dim" id="va-genre-note">Pick a genre to give it its own card and captions. Genres without their own design use the default.</p></div>
   <div class="card"><h3>Preview scene</h3><div class="row">
    <div><label for="vp-format">Frame</label><select id="vp-format"><option value="vertical">Vertical · 9:16</option><option value="horizontal">Landscape · 16:9</option></select></div>
    <div><label for="vp-stage">Show</label><select id="vp-stage"><option value="title">Opening title</option><option value="captions">Story captions</option><option value="next_part">Next-part ending</option></select></div></div>
    <label for="vp-title">Sample title</label><textarea id="vp-title" rows="2" maxlength="300">My landlord charged rent for my houseplant.</textarea>
    <label for="vp-caption">Sample caption</label><input id="vp-caption" maxlength="200" value="It was printed on a cushion.">
    <p class="dim">Sample text is for previewing your design. Rendered videos use each story’s actual title and narration.</p>
    <div class="row"><div><label for="vp-footage">Preview footage</label><select id="vp-footage"><option value="">Plain background</option></select></div><div><label for="vp-frame">Footage time (seconds)</label><input id="vp-frame" type="number" min="0" max="3600" value="1"></div></div>
    <button class="btn sec" id="vp-use-story">Use open library story</button>
   </div>
   <div class="card"><h3>Title card</h3><div class="row">
    <div><label for="va-card">Layout</label><select id="va-card"><option value="post">Social post</option><option value="text">Text panel</option><option value="off">No title card</option></select></div>
    <div><label for="va-card_name">Channel name</label><input id="va-card_name" maxlength="40"></div></div>
    <div class="row"><div><label for="va-card_background">Card colour</label><input id="va-card_background" type="color"></div><div><label for="va-card_text">Text colour</label><input id="va-card_text" type="color"></div></div>
    <label for="va-card_width">Card width <output data-value="card_width"></output></label><input id="va-card_width" type="range" min="0.5" max="0.95" step="0.01">
    <label for="va-card_y">Card position · top to bottom <output data-value="card_y"></output></label><input id="va-card_y" type="range" min="0.15" max="0.85" step="0.01">
    <label for="va-card_font_scale">Title size <output data-value="card_font_scale"></output></label><input id="va-card_font_scale" type="range" min="0.6" max="1.5" step="0.05">
    <div class="row"><div><label for="va-title_secs">Title hold when not read aloud (seconds)</label><input id="va-title_secs" type="number" min="0" max="15" step="0.5"></div><div><label class="check"><input id="va-read_title" type="checkbox"> Read the title aloud</label></div></div>
   </div>
   <div class="card"><h3>Captions</h3>
    <div class="row"><label class="check"><input id="va-captions" type="checkbox"> Show story captions</label><label class="check"><input id="va-caption_animation" type="checkbox"> Caption pop animation</label></div>
    <label for="va-font">Font family</label><input id="va-font" list="video-fonts" maxlength="60"><datalist id="video-fonts"><option value="Noto Sans"><option value="DejaVu Sans"><option value="Liberation Sans"><option value="sans"></datalist>
    <div class="row"><div><label for="va-caption_color">Spoken-word highlight</label><input id="va-caption_color" type="color"></div><div><label for="va-caption_base_color">Unspoken words</label><input id="va-caption_base_color" type="color"></div><div><label for="va-caption_outline_color">Outline</label><input id="va-caption_outline_color" type="color"></div></div>
    <label for="va-caption_scale">Caption size <output data-value="caption_scale"></output></label><input id="va-caption_scale" type="range" min="0.5" max="1.5" step="0.05">
    <label for="va-caption_outline">Outline thickness <output data-value="caption_outline"></output></label><input id="va-caption_outline" type="range" min="0" max="3" step="0.1">
    <label for="va-caption_y">Vertical caption position <output data-value="caption_y"></output></label><input id="va-caption_y" type="range" min="0.1" max="0.9" step="0.01">
    <label for="va-caption_y_horizontal">Landscape caption position <output data-value="caption_y_horizontal"></output></label><input id="va-caption_y_horizontal" type="range" min="0.1" max="0.9" step="0.01">
    <label for="va-caption_words">Words per caption · doubled for landscape</label><input id="va-caption_words" type="number" min="1" max="8" step="1">
   </div>
  </div>
  <aside class="video-preview-panel">
   <div class="gap preview-toolbar"><button class="btn sec" id="vp-refresh">Refresh preview</button><a class="btn sec hidden" id="vp-download" download="video-design.png">Save image</a></div>
   <div id="vp-framebox"><img id="vp-image" alt="Rendered preview of your video design" class="hidden"><div id="vp-placeholder" class="dim">Your preview will appear here.</div></div>
   <p class="dim" id="vp-message" role="status"></p>
   <div class="gap"><button class="btn" id="va-save">Save video design</button><button class="btn sec" id="va-reset">Reset design</button></div>
   <p class="dim" id="va-message" role="status">Saved designs apply to future renders. Existing videos keep their current appearance.</p>
  </aside>
 </div>
</section>

<section id="tab-settings" class="hidden"><div class="page-title"><span class="eyebrow">PREFERENCES</span><h2>Settings</h2><p class="dim">Choose your models, quality checks, and narration. Save to keep them for next time.</p></div><div class="card"><h3>Story generation</h3>
 <div class="row"><div><label for="backend">Model backend</label><select id="backend"><option value="api">Anthropic API key</option><option value="cli">Claude Code login (claude -p)</option><option value="local">Local model · Ollama (no Claude usage)</option><option value="hybrid">Hybrid · local planning and checks, Claude Code writing</option></select></div>
 <div><label for="pass_mean">Pass mark (average score, 1-10)</label><input id="pass_mean" type="number" min="1" max="10" step="0.5"></div></div>
 <div id="local_settings" class="hidden" style="margin-top:14px">
 <div class="row"><div><label for="local_model">Default local model</label><select id="local_model"><option value="qwen3:8b">qwen3:8b</option></select></div>
 <div><label for="local_url">Ollama address</label><input id="local_url" value="http://127.0.0.1:11434"></div>
 <div><label for="local_context">Context size</label><select id="local_context"><option value="8192">8K · lower memory</option><option value="16384">16K · default</option><option value="32768">32K · more memory</option></select></div></div>
 <p class="dim">One-time setup: start Ollama with <code>bash scripts/serve_local.sh</code>, then download the model with <code>ollama pull qwen3:8b</code>. Local mode runs all stages locally. Hybrid uses Ollama for premises, outlines, continuity, scoring and comparisons, with Claude Code for writing and repairs. Both run one story at a time. Claude model fields below apply to API mode.</p>
 <details class="advanced"><summary>Assign local models by task</summary>
 <p class="dim">Leave a task blank to use the default model. Corrections use the writing model unless you choose another. Hybrid keeps writing and corrections on Claude Code.</p>
 <div class="task-models" id="local-task-models"></div>
 <p class="dim">All chosen models must be downloaded in Ollama. Switching between large models can add loading time and memory pressure.</p>
 </details>
 <div class="gap"><button class="btn sec" id="local_refresh">Refresh model list</button><button class="btn sec" id="local_check">Check local models</button></div><p class="dim" id="local_models_message" role="status"></p><p class="dim" id="local_message" role="status"></p>
 </div>
 <h3 class="section-heading">Rejected drafts</h3>
 <div class="row" style="margin-top:14px"><div><label for="reject_retention_days">Keep rejected drafts</label><select id="reject_retention_days"><option value="0">Forever</option><option value="7">7 days</option><option value="14">14 days</option><option value="30">30 days</option><option value="90">90 days</option></select>
  <p class="dim" style="margin-top:6px">Older rejected drafts are removed after each batch. Approved stories, videos and premise memory are never removed, and the database is backed up first. Removing drafts also removes their rejection counts, which are useful when tuning the pass mark.</p></div>
 <div style="flex:0 0 auto;align-self:end"><button class="btn sec" id="retention-prune" type="button">Remove old drafts now</button></div></div>
 <p class="dim" id="retention-msg" role="status"></p>
 <h3 class="section-heading">Quality &amp; originality</h3><div class="row" style="margin-top:14px"><div><label for="premise_sim">Premise similarity limit (0.3-0.99, lower is stricter)</label><input id="premise_sim" type="number" min="0.3" max="0.99" step="0.01"></div>
 <div><label for="pairwise_rounds">Head-to-head rounds vs a sample (0 turns it off)</label><input id="pairwise_rounds" type="number" min="0" max="5"></div>
 <div><label for="pairwise_min_wins">Rounds the story must win</label><input id="pairwise_min_wins" type="number" min="0" max="5"></div></div>
 <div class="row" style="margin-top:14px"><div><label for="m_write">Writer model (blank keeps current)</label><input id="m_write" type="text" placeholder="claude-opus-5-5"></div>
 <div><label for="m_score">Scoring and judging model</label><input id="m_score" type="text" placeholder="claude-sonnet-5-5"></div>
 <div><label for="samples_per_prompt">Samples shown per story (0-6)</label><input id="samples_per_prompt" type="number" min="0" max="6"></div>
 <div><label for="workers_s">Default parallel stories (1-8)</label><input id="workers_s" type="number" min="1" max="8"></div></div>
 <div class="gap"><label style="display:flex;gap:6px;align-items:center;color:var(--text);margin:0"><input id="continuity" type="checkbox" style="width:auto"> Continuity checker (extra editor pass)</label>
  <label style="display:flex;gap:6px;align-items:center;color:var(--text);margin:0"><input id="engagement" type="checkbox" style="width:auto"> Engagement hooks (closing question, open loops)</label>
  <label style="display:flex;gap:6px;align-items:center;color:var(--text);margin:0"><input id="comment_bait" type="checkbox" style="width:auto"> Comment bait (petty annoying characters, debatable choices, small oddities)</label></div>
 <h3 class="section-heading">Narration</h3><div class="row" style="margin-top:18px">
  <div><label for="tts_backend">Narration engine</label><select id="tts_backend"><option value="kokoro">Kokoro · free local voice</option><option value="edge">Edge · online voice</option></select></div>
  <div><label for="tts_local_voice">Local voice</label><select id="tts_local_voice"></select></div>
  <div><label for="tts_edge_voice">Edge voice</label><select id="tts_edge_voice"><option>en-GB-RyanNeural</option><option>en-GB-SoniaNeural</option><option>en-US-GuyNeural</option><option>en-US-JennyNeural</option></select></div>
  <div><label for="tts_rate">Speaking rate (only when voice speed is Normal)</label><select id="tts_rate"><option value="-10%">Slower (-10%)</option><option value="-5%">Relaxed (-5%)</option><option value="+0%">Normal</option><option value="+5%">Faster (+5%)</option><option value="+10%">Fast (+10%)</option></select></div>
  <div><label for="tts_speed">Voice speed (the total speed-up)</label><select id="tts_speed"><option value="1">Normal</option><option value="1.1">1.1x</option><option value="1.2">1.2x</option><option value="1.3">1.3x · TikTok</option><option value="1.4">1.4x</option><option value="1.5">1.5x</option></select></div>
  <div><label for="tts_pitch">Voice pitch</label><select id="tts_pitch"><option value="0">Natural</option><option value="1">Slightly higher (+1)</option><option value="2">Higher (+2)</option><option value="3">High (+3)</option><option value="4">Very high (+4)</option></select></div>
 </div>
 <p class="dim" id="tts_status"></p>
 <label for="tts_text">Voice preview text</label><textarea id="tts_text" rows="4" maxlength="1500">I found her in the kitchen, holding the letter with both hands. "Did you know about this?" she asked. I pulled out the chair beside her. "No. But we are going to sort it out together."</textarea>
 <div class="gap"><button class="btn sec" id="tts_preview">Preview voice</button><button class="btn sec" id="tts_tiktok" title="Speed 1.3x, pitch +2, and a normal synthesis rate">TikTok voice preset</button><span class="dim" id="tts_message"></span></div>
 <audio id="tts_audio" controls class="hidden" style="margin-top:12px;width:100%"></audio>
 <div class="gap"><button class="btn" id="ssave">Save settings</button><span id="setmsg" class="dim" style="align-self:center"></span></div>
 <p class="dim" id="env"></p><p class="dim">Changes are saved to config.json and used from the next batch. An environment variable of the same name overrides config.json, and API keys are never saved there.</p>
</div></section>
<section id="tab-publish" class="hidden"><div class="page-title"><span class="eyebrow">PUBLISH</span><h2>Publish</h2><p class="dim">Review rendered videos before they go to YouTube. New videos join the queue automatically. Uploads stay private unless you change <code>publish.youtube.privacy</code> in config.json.</p></div>
 <div class="card"><div id="pub-setup" class="warn"></div><div class="dim" id="pub-summary">Loading the queue…</div>
  <div class="gap"><button class="btn" id="pub-run">Upload approved now</button><button class="btn sec" id="pub-dry">Dry run</button><button class="btn sec" id="pub-all">Approve all waiting</button><span class="dim" id="pub-msg" style="align-self:center" aria-live="polite"></span></div></div>
 <div class="card"><div class="log-filters" id="pub-filters" role="group" aria-label="Queue filter" style="margin-bottom:8px"></div>
  <table><thead><tr><th>#</th><th>Title</th><th>Status</th><th>Details</th><th></th></tr></thead><tbody id="pub-rows"></tbody></table>
  <div id="pub-empty" class="dim hidden" style="padding:12px 0"></div>
  <div class="gap pager"><button class="btn sec small" id="pprev">Previous</button><span class="dim" id="ppage"></span><button class="btn sec small" id="pnext">Next</button></div></div>
</section>
<section id="tab-admin" class="hidden"><div class="page-title"><span class="eyebrow">ADMIN</span><h2>Admin</h2><p class="dim">Delete generated data for a fresh start. A database backup is saved to <code>backups/</code> first. Footage, music, samples, models, settings and your YouTube sign-in are never touched.</p></div>
 <div class="card"><h3>Choose what to delete</h3><div id="admin-list"></div>
  <div class="gap"><button class="btn sec" id="admin-all">Select everything</button><button class="btn sec" id="admin-none">Clear</button></div>
  <p class="dim small" id="admin-note" style="margin-top:12px"></p></div>
 <div class="card"><h3>Confirm</h3><div class="row"><div><label for="admin-confirm" id="admin-label">Type DELETE to confirm</label><input id="admin-confirm" autocomplete="off" spellcheck="false"></div>
  <button class="btn bad" id="admin-go" disabled>Delete selected</button></div><p id="admin-msg" class="dim" style="margin-top:12px" aria-live="polite"></p></div>
</section>
</main>
<script>
const $=id=>document.getElementById(id);
const api=async(p,body)=>{const r=await fetch(p,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});const j=await r.json();if(j.error)throw new Error(j.error);return j};
const tabs=['generate','library','video','publish','samples','settings','admin'];let cur='generate',status=null,viewId=null,wpm=145;
const tabLabels={generate:'Create',library:'Library',video:'Video design',publish:'Publish',samples:'Style samples',settings:'Settings',admin:'Admin'};
$('nav').innerHTML=tabs.map(t=>`<button data-t="${t}">${tabLabels[t]}</button>`).join('');
$('nav').onclick=e=>{if(e.target.dataset.t)show(e.target.dataset.t)};
function show(t){cur=t;document.title=(tabLabels[t]||t)+' · Story Engine';document.querySelector('.workflow').classList.toggle('hidden',!['generate','library'].includes(t));tabs.forEach(x=>{$('tab-'+x).classList.toggle('hidden',x!==t)});[...$('nav').children].forEach(b=>{b.classList.toggle('on',b.dataset.t===t);if(b.dataset.t===t)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')});
 document.querySelectorAll('[data-route]').forEach(b=>b.classList.toggle('current',b.dataset.route===t&&(t!=='library'||b.dataset.libraryFilter===$('library-filter').value)));
 if(t==='library')loadStories();if(t==='publish')loadPublish();if(t==='samples')loadSamples();if(t==='settings')loadSettings();if(t==='admin')loadAdmin();if(t==='video')loadVideo()}
let adminInfo=null;
const adminNote={videos:'Videos waiting in the upload queue are removed too; uploaded ones stay on YouTube.',stories:'Also deletes the videos made from these stories.',premises:'The next batch may repeat old ideas.',history:'Without it, a story could be uploaded to YouTube a second time.'};
function adminSelected(){return [...document.querySelectorAll('#admin-list input')].filter(i=>i.checked).map(i=>i.value)}
function adminRefresh(){const sel=adminSelected();const word=adminInfo?adminInfo.confirm:'DELETE';
 $('admin-go').disabled=!sel.length||$('admin-confirm').value!==word||adminInfo.running;
 $('admin-note').textContent=sel.filter(k=>adminNote[k]).map(k=>adminNote[k]).join(' ')+(adminInfo&&adminInfo.running?' A job is running: stop it first.':'')}
function adminRender(){const inv=adminInfo.inventory;const box=$('admin-list');box.innerHTML='';
 for(const [k,v] of Object.entries(inv)){const row=document.createElement('label');row.style.cssText='display:flex;gap:10px;align-items:center;color:var(--text);padding:8px 0;border-bottom:1px solid var(--line)';
  const cb=document.createElement('input');cb.type='checkbox';cb.value=k;cb.style.width='auto';cb.onchange=adminRefresh;
  const name=document.createElement('span');name.style.flex='1';name.textContent=v.label;
  const n=document.createElement('span');n.className='dim';n.textContent=`${v.count} · ${(v.bytes/1e6).toFixed(1)} MB`;
  row.append(cb,name,n);box.appendChild(row)}
 $('admin-label').textContent='Type '+adminInfo.confirm+' to confirm';adminRefresh()}
async function loadAdmin(){try{adminInfo=await api('/api/admin/inventory');adminRender()}catch(e){$('admin-msg').textContent=e.message}}
$('admin-confirm').oninput=adminRefresh;
$('admin-all').onclick=()=>{document.querySelectorAll('#admin-list input').forEach(i=>i.checked=true);adminRefresh()};
$('admin-none').onclick=()=>{document.querySelectorAll('#admin-list input').forEach(i=>i.checked=false);adminRefresh()};
$('admin-go').onclick=async()=>{const cats=adminSelected();const whole=cats.length===Object.keys(adminInfo.inventory).length;
 $('admin-go').disabled=true;$('admin-msg').textContent='Deleting…';
 try{const r=await api('/api/admin/wipe',{categories:whole?['everything']:cats,confirm:$('admin-confirm').value});
  adminInfo.inventory=r.inventory;$('admin-confirm').value='';adminRender();
  $('admin-msg').textContent=`Done. Backup saved to ${r.report.backup||'(no database yet)'}.`;if(typeof loadStories==='function')loadStories()}
 catch(e){$('admin-msg').textContent=e.message;adminRefresh()}};
function hint(){const m=parseFloat($('minutes').value)||0;const fmt=$('fmt').value;
 const note=fmt==='youtube_pair'?' Landscape full story plus a vertical opening excerpt, ending under 3 minutes with a spoken callout and downward arrow. Set the Related video in YouTube Studio after uploading.':m>3.9?' Long-form: written in parts with a story plan, posts as a regular video (not a Short/Reel). Takes longer and costs more per story.':fmt!=='vertical'?'':m>2.9?' Over the 3 minute Shorts/Reels limit (videos get sped up, but only so far).':m<1.0?' Under a minute: not eligible for TikTok Creator Rewards.':' Good short-form length (the headline is read first, and anything that runs over 3 minutes is sped up to fit).';
 $('wordhint').textContent=`About ${Math.round(m*wpm)} words per story, read aloud at ${wpm} words per minute.`+note}
$('partminutes').disabled=true;$('split').onchange=()=>{$('partminutes').disabled=!$('split').checked};
$('fmt').onchange=()=>{const paired=$('fmt').value==='youtube_pair';if(paired){$('minutes').value=30;$('split').checked=false;$('partminutes').disabled=true}$('split').disabled=paired;hint()};
$('genre').onchange=()=>$('askbox').classList.toggle('hidden',$('genre').value!=='askreddit');
$('presets').innerHTML=[[2.7,'Short ~3m'],[10,'10m'],[20,'20m'],[30,'30m']].map(([m,l])=>`<button class="btn sec" style="padding:4px 10px" data-m="${m}">${l}</button>`).join('');
$('presets').onclick=e=>{if(e.target.dataset.m){$('minutes').value=e.target.dataset.m;hint()}};
$('minutes').oninput=hint;
$('go').onclick=async()=>{try{await api('/api/start',{genre:$('genre').value,count:+$('count').value,minutes:+$('minutes').value,workers:+$('workers').value,render:$('render').checked,format:$('fmt').value,split_minutes:$('split').checked?+$('partminutes').value:0,ask_style:$('askstyle').value});poll()}catch(e){alert(e.message)}};
$('renderonly').onclick=async()=>{try{await api('/api/render',{format:$('fmt').value,split_minutes:$('split').checked?+$('partminutes').value:0});poll()}catch(e){alert(e.message)}};
$('stop').onclick=async()=>{await api('/api/stop',{});poll()};
let logFilter='activity',logSignature='',logJob=null,eventNodes=new Map();
function renderActivity(s){
 const log=$('log'),events=s.activity?.events||[];
 const signature=JSON.stringify([s.job.started,logFilter,events.map(e=>e.id)]);
 if(signature===logSignature)return;
 logSignature=signature;
 const follow=$('log-follow').checked && log.scrollTop+log.clientHeight>=log.scrollHeight-50;
 const scroll=log.scrollTop;
 if(logJob!==s.job.started){eventNodes.clear();logJob=s.job.started}
 const ids=new Set(events.map(e=>e.id));for(const id of eventNodes.keys())if(!ids.has(id))eventNodes.delete(id);
 const shown=events.filter(e=>logFilter==='all'||(logFilter==='issues'?['retry','dropped','warning','error','repair'].includes(e.kind):e.kind!=='usage'));
 const labels={retry:'Revising',dropped:'Dropped',success:'Complete',usage:'Tokens',error:'Error',warning:'Notice',repair:'Repair',info:'Progress'};
 const nodes=shown.map(e=>{
 if(eventNodes.has(e.id))return eventNodes.get(e.id);
 const row=document.createElement('article');row.className='log-entry '+e.kind;
 const time=document.createElement('time');time.dateTime=e.time;time.textContent=new Date(e.time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
 const badge=document.createElement('span');badge.className='event-badge';badge.textContent=labels[e.kind]||'Progress';
 const content=document.createElement('div');content.className='event-content';const title=document.createElement('div');title.className='event-title';title.textContent=e.title;content.append(title);
 if(e.detail){const detail=document.createElement('details'),summary=document.createElement('summary'),body=document.createElement('pre');summary.textContent=[e.stage,e.reason,'View feedback'].filter(Boolean).join(' · ');body.textContent=e.detail;detail.append(summary,body);content.append(detail)}
 row.append(time,badge,content);eventNodes.set(e.id,row);return row});
 if(!nodes.length){const empty=document.createElement('div');empty.className='log-empty';empty.textContent=events.length?'No entries match this filter.':'No activity yet. Start a batch to follow its progress.';nodes.push(empty)}
 log.replaceChildren(...nodes);log.scrollTop=follow?log.scrollHeight:scroll;$('raw-log').textContent=s.log.join('\n');
}
document.querySelector('.log-filters').onclick=e=>{if(!e.target.dataset.filter)return;logFilter=e.target.dataset.filter;document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('on',b.dataset.filter===logFilter));if(status)renderActivity(status)};
$('log-follow').onchange=()=>{if($('log-follow').checked)$('log').scrollTop=$('log').scrollHeight};
$('log-download').onclick=()=>{const link=document.createElement('a');link.href='/api/log.txt';link.download='story-engine.log';link.click()};
let logGen=null,logAfter=0,logSeen=0,allEvents=[],rawLines=[],wasRunning=false;
async function poll(){try{status=await api(`/api/status?gen=${logGen??''}&after=${logAfter}&lines=${logSeen}`)}catch(e){$('job-state').textContent='Disconnected';$('job-detail').textContent='Cannot reach the app. Reconnecting…';return}
 const s=status,j=s.job,a=s.activity;wpm=s.wpm;
 if(a.full||a.generation!==logGen){allEvents=[];rawLines=[];logAfter=0;logGen=a.generation}
 if(a.events.length)logAfter=a.events[a.events.length-1].id;logSeen=a.line_total;
 allEvents=allEvents.concat(a.events).slice(-400);rawLines=rawLines.concat(s.log).slice(-400);a.events=allEvents;s.log=rawLines;
 renderQueue(s.queue||[]);
 if(wasRunning&&!j.running){if(cur==='library')loadStories();if(cur==='publish')loadPublish();if($('past-logs').open)loadLogs()}wasRunning=j.running;
 if(!$('genre').options.length){for(const g of s.genres){$('genre').add(new Option(g,g));$('sgenre').add(new Option(g,g));$('igenre').add(new Option(g,g));$('lgenre').add(new Option(g,g))}$('minutes').value=s.settings.minutes;$('askstyle').value=s.settings.ask_style;hint();$('workers').value=s.settings.workers}
 renderActivity(s);renderStages();
 const counts=s.activity?.counts||{},done=counts.approved||0;
 $('metric-videos').textContent=counts.videos||0;$('library-render').disabled=j.running;$('voverride').disabled=j.running;$('vrenderimport').disabled=j.running;$('metric-approved').textContent=done;$('metric-retries').textContent=counts.retry||0;$('metric-dropped').textContent=counts.dropped||0;
 const elapsed=j.started?Math.max(0,Math.floor(((j.finished||Date.now()/1000)-j.started))):0;
 $('metric-time').textContent=j.started?`${Math.floor(elapsed/60)}m ${String(elapsed%60).padStart(2,'0')}s`:'—';
 const percent=j.count?Math.min(100,done/j.count*100):0;
 $('prog').style.width=percent+'%';$('progress').setAttribute('aria-valuenow',Math.round(percent));
 $('progress').classList.toggle('busy',j.running&&j.phase==='videos');
 $('job-state').textContent=j.running?(j.stopping?'Stopping…':'Running'):j.error?'Failed':j.started?'Finished':'Idle';
 $('job-title').textContent=j.running?(j.phase==='videos'?'Rendering your videos':j.phase==='upload'?'Uploading approved videos':'Writing & reviewing stories'):j.error?(j.kind==='publish'?'Upload needs attention':'Batch needs attention'):j.started?(j.kind==='publish'?'Upload run finished':'Batch finished'):'Ready when you are';
 $('job-detail').textContent=j.error|| (j.kind==='publish'?j.label+' · see the Publish tab for results':j.started?`${done}${j.count?' / '+j.count:''} stories approved · ${counts.videos||0} videos rendered`:'Your batch progress will appear here.');
 $('workers').disabled=['local','hybrid'].includes(s.settings.backend);if($('workers').disabled)$('workers').value=1;
 $('go').textContent=j.running?'Add to queue':'Create batch';$('renderonly').textContent=j.running?'Queue a render':'Render missing videos';$('stop').classList.toggle('hidden',!j.running);
 const st=s.settings;$('warn').textContent=(st.backend==='api'&&!st.has_api_key)?'No ANTHROPIC_API_KEY found. Set it before starting the UI, or switch to the Claude Code login backend in Settings.':(['cli','hybrid'].includes(st.backend)&&!st.has_claude_cli)?'The "claude" command was not found on PATH. Install Claude Code and log in first.':
  (!st.has_ffmpeg?'ffmpeg was not found: stories will work, but videos cannot be rendered.':!st.footage_files?'No footage in the footage/ folder yet: add gameplay clips before rendering videos.':'');
}
setInterval(()=>{if(cur==='generate'||(status&&status.job.running))poll()},1500);
const lib={page:1,sort:'id',dir:'desc'};let libTicket=0,libTimer=null;
const libCols=[['id','#'],['title','Title'],['genre','Genre'],['words','Words'],['model_mean','Model score'],['human_rating','Your rating'],['status','Status']];
function libHead(){$('lhead').replaceChildren(...libCols.map(([k,l])=>{const th=document.createElement('th');th.className='sort';th.tabIndex=0;
 th.textContent=l+(lib.sort===k?(lib.dir==='asc'?' ▲':' ▼'):'');th.setAttribute('aria-sort',lib.sort===k?(lib.dir==='asc'?'ascending':'descending'):'none');
 th.onclick=()=>{if(lib.sort===k)lib.dir=lib.dir==='asc'?'desc':'asc';else{lib.sort=k;lib.dir=['title','genre','status'].includes(k)?'asc':'desc'}lib.page=1;loadStories()};
 th.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();th.onclick()}};return th}))}
$('library-search').oninput=()=>{clearTimeout(libTimer);libTimer=setTimeout(()=>{lib.page=1;loadStories()},250)};
$('lgenre').onchange=()=>{lib.page=1;loadStories()};
$('library-filter').onchange=()=>{lib.page=1;loadStories();document.querySelectorAll('[data-library-filter]').forEach(b=>b.classList.toggle('current',cur==='library'&&b.dataset.libraryFilter===$('library-filter').value))};
$('lprev').onclick=()=>{lib.page--;loadStories()};$('lnext').onclick=()=>{lib.page++;loadStories()};
function storyStatus(r){return r.status.startsWith('rejected:')?'Rejected: '+r.status.slice(9).replace(/_/g,' '):r.has_video?'Video ready':r.scores?.human_override?'Override approved · needs video':'Needs video'}
async function loadStories(){api('/api/calibration').then(showCal).catch(()=>{});libHead();const ticket=++libTicket;
 let d;try{d=await api('/api/stories?'+new URLSearchParams({page:lib.page,sort:lib.sort,dir:lib.dir,q:$('library-search').value,genre:$('lgenre').value,show:$('library-filter').value}))}catch(e){$('library-count').textContent='Could not load the library: '+e.message;return}
 if(ticket!==libTicket)return;lib.page=d.page;
 $('workflow-review').textContent=d.counts.review;$('workflow-render').textContent=d.counts.render;$('workflow-export').textContent=d.counts.export;
 $('nostories').textContent=d.everything?'No stories match these filters. Try another search or status.':'No stories yet. Create a batch or add your own story.';$('nostories').classList.toggle('hidden',d.rows.length>0);
 $('stories').replaceChildren(...d.rows.map(r=>{const rejected=r.status.startsWith('rejected:');const tr=document.createElement('tr');tr.className='item';tr.tabIndex=0;
  [r.id,r.title,r.genre,r.words,r.model_mean==null?'—':r.model_mean.toFixed(1),r.human_rating??'Not rated',storyStatus(r)].forEach((value,i)=>{const td=document.createElement('td');
   if(i===1){const b=document.createElement('button');b.className='story-link';b.textContent=value;b.onclick=()=>view(r.id);td.appendChild(b)}
   else if(i===6){const badge=document.createElement('span');badge.className='production-status '+(rejected?'rejected':r.has_video?'ready':'pending');badge.textContent=value;td.appendChild(badge)}
   else td.textContent=value;tr.appendChild(td)});
  tr.onclick=e=>{if(!e.target.closest('button'))view(r.id)};tr.onkeydown=e=>{if(e.key==='Enter')view(r.id)};return tr}));
 $('library-count').textContent=`${d.total} of ${d.everything} stories`;
 $('lpage').textContent=`Page ${d.page} of ${d.pages}`;
 $('lprev').disabled=d.page<=1;$('lnext').disabled=d.page>=d.pages}
loadStories();
document.querySelector('.workflow').onclick=e=>{const b=e.target.closest('[data-route]');if(!b)return;if(b.dataset.libraryFilter)$('library-filter').value=b.dataset.libraryFilter;show(b.dataset.route)};
$('import-toggle').onclick=()=>{const panel=$('import-panel');panel.open=!panel.open;$('import-toggle').setAttribute('aria-expanded',String(panel.open));if(panel.open)$('ititle').focus()};
$('viewer-close').onclick=()=>{$('vvid').pause();$('viewer').classList.add('hidden');viewId=null};
$('library-render').onclick=()=>{show('generate');$('renderonly').click()};
function renderQueue(q){$('queue-box').classList.toggle('hidden',!q.length);
 $('queue-list').replaceChildren(...q.map((job,i)=>{const row=document.createElement('div');row.className='queue-row';const name=document.createElement('span');name.textContent=`${i+1}. ${job.label}`;
  const x=document.createElement('button');x.className='btn sec small';x.textContent='Remove';x.onclick=async()=>{await api('/api/queue/remove',{id:job.id});poll()};row.append(name,x);return row}))}
async function loadLogs(){try{const d=await api('/api/logs');$('logs-folder').textContent=d.logs.length?`The newest ${d.logs.length} job logs, kept in ${d.folder}/`:'No saved logs yet. Each job writes one when it starts.';
 $('logs-list').replaceChildren(...d.logs.map(l=>{const a=document.createElement('a');a.href='/api/log.txt?name='+encodeURIComponent(l.name);a.download=l.name;a.textContent=`${l.name} (${Math.max(1,Math.round(l.bytes/1024))} KB)`;a.style.cssText='display:block;color:var(--acc);font-size:13px;padding:3px 0';return a}))}
 catch(e){$('logs-folder').textContent=e.message}}
$('past-logs').ontoggle=()=>{if($('past-logs').open)loadLogs()};
const pub={status:'',page:1};let pubInfo=null;
const pubLabels={review:'Waiting for review',approved:'Approved',uploaded:'Uploaded',failed:'Failed',skipped:'Skipped'};
const pubButtons={review:[['Approve','approve'],['Skip','skip']],approved:[['Back to review','review'],['Skip','skip']],failed:[['Retry','approve'],['Skip','skip']],skipped:[['Approve','approve'],['Back to review','review']],uploaded:[]};
async function loadPublish(){let d;try{d=await api('/api/publish?'+new URLSearchParams(pub))}catch(e){$('pub-summary').textContent='Could not load the queue: '+e.message;return}
 pubInfo=d;pub.page=d.page;const c=d.counts;
 $('pub-setup').textContent=!d.has_client?'YouTube is not set up yet: save your Google OAuth client as secrets/youtube_client.json (see "Publishing" in the README), then run: python publisher.py auth youtube':!d.signed_in?'Not signed in to YouTube yet. Run: python publisher.py auth youtube':'';
 $('pub-summary').textContent=`${c.review||0} waiting for review · ${c.approved||0} approved · ${c.uploaded||0} uploaded · ${c.failed||0} failed. Uploaded in the last 24 hours: ${d.uploaded_24h} of ${d.max_per_day} allowed. Privacy: ${d.privacy}.`+(d.require_review?'':' Review is turned off, so new videos are approved automatically.');
 $('pub-run').disabled=!d.signed_in||!c.approved;$('pub-all').disabled=!c.review;
 $('pub-filters').replaceChildren(...[['','All'],...Object.entries(pubLabels)].map(([k,l])=>{const b=document.createElement('button');b.textContent=k?`${l} (${c[k]||0})`:'All';b.classList.toggle('on',pub.status===k);b.onclick=()=>{pub.status=k;pub.page=1;loadPublish()};return b}));
 $('pub-empty').textContent=Object.keys(c).length?'Nothing here.':'The queue is empty. Rendered videos appear here automatically.';$('pub-empty').classList.toggle('hidden',d.rows.length>0);
 $('pub-rows').replaceChildren(...d.rows.map(r=>{const tr=document.createElement('tr');const cell=(x,cls)=>{const td=document.createElement('td');if(x instanceof Node)td.append(x);else td.textContent=x;if(cls)td.className=cls;tr.appendChild(td);return td};
  cell(r.id);const t=document.createElement('a');t.href='#';t.textContent=r.title;t.style.color='var(--text)';t.title='Open in the Library';t.onclick=e=>{e.preventDefault();show('library');view(r.id)};cell(t);
  cell(pubLabels[r.status]||r.status,'status-'+r.status);
  let info=r.error||(r.attempts?`${r.attempts} of ${d.max_attempts} tries used`:r.has_video?'':'Video file missing');
  if(r.status==='uploaded'&&r.remote_id){info=document.createElement('a');info.href='https://youtube.com/watch?v='+encodeURIComponent(r.remote_id);info.target='_blank';info.rel='noopener';info.textContent='Open on YouTube';info.style.color='var(--acc)'}
  cell(info,'dim');const box=document.createElement('div');box.className='pub-actions';
  for(const [label,action] of pubButtons[r.status]||[]){const b=document.createElement('button');b.className='btn sec small';b.textContent=label;b.onclick=()=>pubSet([r.id],action);box.append(b)}
  cell(box);return tr}));
 $('ppage').textContent=`Page ${d.page} of ${d.pages}`;$('pprev').disabled=d.page<=1;$('pnext').disabled=d.page>=d.pages}
async function pubSet(ids,action){try{const r=await api('/api/publish/set',{ids,action});$('pub-msg').textContent=r.changed.length?`Updated ${r.changed.length} video${r.changed.length===1?'':'s'}.`:'Nothing changed.';loadPublish()}catch(e){$('pub-msg').textContent=e.message}}
async function pubRun(dry){if(!dry&&!confirm(`Upload the approved videos that are due to YouTube now, as ${pubInfo?pubInfo.privacy:'private'}?`))return;
 try{const r=await api('/api/publish/run',{dry_run:dry});$('pub-msg').textContent=(r.queued?`Queued behind the running job (position ${r.queued}).`:'Started.')+' Follow it on the Generate tab.';poll()}catch(e){$('pub-msg').textContent=e.message}}
$('pub-run').onclick=()=>pubRun(false);$('pub-dry').onclick=()=>pubRun(true);$('pub-all').onclick=()=>pubSet('waiting','approve');
$('pprev').onclick=()=>{pub.page--;loadPublish()};$('pnext').onclick=()=>{pub.page++;loadPublish()};
async function view(id){const s=await api('/api/story?id='+id);viewId=id;$('viewer').classList.remove('hidden');$('vtitle').textContent=s.title;$('vmeta').textContent=`#${s.id} · ${s.genre} · ${s.words} words · about ${(s.words/wpm).toFixed(1)} min`;
 $('vrate').value=s.human_rating==null?'':s.human_rating;$('vpremise').textContent=s.premise;$('vrenderimport').classList.toggle('hidden',s.status!=='approved');$('vrenderimport').textContent=s.has_video?'Render again':s.scores?.render_options?'Render saved choices':'Render video';
 const rejected=s.status.startsWith('rejected:');$('voverride').classList.toggle('hidden',!rejected);$('voverride').disabled=!!status?.job.running;$('voverride-msg').textContent=rejected?(status?.job.running?'Available when the current job finishes.':'Approve this saved draft to make it available for rendering.'):'';
 const feedback=rejected?['Rejected: '+s.status.slice(9).replace(/_/g,' '),s.scores?.rejection_feedback||s.scores?.notes||'No detailed feedback was saved.']:s.scores?.human_override?['Approved by your override. Original rejection: '+s.scores.human_override.previous_status.slice(9).replace(/_/g,' '),s.scores?.rejection_feedback||s.scores?.notes||'']:[];$('vfeedback').classList.toggle('hidden',!feedback.length);$('vfeedback').textContent=feedback.filter(Boolean).join('\n\n');
 const bait=(s.scores&&s.scores.comment_bait)||[];$('vbait').classList.toggle('hidden',!bait.length);$('vbait').textContent='Planted for comments: '+bait.join(' · ');$('vbody').textContent=s.body;$('vdl').href='/api/story.txt?id='+id;
 $('vparts').replaceChildren();$('vvidbox').classList.toggle('hidden',!s.has_video);const vid=$('vvid');
 if(s.has_video){const src='/api/video?id='+id+'&t='+Date.now();vid.src=src;$('vviddl').href=src;$('vviddl').download=s.video_file||`${String(id).padStart(5,'0')}.mp4`;const m=s.video_meta;for(const item of m?.series_parts||[]){const a=document.createElement('a');a.className='btn sec';a.textContent='Part '+item.part;a.href='/api/video?id='+id+'&part='+item.part;a.download=item.file.split('/').pop();$('vparts').appendChild(a)}$('vshortdl').classList.toggle('hidden',!m?.short_file);$('vshortdl').href='/api/video?id='+id+'&variant=short';$('vshortdl').download=m?.short_file?.split('/').pop()||'short.mp4';
  $('vvmeta').textContent=m?`${m.duration}s · ${m.format}`+(m.output_folder&&m.output_folder!=='.'?' · '+m.output_folder:'')+(m.format==='vertical'&&!m.shorts_eligible?' · too long for Shorts':'')+(m.tiktok_rewards_eligible===false?' · under 1 min for TikTok rewards':'')+(m.pairing_instructions?' · '+m.pairing_instructions:''):'';$('vcap').dataset.text=m?m.description:s.title}
 else{vid.removeAttribute('src');vid.load()}
 $('viewer').scrollIntoView({behavior:'smooth'})}
$('voverride').onclick=async()=>{const id=viewId;$('voverride').disabled=true;try{await api('/api/story/override',{id});await loadStories();if(viewId===id)await view(id)}catch(e){$('voverride-msg').textContent=e.message}finally{$('voverride').disabled=!!status?.job.running}};
$('vcap').onclick=async()=>{await navigator.clipboard.writeText($('vcap').dataset.text||'');$('vcap').textContent='Copied';setTimeout(()=>$('vcap').textContent='Copy upload caption',1200)};
$('vrsave').onclick=async()=>{try{const v=$('vrate').value;const r=await api('/api/story/rating',{id:viewId,rating:v===''?null:+v});$('vrmsg').textContent='Saved';setTimeout(()=>$('vrmsg').textContent='',1500);showCal(r.calibration);loadStories()}catch(e){$('vrmsg').textContent=e.message}};
function showCal(c){const rj=Object.entries(c.rejected||{}).map(([k,v])=>k.replace(/_/g,' ')+': '+v).join(', ')||'none';
 $('cal').textContent=(c.rated?`You rated ${c.rated} stories. Your average ${c.avg_human}, model average ${c.avg_model}`+(c.correlation==null?'. Rate at least 3 (with some variety) to see how well the model scores match your taste.':`. Agreement (correlation) ${c.correlation}: near 1 means the automatic scores track your taste, near 0 means they do not.`):'Rate some stories yourself (open one below) to see whether the automatic scores match your taste.')+' Rejected drafts so far: '+rj+'.'}
$('vcopy').onclick=async()=>{await navigator.clipboard.writeText($('vbody').textContent);$('vcopy').textContent='Copied';setTimeout(()=>$('vcopy').textContent='Copy text',1200)};
$('vdel').onclick=async()=>{if(!confirm('Delete this story and its rendered videos? Its premise stays remembered.'))return;try{await api('/api/story/delete',{id:viewId});$('vvid').pause();$('vvid').removeAttribute('src');$('viewer').classList.add('hidden');viewId=null;loadStories()}catch(e){$('vrmsg').textContent=e.message}};
async function loadSamples(){const d=await api('/api/samples');const box=$('slist');box.innerHTML='';
 for(const [g,items] of Object.entries(d)){const h=document.createElement('div');h.innerHTML=`<strong>${g}</strong> <span class="pill">${items.length}</span>`;h.style.marginTop='10px';box.appendChild(h);
  for(const it of items){const row=document.createElement('div');row.className='row';row.style.padding='4px 0';const a=document.createElement('a');a.textContent=`${it.name} (${it.words} words)`;a.href='#';a.style.color='var(--acc)';a.onclick=async e=>{e.preventDefault();const s=await api('/api/sample?name='+it.name);$('sview').classList.remove('hidden');$('sname').textContent=s.name;$('sbody').textContent=s.text};
   const x=document.createElement('button');x.className='btn sec';x.textContent='Delete';x.style.flex='0 0 auto';x.onclick=async()=>{if(confirm('Delete '+it.name+'?')){await api('/api/sample/delete',{name:it.name});loadSamples()}};
   const c=document.createElement('div');c.appendChild(a);const c2=document.createElement('div');c2.style.flex='0';c2.appendChild(x);row.append(c,c2);box.appendChild(row)}}}
$('sadd').onclick=async()=>{try{const r=await api('/api/sample',{genre:$('sgenre').value,text:$('stext').value});$('smsg').textContent='Saved as '+r.name;$('stext').value='';loadSamples()}catch(e){$('smsg').textContent=e.message}};
const localTaskLabels={premises:'Story ideas',beats:'Outlines',write:'Writing',repair:'Corrections & repairs',continuity:'Continuity checks',score:'Quality scoring',compare:'Sample comparisons',metadata:'Titles & upload details'};
$('local-task-models').replaceChildren(...Object.entries(localTaskLabels).map(([stage,label])=>{const box=document.createElement('div'),caption=document.createElement('label'),input=document.createElement('select');caption.htmlFor='lm-'+stage;caption.textContent=label;input.id='lm-'+stage;input.add(new Option(stage==='repair'?'Use writing model':'Use default model',''));box.append(caption,input);return box}));
let localModelsLoadedAt=0,localModelsUrl='',localModelsRequest=0;
function populateLocalModels(models){
 const installed=[...new Set(models)].sort((a,b)=>a.localeCompare(b));
 for(const id of ['local_model',...Object.keys(localTaskLabels).map(stage=>'lm-'+stage)]){
  const select=$(id),value=select.value,options=[];
  if(id!=='local_model')options.push(new Option(id==='lm-repair'?'Use writing model':'Use default model',''));
  else if(!value&&!installed.length)options.push(new Option('No local models installed',''));
  options.push(...installed.map(model=>new Option(model,model)));
  if(value&&!installed.includes(value))options.push(new Option(value+' (not installed)',value));
  select.replaceChildren(...options);select.value=value|| (id==='local_model'?(installed[0]||''):'');
 }
}
async function refreshLocalModels(force=false){
 const url=$('local_url').value.trim();
 if(!force&&localModelsUrl===url&&Date.now()-localModelsLoadedAt<15000)return;
 const request=++localModelsRequest;localModelsUrl=url;localModelsLoadedAt=Date.now();
 $('local_refresh').disabled=true;$('local_models_message').textContent='Loading installed models from Ollama…';
 try{const result=await api('/api/local/models?url='+encodeURIComponent(url));if(request!==localModelsRequest||url!==$('local_url').value.trim())return;
 populateLocalModels(result.models);$('local_models_message').textContent=result.models.length?`${result.models.length} installed model${result.models.length===1?'':'s'} available. Refresh after downloading another model.`:'No local models installed on this Ollama server. Download a model with ollama pull, then refresh.';
 }catch(e){if(request!==localModelsRequest)return;localModelsLoadedAt=0;$('local_models_message').textContent='Could not load models. '+e.message}
 finally{if(request===localModelsRequest)$('local_refresh').disabled=false}
}
$('local_refresh').onclick=()=>refreshLocalModels(true);
$('local_url').onchange=()=>refreshLocalModels(true);
for(const id of ['local_model',...Object.keys(localTaskLabels).map(stage=>'lm-'+stage)])$(id).addEventListener('focus',()=>refreshLocalModels());
function localTaskModels(){return Object.fromEntries(Object.keys(localTaskLabels).map(stage=>[stage,$('lm-'+stage).value.trim()]))}
function localSettings(){return {url:$('local_url').value.trim(),model:$('local_model').value.trim(),context:+$('local_context').value}}
function showBackend(){const backend=$('backend').value;const local=['local','hybrid'].includes(backend);$('local_settings').classList.toggle('hidden',!local);$('m_write').disabled=backend!=='api';$('m_score').disabled=backend!=='api';for(const stage of ['write','repair'])$('lm-'+stage).disabled=backend==='hybrid';if(local)refreshLocalModels()}
$('backend').onchange=showBackend;
$('local_check').onclick=async()=>{const btn=$('local_check');btn.disabled=true;$('local_message').textContent='Checking Ollama…';try{const r=await api('/api/local/check',{local:localSettings(),local_models:localTaskModels(),backend:$('backend').value});populateLocalModels(r.models);$('local_message').textContent=r.message}catch(e){$('local_message').textContent=e.message}finally{btn.disabled=false}};
function narrationSettings(){return {backend:$('tts_backend').value,local_voice:$('tts_local_voice').value,edge_voice:$('tts_edge_voice').value,rate:$('tts_rate').value,speed:parseFloat($('tts_speed').value),pitch:parseFloat($('tts_pitch').value)}}
function selectValue(id,value){const el=$(id);if(![...el.options].some(o=>o.value===value))el.add(new Option(value,value));el.value=value}
let previewUrl=null;
$('tts_tiktok').onclick=()=>{$('tts_speed').value='1.3';$('tts_pitch').value='2';$('tts_rate').value='+0%';$('tts_message').textContent='TikTok voice selected: 1.3x, pitch +2, normal synthesis rate. Preview it, then Save settings.'};
$('tts_preview').onclick=async()=>{const btn=$('tts_preview');btn.disabled=true;$('tts_message').textContent='Generating preview…';try{
 const r=await fetch('/api/narration/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({narration:narrationSettings(),text:$('tts_text').value})});
 if(!r.ok){const e=await r.json();throw new Error(e.error||'Voice preview failed')}
 const blob=await r.blob();if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=URL.createObjectURL(blob);const audio=$('tts_audio');audio.src=previewUrl;audio.classList.remove('hidden');$('tts_message').textContent='Preview ready. Save settings to use this voice for videos.';audio.play().catch(()=>{});
 }catch(e){$('tts_message').textContent=e.message}finally{btn.disabled=false}};
async function loadSettings(){const s=(await api('/api/status')).settings;if(![...$('reject_retention_days').options].some(o=>+o.value===s.reject_retention_days))$('reject_retention_days').add(new Option(s.reject_retention_days+' days',s.reject_retention_days));$('reject_retention_days').value=s.reject_retention_days;for(const k of ['backend','pass_mean','premise_sim','samples_per_prompt','pairwise_rounds','pairwise_min_wins'])$(k).value=s[k];$('m_write').value=s.models.write;$('m_score').value=s.models.score;$('workers_s').value=s.workers;$('continuity').checked=s.continuity;$('engagement').checked=s.engagement;$('comment_bait').checked=s.comment_bait;
 for(const stage of Object.keys(localTaskLabels))selectValue('lm-'+stage,s.local_models?.[stage]||'');
 $('local_url').value=s.local.url;selectValue('local_model',s.local.model);selectValue('local_context',String(s.local.context));showBackend();
 $('tts_local_voice').replaceChildren(...Object.entries(s.local_voices).map(([value,label])=>new Option(label,value)));
 selectValue('tts_backend',s.narration.backend);selectValue('tts_local_voice',s.narration.local_voice);selectValue('tts_edge_voice',s.narration.edge_voice);selectValue('tts_rate',s.narration.rate);selectValue('tts_speed',String(s.narration.speed));selectValue('tts_pitch',String(s.narration.pitch));
 $('tts_status').textContent=s.kokoro_ready?'Local voice files are installed. Preview voices to choose the delivery you prefer.':'Local voice files are missing. Run .venv/bin/python scripts/setup_kokoro.py to install them.';
 $('env').textContent=`Story model: ${s.backend==='hybrid'?s.local.model+' + Claude Code':s.backend==='local'?s.local.model:s.backend==='cli'?'Claude Code default':s.model}. API key found: ${s.has_api_key?'yes':'no'}. Claude Code CLI found: ${s.has_claude_cli?'yes':'no'}. ffmpeg found: ${s.has_ffmpeg?'yes':'no'}. Footage files: ${s.footage_files}.`}
$('retention-prune').onclick=async()=>{const days=+$('reject_retention_days').value,msg=$('retention-msg');
 if(!days){msg.textContent='Choose a number of days first. "Forever" keeps every rejected draft.';return}
 try{const d=await api('/api/admin/retention?days='+days);if(!d.eligible){msg.textContent=`No rejected drafts are older than ${days} days.`;return}
  if(!confirm(`Remove ${d.eligible} rejected draft${d.eligible===1?'':'s'} older than ${days} days? A database backup is saved first. Approved stories are not touched.`))return;
  const r=await api('/api/admin/prune',{days});msg.textContent=`Removed ${r.removed} rejected draft${r.removed===1?'':'s'}. Backup: ${r.backup}`;if(cur==='library')loadStories()}catch(e){msg.textContent=e.message}};
$('ssave').onclick=async()=>{try{await api('/api/settings',{local:localSettings(),local_models:localTaskModels(),narration:narrationSettings(),backend:$('backend').value,reject_retention_days:+$('reject_retention_days').value,pass_mean:$('pass_mean').value,workers:$('workers_s').value,premise_sim:$('premise_sim').value,samples_per_prompt:$('samples_per_prompt').value,pairwise_rounds:$('pairwise_rounds').value,pairwise_min_wins:$('pairwise_min_wins').value,continuity:$('continuity').checked,engagement:$('engagement').checked,comment_bait:$('comment_bait').checked,models:{write:$('m_write').value,beats:$('m_write').value,score:$('m_score').value,compare:$('m_score').value,continuity:$('m_score').value}});$('setmsg').textContent='Saved to config.json';checkReadiness();setTimeout(()=>$('setmsg').textContent='',1500)}catch(e){$('setmsg').textContent=e.message}};
function iwords(){const n=($('ititle').value+' '+$('ibody').value).trim().split(/\s+/).filter(Boolean).length;$('iwords').textContent=n?`${n} words, about ${(n/wpm).toFixed(1)} min read aloud`+(n/wpm>2.95&&$('imode').value==='single'&&!$('iextraspeed').checked?' · full-length video; no extra speed-up':''):''}
$('ibody').oninput=iwords;$('ititle').oninput=iwords;
$('ifile').onchange=async()=>{const f=$('ifile').files[0];if(!f)return;const t=(await f.text()).trim();const i=t.indexOf('\n');
 if(i>0&&!$('ititle').value){$('ititle').value=t.slice(0,i).replace(/^#+\s*/,'').trim();$('ibody').value=t.slice(i+1).trim()}else $('ibody').value=t;iwords()};
async function importStory(render){try{const r=await api('/api/story/import',{genre:$('igenre').value,title:$('ititle').value,body:$('ibody').value,render,clean:$('iclean').checked,video_mode:$('imode').value,format:$('iformat').value,part_minutes:+$('ipartminutes').value,allow_extra_speedup:$('iextraspeed').checked});
 $('imsg').textContent=`Added as #${r.id}.`+(r.warnings.length?' '+r.warnings.join(' '):'')+(r.rendering?' Rendering: watch the Generate tab.':'');$('ititle').value='';$('ibody').value='';$('ifile').value='';iwords();loadStories();if(render)poll()}catch(e){$('imsg').textContent=e.message}}
function importMode(){const mode=$('imode').value,paired=mode==='pair';$('iformat').disabled=paired;if(paired)$('iformat').value='horizontal';$('ipartbox').classList.toggle('hidden',mode!=='split');const extra=mode==='single'&&$('iformat').value==='vertical';$('iextraspeed').disabled=!extra;if(!extra)$('iextraspeed').checked=false;$('imodehint').textContent=mode==='split'?'Keeps your configured voice speed. Every part opens with the title; later parts repeat ~10 seconds. Next-part captions appear for the final 3 seconds.':paired?'Landscape full video plus a vertical opening Short under 3 minutes. Keeps your configured voice speed. Set the Related video link in YouTube Studio.':$('iextraspeed').checked?'Tries to fit a Short by increasing speed within the existing limit. Very long stories can still exceed three minutes.':'Keeps your configured voice speed and the full story, with no time limit. A video over three minutes is a regular upload.';iwords()}
$('imode').onchange=importMode;$('iformat').onchange=importMode;$('iextraspeed').onchange=importMode;
$('vrenderimport').onclick=async()=>{try{await api('/api/story/render',{id:viewId});poll();show('generate')}catch(e){alert(e.message)}};
$('iadd').onclick=()=>importStory(true);$('iaddonly').onclick=()=>importStory(false);
async function checkReadiness(){
 const btn=$('ready-refresh');btn.disabled=true;$('ready-summary').textContent='Checking your setup…';
 try{const r=await api('/api/readiness');$('setup-badge').textContent=r.stories_ready&&r.videos_ready?'All set':'Needs attention';$('setup').open=!(r.stories_ready&&r.videos_ready);$('ready-summary').textContent=`Stories: ${r.stories_ready?'ready':'needs attention'} · Videos: ${r.videos_ready?'ready':'needs attention'}`;
 $('ready-checks').replaceChildren(...r.checks.map(c=>{const row=document.createElement('div');row.style.marginTop='12px';
 const title=document.createElement('strong');title.textContent=`${c.state==='ready'?'✓':c.state==='warning'?'○':'!'} ${c.name} — ${c.state==='warning'?'optional':c.state}`;if(c.state!=='ready')title.className='warn';
 const detail=document.createElement('div');detail.className='dim';detail.textContent=c.detail;row.append(title,detail);
 if(c.fix){const fix=document.createElement('div');fix.textContent=c.fix;fix.style.overflowWrap='anywhere';row.append(fix)}return row}));
 }catch(e){$('setup-badge').textContent='Check failed';$('setup').open=true;$('ready-summary').textContent='Could not check setup: '+e.message}finally{btn.disabled=false}}
$('ready-refresh').onclick=checkReadiness;$('ready-settings').onclick=()=>show('settings');
let videoLoaded=false,videoBase={},videoGenres={},videoDefaults={},videoKeys=[],videoPreviewUrl=null,previewTimer=null,previewBusy=false,previewDirty=false,previewRevision=0;
function videoValues(){const value={};for(const key of videoKeys){const el=$('va-'+key);if(!el)continue;value[key]=el.type==='checkbox'?el.checked:['range','number'].includes(el.type)?Number(el.value):el.value}return value}
function setVideoValues(value){for(const [key,v] of Object.entries(value)){const el=$('va-'+key);if(el){if(el.type==='checkbox')el.checked=v;else el.value=v}}videoLabels()}
function videoLabels(){document.querySelectorAll('[data-value]').forEach(el=>{const key=el.dataset.value,v=Number($('va-'+key).value);el.textContent=key.includes('scale')||key==='caption_outline'?v.toFixed(2)+'×':Math.round(v*100)+'%'})}
async function loadVideo(){if(videoLoaded)return;try{const s=(await api('/api/status')).settings;videoDefaults=s.video_defaults;videoKeys=Object.keys(s.video_defaults);videoBase=s.video;videoGenres=s.video_genres||{};for(const g of s.genres_list||[])$('va-genre').add(new Option(g+(videoGenres[g]?' · custom design':''),g));setVideoValues(s.video);for(const name of s.footage_choices)$('vp-footage').add(new Option(name,name));videoLoaded=true;queueVideoPreview();$('va-message').textContent='Saved designs apply to future renders. Existing videos keep their current appearance.'}catch(e){$('vp-message').textContent=e.message}}
function queueVideoPreview(){videoLabels();previewRevision++;clearTimeout(previewTimer);previewTimer=setTimeout(renderVideoPreview,550);$('va-message').textContent='Unsaved changes. Save video design to use these settings in renders.'}
async function renderVideoPreview(){if(!videoLoaded)return;if(previewBusy){previewDirty=true;return}previewBusy=true;previewDirty=false;const revision=previewRevision;$('vp-message').textContent='Rendering preview…';try{
 const r=await fetch('/api/video/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({video:videoValues(),format:$('vp-format').value,stage:$('vp-stage').value,title:$('vp-title').value,caption:$('vp-caption').value,footage:$('vp-footage').value,frame_at:Number($('vp-frame').value)})});
 if(!r.ok){const data=await r.json();throw new Error(data.error||'Preview failed')}
 const blob=await r.blob();if(revision!==previewRevision){previewDirty=true;return}const next=URL.createObjectURL(blob);$('vp-image').src=next;$('vp-image').classList.remove('hidden');$('vp-placeholder').classList.add('hidden');$('vp-framebox').style.aspectRatio=$('vp-format').value==='vertical'?'9 / 16':'16 / 9';$('vp-download').href=next;$('vp-download').classList.remove('hidden');if(videoPreviewUrl)URL.revokeObjectURL(videoPreviewUrl);videoPreviewUrl=next;$('vp-message').textContent='Preview updated. Fonts, colours and positions use the actual video renderer.';
 }catch(e){$('vp-message').textContent=e.message}finally{previewBusy=false;if(previewDirty)renderVideoPreview()}}
$('appearance-controls').addEventListener('input',e=>{if(e.target.id.startsWith('va-')||e.target.id.startsWith('vp-'))queueVideoPreview()});
$('appearance-controls').addEventListener('change',e=>{if(e.target.tagName==='SELECT')queueVideoPreview()});
$('vp-refresh').onclick=()=>{clearTimeout(previewTimer);renderVideoPreview()};
function genreLabels(){for(const o of $('va-genre').options)if(o.value)o.textContent=o.value+(videoGenres[o.value]?' · custom design':'')}
$('va-genre').onchange=()=>{const g=$('va-genre').value;setVideoValues({...videoBase,...(g?videoGenres[g]||{}:{})});$('va-reset').textContent=g?'Use the default design':'Reset design';
 $('va-genre-note').textContent=g?(videoGenres[g]?`${g} has its own design. Changes here only affect ${g} stories.`:`${g} uses the default design. Save changes to give it its own.`):'Pick a genre to give it its own card and captions. Genres without their own design use the default.';queueVideoPreview();$('va-message').textContent='Showing the saved design. Edit it, then save.'};
$('va-reset').onclick=()=>{const g=$('va-genre').value;setVideoValues(g?videoBase:videoDefaults);queueVideoPreview()};
$('va-save').onclick=async()=>{try{const g=$('va-genre').value;const r=await api('/api/settings',g?{video_genres:{[g]:videoValues()}}:{video:videoValues()});videoBase=r.settings.video;videoGenres=r.settings.video_genres||{};genreLabels();$('va-message').textContent=g?`Design for ${g} saved (${videoGenres[g]?'custom':'same as the default'}). It will be used the next time you render.`:'Video design saved. It will be used the next time you render.'}catch(e){$('va-message').textContent=e.message}};
$('vp-use-story').onclick=async()=>{if(!viewId){$('vp-message').textContent='Open a story in the Library first, then use this button.';return}try{const s=await api('/api/story?id='+viewId);$('vp-title').value=s.title.slice(0,300);$('vp-caption').value=s.body.split(/\s+/).slice(0,12).join(' ').slice(0,200);queueVideoPreview()}catch(e){$('vp-message').textContent=e.message}};

let liveModel={},liveConnected=false;
const stageNames={premises:'Premises',beats:'Story plan',write:'Draft',repair:'Corrections',continuity:'Continuity',score:'Scoring',compare:'Comparison',metadata:'Upload details'};
function liveReadable(text){if($('live-raw').checked)return text;const m=text.match(/"body"\s*:\s*"((?:\\.|[^"\\])*)/s);if(!m)return text;let body=m[1];if(body.endsWith('\\'))body=body.slice(0,-1);try{return JSON.parse('"'+body+'"')}catch(e){return body.replace(/\\n/g,'\n').replace(/\\"/g,'"')}}
function liveClock(){const d=liveModel;if(!d.started)return;const now=Date.now()/1000,elapsed=Math.floor((d.finished||now)-d.started),quiet=Math.max(0,Math.floor(now-d.updated));
 const words=[stageNames[d.stage]||d.stage,d.model,`${elapsed}s`,`${(d.characters||0).toLocaleString()} characters`];if(d.output_tokens!=null)words.push(`${d.output_tokens.toLocaleString()} output tokens`);if(['waiting','streaming'].includes(d.state))words.push(d.state==='waiting'?'Waiting for first output':`Last output ${quiet}s ago`);$('live-meta').textContent=words.join(' · ');
 $('live-note').textContent=d.error||(!liveConnected?'Reconnecting to the live feed. The batch continues on the server.':d.truncated?'Showing the latest 100,000 characters. The pipeline retains the full answer.':d.state==='waiting'?'The model is loading or processing its prompt; no answer text has arrived yet.':quiet>20&&d.state==='streaming'?'No new text recently. The model request is still open.':'Draft output is shown before quality checks. Prompts and model thinking are not displayed.')}
function renderLive(data){liveModel=data;const box=$('live-text'),follow=$('live-follow').checked&&box.scrollTop+box.clientHeight>=box.scrollHeight-50,scroll=box.scrollTop;
 const text=data.text||((data.state==='waiting')?'Waiting for the model’s first answer chunk…':'Start a batch to watch the local model write.');const display=liveReadable(text);if(box.textContent!==display){box.textContent=display;box.scrollTop=follow?box.scrollHeight:scroll}
 const labels={waiting:'Processing prompt',streaming:'Writing live',complete:'Response complete',error:'Request failed',stopped:'Stopped'};$('live-state').textContent=labels[data.state]||'Waiting for a batch';liveClock();renderStages()}
function renderStages(){const active=status?.job.phase==='videos'?'render':liveModel.stage;const stages=[['premises','Premises'],['beats','Plan'],['write','Draft'],['repair','Repair'],['continuity','Check'],['score','Score'],['compare','Compare'],['render','Video']];$('stage-strip').replaceChildren(...stages.map(([key,label])=>{const el=document.createElement('span');el.textContent=label;el.className=key===active?'active':'';if(key===active)el.setAttribute('aria-current','step');return el}))}
const outputFeed=new EventSource('/api/live');outputFeed.addEventListener('output',event=>{liveConnected=true;try{renderLive(JSON.parse(event.data))}catch(e){$('live-note').textContent='Could not read a live update. Waiting for the next one.'}});outputFeed.onopen=()=>{liveConnected=true;liveClock()};outputFeed.onerror=()=>{liveConnected=false;$('live-state').textContent='Reconnecting…';liveClock()};
$('live-raw').onchange=()=>renderLive(liveModel);$('live-follow').onchange=()=>{if($('live-follow').checked)$('live-text').scrollTop=$('live-text').scrollHeight};$('live-copy').onclick=async()=>{try{await navigator.clipboard.writeText($('live-text').textContent);$('live-copy').textContent='Copied';setTimeout(()=>$('live-copy').textContent='Copy',1200)}catch(e){$('live-note').textContent='Select the output text to copy it.'}};
setInterval(liveClock,1000);renderStages();

show('generate');poll();checkReadiness();
</script></body></html>
"""


def main():
    ap = argparse.ArgumentParser(description="Local web UI for story_engine.py")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    Handler.allowed_hosts = {f"127.0.0.1:{args.port}", f"localhost:{args.port}"}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Story Engine UI running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        server.server_close()
        shutdown_jobs()


def shutdown_jobs(wait=30):
    """Ask a running job to stop cleanly before the process exits (the job thread is a daemon)."""
    stop_all()
    thread = JOB_THREAD["thread"]
    if thread is not None and thread.is_alive():
        print(f"Asking the running job to stop (waiting up to {wait} s). An unfinished video is never left under its final name.")
        thread.join(wait)


if __name__ == "__main__":
    main()
