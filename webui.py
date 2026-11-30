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
import threading
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import admin
import analytics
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
    def __init__(self):
        self.lines, self._partial, self.lock = [], "", threading.Lock()
        self.events, self.counts, self.sequence = [], Counter(), 0

    def write(self, text):
        with self.lock:
            self._partial += text
            while "\n" in self._partial:
                line, self._partial = self._partial.split("\n", 1)
                se.audit_event("pipeline_log", line=line)
                self.lines.append(line)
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

    def reset(self):
        with self.lock:
            self.lines, self._partial = [], ""
            self.events, self.counts, self.sequence = [], Counter(), 0

    def tail(self, n=400):
        with self.lock:
            return list(self.lines[-n:])


    def activity(self):
        with self.lock:
            return {"events": list(self.events[-400:]), "counts": dict(self.counts)}

    def since(self, after):
        """Events newer than `after` (the last id the page has), so polling only sends what changed."""
        with self.lock:
            fresh = [e for e in self.events if e["id"] > after] if 0 < after <= self.sequence else self.events[-400:]
            return {"events": fresh[-400:], "counts": dict(self.counts), "sequence": self.sequence}


LOG = LogBuf()
LIVE = LiveOutput()
JOB = {"running": False, "phase": "", "genre": "", "count": 0, "words": 0, "workers": 1, "made": 0, "error": ""}
JOB_LOCK = threading.Lock()
STATS_LOCK = threading.Lock()   # one YouTube stats refresh at a time


def job_main(genre, count, words, workers, render, fmt, ask_style=None, split_minutes=0, video_ids=None, fit_to_short=None):
    """Write stories (count > 0), then optionally render videos for every story that has none yet."""
    previous_observer = se.LOCAL_STREAM_OBSERVER
    se.LOCAL_STREAM_OBSERVER = LIVE.update
    with contextlib.redirect_stdout(LOG), contextlib.redirect_stderr(LOG):
        try:
            se.audit_event("job_started", genre=genre, count=count, words=words, render=render, format=fmt, video_ids=video_ids)
            if count:
                JOB["phase"] = "stories"
                JOB["made"] = se.run(genre, count, words, db_path=se.DB_PATH, workers=workers, ask_style=ask_style)
            if render and not se.STOP.is_set():
                JOB["phase"] = "videos"
                print("\n--- rendering videos ---")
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


def upload_main():
    """Upload the approved videos that are due (publisher.run_queue), with output captured for the activity feed."""
    with contextlib.redirect_stdout(LOG), contextlib.redirect_stderr(LOG):
        try:
            JOB["phase"] = "uploads"
            cfg = publisher.settings()
            con = publisher.open_db()
            try:
                JOB["made"] = len(publisher.run_queue(con, publisher.upload_youtube, cfg, video_dir=vs.VIDEO_DIR))
            finally:
                con.close()
        except publisher.SetupError as e:
            JOB["error"] = f"{e} Sign in with: .venv/bin/python publisher.py auth youtube"
            print(f"[error] {JOB['error']}")
        except Exception as e:  # shown in the UI log
            JOB["error"] = str(e)
            print(f"[error] {e}")
    with JOB_LOCK:
        JOB["running"] = False
        JOB["finished"] = time.time()
        JOB["phase"] = ""


def launch(target, args=(), **fields):
    with JOB_LOCK:
        if JOB["running"]:
            raise ValueError("A job is already running. Wait for it to finish or stop it first.")
        LOG.reset()
        LIVE.reset()
        se.STOP.clear()
        JOB.update(started=time.time(), finished=None, stopping=False, running=True, phase="", genre="", count=0,
                   words=0, workers=1, made=0, error="", kind="batch")
        JOB.update(fields)
        threading.Thread(target=target, args=args, daemon=True).start()


def start_job(genre, count, words, workers, render=False, fmt="vertical", ask_style=None, split_minutes=0, video_ids=None, fit_to_short=None):
    split_minutes = float(split_minutes or 0)
    if not math.isfinite(split_minutes) or split_minutes < 0 or split_minutes > 40 or 0 < split_minutes < 0.5:
        raise ValueError("Part length must be between 0.5 and 40 minutes, or 0 to disable splitting.")
    if fmt == "youtube_pair" and split_minutes:
        raise ValueError("Choose either YouTube full video + Short or split story parts.")
    launch(job_main, (genre, count, words, workers, render, fmt, ask_style, split_minutes, video_ids, fit_to_short),
           genre=genre, count=count, words=words, workers=workers, kind="batch" if count else "render")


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


