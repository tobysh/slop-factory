#!/usr/bin/env python3
"""analytics.py - pull real viewer numbers for uploaded videos and compare them with the story scores.

    python analytics.py sync      # fetch views, watch time and retention from YouTube Analytics
    python analytics.py report    # which scores, genres and lengths actually hold viewers

The numbers go into the `video_stats` table (one row per story and platform, replaced on each sync). They never
touch `human_rating`, which stays your own rating. Needs the extra read-only Analytics permission: if you signed in
before it existed, run `python publisher.py auth youtube` once more. Only the standard library is used.
"""
import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone

import publisher

REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
METRICS = ("views", "averageViewDuration", "averageViewPercentage", "estimatedMinutesWatched", "likes", "comments",
           "subscribersGained")
BATCH = 100               # video ids per request (the API allows 500)
MIN_AGE = 2 * 86400       # numbers for a brand-new video are too incomplete to learn from
MAX_AGE = 60 * 86400      # after this the numbers have settled, so stop re-fetching
REFRESH = 86400           # re-fetch a video at most once a day
MIN_VIEWS = 100           # below this a retention percentage is noise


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


def open_db(path=None):
    con = publisher.open_db(path)
    con.execute("""CREATE TABLE IF NOT EXISTS video_stats (
        story_id INTEGER, platform TEXT, fetched REAL, views INTEGER, avg_view_secs REAL, avg_view_pct REAL,
        minutes_watched REAL, likes INTEGER, comments INTEGER, subs_gained INTEGER, PRIMARY KEY (story_id, platform))""")
    con.commit()
    return con


def due(con, now):
    """(story_id, remote_id, uploaded) for videos whose numbers should be fetched or refreshed now."""
    rows = con.execute(
        "SELECT u.story_id, u.remote_id, u.uploaded, v.fetched FROM uploads u "
        "LEFT JOIN video_stats v ON v.story_id=u.story_id AND v.platform=u.platform "
        "WHERE u.platform=? AND u.status='uploaded' AND u.remote_id IS NOT NULL", (publisher.PLATFORM,)).fetchall()
    return [(sid, remote, up) for sid, remote, up, fetched in rows
            if MIN_AGE <= now - (up or 0) <= MAX_AGE and (fetched is None or now - fetched >= REFRESH)]


def query(video_ids, start, end, token, request=None):
    """One Analytics call for a batch of videos. Returns {video_id: {metric: value}}."""
    request = request or publisher._request
    params = {"ids": "channel==MINE", "startDate": start, "endDate": end, "metrics": ",".join(METRICS),
              "dimensions": "video", "filters": "video==" + ",".join(video_ids), "maxResults": str(len(video_ids))}
    url = REPORTS_URL + "?" + publisher.urllib.parse.urlencode(params)
    status, _, body = request("GET", url, {"Authorization": f"Bearer {token}"}, None, 60)
    if status in (401, 403):
        raise publisher.SetupError("YouTube would not share analytics. Run `python publisher.py auth youtube` again "
                                   "and allow the read-only analytics permission, and make sure the YouTube Analytics API "
                                   "is enabled in your Google Cloud project.")
    if status != 200:
        raise publisher.PublishError(f"YouTube Analytics error {status}: {body[:200]!r}")
    data = json.loads(body or b"{}")
    names = [c["name"] for c in data.get("columnHeaders", [])]
    out = {}
    for row in data.get("rows", []):
        item = dict(zip(names, row))
        out[item.pop("video")] = item
    return out


