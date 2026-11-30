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
import time
from datetime import datetime
from collections import Counter
import log_events
import os
import re
import shutil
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
import readiness
import story_engine as se
import video_stage as vs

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


LOG = LogBuf()
JOB = {"running": False, "phase": "", "genre": "", "count": 0, "words": 0, "workers": 1, "made": 0, "error": ""}
JOB_LOCK = threading.Lock()
STATS_LOCK = threading.Lock()   # one YouTube stats refresh at a time


def job_main(genre, count, words, workers, render, fmt, ask_style=None):
    """Write stories (count > 0), then optionally render videos for every story that has none yet."""
    with contextlib.redirect_stdout(LOG), contextlib.redirect_stderr(LOG):
        try:
            if count:
                JOB["phase"] = "stories"
                JOB["made"] = se.run(genre, count, words, db_path=se.DB_PATH, workers=workers, ask_style=ask_style)
            if render and not se.STOP.is_set():
                JOB["phase"] = "videos"
                print("\n--- rendering videos ---")
                vs.main(["--all", "--format", fmt])
        except SystemExit as e:  # the video stage exits with a message when footage or ffmpeg is missing
            if e.code not in (0, None):
                JOB["error"] = str(e.code)
                print(f"[error] {e.code}")
        except Exception as e:  # shown in the UI log
            JOB["error"] = str(e)
            print(f"[error] {e}")
    with JOB_LOCK:
        JOB["running"] = False
        JOB["finished"] = time.time()
        JOB["phase"] = ""


def start_job(genre, count, words, workers, render=False, fmt="vertical", ask_style=None):
    with JOB_LOCK:
        if JOB["running"]:
            raise ValueError("A job is already running.")
        LOG.reset()
        se.STOP.clear()
        JOB.update(started=time.time(), finished=None, running=True, phase="", genre=genre, count=count, words=words, workers=workers, made=0, error="")
        threading.Thread(target=job_main, args=(genre, count, words, workers, render, fmt, ask_style), daemon=True).start()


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


def list_stories():
    con = db()
    rows = con.execute(
        "SELECT id, created, genre, title, body, scores, human_rating FROM stories WHERE status='approved' ORDER BY id DESC"
    ).fetchall()
    stats = story_stats(con)
    con.close()
    out = []
    for i, created, genre, title, body, scores, rating in rows:
        sc = json.loads(scores or "{}")
        out.append({"id": i, "created": created, "genre": genre, "title": title, "words": len(body.split()),
                    "scores": sc, "model_mean": model_mean(sc), "human_rating": rating,
                    "has_video": video_path(i) is not None, "views": (stats.get(i) or {}).get("views")})
    return out


def get_story(sid):
    con = db()
    r = con.execute("SELECT id, genre, premise, twist, title, body, scores, human_rating FROM stories WHERE id=?", (sid,)).fetchone()
    stats = story_stats(con, sid).get(sid)
    con.close()
    if not r:
        return None
    meta = None
    mp = naming.find(vs.VIDEO_DIR, sid, ".json")
    if video_path(sid) and mp:
        try:
            meta = json.loads(mp.read_text())
        except ValueError:
            pass
    return {"id": r[0], "genre": r[1], "premise": r[2], "twist": r[3], "title": r[4], "body": r[5],
            "scores": json.loads(r[6] or "{}"), "words": len(r[5].split()), "human_rating": r[7],
            "has_video": video_path(sid) is not None, "video_meta": meta,
            "video_file": video_path(sid).name if video_path(sid) else None,
            "file_stem": naming.stem(r[0], r[1], r[4]), "stats": stats}