def story_stats(con, sid=None):
    """Latest YouTube stats by story id (all stories, or one). Empty before the first refresh."""
    try:
        rows = con.execute("SELECT story_id, views, avg_view_pct, avg_view_duration, likes, fetched FROM video_stats "
                           "WHERE platform='youtube'" + (" AND story_id=?" if sid is not None else ""),
                           (() if sid is None else (sid,))).fetchall()
    except Exception:  # no video_stats table yet: stats were never fetched
        return {}
    return {r[0]: {"views": r[1], "avg_view_pct": r[2], "avg_view_duration": r[3], "likes": r[4], "fetched": r[5]}
            for r in rows}


def stats_summary():
    con = analytics.open_db(se.DB_PATH)
    try:
        return analytics.summary(con, vs.VIDEO_DIR)
    finally:
        con.close()


def refresh_stats(force=False):
    if not STATS_LOCK.acquire(blocking=False):
        raise ValueError("Stats are already being fetched. Wait a moment and try again.")
    try:
        con = analytics.open_db(se.DB_PATH)
        notes = []
        try:
            analytics.refresh(con, force=force, log=notes.append)
        finally:
            con.close()
        return {"ok": True, "message": " ".join(n.replace("[warn] ", "").replace("[stats] ", "") for n in notes),
                **stats_summary()}
    finally:
        STATS_LOCK.release()




def fill_words(con, sid):
    """Word count for a row saved without one (direct inserts); stored for next time."""
    r = con.execute("SELECT body FROM stories WHERE id=?", (sid,)).fetchone()
    n = len((r[0] or "").split()) if r else 0
    con.execute("UPDATE stories SET words=? WHERE id=?", (n, sid))
    return n


def list_stories(include_rejected=False):
    con = db()
    rows = con.execute(
        "SELECT id, created, genre, title, words, scores, human_rating, status FROM stories "
        "WHERE status='approved' OR (? AND status LIKE 'rejected:%') ORDER BY id DESC",
        (include_rejected,)
    ).fetchall()
    try:
        uploads = dict(con.execute("SELECT story_id, status FROM uploads WHERE platform=?", (publisher.PLATFORM,)).fetchall())
    except sqlite3.OperationalError:  # no uploads table yet: nothing has been queued
        uploads = {}
    stats = story_stats(con)
    rows = [(i, c, g, t, w if w is not None else fill_words(con, i), sc, r, st)
            for i, c, g, t, w, sc, r, st in rows]
    con.commit()
    con.close()
    out = []
    for i, created, genre, title, words, scores, rating, status in rows:
        sc = json.loads(scores or "{}")
        out.append({"id": i, "created": created, "genre": genre, "title": title, "words": words,
                    "scores": sc, "model_mean": model_mean(sc), "human_rating": rating, "status": status,
                    "has_video": video_path(i) is not None, "upload": uploads.get(i),
                    "views": (stats.get(i) or {}).get("views")})
    return out


UPLOAD_STATUSES = ("approved", "skipped", "review")


def list_uploads():
    """The YouTube review queue (publisher.py), with each video's upload title and length."""
    cfg = publisher.settings()
    con = publisher.open_db()
    try:
        publisher.sync_queue(con, cfg["require_review"], vs.VIDEO_DIR)  # idempotent: queues newly rendered videos
        rows = con.execute(
            "SELECT u.story_id, u.status, u.attempts, u.remote_id, u.error, u.queued, u.uploaded, s.title, s.genre, s.scores "
            "FROM uploads u LEFT JOIN stories s ON s.id=u.story_id WHERE u.platform=? ORDER BY u.story_id DESC",
            (publisher.PLATFORM,)).fetchall()
        recent = publisher.uploaded_recently(con, time.time())
    finally:
        con.close()
    items = []
    for sid, status, attempts, remote, error, queued, uploaded, title, genre, scores in rows:
        meta = {}
        meta_file = naming.find(vs.VIDEO_DIR, sid, ".json")
        if meta_file:
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except ValueError:
                pass
        try:
            sc = json.loads(scores or "{}")
        except ValueError:
            sc = {}
        items.append({"id": sid, "status": status, "model_mean": model_mean(sc if isinstance(sc, dict) else {}), "attempts": attempts or 0, "remote_id": remote, "error": error,
                      "queued": queued, "uploaded": uploaded, "title": title or meta.get("title") or f"Story {sid}",
                      "genre": genre, "upload_title": meta.get("upload_title") or meta.get("title") or title,
                      "duration": meta.get("duration"), "format": meta.get("format")})
    return {"items": items, "max_per_day": cfg["max_per_day"], "uploaded_24h": recent,
            "privacy": cfg["youtube"]["privacy"], "require_review": cfg["require_review"],
            "client_ready": publisher.CLIENT_FILE.is_file(), "signed_in": publisher.TOKEN_FILE.is_file(),
            "max_attempts": publisher.MAX_ATTEMPTS}


