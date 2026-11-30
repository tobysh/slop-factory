#!/usr/bin/env python3
"""analytics.py - how uploaded videos perform, so genres, hooks and voices can be compared.

    python analytics.py refresh          # pull YouTube Analytics stats for every uploaded video
    python analytics.py refresh --force  # ignore the 6-hour cache
    python analytics.py report           # compare genres, hooks and voices in the terminal

Reads the YouTube video ids that publisher.py stored in the `uploads` table and saves the latest
numbers in a `video_stats` table in stories.db. Stats are read with the YouTube Analytics API, which
needs one extra permission: run `python publisher.py auth youtube` again once, and enable
"YouTube Analytics API" in the same Google Cloud project as the Data API. YouTube's numbers lag
by about two days, and private videos have no views. Only the standard library is used.
"""
import argparse
import json
import statistics
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import naming
import publisher
import story_engine as se

REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
METRICS = ("views", "estimatedMinutesWatched", "averageViewDuration", "averageViewPercentage",
           "likes", "comments", "shares", "subscribersGained")
COLUMNS = {"views": "views", "estimatedMinutesWatched": "minutes_watched", "averageViewDuration": "avg_view_duration",
           "averageViewPercentage": "avg_view_pct", "likes": "likes", "comments": "comments", "shares": "shares",
           "subscribersGained": "subs_gained"}
BATCH = 200            # video ids per report request
STALE = 6 * 3600       # refetch at most this often unless forced
RETENTION_POINTS = (0.25, 0.5, 0.75, 1.0)


def open_db(path=None):
    con = publisher.open_db(path)
    con.execute("""CREATE TABLE IF NOT EXISTS video_stats (
        story_id INTEGER, platform TEXT, remote_id TEXT, fetched REAL,
        views INTEGER, minutes_watched REAL, avg_view_duration REAL, avg_view_pct REAL,
        likes INTEGER, comments INTEGER, shares INTEGER, subs_gained INTEGER, retention TEXT,
        PRIMARY KEY (story_id, platform))""")
    con.commit()
    return con


# ----------------------------------------------------------------- YouTube Analytics requests
def _get(params, token, request):
    url = REPORTS_URL + "?" + urllib.parse.urlencode(params)
    status, _, body = request("GET", url, {"Authorization": f"Bearer {token}"}, None, 60)
    _raise_for(status, body)
    try:
        return json.loads(body or b"{}")
    except ValueError as exc:
        raise publisher.PublishError("YouTube Analytics returned something that is not JSON.") from exc


def _raise_for(status, body):
    if 200 <= status < 300:
        return
    try:
        error = json.loads(body or b"{}").get("error", {})
        reasons = [e.get("reason", "") for e in error.get("errors", [])]
        message = error.get("message", "") or f"HTTP {status}"
    except (ValueError, AttributeError):
        reasons, message = [], f"HTTP {status}"
    text = f"{message} {' '.join(reasons)}".lower()
    if status == 401 or "insufficient" in text or "scope" in text:
        raise publisher.SetupError("Your YouTube sign-in does not allow reading stats yet. "
                                   "Run: python publisher.py auth youtube, and accept the analytics permission.")
    if "accessnotconfigured" in text or "has not been used" in text or "disabled" in text:
        raise publisher.SetupError("The YouTube Analytics API is not enabled. In the Google Cloud console, open the "
                                   "project that has your OAuth client, enable 'YouTube Analytics API', then try again.")
    if "quota" in text or status == 429:
        raise publisher.QuotaExceeded(f"YouTube Analytics quota reached ({message}). Try again later.")
    raise publisher.PublishError(f"YouTube Analytics error {status}: {message}")


def _table(report):
    """Rows of a resultTable as dicts keyed by column name."""
    names = [h.get("name") for h in report.get("columnHeaders", [])]
    return [dict(zip(names, row)) for row in report.get("rows") or []]


def fetch_totals(video_ids, start, end, token, request=None):
    """Lifetime totals per video id between start and end (YYYY-MM-DD). Videos with no data are left out."""
    request = request or publisher._request
    out = {}
    ids = list(dict.fromkeys(video_ids))
    for i in range(0, len(ids), BATCH):
        chunk = ids[i:i + BATCH]
        report = _get({"ids": "channel==MINE", "startDate": start, "endDate": end, "metrics": ",".join(METRICS),
                       "dimensions": "video", "filters": "video==" + ",".join(chunk), "sort": "-views",
                       "maxResults": len(chunk)}, token, request)
        for row in _table(report):
            out[row["video"]] = {COLUMNS[m]: row.get(m) or 0 for m in METRICS}
    return out


def fetch_retention(video_id, start, end, token, request=None):
    """Audience retention curve: [[share of the video elapsed, share of viewers still watching], ...].
    On Shorts the second value can pass 1.0 because viewers loop the video."""
    request = request or publisher._request
    report = _get({"ids": "channel==MINE", "startDate": start, "endDate": end, "metrics": "audienceWatchRatio",
                   "dimensions": "elapsedVideoTimeRatio", "filters": f"video=={video_id}"}, token, request)
    return sorted([round(float(r["elapsedVideoTimeRatio"]), 3), round(float(r["audienceWatchRatio"]), 4)]
                  for r in _table(report))