def delete_story(sid):
    con = db()
    con.execute("DELETE FROM stories WHERE id=?", (sid,))  # premise stays remembered
    try:
        con.execute("DELETE FROM videos WHERE story_id=?", (sid,))
    except Exception:  # no videos table yet: the video stage has never run
        pass
    con.commit()
    con.close()
    for path in naming.files_for(vs.VIDEO_DIR, sid) + naming.files_for(se.OUT_DIR, sid):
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
        "narration": dict(vs.NARRATION),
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
    if isinstance(d.get("local"), dict):
        config = d["local"]
        url, model, context = se.local_story.validate_options(
            config.get("url", se.LOCAL_URL), config.get("model", se.LOCAL_MODEL),
            int(config.get("context", se.LOCAL_CONTEXT)))
        se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_CONTEXT = url, model, context
    narration = vs.narration_options(d["narration"]) if isinstance(d.get("narration"), dict) else None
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

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "Bad host", "text/plain")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self._send(200, PAGE, "text/html")
            if u.path == "/api/log.txt":
                return self._send(200, "\n".join(LOG.tail(2000)), "text/plain",
                                  {"Content-Disposition": 'attachment; filename="story-engine.log"'})
            if u.path == "/api/readiness":
                return self._json(readiness.check(se, vs))
            if u.path == "/api/status":
                return self._json({"job": JOB, "log": LOG.tail(), "settings": settings(), "genres": list(se.GENRES),
                                   "wpm": se.WPM, "activity": LOG.activity()})
            if u.path == "/api/admin/inventory":
                return self._json({"inventory": admin.inventory(admin.Locations()), "running": JOB["running"],
                                   "confirm": admin.CONFIRM_WORD})
            if u.path == "/api/calibration":
                return self._json(calibration())
            if u.path == "/api/analytics":
                return self._json(stats_summary())
            if u.path == "/api/stories":
                return self._json(list_stories())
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
                p = video_path(int(q["id"]))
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
                installed = model in models or (":" not in model.rsplit("/", 1)[-1] and model + ":latest" in models)
                return self._json({"ok": True, "models": models, "installed": installed,
                                   "message": f"Ready: {model}" if installed else f"Model not installed. Run: ollama pull {model}"})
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
                words = min(se.MAX_WORDS, max(60, words))
                workers = min(8, max(1, int(d.get("workers") or se.WORKERS)))
                fmt = d.get("format") if d.get("format") in vs.FORMATS else "vertical"
                start_job(genre, count, words, workers, render=bool(d.get("render")), fmt=fmt,
                          ask_style=d.get("ask_style") if d.get("ask_style") in se.ASK_STYLES else None)
                return self._json({"ok": True})
            if path == "/api/story/import":
                title, body = str(d.get("title") or "").strip(), str(d.get("body") or "")
                if not title:  # allow pasting a whole file: headline on line one
                    title, body = se.parse_story_file(body)
                sid, warn = se.import_story(d.get("genre", ""), title, body)
                if d.get("render"):
                    try:
                        start_job("", 0, 0, 1, render=True,
                                  fmt=d.get("format") if d.get("format") in vs.FORMATS else "vertical")
                    except ValueError:  # a job is running: the story is saved, render it afterwards
                        warn.append("A job is already running, so press 'Render missing videos only' when it ends.")
                return self._json({"ok": True, "id": sid, "warnings": warn})
            if path == "/api/render":
                fmt = d.get("format") if d.get("format") in vs.FORMATS else "vertical"
                start_job("", 0, 0, 1, render=True, fmt=fmt)
                return self._json({"ok": True})
            if path == "/api/story/rating":
                set_rating(int(d["id"]), d.get("rating"))
                return self._json({"ok": True, "calibration": calibration()})
            if path == "/api/analytics/refresh":
                return self._json(refresh_stats(bool(d.get("force"))))
            if path == "/api/stop":
                se.STOP.set()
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
                keys = ("backend", "local", "narration", "pass_mean", "premise_sim",
                        "samples_per_prompt", "workers", "models", "pairwise_rounds",
                        "pairwise_min_wins", "continuity", "engagement", "comment_bait")
                current = settings()
                app_config.save({key: current[key] for key in keys})
                return self._json({"ok": True, "settings": settings()})
            return self._send(404, "Not found", "text/plain")
        except Exception as e:
            return self._json({"error": str(e)}, 400)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Story Engine</title>
