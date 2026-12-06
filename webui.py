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
import sqlite3
import subprocess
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


def move_queued(job_id, direction):
    """Move a waiting job one place up or down. Returns True if it moved."""
    if direction not in ("up", "down"):
        raise ValueError("Choose up or down.")
    with JOB_LOCK:
        at = next((i for i, spec in enumerate(QUEUE) if spec["id"] == job_id), None)
        to = None if at is None else at + (-1 if direction == "up" else 1)
        if to is None or not 0 <= to < len(QUEUE):
            return False
        QUEUE[at], QUEUE[to] = QUEUE[to], QUEUE[at]
        return True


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
        rows = con.execute("SELECT id, created, genre, title, length(body), scores, human_rating, status, premise FROM stories "
                           "WHERE status='approved' OR (? AND status LIKE 'rejected:%') ORDER BY id DESC",
                           (include_rejected,)).fetchall()
        words = _word_counts(con, [(r[0], r[4]) for r in rows])
    finally:
        con.close()
    videos = naming.index(vs.VIDEO_DIR, ".mp4")
    uploads = upload_states()
    out = []
    for i, created, genre, title, _, scores, rating, status, premise in rows:
        sc = json.loads(scores or "{}")
        review = sc.get("human_review") if isinstance(sc.get("human_review"), dict) else {}
        row = {"id": i, "created": created, "genre": genre, "title": title, "words": words.get(i, 0),
               "scores": sc, "model_mean": model_mean(sc), "human_rating": rating, "status": status,
               "has_video": i in videos, "decision": review.get("decision"),
               "group": " ".join(str(premise or "").lower().split())[:200] or None}
        row["lifecycle"] = lifecycle(row, uploads.get(i))
        out.append(row)
    return out


def upload_states():
    """story id -> upload status, read-only. Empty when nothing has been queued for upload yet."""
    con = db()
    try:
        return dict(con.execute("SELECT story_id, status FROM uploads WHERE platform=?", (publisher.PLATFORM,)).fetchall())
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def needs_review(row):
    """Waiting on a person: approved by the engine, not yet rated, and no decision made."""
    return row["status"] == "approved" and row["human_rating"] is None and not row.get("decision")


def lifecycle(row, upload=None):
    """The single status every screen shows: one of the names in web/js/ui.js STATES."""
    if row["status"].startswith("rejected:"):
        return "rejected"
    if needs_review(row):
        return "needs_review"
    if upload == "uploaded":
        return "uploaded"
    if upload == "failed":
        return "failed"
    if upload == "approved":
        return "queued"
    return "ready" if row["has_video"] else "approved"


STORY_SORTS = ("id", "title", "genre", "words", "model_mean", "human_rating", "has_video", "status")


