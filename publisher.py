#!/usr/bin/env python3
"""publisher.py - review queue and automatic YouTube upload for rendered videos.

Flow:  videos/NNNNN.mp4  ->  queue (review)  ->  you approve  ->  upload (private by default)

    python publisher.py auth youtube     # one-time Google sign-in (see README, "Publishing")
    python publisher.py queue            # add newly rendered videos to the queue
    python publisher.py list             # show the queue
    python publisher.py approve 3 4 5    # or: approve --all
    python publisher.py skip 6           # never upload this one
    python publisher.py run              # upload approved videos that are due (also queues new ones)
    python publisher.py run --dry-run    # show what would be uploaded

Settings live under "publish" in config.json:
    require_review   true: videos wait for `approve`. false: every rendered video is uploaded.
    max_per_day      uploads allowed in any rolling 24 hours (YouTube's default quota allows about six).
    youtube.privacy  private (default), unlisted or public. New Google API projects are forced to private
                     until Google audits them, whatever is requested here.
    youtube.category YouTube category id, default "24" (Entertainment).
Sign-in also asks for read-only analytics, which analytics.py uses to learn what viewers watch.
Secrets stay in secrets/ (gitignored): youtube_client.json (you download it) and youtube_token.json.
Only the standard library is used.
"""
import argparse
import base64
import hashlib
import json
import os
import secrets as secrets_lib
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import app_config
import naming
import story_engine as se

ROOT = Path(__file__).resolve().parent
SECRETS_DIR = Path(os.environ.get("PUBLISH_SECRETS", ROOT / "secrets"))
CLIENT_FILE = SECRETS_DIR / "youtube_client.json"
TOKEN_FILE = SECRETS_DIR / "youtube_token.json"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
# Upload, plus read-only YouTube Analytics so analytics.py can compare how videos perform.
SCOPE = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/yt-analytics.readonly"
PLATFORM = "youtube"
MAX_ATTEMPTS = 3
DAY = 24 * 3600
DEFAULTS = {"require_review": True, "max_per_day": 3, "youtube": {"privacy": "private", "category": "24"}}


class PublishError(RuntimeError):
    """An upload or sign-in problem with a message the user can act on."""


class SetupError(PublishError):
    """Missing or rejected credentials: a problem with the setup, not with the video. Never counts as an attempt."""


class QuotaExceeded(PublishError):
    """The platform's daily quota is used up: stop the run, keep the video queued."""


def settings():
    configured = app_config.load().get("publish", {})
    if not isinstance(configured, dict):
        raise ValueError("config.json: publish must be an object.")
    merged = {**DEFAULTS, **{k: v for k, v in configured.items() if k != "youtube"}}
    merged["youtube"] = {**DEFAULTS["youtube"], **(configured.get("youtube") or {})}
    if merged["youtube"]["privacy"] not in ("private", "unlisted", "public"):
        raise ValueError("publish.youtube.privacy must be private, unlisted or public.")
    return merged