<style>
:root{--bg:#121518;--panel:#181c20;--line:#2c3137;--text:#e5e7e9;--dim:#959ea8;--acc:#aec4bd;--ok:#4cc38a;--bad:#ef6b6b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,Segoe UI,sans-serif}
header{display:flex;align-items:center;gap:24px;padding:14px 24px;border-bottom:1px solid var(--line)}
header h1{font-size:17px;margin:0}nav{display:flex;gap:4px}
nav button{background:none;border:0;color:var(--dim);padding:8px 14px;border-radius:8px;cursor:pointer;font:inherit}
nav button.on{background:var(--panel);color:var(--text)}
main{max-width:980px;margin:0 auto;padding:24px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:18px}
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
@media(prefers-reduced-motion:reduce){.bar.busy i{animation:none}.bar i{transition:none}}
</style></head><body>
<header><h1>Story Engine</h1><nav id="nav"></nav></header>
<main>
<section id="tab-generate">
 <details class="card setup" id="setup"><summary><span>Setup &amp; readiness</span><span class="pill" id="setup-badge">Checking…</span></summary><div class="row"><div><strong>Your setup</strong>
 <p class="dim" id="ready-summary" aria-live="polite">Checking your setup…</p></div>
 <button class="btn sec" id="ready-refresh">Check again</button>
 <button class="btn sec" id="ready-settings">Open settings</button></div>
 <div id="ready-checks" aria-live="polite"></div></details>
 <div class="page-title"><div><span class="eyebrow">CREATE</span><h2>Create a batch</h2><p class="dim">Generate stories, review drafts, and render videos.</p></div></div>
 <div class="card batch-form"><h3>Batch settings</h3><div class="generate-grid">
  <div><label>Genre</label><select id="genre"></select></div>
  <div id="askbox" class="hidden"><label>Answers</label><select id="askstyle"><option value="multi">Several shorter answers</option><option value="single">One long answer</option></select></div>
  <div><label>How many</label><input id="count" type="number" min="1" max="50" value="3"></div>
  <div><label>Length (minutes)</label><input id="minutes" type="number" min="0.5" max="40" step="0.1" value="2.7">
   <div class="gap" style="margin-top:6px" id="presets"></div></div>
  <div><label>In parallel</label><input id="workers" type="number" min="1" max="8" value="3"></div>
  <div><label>Video format</label><select id="fmt"><option value="vertical">Vertical · 9:16</option><option value="horizontal">Horizontal · 16:9</option></select></div>
 </div>
 <div class="gap"><label style="align-self:center;margin:0;display:flex;gap:6px;align-items:center;color:var(--text)"><input id="render" type="checkbox" checked style="width:auto"> Render videos afterwards</label>
  <button class="btn" id="go">Generate</button><button class="btn sec" id="renderonly">Render missing videos</button><button class="btn bad hidden" id="stop">Stop</button></div>
 <div class="dim" id="wordhint" style="margin-top:8px"></div>
 <div id="warn" class="warn" style="margin-top:8px"></div>
 </div>
 <div class="card activity-card"><div class="activity-heading"><div><span class="eyebrow">ACTIVITY</span><h3 id="job-title">Ready when you are</h3><div class="dim" id="job-detail">Your batch progress will appear here.</div></div><span class="pill" id="job-state" role="status">Idle</span></div>
 <div class="metrics"><div><strong id="metric-approved">0</strong><span>Stories approved</span></div><div><strong id="metric-retries">0</strong><span>Drafts needing work</span></div><div><strong id="metric-dropped">0</strong><span>Premises dropped</span></div><div><strong id="metric-time">—</strong><span>Elapsed</span></div></div>
 <div class="bar" role="progressbar" aria-label="Stories approved" aria-valuemin="0" aria-valuemax="100" id="progress"><i id="prog"></i></div>
 <div class="log-tools"><div class="log-filters" role="group" aria-label="Activity filter"><button class="on" data-filter="activity">Activity</button><button data-filter="issues">Needs attention</button><button data-filter="all">All details</button></div><div class="gap"><label class="inline-check"><input type="checkbox" id="log-follow" checked> Follow latest</label><button class="btn sec small" id="log-download">Save log</button></div></div>
 <div id="log" aria-label="Batch activity"><div class="log-empty">No activity yet. Start a batch to follow its progress.</div></div>
 <details class="raw-log"><summary>Raw console output</summary><pre id="raw-log"></pre></details></div>
</section>
<section id="tab-library" class="hidden"><div class="page-title"><span class="eyebrow">LIBRARY</span><h2>Library</h2><p class="dim">Review finished stories, preview videos, and add your own scripts.</p></div>
 <div class="card"><strong>Add your own story</strong>
  <div class="row" style="margin-top:10px"><div style="flex:0 0 180px"><label>Genre</label><select id="igenre"></select></div>
   <div><label>Headline (shown on the opening card and read first)</label><input id="ititle" type="text" placeholder="When I Was Seventeen, My Family Moved Away Without Telling Me..."></div></div>
  <label style="margin-top:12px">Story (or load a .txt with the headline on line one)</label><textarea id="ibody"></textarea>
  <div class="gap"><input id="ifile" type="file" accept=".txt,text/plain" style="max-width:260px"><span class="dim" id="iwords" style="align-self:center"></span></div>
  <div class="gap"><button class="btn" id="iadd">Add and render video</button><button class="btn sec" id="iaddonly">Add only</button><span id="imsg" class="dim" style="align-self:center"></span></div></div>
 <div class="card dim" id="cal"></div>
 <div class="card" id="perf"><div class="row"><div><strong>Performance on YouTube</strong><div class="dim" id="perfsum">Loading…</div></div>
  <div style="flex:0 0 170px"><label>Compare by</label><select id="perfby"><option value="genre">Genre</option><option value="voice">Voice</option><option value="hook_length">Hook length</option><option value="hook_kind">Hook style</option><option value="title_source">Upload title</option></select></div>
  <button class="btn sec" id="perfrefresh" style="flex:0 0 auto">Refresh stats</button></div>
  <div id="perfmsg" class="dim" style="margin-top:8px" aria-live="polite"></div>
  <table id="perfgroups" class="hidden" style="margin-top:12px"><thead><tr><th>Group</th><th>Videos</th><th>Median views</th><th>Total views</th><th title="Average share of the video watched. Over 100% means viewers loop it.">Avg viewed</th><th>Avg watch</th><th title="Viewers still watching halfway through, from YouTube's retention curve.">Kept at 50%</th><th>Likes per 1k views</th></tr></thead><tbody></tbody></table>
  <details id="perfvids" class="hidden" style="margin-top:12px"><summary class="dim" style="cursor:pointer">Each uploaded video</summary><table><thead><tr><th>#</th><th>Title</th><th>Hook</th><th>Voice</th><th>Views</th><th>Avg viewed</th><th>Kept at 50%</th></tr></thead><tbody></tbody></table></details></div>
 <div class="card"><table><thead><tr><th>#</th><th>Title</th><th>Genre</th><th>Words</th><th>Model score</th><th>Your rating</th><th>Video</th><th>Views</th></tr></thead><tbody id="stories"></tbody></table>
 <div id="nostories" class="dim hidden" style="padding:12px 0">No approved stories yet.</div></div>
 <div class="card hidden" id="viewer"><div class="row"><div><strong id="vtitle"></strong> <span class="pill" id="vmeta"></span></div></div>
  <div class="dim" id="vpremise" style="margin:6px 0 10px"></div>
  <div class="dim hidden" id="vbait" style="margin:-4px 0 10px"></div>
  <div class="dim hidden" id="vstats" style="margin:-4px 0 10px"></div>
  <div id="vvidbox" class="hidden" style="margin-bottom:12px"><video id="vvid" controls preload="metadata" style="max-height:60vh;max-width:100%;border-radius:8px;background:#000"></video>
   <div class="gap"><a class="btn sec" id="vviddl" style="text-decoration:none" download>Download .mp4</a><button class="btn sec" id="vcap">Copy upload caption</button><span class="dim" id="vvmeta" style="align-self:center"></span></div></div>
  <div class="story" id="vbody"></div>
  <div class="gap"><label style="align-self:center">Your rating (1-10)</label><input id="vrate" type="number" min="1" max="10" step="0.5" style="max-width:90px"><button class="btn sec" id="vrsave">Save rating</button><span class="dim" id="vrmsg" style="align-self:center"></span></div>
  <div class="gap"><button class="btn" id="vcopy">Copy text</button><a class="btn sec" id="vdl" style="text-decoration:none">Download .txt</a><button class="btn sec" id="vdel">Delete</button></div></div>
</section>
<section id="tab-samples" class="hidden"><div class="page-title"><span class="eyebrow">STYLE REFERENCES</span><h2>Style samples</h2><p class="dim">Add examples to guide the voice and compare new drafts against.</p></div>
 <div class="card"><div class="row"><div style="flex:0 0 180px"><label>Genre</label><select id="sgenre"></select></div></div>
  <label style="margin-top:12px">Paste a sample story (saved as the next <code>genre_N.txt</code>)</label><textarea id="stext"></textarea>
  <div class="gap"><button class="btn" id="sadd">Add sample</button><span id="smsg" class="dim" style="align-self:center"></span></div></div>
 <div class="card"><div id="slist"></div></div>
 <div class="card hidden" id="sview"><strong id="sname"></strong><div class="story dim" id="sbody" style="margin-top:8px;max-height:40vh"></div></div>
</section>
<section id="tab-settings" class="hidden"><div class="page-title"><span class="eyebrow">PREFERENCES</span><h2>Settings</h2><p class="dim">Choose your models, quality checks, and narration. Save to keep them for next time.</p></div><div class="card"><h3>Story generation</h3>
 <div class="row"><div><label>Model backend</label><select id="backend"><option value="api">Anthropic API key</option><option value="cli">Claude Code login (claude -p)</option><option value="local">Local model · Ollama (no Claude usage)</option><option value="hybrid">Hybrid · local planning and checks, Claude Code writing</option></select></div>
 <div><label>Pass mark (average score, 1-10)</label><input id="pass_mean" type="number" min="1" max="10" step="0.5"></div></div>
 <div id="local_settings" class="hidden" style="margin-top:14px">
 <div class="row"><div><label>Local story model</label><input id="local_model" value="qwen3:8b" list="local_models"><datalist id="local_models"></datalist></div>
 <div><label>Ollama address</label><input id="local_url" value="http://127.0.0.1:11434"></div>
 <div><label>Context size</label><select id="local_context"><option value="8192">8K · lower memory</option><option value="16384">16K · default</option><option value="32768">32K · more memory</option></select></div></div>
 <p class="dim">One-time setup: start Ollama with <code>bash scripts/serve_local.sh</code>, then download the model with <code>ollama pull qwen3:8b</code>. Local mode runs all stages locally. Hybrid uses Ollama for premises, outlines, continuity, scoring and comparisons, with Claude Code for writing and repairs. Both run one story at a time. Claude model fields below apply to API mode.</p>
 <div class="gap"><button class="btn sec" id="local_check">Check local model</button><span class="dim" id="local_message"></span></div>
 </div>
 <h3 class="section-heading">Quality &amp; originality</h3><div class="row" style="margin-top:14px"><div><label>Premise similarity limit (0.3-0.99, lower is stricter)</label><input id="premise_sim" type="number" min="0.3" max="0.99" step="0.01"></div>
 <div><label>Head-to-head rounds vs a sample (0 turns it off)</label><input id="pairwise_rounds" type="number" min="0" max="5"></div>
 <div><label>Rounds the story must win</label><input id="pairwise_min_wins" type="number" min="0" max="5"></div></div>
 <div class="row" style="margin-top:14px"><div><label>Writer model (blank keeps current)</label><input id="m_write" type="text" placeholder="claude-opus-5-5"></div>
 <div><label>Scoring and judging model</label><input id="m_score" type="text" placeholder="claude-sonnet-5-5"></div>
 <div><label>Samples shown per story (0-6)</label><input id="samples_per_prompt" type="number" min="0" max="6"></div>
 <div><label>Default parallel stories (1-8)</label><input id="workers_s" type="number" min="1" max="8"></div></div>
 <div class="gap"><label style="display:flex;gap:6px;align-items:center;color:var(--text);margin:0"><input id="continuity" type="checkbox" style="width:auto"> Continuity checker (extra editor pass)</label>
  <label style="display:flex;gap:6px;align-items:center;color:var(--text);margin:0"><input id="engagement" type="checkbox" style="width:auto"> Engagement hooks (closing question, open loops)</label>
  <label style="display:flex;gap:6px;align-items:center;color:var(--text);margin:0"><input id="comment_bait" type="checkbox" style="width:auto"> Comment bait (petty annoying characters, debatable choices, small oddities)</label></div>
 <h3 class="section-heading">Narration</h3><div class="row" style="margin-top:18px">
  <div><label>Narration engine</label><select id="tts_backend"><option value="kokoro">Kokoro · free local voice</option><option value="edge">Edge · online voice</option></select></div>
  <div><label>Local voice</label><select id="tts_local_voice"></select></div>
  <div><label>Edge voice</label><select id="tts_edge_voice"><option>en-GB-RyanNeural</option><option>en-GB-SoniaNeural</option><option>en-US-GuyNeural</option><option>en-US-JennyNeural</option></select></div>
  <div><label>Speaking rate (only when voice speed is Normal)</label><select id="tts_rate"><option value="-10%">Slower (-10%)</option><option value="-5%">Relaxed (-5%)</option><option value="+0%">Normal</option><option value="+5%">Faster (+5%)</option><option value="+10%">Fast (+10%)</option></select></div>
  <div><label>Voice speed (the total speed-up)</label><select id="tts_speed"><option value="1">Normal</option><option value="1.1">1.1x</option><option value="1.2">1.2x</option><option value="1.3">1.3x · TikTok</option><option value="1.4">1.4x</option><option value="1.5">1.5x</option></select></div>
  <div><label>Voice pitch</label><select id="tts_pitch"><option value="0">Natural</option><option value="1">Slightly higher (+1)</option><option value="2">Higher (+2)</option><option value="3">High (+3)</option><option value="4">Very high (+4)</option></select></div>
 </div>
 <p class="dim" id="tts_status"></p>
 <label>Voice preview text</label><textarea id="tts_text" rows="4" maxlength="1500">I found her in the kitchen, holding the letter with both hands. "Did you know about this?" she asked. I pulled out the chair beside her. "No. But we are going to sort it out together."</textarea>
 <div class="gap"><button class="btn sec" id="tts_preview">Preview voice</button><button class="btn sec" id="tts_tiktok" title="Speed 1.3x, pitch +2, and a normal synthesis rate">TikTok voice preset</button><span class="dim" id="tts_message"></span></div>
 <audio id="tts_audio" controls class="hidden" style="margin-top:12px;width:100%"></audio>
 <div class="gap"><button class="btn" id="ssave">Save settings</button><span id="setmsg" class="dim" style="align-self:center"></span></div>
 <p class="dim" id="env"></p><p class="dim">Settings last until you restart the web UI. To make them permanent, edit the constants at the top of story_engine.py.</p>
</div></section>
<section id="tab-admin" class="hidden"><div class="page-title"><span class="eyebrow">ADMIN</span><h2>Admin</h2><p class="dim">Delete generated data for a fresh start. A database backup is saved to <code>backups/</code> first. Footage, music, samples, models, settings and your YouTube sign-in are never touched.</p></div>
 <div class="card"><h3>Choose what to delete</h3><div id="admin-list"></div>
  <div class="gap"><button class="btn sec" id="admin-all">Select everything</button><button class="btn sec" id="admin-none">Clear</button></div>
  <p class="dim small" id="admin-note" style="margin-top:12px"></p></div>
 <div class="card"><h3>Confirm</h3><div class="row"><div><label id="admin-label">Type DELETE to confirm</label><input id="admin-confirm" autocomplete="off" spellcheck="false"></div>
  <button class="btn bad" id="admin-go" disabled>Delete selected</button></div><p id="admin-msg" class="dim" style="margin-top:12px" aria-live="polite"></p></div>
</section>
</main>
<script>
const $=id=>document.getElementById(id);
const api=async(p,body)=>{const r=await fetch(p,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});const j=await r.json();if(j.error)throw new Error(j.error);return j};
const tabs=['generate','library','samples','settings','admin'];let cur='generate',status=null,viewId=null,wpm=145;
$('nav').innerHTML=tabs.map(t=>`<button data-t="${t}">${t[0].toUpperCase()+t.slice(1)}</button>`).join('');
$('nav').onclick=e=>{if(e.target.dataset.t)show(e.target.dataset.t)};
function show(t){cur=t;tabs.forEach(x=>{$('tab-'+x).classList.toggle('hidden',x!==t)});[...$('nav').children].forEach(b=>b.classList.toggle('on',b.dataset.t===t));
 if(t==='library')loadStories();if(t==='samples')loadSamples();if(t==='settings')loadSettings();if(t==='admin')loadAdmin()}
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
 const note=m>3.9?' Long-form: written in parts with a story plan, posts as a regular video (not a Short/Reel). Takes longer and costs more per story.':fmt!=='vertical'?'':m>2.9?' Over the 3 minute Shorts/Reels limit (videos get sped up, but only so far).':m<1.0?' Under a minute: not eligible for TikTok Creator Rewards.':' Good short-form length (the headline is read first, and anything that runs over 3 minutes is sped up to fit).';
 $('wordhint').textContent=`About ${Math.round(m*wpm)} words per story, read aloud at ${wpm} words per minute.`+note}