def set_upload_status(ids, status):
    if status not in UPLOAD_STATUSES:
        raise ValueError("Choose approve, skip or back to review.")
    if not isinstance(ids, list) or not ids or len(ids) > 1000:
        raise ValueError("Choose at least one video.")
    with JOB_LOCK:
        if JOB["running"] and JOB.get("kind") == "upload":
            raise ValueError("The upload queue cannot change while uploads are running. Wait for them to finish.")
    con = publisher.open_db()
    try:
        return publisher.set_status(con, [int(i) for i in ids], status)
    finally:
        con.close()


def get_story(sid):
    con = db()
    r = con.execute("SELECT id, genre, premise, twist, title, body, scores, human_rating, status, words FROM stories WHERE id=?", (sid,)).fetchone()
    stats = story_stats(con, sid).get(sid)
    con.close()
    if not r:
        return None
    meta = None
    mp = video_path(sid).with_suffix(".json") if video_path(sid) else None
    if mp and mp.is_file():
        try:
            meta = json.loads(mp.read_text())
        except ValueError:
            pass
    return {"id": r[0], "genre": r[1], "premise": r[2], "twist": r[3], "title": r[4], "body": r[5],
            "scores": json.loads(r[6] or "{}"), "words": r[9] if r[9] is not None else len((r[5] or "").split()), "human_rating": r[7],
            "has_video": video_path(sid) is not None, "video_meta": meta,
            "video_file": video_path(sid).name if video_path(sid) else None,
            "file_stem": naming.stem(r[0], r[1], r[4]), "status": r[8], "stats": stats}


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


def settings():
    return {
        "backend": se.BACKEND,
        "local": {"url": se.LOCAL_URL, "model": se.LOCAL_MODEL, "context": se.LOCAL_CONTEXT},
        "local_models": dict(se.LOCAL_MODELS),
        "narration": dict(vs.NARRATION),
        "video": dict(vs.APPEARANCE),
        "video_defaults": dict(video_appearance.DEFAULTS),
        "footage_choices": [p.name for p in vs.list_files(vs.FOOTAGE_DIR, vs.VIDEO_EXT) if not p.is_symlink()],
        "avatar": avatar_info(),
        "graphic_choices": vs.graphic_choices(),
        "local_voices": dict(vs.local_tts.VOICES),
        "kokoro_ready": vs.local_tts.ready(),
        "pass_mean": se.PASS_MEAN,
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
        "has_claude_cli": bool(shutil.which("claude")),
        "has_ffmpeg": bool(shutil.which("ffmpeg")),
        "footage_files": len(vs.list_files(vs.FOOTAGE_DIR, vs.VIDEO_EXT)),
    }


AVATAR_MAX_BYTES = 4_000_000


def avatar_info():
    path = vs.avatar_file()
    return {"exists": path is not None, "name": path.name if path else None,
            "uploaded": path is not None and path == vs.ASSETS_DIR / "avatar.png"}