# ----------------------------------------------------------------- queue
def open_db(path=None):
    con = se.open_db(path or se.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS videos (story_id INTEGER PRIMARY KEY, path TEXT, fmt TEXT, created REAL)")
    con.execute("""CREATE TABLE IF NOT EXISTS uploads (
        story_id INTEGER, platform TEXT, status TEXT, attempts INTEGER DEFAULT 0, remote_id TEXT,
        error TEXT, queued REAL, uploaded REAL, PRIMARY KEY (story_id, platform))""")
    con.commit()
    return con


def sync_queue(con, require_review=True, video_dir=None):
    """Queue every rendered video that has its metadata file. Returns the ids added."""
    video_dir = Path(video_dir or os.environ.get("VIDEO_OUT", ROOT / "videos"))
    added = []
    for sid, in con.execute("SELECT story_id FROM videos ORDER BY story_id").fetchall():
        if con.execute("SELECT 1 FROM uploads WHERE story_id=? AND platform=?", (sid, PLATFORM)).fetchone():
            continue
        if not naming.find(video_dir, sid, ".mp4") or not naming.find(video_dir, sid, ".json"):
            continue
        con.execute("INSERT INTO uploads (story_id, platform, status, queued) VALUES (?,?,?,?)",
                    (sid, PLATFORM, "approved" if not require_review else "review", time.time()))
        added.append(sid)
    con.commit()
    return added


def set_status(con, ids, status, only=("review", "skipped", "failed", "approved")):
    changed = []
    for sid in ids:
        cur = con.execute(f"UPDATE uploads SET status=?, error=NULL, attempts=CASE WHEN ?='approved' THEN 0 ELSE attempts END "
                          f"WHERE story_id=? AND platform=? AND status IN ({','.join('?' * len(only))})",
                          (status, status, sid, PLATFORM, *only))
        if cur.rowcount:
            changed.append(sid)
    con.commit()
    return changed


def uploaded_recently(con, now):
    return con.execute("SELECT COUNT(*) FROM uploads WHERE platform=? AND status='uploaded' AND uploaded>?",
                       (PLATFORM, now - DAY)).fetchone()[0]


def due_ids(con, max_per_day, now):
    room = max(0, int(max_per_day) - uploaded_recently(con, now))
    rows = con.execute("SELECT story_id FROM uploads WHERE platform=? AND status='approved' AND attempts<? "
                       "ORDER BY story_id LIMIT ?", (PLATFORM, MAX_ATTEMPTS, room)).fetchall()
    return [r[0] for r in rows]


def run_queue(con, upload, cfg, video_dir=None, now=time.time, dry_run=False, log=print):
    """Upload the approved videos that are due. `upload(meta, mp4_path, cfg)` returns the remote id."""
    video_dir = Path(video_dir or os.environ.get("VIDEO_OUT", ROOT / "videos"))
    sync_queue(con, cfg["require_review"], video_dir)
    ids = due_ids(con, cfg["max_per_day"], now())
    if not ids:
        log("Nothing to upload (nothing approved, or the daily limit is reached).")
        return []
    done = []
    for sid in ids:
        if dry_run:
            log(f"[dry run] would upload {sid:05d}")
            continue
        try:
            meta_file, video_file = naming.find(video_dir, sid, ".json"), naming.find(video_dir, sid, ".mp4")
            if not meta_file or not video_file:
                raise PublishError(f"The video files for {sid:05d} are missing from {video_dir}.")
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            remote = upload(meta, video_file, cfg)
        except SetupError:
            raise   # nothing is marked failed: fix the setup and run again
        except QuotaExceeded as exc:
            log(f"[stop] {exc} Videos stay queued; try again tomorrow.")
            break
        except (PublishError, OSError, ValueError) as exc:
            con.execute("UPDATE uploads SET attempts=attempts+1, error=?, status=CASE WHEN attempts+1>=? THEN 'failed' ELSE status END "
                        "WHERE story_id=? AND platform=?", (str(exc)[:400], MAX_ATTEMPTS, sid, PLATFORM))
            con.commit()
            log(f"[error] {sid:05d}: {exc}")
            continue
        con.execute("UPDATE uploads SET status='uploaded', remote_id=?, uploaded=?, error=NULL WHERE story_id=? AND platform=?",
                    (remote, now(), sid, PLATFORM))
        con.commit()
        done.append(sid)
        log(f"[ok] uploaded {sid:05d} -> https://youtube.com/watch?v={remote}")
    return done


# ----------------------------------------------------------------- HTTP and sign-in
def _request(method, url, headers=None, data=None, timeout=300):
    """One HTTP call. Returns (status, response headers, body bytes); HTTP errors are returned, not raised."""
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PublishError(f"Network error talking to Google: {exc}") from exc


def _client():
    if not CLIENT_FILE.is_file():
        raise SetupError(f"Missing {CLIENT_FILE}. Create a Google OAuth client (Desktop app) and save its JSON there; "
                           "see README, 'Publishing'.")
    data = json.loads(CLIENT_FILE.read_text(encoding="utf-8"))
    data = data.get("installed") or data.get("web") or data
    if not data.get("client_id"):
        raise SetupError(f"{CLIENT_FILE} does not look like a Google OAuth client file.")
    return data


def _write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)


def _post_form(url, fields):
    status, _, body = _request("POST", url, {"Content-Type": "application/x-www-form-urlencoded"},
                               urllib.parse.urlencode(fields).encode())
    result = json.loads(body or b"{}")
    if status != 200:
        raise SetupError(f"Google sign-in failed: {result.get('error_description') or result.get('error') or status}")
    return result