$('fmt').onchange=hint;
$('genre').onchange=()=>$('askbox').classList.toggle('hidden',$('genre').value!=='askreddit');
$('presets').innerHTML=[[2.7,'Short ~3m'],[10,'10m'],[20,'20m'],[30,'30m']].map(([m,l])=>`<button class="btn sec" style="padding:4px 10px" data-m="${m}">${l}</button>`).join('');
$('presets').onclick=e=>{if(e.target.dataset.m){$('minutes').value=e.target.dataset.m;hint()}};
$('minutes').oninput=hint;
$('go').onclick=async()=>{try{await api('/api/start',{genre:$('genre').value,count:+$('count').value,minutes:+$('minutes').value,workers:+$('workers').value,render:$('render').checked,format:$('fmt').value,ask_style:$('askstyle').value});poll()}catch(e){alert(e.message)}};
$('renderonly').onclick=async()=>{try{await api('/api/render',{format:$('fmt').value});poll()}catch(e){alert(e.message)}};
$('stop').onclick=()=>api('/api/stop',{});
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
async function poll(){try{status=await api('/api/status')}catch(e){$('job-state').textContent='Disconnected';$('job-detail').textContent='Cannot reach the app. Reconnecting…';return}
 const s=status,j=s.job;wpm=s.wpm;
 if(!$('genre').options.length){for(const g of s.genres){$('genre').add(new Option(g,g));$('sgenre').add(new Option(g,g));$('igenre').add(new Option(g,g))}$('minutes').value=s.settings.minutes;$('askstyle').value=s.settings.ask_style;hint();$('workers').value=s.settings.workers}
 renderActivity(s);
 const counts=s.activity?.counts||{},done=counts.approved||0;
 $('metric-approved').textContent=done;$('metric-retries').textContent=counts.retry||0;$('metric-dropped').textContent=counts.dropped||0;
 const elapsed=j.started?Math.max(0,Math.floor(((j.finished||Date.now()/1000)-j.started))):0;
 $('metric-time').textContent=j.started?`${Math.floor(elapsed/60)}m ${String(elapsed%60).padStart(2,'0')}s`:'—';
 const percent=j.count?Math.min(100,done/j.count*100):0;
 $('prog').style.width=percent+'%';$('progress').setAttribute('aria-valuenow',Math.round(percent));
 $('progress').classList.toggle('busy',j.running&&j.phase==='videos');
 $('job-state').textContent=j.running?'Running':j.error?'Failed':j.started?'Finished':'Idle';
 $('job-title').textContent=j.running?(j.phase==='videos'?'Rendering your videos':'Writing & reviewing stories'):j.error?'Batch needs attention':j.started?'Batch finished':'Ready when you are';
 $('job-detail').textContent=j.error|| (j.started?`${done}${j.count?' / '+j.count:''} stories approved · ${counts.videos||0} videos rendered`:'Your batch progress will appear here.');
 $('go').disabled=j.running;$('renderonly').disabled=j.running;$('stop').classList.toggle('hidden',!j.running);
 const st=s.settings;$('warn').textContent=(st.backend==='api'&&!st.has_api_key)?'No ANTHROPIC_API_KEY found. Set it before starting the UI, or switch to the Claude Code login backend in Settings.':(['cli','hybrid'].includes(st.backend)&&!st.has_claude_cli)?'The "claude" command was not found on PATH. Install Claude Code and log in first.':
  (st.backend==='local'?'Local story mode: start Ollama and check the downloaded model in Settings. ':'')+(!st.has_ffmpeg?'ffmpeg was not found: stories will work, but videos cannot be rendered.':!st.footage_files?'No footage in the footage/ folder yet: add gameplay clips before rendering videos.':'');
}
setInterval(()=>{if(cur==='generate'||(status&&status.job.running))poll()},1500);
async function loadStories(){api('/api/calibration').then(showCal);api('/api/analytics').then(showPerf).catch(e=>$('perfsum').textContent=e.message);const rows=await api('/api/stories');$('nostories').classList.toggle('hidden',rows.length>0);
 $('stories').innerHTML='';for(const r of rows){const v=Object.entries(r.scores).filter(([k,x])=>typeof x==='number').map(([k,x])=>x);const avg=v.length?(v.reduce((a,b)=>a+b,0)/v.length).toFixed(1):'-';
  const tr=document.createElement('tr');tr.className='item';for(const x of [r.id,r.title,r.genre,r.words,avg,r.human_rating==null?'-':r.human_rating,r.has_video?'yes':'-',r.views==null?'-':fmtN(r.views)]){const td=document.createElement('td');td.textContent=x;tr.appendChild(td)}tr.onclick=()=>view(r.id);$('stories').appendChild(tr)}}