def save_avatar(data_url):
    """Store an uploaded image as assets/avatar.png: decoded, checked by Pillow, cropped square and resized."""
    import base64
    if not isinstance(data_url, str) or not data_url.startswith("data:image/"):
        raise ValueError("Choose a PNG, JPEG or WebP image.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except (IndexError, ValueError):
        raise ValueError("The image could not be read. Choose the file again.") from None
    if len(raw) > AVATAR_MAX_BYTES:
        raise ValueError("The image is over 4 MB. Choose a smaller one.")
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("Install Pillow to use an avatar: .venv/bin/pip install pillow") from None
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ("PNG", "JPEG", "WEBP"):
            raise ValueError()
        img = img.convert("RGBA")
    except Exception:
        raise ValueError("That file is not a PNG, JPEG or WebP image.") from None
    side = min(img.size)
    img = img.crop(((img.width - side) // 2, (img.height - side) // 2, (img.width + side) // 2, (img.height + side) // 2))
    vs.ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    img.resize((512, 512), Image.LANCZOS).save(vs.ASSETS_DIR / "avatar.png")
    return avatar_info()


GRAPHIC_MAX_BYTES = 8_000_000
GRAPHIC_MAX_SIDE = 2160   # larger than any video frame, so a full-frame overlay stays sharp
GRAPHIC_MAX_FILES = 60


def save_graphic(data_url, filename):
    """Store an uploaded overlay, frame or card background in assets/graphics/ as a PNG, keeping transparency."""
    import base64
    if not isinstance(data_url, str) or not data_url.startswith("data:image/"):
        raise ValueError("Choose a PNG, WebP or JPEG image.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except (IndexError, ValueError):
        raise ValueError("The image could not be read. Choose the file again.") from None
    if len(raw) > GRAPHIC_MAX_BYTES:
        raise ValueError("The image is over 8 MB. Choose a smaller one.")
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("Install Pillow to use custom graphics: .venv/bin/pip install pillow") from None
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ("PNG", "JPEG", "WEBP"):
            raise ValueError()
        img = img.convert("RGBA")
    except Exception:
        raise ValueError("That file is not a PNG, WebP or JPEG image.") from None
    folder = vs.ASSETS_DIR / "graphics"
    if len(vs.graphic_choices()) >= GRAPHIC_MAX_FILES:
        raise ValueError(f"There are already {GRAPHIC_MAX_FILES} graphics. Delete some you no longer use first.")
    img.thumbnail((GRAPHIC_MAX_SIDE, GRAPHIC_MAX_SIDE), Image.LANCZOS)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(str(filename or "")).stem).strip("-._")[:40] or "graphic"
    name, n = f"{stem}.png", 2
    while (folder / name).exists() or (folder / name).is_symlink():
        name, n = f"{stem}-{n}.png", n + 1
    folder.mkdir(parents=True, exist_ok=True)
    img.save(folder / name)
    return name


def delete_graphic(name):
    path = vs.graphic_file(name)
    if path is None:
        raise ValueError("That graphic is not in the assets/graphics folder.")
    path.unlink()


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
    if narration is not None:
        vs.NARRATION.update(narration)
    if d.get("backend") in ("api", "cli", "local", "hybrid"):
        se.BACKEND = d["backend"]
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
            if u.path == "/":
                return self._send(200, page(), "text/html")
            if u.path == "/api/live":
                return self._live_output()
            if u.path == "/api/model-logs.zip":
                with tempfile.TemporaryDirectory(prefix="model-logs-export-") as folder:
                    target = Path(folder) / "model-logs.zip"
                    model_audit.export(se.OUT_DIR, target)
                    return self._file(target, "application/zip")
            if u.path == "/api/log.txt":
                return self._send(200, "\n".join(LOG.tail(2000)), "text/plain",
                                  {"Content-Disposition": 'attachment; filename="story-engine.log"'})
            if u.path == "/api/readiness":
                return self._json(readiness.check(se, vs))
            if u.path == "/api/local/models":
                url = q.get("url", se.LOCAL_URL)
                return self._json({"models": se.local_story.installed_models(url)})
            if u.path == "/api/status":
                return self._json({"job": JOB, "log": LOG.tail(), "settings": settings(), "genres": list(se.GENRES),
                                   "wpm": se.WPM, "activity": LOG.activity(), "model_activity": LIVE.snapshot(include_text=False)})
            if u.path == "/api/job":  # light, frequent poll: job state plus only the new activity events
                after = int(q.get("after", 0) or 0)
                body = {"job": JOB, "wpm": se.WPM, "model_activity": LIVE.snapshot(include_text=False), **LOG.since(after)}
                if q.get("log"):
                    body["log"] = LOG.tail()
                return self._json(body)
            if u.path == "/api/video/avatar":
                path = vs.avatar_file()
                if not path:
                    return self._send(404, "Not found", "text/plain")
                return self._file(path, "image/png" if path.suffix.lower() == ".png" else "image/jpeg")
            if u.path == "/api/video/graphic":
                path = vs.graphic_file(q.get("name", ""))
                if not path:
                    return self._send(404, "Not found", "text/plain")
                return self._file(path, "image/webp" if path.suffix.lower() == ".webp" else "image/png")
            if u.path == "/api/uploads":
                return self._json(list_uploads())
            if u.path == "/api/admin/inventory":
                return self._json({"inventory": admin.inventory(admin.Locations()), "running": JOB["running"],
                                   "confirm": admin.CONFIRM_WORD})
            if u.path == "/api/calibration":
                return self._json(calibration())
            if u.path == "/api/analytics":
                return self._json(stats_summary())
            if u.path == "/api/stories":
                return self._json(list_stories(include_rejected=True))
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
                png, layout = video_preview.render_preview_layout(d)
                # where each element sits, for the clickable preview (JSON is ASCII-escaped, so header-safe)
                return self._send(200, png, "image/png", {"X-Preview-Layout": json.dumps(layout)})
            if path == "/api/video/avatar":
                ensure_not_running("Changing the avatar")
                return self._json({"ok": True, "avatar": save_avatar(d.get("image"))})
            if path == "/api/video/avatar/delete":
                ensure_not_running("Changing the avatar")
                (vs.ASSETS_DIR / "avatar.png").unlink(missing_ok=True)
                return self._json({"ok": True, "avatar": avatar_info()})
            if path == "/api/video/graphic":
                ensure_not_running("Adding a graphic")
                name = save_graphic(d.get("image"), d.get("name"))
                return self._json({"ok": True, "name": name, "graphics": vs.graphic_choices()})
            if path == "/api/video/graphic/delete":
                ensure_not_running("Deleting a graphic")
                delete_graphic(d.get("name", ""))
                return self._json({"ok": True, "graphics": vs.graphic_choices()})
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
                start_job(genre, count, words, workers, render=bool(d.get("render")), fmt=fmt,
                          ask_style=d.get("ask_style") if d.get("ask_style") in se.ASK_STYLES else None,
                          split_minutes=d.get("split_minutes", 0))
                return self._json({"ok": True})
            if path == "/api/story/import":
                options = import_video_options(d)
                title, body = str(d.get("title") or "").strip(), str(d.get("body") or "")
                if not title:  # allow pasting a whole file: headline on line one
                    title, body = se.parse_story_file(body)
                sid, warn = se.import_story(d.get("genre", ""), title, body)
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
                        start_job("", 0, 0, 1, render=True, video_ids=[sid], **options)
                        rendering = True
                    except ValueError:
                        warn.append("The story and render choices are saved. When the current job finishes, open this story and click 'Render saved choices'.")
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
                start_job("", 0, 0, 1, render=True, video_ids=[story["id"]], **options)
                return self._json({"ok": True})
            if path == "/api/render":
                fmt = d.get("format") if d.get("format") in (*vs.FORMATS, "youtube_pair") else "vertical"
                start_job("", 0, 0, 1, render=True, fmt=fmt, split_minutes=d.get("split_minutes", 0))
                return self._json({"ok": True})
            if path == "/api/uploads/status":
                changed = set_upload_status(d.get("ids"), d.get("status"))
                return self._json({"ok": True, "changed": changed, **list_uploads()})
            if path == "/api/uploads/run":
                launch(upload_main, kind="upload")
                return self._json({"ok": True})
            if path == "/api/story/rating":
                set_rating(int(d["id"]), d.get("rating"))
                return self._json({"ok": True, "calibration": calibration()})
            if path == "/api/analytics/refresh":
                return self._json(refresh_stats(bool(d.get("force"))))
            if path == "/api/stop":
                se.STOP.set()
                JOB["stopping"] = JOB.get("running", False)
                return self._json({"ok": True})
            if path == "/api/story/delete":
                delete_story(int(d["id"]))
                return self._json({"ok": True})
            if path == "/api/sample":
                return self._json({"ok": True, "name": add_sample(d.get("genre", ""), d.get("text", ""))})
            if path == "/api/sample/delete":
                safe_sample_path(d["name"]).unlink(missing_ok=True)
                return self._json({"ok": True})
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
                keys = ("backend", "local", "local_models", "narration", "video", "pass_mean", "premise_sim",
                        "samples_per_prompt", "workers", "models", "pairwise_rounds",
                        "pairwise_min_wins", "continuity", "engagement", "comment_bait")
                current = settings()
                app_config.save({key: current[key] for key in keys})
                return self._json({"ok": True, "settings": settings()})
            return self._send(404, "Not found", "text/plain")
        except Exception as e:
            return self._json({"error": str(e)}, 400)


UI_DIR = Path(__file__).resolve().parent / "ui"


def page():
    """The single-page UI: ui/index.html with ui/app.css and ui/app.js inlined. Re-read per request so edits show on reload."""
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    css = (UI_DIR / "app.css").read_text(encoding="utf-8")
    js = (UI_DIR / "app.js").read_text(encoding="utf-8")
    return html.replace("/*APP_CSS*/", css).replace("/*APP_JS*/", js)


PAGE = page()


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


if __name__ == "__main__":
    main()