def retention_at(curve, point):
    """Share still watching at a point of the video (0-1), from the nearest sample, or None."""
    if not curve:
        return None
    return min(curve, key=lambda p: abs(p[0] - point))[1]


# ----------------------------------------------------------------- refresh
def uploaded(con, platform=publisher.PLATFORM):
    return con.execute("SELECT story_id, remote_id, uploaded FROM uploads WHERE platform=? AND status='uploaded' "
                       "AND remote_id IS NOT NULL ORDER BY story_id", (platform,)).fetchall()


def refresh(con, request=None, token=None, now=time.time, force=False, retention=True, log=print):
    """Fetch and store the latest stats for every uploaded video. Returns the story ids updated.
    A SetupError (sign-in or API not enabled) is raised; a problem with one video's retention is logged and skipped."""
    rows = uploaded(con)
    if not rows:
        log("No uploaded videos yet, so there are no stats to fetch. Upload with: python publisher.py run")
        return []
    fetched = dict(con.execute("SELECT story_id, fetched FROM video_stats WHERE platform=?", (publisher.PLATFORM,)))
    due = [r for r in rows if force or now() - (fetched.get(r[0]) or 0) >= STALE]
    if not due:
        log("Stats were fetched in the last 6 hours. Use --force to fetch again.")
        return []
    token = token or publisher._access_token()
    pacific_today = datetime.fromtimestamp(now(), timezone(timedelta(hours=-8))).date()   # YouTube reports in Pacific time
    first = min(datetime.fromtimestamp(r[2] or now(), timezone.utc).date() for r in due)
    start, end = (first - timedelta(days=1)).isoformat(), pacific_today.isoformat()
    totals = fetch_totals([r[1] for r in due], start, end, token, request)
    done = []
    for sid, remote, _ in due:
        stats = totals.get(remote) or {c: 0 for c in COLUMNS.values()}   # no row yet: no views, or data still pending
        curve = None
        if retention and stats["views"]:
            try:
                curve = fetch_retention(remote, start, end, token, request)
            except publisher.SetupError:
                raise
            except publisher.QuotaExceeded as exc:
                log(f"[warn] {exc}")
                retention = False
            except (publisher.PublishError, KeyError, ValueError, TypeError) as exc:
                log(f"[warn] {sid:05d}: could not read audience retention: {exc}")
        if curve is None:   # keep the previous curve rather than losing it to a skipped or failed fetch
            old = con.execute("SELECT retention FROM video_stats WHERE story_id=? AND platform=?",
                              (sid, publisher.PLATFORM)).fetchone()
            curve = json.loads(old[0]) if old and old[0] else None
        con.execute("INSERT OR REPLACE INTO video_stats (story_id, platform, remote_id, fetched, views, minutes_watched, "
                    "avg_view_duration, avg_view_pct, likes, comments, shares, subs_gained, retention) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, publisher.PLATFORM, remote, now(), int(stats["views"]), float(stats["minutes_watched"]),
                     float(stats["avg_view_duration"]), float(stats["avg_view_pct"]), int(stats["likes"]),
                     int(stats["comments"]), int(stats["shares"]), int(stats["subs_gained"]),
                     json.dumps(curve) if curve else None))
        con.commit()
        done.append(sid)
    log(f"[stats] updated {len(done)} video(s) | {sum(1 for r in due if r[1] in totals)} with views so far")
    return done


# ----------------------------------------------------------------- comparison
def hook_of(body, genre=""):
    """The opening sentence and a coarse style label, so openers can be compared."""
    sentence = se.first_sentence(body or "") or ""
    words = len(sentence.split())
    if not sentence:
        length = "unknown"
    elif words <= 8:
        length = "short (8 words or fewer)"
    elif words <= 12:
        length = "medium (9-12 words)"
    else:
        length = "long (13+ words)"
    stripped = sentence.lstrip()
    if not sentence:
        kind = "unknown"
    elif stripped[:1] in "\"“'":
        kind = "dialogue"
    elif sentence.rstrip("\"'”) ").endswith("?"):
        kind = "question"
    else:
        kind = "statement"
    return {"text": sentence, "words": words, "length": length, "kind": kind}


def voice_label(meta):
    """Engine, voice and speed from the render metadata; videos rendered before this was recorded say so."""
    name = ":".join(x for x in (meta.get("tts"), meta.get("voice")) if x) or "not recorded"
    speed = meta.get("voice_speed") or 1.0
    return name + (f" @ {speed:g}x" if abs(float(speed) - 1.0) > 1e-6 else "")