async function view(id){const s=await api('/api/story?id='+id);viewId=id;$('viewer').classList.remove('hidden');$('vtitle').textContent=s.title;$('vmeta').textContent=`#${s.id} · ${s.genre} · ${s.words} words · about ${(s.words/wpm).toFixed(1)} min`;
 $('vrate').value=s.human_rating==null?'':s.human_rating;$('vpremise').textContent=s.premise;const st=s.stats;$('vstats').classList.toggle('hidden',!st);
 if(st)$('vstats').textContent=`On YouTube: ${fmtN(st.views)} views · ${fmtPct(st.avg_view_pct)} watched on average · ${fmtS(st.avg_view_duration)} average watch · ${fmtN(st.likes)} likes`;
 const bait=(s.scores&&s.scores.comment_bait)||[];$('vbait').classList.toggle('hidden',!bait.length);$('vbait').textContent='Planted for comments: '+bait.join(' · ');$('vbody').textContent=s.body;$('vdl').href='/api/story.txt?id='+id;
 $('vvidbox').classList.toggle('hidden',!s.has_video);const vid=$('vvid');
 if(s.has_video){const src='/api/video?id='+id+'&t='+Date.now();vid.src=src;$('vviddl').href=src;$('vviddl').download=s.video_file||`${String(id).padStart(5,'0')}.mp4`;const m=s.video_meta;
  $('vvmeta').textContent=m?`${m.duration}s · ${m.format}`+(m.format==='vertical'&&!m.shorts_eligible?' · too long for Shorts':'')+(m.tiktok_rewards_eligible===false?' · under 1 min for TikTok rewards':''):'';$('vcap').dataset.text=m?m.description:s.title}
 else{vid.removeAttribute('src');vid.load()}
 $('viewer').scrollIntoView({behavior:'smooth'})}
