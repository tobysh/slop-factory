#!/usr/bin/env python3
"""admin.py - inventory and reset of generated data, with a backup before every wipe.

    python admin.py inventory
    python admin.py wipe videos rejected          # prompts you to type DELETE
    python admin.py wipe everything --yes         # no prompt

Categories:
    videos     rendered videos (mp4 + details) and upload-queue entries that were not uploaded yet
    stories    approved stories and their text files (also removes their videos)
    rejected   rejected drafts kept for tuning thresholds
    premises   premise memory used to avoid repeats (the next batch may reuse old ideas)
    history    record of what was already uploaded (wiping it allows duplicate uploads)
    usage      the token usage log
    everything all of the above, and numbering restarts at 1

Never touched: footage/, music/, samples/, models/, config.json, secrets/ and videos already on YouTube.
Only files named like 00123.mp4 / 00123.json / 00123.txt inside the video and out folders are deleted.
"""
import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import naming
import story_engine as se

ROOT = Path(__file__).resolve().parent
CONFIRM_WORD = "DELETE"
CATEGORIES = {
    "videos": "Rendered videos and queued uploads",
    "stories": "Approved stories (and their videos)",
    "rejected": "Rejected drafts",
    "premises": "Premise memory (avoids repeated ideas)",
    "history": "Upload history (records what is already on YouTube)",
    "usage": "Token usage log",
}
VIDEO_FILE = re.compile(naming.ID_PART + r"(\.mp4|\.json|\.part\.mp4|\.json\.tmp)$")
OUT_FILE = re.compile(naming.ID_PART + r"\.(json|txt)$")


class Locations:
    """Where the generated data lives; defaults follow the same settings as the rest of the app."""

    def __init__(self, db_path=None, video_dir=None, out_dir=None, usage_log=None, backup_dir=None):
        self.db = Path(db_path or se.DB_PATH)
        self.videos = Path(video_dir or os.environ.get("VIDEO_OUT", "videos"))
        self.out = Path(out_dir or se.OUT_DIR)
        self.usage = Path(usage_log or os.environ.get("STORY_USAGE_LOG", self.out / "usage.jsonl"))
        self.backups = Path(backup_dir or os.environ.get("STORY_BACKUPS", ROOT / "backups"))


def _files(folder, pattern):
    if folder.is_symlink():
        return []
    return [p for root in naming.output_folders(folder) for p in root.iterdir() if pattern.match(p.name) and p.is_file() and not p.is_symlink()]