def query_stories(params):
    """One page of the Library: optional search text, genre and video filters, and a sort column."""
    rows = list_stories(include_rejected=True)
    if not params.get("show"):  # rejected drafts appear only when asked for ("all" or "rejected")
        rows = [r for r in rows if r["status"] == "approved"]
    everything = len(rows)
    by_state = dict(Counter(r["lifecycle"] for r in rows))
    counts = {"review": sum(needs_review(r) for r in rows),
              "render": sum(r["status"] == "approved" and not r["has_video"] for r in rows),
              "export": sum(bool(r["has_video"]) for r in rows)}
    text = str(params.get("q") or "").strip().lower()
    if text:
        rows = [r for r in rows if text in (r["title"] or "").lower() or text.lstrip("#") == str(r["id"])]
    if params.get("genre"):
        rows = [r for r in rows if r["genre"] == params["genre"]]
    show = params.get("show") or "all"
    tests = {"rejected": lambda r: r["status"].startswith("rejected:"), "approved": lambda r: r["status"] == "approved",
             "unrated": needs_review,
             "missing": lambda r: r["status"] == "approved" and not r["has_video"], "ready": lambda r: r["has_video"]}
    if show in tests:
        rows = [r for r in rows if tests[show](r)]
    if params.get("lifecycle"):  # comma separated lifecycle names, for the Library tabs
        allowed = {name for name in str(params["lifecycle"]).split(",") if name}
        rows = [r for r in rows if r["lifecycle"] in allowed]
    if params.get("video") in ("yes", "no"):
        rows = [r for r in rows if r["has_video"] == (params["video"] == "yes")]
    key = params.get("sort") if params.get("sort") in STORY_SORTS else "id"
    descending = params.get("dir") != "asc"
    known = [r for r in rows if r[key] is not None]
    known.sort(key=lambda r: r[key].lower() if isinstance(r[key], str) else r[key], reverse=descending)
    rows = known + [r for r in rows if r[key] is None]  # unrated or unscored stories always go last
    if params.get("group") == "premise":  # several attempts at one premise show as its newest attempt plus a count
        seen, collapsed = {}, []
        for r in rows:
            first = seen.get(r["group"]) if r["group"] else None
            if first is None:
                first = dict(r, attempts=1, attempt_ids=[r["id"]])
                collapsed.append(first)
                if r["group"]:
                    seen[r["group"]] = first
            else:
                first["attempts"] += 1
                first["attempt_ids"].append(r["id"])
        rows = collapsed
    per = min(200, max(10, int(params.get("per") or 50)))
    pages = max(1, math.ceil(len(rows) / per))
    page = min(pages, max(1, int(params.get("page") or 1)))
    return {"rows": rows[(page - 1) * per: page * per], "total": len(rows), "everything": everything,
            "page": page, "pages": pages, "per": per, "counts": counts, "lifecycles": by_state, "sort": key, "dir": "desc" if descending else "asc"}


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
    story = {"id": r[0], "genre": r[1], "premise": r[2], "twist": r[3], "title": r[4], "body": r[5],
            "scores": json.loads(r[6] or "{}"), "words": len(r[5].split()), "human_rating": r[7],
            "has_video": video is not None, "video_meta": meta,
            "video_file": video.name if video else None,
            "file_stem": naming.stem(r[0], r[1], r[4]), "status": r[8]}
    review = story["scores"].get("human_review")
    story["decision"] = review.get("decision") if isinstance(review, dict) else None
    story["human_review"] = review if isinstance(review, dict) else None
    story["lifecycle"] = lifecycle(story, upload_states().get(sid))
    return story



DECISIONS = {"approve": None, "needs_work": "rejected:needs_work", "reject": "rejected:human"}


REASON_MAX = 8


def clean_reasons(reasons):
    """Short labels a person picked for a rejection (for example "weak hook"). At most a handful, each under 40 characters."""
    if reasons in (None, ""):
        return []
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        raise ValueError("Reasons must be a list of short labels.")
    out = []
    for r in reasons:
        r = " ".join(r.split())[:40]
        if r and r not in out:
            out.append(r)
    return out[:REASON_MAX]