let perf=null;
const fmtPct=v=>v==null?'-':Math.round(v)+'%',fmtS=v=>v==null?'-':Math.round(v)+'s',fmtN=v=>v==null?'-':(+v).toLocaleString();
function cells(tr,vals){for(const x of vals){const td=document.createElement('td');if(x instanceof Node)td.appendChild(x);else td.textContent=x;tr.appendChild(td)}}
function showPerf(d){perf=d;const n=d.videos.length;
 $('perfsum').textContent=!n?'Nothing uploaded yet. Uploaded videos appear here with their views and retention, so you can see which genres, hooks and voices work.':!d.with_stats?`${n} uploaded video${n>1?'s':''}. Press Refresh stats to fetch their numbers from YouTube.`:`${d.with_stats} of ${n} uploaded videos have stats, last fetched ${new Date(d.fetched*1000).toLocaleString()}. YouTube's numbers lag about two days, and private videos have no views.`;
 $('perfrefresh').disabled=!n;const groups=d.groups[$('perfby').value]||[];$('perfgroups').classList.toggle('hidden',!groups.length);const gb=$('perfgroups').querySelector('tbody');gb.innerHTML='';
 for(const g of groups){const tr=document.createElement('tr');cells(tr,[g.value,g.videos,fmtN(g.median_views),fmtN(g.total_views),fmtPct(g.avg_view_pct),fmtS(g.avg_view_duration),fmtPct(g.kept_at_half),g.likes_per_1k==null?'-':g.likes_per_1k]);gb.appendChild(tr)}
 $('perfvids').classList.toggle('hidden',!n);const vb=$('perfvids').querySelector('tbody');vb.innerHTML='';
 for(const v of d.videos){const tr=document.createElement('tr');const a=document.createElement('a');a.href=v.url;a.target='_blank';a.rel='noopener';a.textContent=v.title;a.style.color='var(--acc)';
  cells(tr,[v.id,a,v.hook.text||'-',v.voice,v.has_stats?fmtN(v.views):'-',v.has_stats?fmtPct(v.avg_view_pct):'-',v.retention&&v.retention['0.5']!=null?fmtPct(v.retention['0.5']*100):'-']);vb.appendChild(tr)}}