def _has_table(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _count(con, sql):
    return con.execute(sql).fetchone()[0]


def inventory(loc):
    """What a wipe would remove, per category."""
    result = {k: {"label": v, "count": 0, "bytes": 0} for k, v in CATEGORIES.items()}
    video_files, out_files = (_files(loc.videos, VIDEO_FILE) + _files(loc.videos / "shorts", VIDEO_FILE) + _files(loc.videos / "parts", VIDEO_FILE)), _files(loc.out, OUT_FILE)
    result["videos"]["count"] = len([p for p in video_files if p.suffix == ".mp4" and ".part" not in p.name])
    result["videos"]["bytes"] = sum(p.stat().st_size for p in video_files)
    result["stories"]["bytes"] = sum(p.stat().st_size for p in out_files)
    if loc.db.is_file():
        con = sqlite3.connect(f"file:{loc.db}?mode=ro", uri=True)
        try:
            result["stories"]["count"] = _count(con, "SELECT COUNT(*) FROM stories WHERE status='approved'")
            result["rejected"]["count"] = _count(con, "SELECT COUNT(*) FROM stories WHERE status LIKE 'rejected:%'")
            result["premises"]["count"] = _count(con, "SELECT COUNT(*) FROM premises") if _has_table(con, "premises") else 0
            if _has_table(con, "uploads"):
                result["history"]["count"] = _count(con, "SELECT COUNT(*) FROM uploads WHERE status='uploaded'")
        finally:
            con.close()
    if loc.usage.is_file():
        result["usage"]["bytes"] = loc.usage.stat().st_size
        result["usage"]["count"] = sum(1 for _ in loc.usage.open("rb"))
    return result


def backup_db(loc):
    """Consistent copy of the database (safe while it is in use). Returns the path, or None if there is no database."""
    if not loc.db.is_file():
        return None
    loc.backups.mkdir(parents=True, exist_ok=True)
    target = loc.backups / f"stories-{time.strftime('%Y%m%d-%H%M%S')}.db"
    source = sqlite3.connect(loc.db)
    try:
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    return target


def _delete(paths):
    removed = 0
    for p in paths:
        try:
            p.unlink()
            removed += 1
        except FileNotFoundError:
            pass
    return removed


def prune_rejected(days, loc=None, now=None, dry_run=False, log=print):
    """Delete rejected drafts older than `days` days (0 = keep forever). Approved stories are never touched.

    The database is backed up first, and only when something will actually be deleted. Premise memory is kept,
    so pruned ideas are still not reused. Returns {"eligible": n, "removed": n, "backup": path or None}."""
    loc = loc or Locations()
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise ValueError("Retention must be a whole number of days, or 0 to keep rejected drafts forever.")
    result = {"eligible": 0, "removed": 0, "backup": None}
    if days == 0 or not loc.db.is_file():
        return result
    cutoff = (time.time() if now is None else now) - days * 86400
    con = sqlite3.connect(loc.db)
    try:
        ids = [r[0] for r in con.execute(
            "SELECT id FROM stories WHERE status LIKE 'rejected:%' AND created IS NOT NULL AND created < ?", (cutoff,))]
        result["eligible"] = len(ids)
        if dry_run or not ids:
            return result
        result["backup"] = str(backup_db(loc))
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            con.execute(f"DELETE FROM stories WHERE status LIKE 'rejected:%' AND id IN ({','.join('?' * len(chunk))})", chunk)
        con.commit()
        result["removed"] = len(ids)
    finally:
        con.close()
    for sid in ids:
        _delete(naming.files_for(loc.out, sid))
    log(f"[admin] removed {len(ids)} rejected draft(s) older than {days} days; backup {result['backup']}")
    return result


def wipe(categories, loc=None, confirm=None, log=print):
    """Delete the chosen categories after backing up the database. `confirm` must equal CONFIRM_WORD."""
    loc = loc or Locations()
    if confirm != CONFIRM_WORD:
        raise ValueError(f"Type {CONFIRM_WORD} to confirm.")
    chosen = set(categories or [])
    everything = "everything" in chosen
    if everything:
        chosen = set(CATEGORIES)
    unknown = chosen - set(CATEGORIES)
    if unknown or not chosen:
        raise ValueError("Choose what to delete: " + ", ".join(list(CATEGORIES) + ["everything"]))
    if "stories" in chosen:
        chosen.add("videos")  # videos belong to stories
    report = {"deleted": {}, "files": 0, "backup": None}
    report["backup"] = str(backup_db(loc)) if loc.db.is_file() else None
    if loc.db.is_file():
        con = sqlite3.connect(loc.db, timeout=30)
        try:
            has_uploads = _has_table(con, "uploads")
            has_videos = _has_table(con, "videos")
            with con:
                if "videos" in chosen:
                    if has_videos:
                        report["deleted"]["videos"] = con.execute("DELETE FROM videos").rowcount
                    if has_uploads:  # files are gone, so waiting entries would only fail
                        con.execute("DELETE FROM uploads WHERE status != 'uploaded'")
                if "stories" in chosen:
                    report["deleted"]["stories"] = con.execute("DELETE FROM stories WHERE status='approved'").rowcount
                if "rejected" in chosen:
                    report["deleted"]["rejected"] = con.execute("DELETE FROM stories WHERE status LIKE 'rejected:%'").rowcount
                if "premises" in chosen and _has_table(con, "premises"):
                    report["deleted"]["premises"] = con.execute("DELETE FROM premises").rowcount
                if "history" in chosen and has_uploads:
                    report["deleted"]["history"] = con.execute("DELETE FROM uploads").rowcount
                # Restart numbering only when nothing that refers to old ids is left.
                if everything:
                    con.execute("DELETE FROM sqlite_sequence WHERE name IN ('stories', 'premises')")
            con.execute("VACUUM")
        finally:
            con.close()
    if "videos" in chosen:
        report["files"] += _delete((_files(loc.videos, VIDEO_FILE) + _files(loc.videos / "shorts", VIDEO_FILE) + _files(loc.videos / "parts", VIDEO_FILE)))
    if "stories" in chosen:
        report["files"] += _delete(_files(loc.out, OUT_FILE))
    if "usage" in chosen and loc.usage.is_file():
        loc.usage.unlink()
        report["files"] += 1
        report["deleted"]["usage"] = 1
    log(f"Deleted: {report['deleted']}; {report['files']} file(s). Backup: {report['backup'] or 'none (no database)'}")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventory")
    w = sub.add_parser("wipe")
    w.add_argument("categories", nargs="+", choices=list(CATEGORIES) + ["everything"])
    w.add_argument("--yes", action="store_true", help=f"skip the typed {CONFIRM_WORD} prompt")
    args = ap.parse_args(argv)
    loc = Locations()
    if args.cmd == "inventory":
        for key, item in inventory(loc).items():
            print(f"{key:9} {item['count']:6}  {item['bytes'] / 1e6:8.1f} MB  {item['label']}")
        return 0
    chosen = ", ".join(args.categories)
    confirm = CONFIRM_WORD if args.yes else input(f"This deletes: {chosen}. A database backup is made first.\n"
                                                  f"Type {CONFIRM_WORD} to continue: ").strip()
    try:
        wipe(args.categories, loc, confirm)
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