def decide_story(sid, decision, note="", rating=None, reasons=None):
    """A person's call on an engine-approved story. Approve keeps it (with an optional rating); Needs work and Reject move it
    to the Library as a rejected draft. Everything needed to undo is saved with the decision. "undo" puts it back."""
    note = str(note or "").strip()[:500]
    reasons = clean_reasons(reasons)
    if decision != "undo" and decision not in DECISIONS:
        raise ValueError("Choose approve, needs_work, reject or undo.")
    if rating is not None:
        rating = float(rating)
        if not 1 <= rating <= 10:
            raise ValueError("Rating must be between 1 and 10.")
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT status, scores, human_rating FROM stories WHERE id=?", (sid,)).fetchone()
        if not row:
            raise ValueError("Story not found.")
        status, raw, previous_rating = row
        scores = json.loads(raw or "{}")
        review = scores.get("human_review") if isinstance(scores.get("human_review"), dict) else None
        if decision == "undo":
            if not review:
                raise ValueError("There is no decision to undo on this story.")
            con.execute("UPDATE stories SET status=?, human_rating=?, scores=? WHERE id=?",
                        (review["previous_status"], review.get("previous_rating"),
                         json.dumps({k: v for k, v in scores.items() if k != "human_review"}), sid))
            con.commit()
            if review.get("publish_was"):
                _set_upload(sid, review["publish_was"], ("skipped",))
            se.audit_event("human_decision_undone", story_id=sid, decision=review.get("decision"))
            return
        if status != "approved":
            raise ValueError("Only stories the engine approved can be reviewed here. Rescue a rejected draft from the Library first.")
        if review:
            raise ValueError("A decision is already saved for this story. Undo it first.")
        entry = {"decision": decision, "note": note, "reasons": reasons, "at": time.time(), "previous_status": status, "previous_rating": previous_rating}
        new_status = DECISIONS[decision] or status
        if decision != "approve":
            entry["publish_was"] = _upload_status(sid)
        scores["human_review"] = entry
        con.execute("UPDATE stories SET status=?, human_rating=?, scores=? WHERE id=?",
                    (new_status, rating if rating is not None else previous_rating, json.dumps(scores), sid))
        con.commit()
    finally:
        con.close()
    if decision != "approve" and entry.get("publish_was") in ("review", "approved"):
        _set_upload(sid, "skipped", ("review", "approved"))  # a rejected story must never be uploaded
    se.audit_event("human_decision", story_id=sid, decision=decision, note=note, reasons=reasons)


def _upload_status(sid):
    return upload_states().get(sid)


def _set_upload(sid, status, only):
    con = publisher.open_db(se.DB_PATH)
    try:
        publisher.set_status(con, [sid], status, only)
    finally:
        con.close()


POSTERS = {}  # story id -> (video mtime, jpeg bytes): grabbing a frame costs an ffmpeg run, so keep the last few


def poster_image(sid):
    """A frame from the rendered video, or None when there is no video or ffmpeg cannot read it."""
    video = video_path(sid)
    if not video:
        return None
    stamp = video.stat().st_mtime
    if POSTERS.get(sid, (None,))[0] == stamp:
        return POSTERS[sid][1]
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", str(video), "-frames:v", "1",
           "-vf", "scale=270:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not out:
        return None
    if len(POSTERS) > 200:
        POSTERS.clear()
    POSTERS[sid] = (stamp, out)
    return out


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
            scores.pop("human_review", None)  # a rescued draft returns to the Review inbox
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
        se.apply_voice_speed(vs.NARRATION["speed"])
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
        if "Cache-Control" not in (extra or {}):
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
            if u.path == "/":
                return self._send(301, "", "text/plain", {"Location": "/app/"})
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
            if u.path == "/api/poster":
                image = poster_image(int(q["id"]))
                return self._send(200, image, "image/jpeg", {"Cache-Control": "private, max-age=3600"}) if image \
                    else self._send(404, "No poster", "text/plain")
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
            if path == "/api/story/decision":
                decide_story(int(d["id"]), d.get("decision"), d.get("note"), d.get("rating"), d.get("reasons"))
                return self._json({"ok": True, "story": get_story(int(d["id"])), "calibration": calibration()})
            if path == "/api/story/rating":
                set_rating(int(d["id"]), d.get("rating"))
                return self._json({"ok": True, "calibration": calibration()})
            if path == "/api/stop":
                stop_all()
                JOB["stopping"] = JOB.get("running", False)
                return self._json({"ok": True})
            if path == "/api/queue/remove":
                return self._json({"ok": remove_queued(int(d["id"])), "queue": queue_view()})
            if path == "/api/queue/move":
                return self._json({"ok": move_queued(int(d["id"]), d.get("direction")), "queue": queue_view()})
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


def main():
    ap = argparse.ArgumentParser(description="Local web UI for story_engine.py")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    Handler.allowed_hosts = {f"127.0.0.1:{args.port}", f"localhost:{args.port}"}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/app/"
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