def authorize(open_browser=True, log=print):
    """One-time sign-in: opens Google's consent page, catches the redirect on localhost, saves a refresh token."""
    client = _client()
    verifier = secrets_lib.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state, result = secrets_lib.token_urlsafe(16), {}

    class Catcher(BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            result.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this tab and return to the terminal.")
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Catcher)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    log("Open this address and sign in with the Google account that owns your YouTube channel:\n" + url)
    if open_browser:
        webbrowser.open(url)
    server.timeout = 300
    threading.Timer(300, server.shutdown).start()
    server.serve_forever()
    server.server_close()
    if result.get("state") != state or "code" not in result:
        raise PublishError(f"Sign-in was not completed ({result.get('error', 'no response within 5 minutes')}).")
    token = _post_form(TOKEN_URL, {
        "client_id": client["client_id"], "client_secret": client.get("client_secret", ""), "code": result["code"],
        "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect})
    if "refresh_token" not in token:
        raise PublishError("Google did not return a refresh token. Remove this app at "
                           "https://myaccount.google.com/permissions and sign in again.")
    _write_private(TOKEN_FILE, {"refresh_token": token["refresh_token"]})
    log(f"Saved {TOKEN_FILE}. Uploads and stats (python analytics.py refresh) are now possible.")


def _access_token():
    if not TOKEN_FILE.is_file():
        raise SetupError("Not signed in. Run: python publisher.py auth youtube")
    client = _client()
    token = _post_form(TOKEN_URL, {
        "client_id": client["client_id"], "client_secret": client.get("client_secret", ""),
        "refresh_token": json.loads(TOKEN_FILE.read_text(encoding="utf-8"))["refresh_token"],
        "grant_type": "refresh_token"})
    return token["access_token"]


# ----------------------------------------------------------------- YouTube upload
def video_resource(meta, cfg):
    """The metadata sent with the upload. The AI/synthetic disclosure comes from the render step."""
    yt = cfg["youtube"]
    title = (meta.get("upload_title") or meta["title"])[:100]
    description = meta.get("description", "")
    if meta.get("shorts_eligible") and "#shorts" not in description.lower():
        description += "\n#Shorts"
    return {
        "snippet": {"title": title, "description": description[:4900], "tags": list(meta.get("search_tags") or meta.get("tags", []))[:15],
                    "categoryId": str(yt["category"]), "defaultLanguage": "en", "defaultAudioLanguage": "en"},
        "status": {"privacyStatus": yt["privacy"], "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": bool(meta.get("synthetic_media_disclosure", True))},
    }


def upload_youtube(meta, path, cfg, request=None, token=None):
    """Resumable upload of one video. Returns the YouTube video id."""
    request = request or _request
    path = Path(path)
    size = path.stat().st_size
    token = token or _access_token()
    auth = {"Authorization": f"Bearer {token}"}
    body = json.dumps(video_resource(meta, cfg)).encode()
    status, headers, reply = request("POST", UPLOAD_URL + "?uploadType=resumable&part=snippet,status", {
        **auth, "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Length": str(size),
        "X-Upload-Content-Type": "video/mp4"}, body)
    _raise_for(status, reply)
    session = headers.get("Location")
    if not session:
        raise PublishError("YouTube did not return an upload address.")
    with path.open("rb") as handle:
        status, _, reply = request("PUT", session, {"Content-Length": str(size), "Content-Type": "video/mp4"},
                                   handle.read(), 1800)
    _raise_for(status, reply)
    try:
        return json.loads(reply)["id"]
    except (ValueError, KeyError) as exc:
        raise PublishError("YouTube accepted the upload but returned no video id.") from exc


def _raise_for(status, body):
    if 200 <= status < 300:
        return
    try:
        error = json.loads(body or b"{}").get("error", {})
        reasons = [e.get("reason", "") for e in error.get("errors", [])]
        message = error.get("message", "") or str(status)
    except (ValueError, AttributeError):
        reasons, message = [], f"HTTP {status}"
    if "quotaExceeded" in reasons or "uploadLimitExceeded" in reasons:
        raise QuotaExceeded(f"YouTube upload limit reached ({message}).")
    if status in (401, 403) and "forbidden" in reasons:
        raise PublishError(f"YouTube refused the upload: {message}")
    raise PublishError(f"YouTube error {status}: {message}")


# ----------------------------------------------------------------- command line
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    auth = sub.add_parser("auth")
    auth.add_argument("platform", choices=["youtube"])
    sub.add_parser("queue")
    sub.add_parser("list")
    for name in ("approve", "skip"):
        s = sub.add_parser(name)
        s.add_argument("ids", nargs="*", type=int)
        if name == "approve":
            s.add_argument("--all", action="store_true", help="approve everything waiting for review")
    run = sub.add_parser("run")
    run.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        cfg = settings()
        if args.cmd == "auth":
            authorize()
            return 0
        con = open_db()
        if args.cmd == "queue":
            added = sync_queue(con, cfg["require_review"])
            print(f"Queued {len(added)} video(s): {added}" if added else "Nothing new to queue.")
        elif args.cmd == "list":
            rows = con.execute("SELECT u.story_id, u.status, u.attempts, u.remote_id, u.error, s.title FROM uploads u "
                               "LEFT JOIN stories s ON s.id=u.story_id WHERE u.platform=? ORDER BY u.story_id", (PLATFORM,)).fetchall()
            for sid, status, attempts, remote, error, title in rows or []:
                extra = f"https://youtube.com/watch?v={remote}" if remote else (f"error: {error}" if error else "")
                print(f"{sid:05d}  {status:9}  {(title or '')[:60]:60}  {extra}")
            if not rows:
                print("The queue is empty. Render videos, then run: python publisher.py queue")
            print(f"\nUploaded in the last 24 hours: {uploaded_recently(con, time.time())} of {cfg['max_per_day']} allowed.")
        elif args.cmd in ("approve", "skip"):
            sync_queue(con, cfg["require_review"])
            ids = args.ids or ([r[0] for r in con.execute("SELECT story_id FROM uploads WHERE platform=? AND status='review'", (PLATFORM,))]
                               if getattr(args, "all", False) else [])
            if not ids:
                ap.error("give story ids, or --all to approve everything waiting for review")
            changed = set_status(con, ids, "approved" if args.cmd == "approve" else "skipped")
            print(f"{args.cmd.capitalize()}d: {changed}" if changed else "No matching videos in the queue.")
        elif args.cmd == "run":
            run_queue(con, upload_youtube, cfg, dry_run=args.dry_run)
        con.close()
        return 0
    except (PublishError, ValueError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