$('perfby').onchange=()=>perf&&showPerf(perf);
$('perfrefresh').onclick=async()=>{const b=$('perfrefresh');b.disabled=true;$('perfmsg').textContent='Fetching stats from YouTube…';try{const r=await api('/api/analytics/refresh',{});$('perfmsg').textContent=r.message||'Updated.';showPerf(r);loadStories()}catch(e){$('perfmsg').textContent=e.message;b.disabled=false}};
$('vcap').onclick=async()=>{await navigator.clipboard.writeText($('vcap').dataset.text||'');$('vcap').textContent='Copied';setTimeout(()=>$('vcap').textContent='Copy upload caption',1200)};
$('vrsave').onclick=async()=>{try{const v=$('vrate').value;const r=await api('/api/story/rating',{id:viewId,rating:v===''?null:+v});$('vrmsg').textContent='Saved';setTimeout(()=>$('vrmsg').textContent='',1500);showCal(r.calibration);loadStories()}catch(e){$('vrmsg').textContent=e.message}};
function showCal(c){const rj=Object.entries(c.rejected||{}).map(([k,v])=>k.replace(/_/g,' ')+': '+v).join(', ')||'none';
 $('cal').textContent=(c.rated?`You rated ${c.rated} stories. Your average ${c.avg_human}, model average ${c.avg_model}`+(c.correlation==null?'. Rate at least 3 (with some variety) to see how well the model scores match your taste.':`. Agreement (correlation) ${c.correlation}: near 1 means the automatic scores track your taste, near 0 means they do not.`):'Rate some stories yourself (open one below) to see whether the automatic scores match your taste.')+' Rejected drafts so far: '+rj+'.'}
$('vcopy').onclick=async()=>{await navigator.clipboard.writeText($('vbody').textContent);$('vcopy').textContent='Copied';setTimeout(()=>$('vcopy').textContent='Copy text',1200)};
$('vdel').onclick=async()=>{if(!confirm('Delete this story? Its premise stays remembered so it will not be reused.'))return;await api('/api/story/delete',{id:viewId});$('vvid').removeAttribute('src');$('viewer').classList.add('hidden');loadStories()};
async function loadSamples(){const d=await api('/api/samples');const box=$('slist');box.innerHTML='';
 for(const [g,items] of Object.entries(d)){const h=document.createElement('div');h.innerHTML=`<strong>${g}</strong> <span class="pill">${items.length}</span>`;h.style.marginTop='10px';box.appendChild(h);
  for(const it of items){const row=document.createElement('div');row.className='row';row.style.padding='4px 0';const a=document.createElement('a');a.textContent=`${it.name} (${it.words} words)`;a.href='#';a.style.color='var(--acc)';a.onclick=async e=>{e.preventDefault();const s=await api('/api/sample?name='+it.name);$('sview').classList.remove('hidden');$('sname').textContent=s.name;$('sbody').textContent=s.text};
   const x=document.createElement('button');x.className='btn sec';x.textContent='Delete';x.style.flex='0 0 auto';x.onclick=async()=>{if(confirm('Delete '+it.name+'?')){await api('/api/sample/delete',{name:it.name});loadSamples()}};
   const c=document.createElement('div');c.appendChild(a);const c2=document.createElement('div');c2.style.flex='0';c2.appendChild(x);row.append(c,c2);box.appendChild(row)}}}