def performance_rows(con, video_dir):
    """One dict per uploaded video: what it was (genre, hook, voice) and how it did (latest stats, if any)."""
    rows = con.execute(
        "SELECT u.story_id, u.remote_id, u.uploaded, s.genre, s.title, s.body, v.fetched, v.views, v.minutes_watched, "
        "v.avg_view_duration, v.avg_view_pct, v.likes, v.comments, v.shares, v.subs_gained, v.retention "
        "FROM uploads u LEFT JOIN stories s ON s.id=u.story_id "
        "LEFT JOIN video_stats v ON v.story_id=u.story_id AND v.platform=u.platform "
        "WHERE u.platform=? AND u.status='uploaded' ORDER BY u.story_id DESC", (publisher.PLATFORM,)).fetchall()
    out = []
    for (sid, remote, up, genre, title, body, fetched, views, minutes, avg_dur, avg_pct,
         likes, comments, shares, subs, retention) in rows:
        meta = {}
        meta_file = naming.find(Path(video_dir), sid, ".json")
        if meta_file:
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        curve = json.loads(retention) if retention else None
        out.append({
            "id": sid, "remote_id": remote, "url": f"https://youtube.com/watch?v={remote}", "uploaded": up,
            "genre": genre or "deleted story", "title": meta.get("upload_title") or title or f"Video {sid}",
            "hook": hook_of(body, genre), "voice": voice_label(meta), "title_source": meta.get("title_source", "not recorded"),
            "duration": meta.get("duration"), "has_stats": fetched is not None, "fetched": fetched,
            "views": views, "minutes_watched": minutes, "avg_view_duration": avg_dur, "avg_view_pct": avg_pct,
            "likes": likes, "comments": comments, "shares": shares, "subs_gained": subs,
            "retention": {str(p): retention_at(curve, p) for p in RETENTION_POINTS} if curve else None,
        })
    return out


GROUPS = {"genre": lambda r: r["genre"], "voice": lambda r: r["voice"], "hook_length": lambda r: r["hook"]["length"],
          "hook_kind": lambda r: r["hook"]["kind"], "title_source": lambda r: r["title_source"]}


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def compare(rows):
    """Per grouping, one summary per value: count, views, watch time and retention. Only videos with stats count."""
    rows = [r for r in rows if r["has_stats"]]
    out = {}
    for name, key in GROUPS.items():
        buckets = {}
        for r in rows:
            buckets.setdefault(key(r), []).append(r)
        summary = []
        for value, items in buckets.items():
            views = [r["views"] or 0 for r in items]
            total = sum(views)
            summary.append({
                "value": value, "videos": len(items), "total_views": total,
                "median_views": round(statistics.median(views), 1),
                "avg_view_pct": _mean(r["avg_view_pct"] for r in items if r["views"]),
                "avg_view_duration": _mean(r["avg_view_duration"] for r in items if r["views"]),
                "kept_at_half": _mean(r["retention"]["0.5"] * 100 for r in items if r["retention"] and r["retention"]["0.5"] is not None),
                "likes_per_1k": round(1000 * sum(r["likes"] or 0 for r in items) / total, 1) if total else None,
                "subs_gained": sum(r["subs_gained"] or 0 for r in items),
            })
        summary.sort(key=lambda s: (-s["median_views"], -s["videos"], str(s["value"])))
        out[name] = summary
    return out


def summary(con, video_dir):
    rows = performance_rows(con, video_dir)
    last = max((r["fetched"] for r in rows if r["fetched"]), default=None)
    return {"videos": rows, "groups": compare(rows), "fetched": last,
            "with_stats": sum(1 for r in rows if r["has_stats"])}


# ----------------------------------------------------------------- command line
def _print_report(data, log=print):
    if not data["videos"]:
        log("No uploaded videos yet.")
        return
    if not data["with_stats"]:
        log("No stats yet. Run: python analytics.py refresh")
        return
    labels = {"genre": "Genre", "voice": "Voice", "hook_length": "Hook length", "hook_kind": "Hook style",
              "title_source": "Upload title"}
    for name, items in data["groups"].items():
        log(f"\n{labels[name]}")
        log(f"  {'':34} {'videos':>6} {'median views':>12} {'avg viewed':>10} {'avg watch':>9} {'kept at 50%':>11}")
        for s in items:
            pct = "-" if s["avg_view_pct"] is None else f"{s['avg_view_pct']:.0f}%"
            dur = "-" if s["avg_view_duration"] is None else f"{s['avg_view_duration']:.0f}s"
            half = "-" if s["kept_at_half"] is None else f"{s['kept_at_half']:.0f}%"
            log(f"  {str(s['value'])[:34]:34} {s['videos']:>6} {s['median_views']:>12g} {pct:>10} {dur:>9} {half:>11}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ref = sub.add_parser("refresh")
    ref.add_argument("--force", action="store_true", help="fetch even if stats are less than 6 hours old")
    ref.add_argument("--no-retention", action="store_true", help="skip the per-video retention curves")
    sub.add_parser("report")
    args = ap.parse_args(argv)
    import video_stage as vs
    try:
        con = open_db()
        if args.cmd == "refresh":
            refresh(con, force=args.force, retention=not args.no_retention)
        _print_report(summary(con, vs.VIDEO_DIR))
        con.close()
        return 0
    except publisher.PublishError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