def sync(con, now=time.time, token=None, request=None, log=print):
    """Fetch numbers for every due video. Returns the story ids updated."""
    now_ts = now()
    todo = due(con, now_ts)
    if not todo:
        log("No uploaded videos need new numbers yet (they are fetched once a video is two days old).")
        return []
    token = token or publisher._access_token()
    end = datetime.fromtimestamp(now_ts, timezone.utc).date().isoformat()
    updated = []
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        start = (datetime.fromtimestamp(min(up for _, _, up in chunk), timezone.utc).date() - timedelta(days=1)).isoformat()
        found = query([remote for _, remote, _ in chunk], start, end, token, request)
        for sid, remote, _ in chunk:
            m = found.get(remote)
            if m is None:   # YouTube has no row yet (still processing, or zero views)
                continue
            con.execute("INSERT OR REPLACE INTO video_stats VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (sid, publisher.PLATFORM, now_ts, m.get("views"), m.get("averageViewDuration"),
                         m.get("averageViewPercentage"), m.get("estimatedMinutesWatched"), m.get("likes"),
                         m.get("comments"), m.get("subscribersGained")))
            updated.append(sid)
    con.commit()
    log(f"Updated numbers for {len(updated)} of {len(todo)} video(s).")
    return updated


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def report_data(con):
    """Joins scores and numbers. Returns {'rows': [...], 'correlations': {...}, 'genres': {...}} for videos with enough views."""
    rows = []
    for sid, genre, title, body, scores, views, pct, secs, rating in con.execute(
            "SELECT s.id, s.genre, s.title, s.body, s.scores, v.views, v.avg_view_pct, v.avg_view_secs, s.human_rating "
            "FROM video_stats v JOIN stories s ON s.id=v.story_id WHERE v.platform=?", (publisher.PLATFORM,)):
        if (views or 0) < MIN_VIEWS or pct is None:
            continue
        sc = json.loads(scores or "{}")
        nums = {k: float(x) for k, x in sc.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}
        rows.append({"id": sid, "genre": genre, "title": title, "words": len(body.split()), "views": views, "pct": pct,
                     "secs": secs, "scores": nums, "human": rating})
    corr = {}
    for key in sorted({k for r in rows for k in r["scores"]}):
        pairs = [(r["scores"][key], r["pct"]) for r in rows if key in r["scores"]]
        corr[key] = pearson([p[0] for p in pairs], [p[1] for p in pairs])
    corr["words"] = pearson([r["words"] for r in rows], [r["pct"] for r in rows])
    rated = [r for r in rows if r["human"] is not None]
    corr["your rating"] = pearson([r["human"] for r in rated], [r["pct"] for r in rated])
    genres = {}
    for g in sorted({r["genre"] for r in rows}):
        sub = [r for r in rows if r["genre"] == g]
        genres[g] = {"videos": len(sub), "views": sum(r["views"] for r in sub), "avg_pct": _mean([r["pct"] for r in sub]),
                     "avg_secs": _mean([r["secs"] for r in sub])}
    return {"rows": rows, "correlations": corr, "genres": genres}


def print_report(data, out=print):
    rows = data["rows"]
    if not rows:
        out(f"No videos have {MIN_VIEWS}+ views with numbers yet. Run `python analytics.py sync` after uploads are a few days old.")
        return
    out(f"{len(rows)} video(s) with at least {MIN_VIEWS} views.\n\nBy genre (avg % of the video watched):")
    for g, s in data["genres"].items():
        out(f"  {g:10} {s['videos']:3} videos  {s['views']:7} views  {s['avg_pct']}% watched  {s['avg_secs']} s average")
    out("\nHow well each score predicts % watched (1 = perfectly, 0 = not at all, negative = backwards):")
    for k, v in data["correlations"].items():
        out(f"  {k:12} {'not enough data' if v is None else v}")
    out("\nBest and worst by % watched:")
    ranked = sorted(rows, key=lambda r: r["pct"], reverse=True)
    for r in ranked[:3] + (ranked[-3:] if len(ranked) > 6 else []):
        out(f"  {r['id']:05d} {r['pct']:5.1f}%  {r['views']:6} views  {r['genre']:8} {r['title'][:55]}")
    out("\nSmall samples mislead: treat these as hints until you have 30 or more videos.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sync", "report"])
    args = ap.parse_args(argv)
    try:
        con = open_db()
        if args.cmd == "sync":
            sync(con)
        else:
            print_report(report_data(con))
        con.close()
        return 0
    except (publisher.PublishError, ValueError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