$('sadd').onclick=async()=>{try{const r=await api('/api/sample',{genre:$('sgenre').value,text:$('stext').value});$('smsg').textContent='Saved as '+r.name;$('stext').value='';loadSamples()}catch(e){$('smsg').textContent=e.message}};
function localSettings(){return {url:$('local_url').value.trim(),model:$('local_model').value.trim(),context:+$('local_context').value}}
function showBackend(){const backend=$('backend').value;const local=['local','hybrid'].includes(backend);$('local_settings').classList.toggle('hidden',!local);$('m_write').disabled=backend!=='api';$('m_score').disabled=backend!=='api'}
$('backend').onchange=showBackend;
$('local_check').onclick=async()=>{const btn=$('local_check');btn.disabled=true;$('local_message').textContent='Checking Ollama…';try{const r=await api('/api/local/check',{local:localSettings()});$('local_models').replaceChildren(...r.models.map(m=>new Option(m,m)));$('local_message').textContent=r.message}catch(e){$('local_message').textContent=e.message}finally{btn.disabled=false}};
function narrationSettings(){return {backend:$('tts_backend').value,local_voice:$('tts_local_voice').value,edge_voice:$('tts_edge_voice').value,rate:$('tts_rate').value,speed:parseFloat($('tts_speed').value),pitch:parseFloat($('tts_pitch').value)}}
function selectValue(id,value){const el=$(id);if(![...el.options].some(o=>o.value===value))el.add(new Option(value,value));el.value=value}
let previewUrl=null;
$('tts_tiktok').onclick=()=>{$('tts_speed').value='1.3';$('tts_pitch').value='2';$('tts_rate').value='+0%';$('tts_message').textContent='TikTok voice selected: 1.3x, pitch +2, normal synthesis rate. Preview it, then Save settings.'};
$('tts_preview').onclick=async()=>{const btn=$('tts_preview');btn.disabled=true;$('tts_message').textContent='Generating preview…';try{
 const r=await fetch('/api/narration/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({narration:narrationSettings(),text:$('tts_text').value})});
 if(!r.ok){const e=await r.json();throw new Error(e.error||'Voice preview failed')}
 const blob=await r.blob();if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=URL.createObjectURL(blob);const audio=$('tts_audio');audio.src=previewUrl;audio.classList.remove('hidden');$('tts_message').textContent='Preview ready. Save settings to use this voice for videos.';audio.play().catch(()=>{});
 }catch(e){$('tts_message').textContent=e.message}finally{btn.disabled=false}};
async function loadSettings(){const s=(await api('/api/status')).settings;for(const k of ['backend','pass_mean','premise_sim','samples_per_prompt','pairwise_rounds','pairwise_min_wins'])$(k).value=s[k];$('m_write').value=s.models.write;$('m_score').value=s.models.score;$('workers_s').value=s.workers;$('continuity').checked=s.continuity;$('engagement').checked=s.engagement;$('comment_bait').checked=s.comment_bait;
 $('local_url').value=s.local.url;$('local_model').value=s.local.model;selectValue('local_context',String(s.local.context));showBackend();
 $('tts_local_voice').replaceChildren(...Object.entries(s.local_voices).map(([value,label])=>new Option(label,value)));
 selectValue('tts_backend',s.narration.backend);selectValue('tts_local_voice',s.narration.local_voice);selectValue('tts_edge_voice',s.narration.edge_voice);selectValue('tts_rate',s.narration.rate);selectValue('tts_speed',String(s.narration.speed));selectValue('tts_pitch',String(s.narration.pitch));
 $('tts_status').textContent=s.kokoro_ready?'Local voice files are installed. Preview voices to choose the delivery you prefer.':'Local voice files are missing. Run .venv/bin/python scripts/setup_kokoro.py to install them.';
 $('env').textContent=`Story model: ${s.backend==='hybrid'?s.local.model+' + Claude Code':s.backend==='local'?s.local.model:s.backend==='cli'?'Claude Code default':s.model}. API key found: ${s.has_api_key?'yes':'no'}. Claude Code CLI found: ${s.has_claude_cli?'yes':'no'}. ffmpeg found: ${s.has_ffmpeg?'yes':'no'}. Footage files: ${s.footage_files}.`}
$('ssave').onclick=async()=>{try{await api('/api/settings',{local:localSettings(),narration:narrationSettings(),backend:$('backend').value,pass_mean:$('pass_mean').value,workers:$('workers_s').value,premise_sim:$('premise_sim').value,samples_per_prompt:$('samples_per_prompt').value,pairwise_rounds:$('pairwise_rounds').value,pairwise_min_wins:$('pairwise_min_wins').value,continuity:$('continuity').checked,engagement:$('engagement').checked,comment_bait:$('comment_bait').checked,models:{write:$('m_write').value,beats:$('m_write').value,score:$('m_score').value,compare:$('m_score').value,continuity:$('m_score').value}});$('setmsg').textContent='Saved to config.json';checkReadiness();setTimeout(()=>$('setmsg').textContent='',1500)}catch(e){$('setmsg').textContent=e.message}};
function iwords(){const n=($('ititle').value+' '+$('ibody').value).trim().split(/\s+/).filter(Boolean).length;$('iwords').textContent=n?`${n} words, about ${(n/wpm).toFixed(1)} min read aloud`+(n/wpm>2.95?' (will be sped up to fit 3 min)':''):''}
$('ibody').oninput=iwords;$('ititle').oninput=iwords;
$('ifile').onchange=async()=>{const f=$('ifile').files[0];if(!f)return;const t=(await f.text()).trim();const i=t.indexOf('\n');
 if(i>0&&!$('ititle').value){$('ititle').value=t.slice(0,i).replace(/^#+\s*/,'').trim();$('ibody').value=t.slice(i+1).trim()}else $('ibody').value=t;iwords()};
async function importStory(render){try{const r=await api('/api/story/import',{genre:$('igenre').value,title:$('ititle').value,body:$('ibody').value,render,format:$('fmt').value});
 $('imsg').textContent=`Added as #${r.id}.`+(r.warnings.length?' '+r.warnings.join(' '):'')+(render?' Rendering: watch the Generate tab.':'');$('ititle').value='';$('ibody').value='';$('ifile').value='';iwords();loadStories();if(render)poll()}catch(e){$('imsg').textContent=e.message}}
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


if __name__ == "__main__":
    main()
