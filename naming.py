#!/usr/bin/env python3
"""naming.py - one place that decides what generated files are called.

    00129-horror-the-night-guard-never-counts-the-cars.mp4      (video)
    00129-horror-the-night-guard-never-counts-the-cars.json     (upload details)
    00129-horror-the-night-guard-never-counts-the-cars.txt      (story text, in out/)

The zero-padded story id comes first, so files sort in creation order and the id stays the key.
Old files named just 00129.mp4 are still found everywhere, and can be renamed with:

    python naming.py migrate           # show what would be renamed
    python naming.py migrate --apply   # rename them (also updates the database and each .json)

Never build a path like f"{sid:05d}.mp4" by hand: use stem(), find() and files_for().
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

import story_engine as se

SLUG_MAX = 50
# 00129 or 00129-horror-some-slug (the id, then optional lowercase words). Extensions are matched separately.
ID_PART = r"\d{5,}(?:-[a-z0-9]+(?:-[a-z0-9]+)*)?"
SUFFIXES = (".mp4", ".json", ".txt", ".part.mp4", ".json.tmp")


def slug(text, max_len=SLUG_MAX):
    """'My Boss Kept Putting My Designs On Menus!' -> 'my-boss-kept-putting-my-designs-on-menus' (cut at a word)."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    text = re.sub(r"['’]", "", text.lower())
    words = re.findall(r"[a-z0-9]+", text)
    out = ""
    for word in words:
        trial = f"{out}-{word}" if out else word
        if len(trial) > max_len:
            break
        out = trial
    return out or (words[0][:max_len] if words else "")


def stem(sid, genre="", title=""):
    """'00129-horror-the-night-guard-never-counts-the-cars'. Genre and title are optional."""
    parts = [f"{int(sid):05d}"]
    genre_slug = slug(genre, 20)
    if genre_slug:
        parts.append(genre_slug)
    title_slug = slug(title)
    if genre_slug and (title_slug == genre_slug or title_slug.startswith(genre_slug + "-")):
        title_slug = title_slug[len(genre_slug):].lstrip("-")     # 'aita-for-telling...' after 'aita'
    if title_slug:
        parts.append(title_slug)
    return "-".join(parts)


def _matcher(sid, suffix):
    return re.compile(rf"^{int(sid):05d}(?:-[a-z0-9]+(?:-[a-z0-9]+)*)?{re.escape(suffix)}$")


def output_folders(folder):
    """Known output locations only; never traverse symlinked directories."""
    folder = Path(folder)
    if folder.is_symlink():
        return []
    found = [folder] if folder.is_dir() else []
    auxiliary = folder.name in ("shorts", "parts")
    batches = (folder.parent if auxiliary else folder) / "batches"
    if batches.is_dir() and not batches.is_symlink():
        for batch in sorted(batches.iterdir()):
            if batch.is_symlink() or not batch.is_dir() or not batch.name.startswith("batch-"):
                continue
            target = batch / folder.name if auxiliary else batch
            if target.is_dir() and not target.is_symlink():
                found.append(target)
    series = folder / "series"
    if not auxiliary and series.is_dir() and not series.is_symlink():
        found += [p for p in sorted(series.iterdir()) if p.is_dir() and not p.is_symlink()
                  and re.fullmatch(ID_PART, p.name)]
    return found


def part_stem(sid, genre, title, number):
    return stem(sid, genre, title) + f"-part-{int(number):02d}"


def files_for(folder, sid, suffixes=SUFFIXES):
    """Every file in `folder` that belongs to story `sid` (new or old naming), never following symlinks."""
    folder = Path(folder)
    matchers = [_matcher(sid, s) for s in suffixes]
    return sorted(p for root in output_folders(folder) for p in root.iterdir()
                  if p.is_file() and not p.is_symlink() and any(m.match(p.name) for m in matchers))


def find(folder, sid, suffix):
    """The file for `sid` with this suffix (e.g. '.mp4'), or None. If there are several, the newest wins."""
    matches = files_for(folder, sid, (suffix,))
    # A split story's primary video is part 1, regardless of later parts' timestamps.
    matches = [p for p in matches if p.parent.parent.name != "series"
               or p.name.endswith("-part-01" + suffix)]
    return max(matches, key=lambda p: p.stat().st_mtime) if matches else None


def index(folder, suffix):
    """{story id: file} for every file in `folder` with this suffix, from one directory scan.

    Use it instead of calling find() once per story, which re-reads the folder each time. Like find(),
    the newest file wins when a story has several, and symlinks are never followed."""
    folder = Path(folder)
    if not folder.is_dir():
        return {}
    pattern = re.compile(rf"^(\d{{5,}})(?:-[a-z0-9]+(?:-[a-z0-9]+)*)?{re.escape(suffix)}$")
    found = {}
    for path in folder.iterdir():
        m = pattern.match(path.name)
        if not m or path.is_symlink() or not path.is_file():
            continue
        sid = int(m.group(1))
        if sid not in found or path.stat().st_mtime > found[sid].stat().st_mtime:
            found[sid] = path
    return found


def remove_others(folder, sid, keep):
    """After a re-render under a new name, delete the story's older files that use a different stem."""
    keep = Path(keep)
    for path in files_for(folder, sid):
        if path.name.split(".", 1)[0] != keep.name.split(".", 1)[0]:
            path.unlink(missing_ok=True)


def is_generated_name(name, suffixes=SUFFIXES):
    return any(re.fullmatch(ID_PART + re.escape(s), name) for s in suffixes)


# ----------------------------------------------------------------- migration
def plan_migration(db_path, video_dir, out_dir):
    """[(old path, new path)] for files that still use the old bare-id names."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        info = {sid: (genre, title) for sid, genre, title in con.execute("SELECT id, genre, title FROM stories")}
    finally:
        con.close()
    moves = []
    for folder, suffixes in ((Path(video_dir), (".mp4", ".json")), (Path(out_dir), (".json", ".txt"))):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            m = re.fullmatch(r"(\d{5,})(\.mp4|\.json|\.txt)", path.name)
            if not m or m.group(2) not in suffixes or not path.is_file() or path.is_symlink():
                continue
            sid = int(m.group(1))
            if sid in info:
                target = path.with_name(stem(sid, *info[sid]) + m.group(2))
                if target != path and not target.exists():
                    moves.append((path, target))
    return moves


def migrate(db_path, video_dir, out_dir, apply=False, log=print):
    moves = plan_migration(db_path, video_dir, out_dir)
    for old, new in moves:
        log(f"{'rename' if apply else 'would rename'}: {old.name} -> {new.name}")
    if apply and moves:
        con = sqlite3.connect(db_path, timeout=30)
        try:
            with con:
                for old, new in moves:
                    os.replace(old, new)
                    if new.suffix == ".mp4":
                        try:
                            con.execute("UPDATE videos SET path=? WHERE story_id=?", (str(new), _id_of(new.name)))
                        except sqlite3.OperationalError:   # the video stage has never run: no videos table yet
                            pass
                    elif new.suffix == ".json" and Path(video_dir) == new.parent:
                        try:
                            meta = json.loads(new.read_text(encoding="utf-8"))
                            meta["file"] = new.with_suffix(".mp4").name
                            tmp = new.with_name(new.name + ".tmp")
                            tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                            os.replace(tmp, new)
                        except (OSError, ValueError):
                            pass
        finally:
            con.close()
    log(f"{len(moves)} file(s) {'renamed' if apply else 'to rename (run with --apply)'}.")
    return moves


def _id_of(name):
    return int(re.match(r"\d+", name).group())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate")
    m.add_argument("--apply", action="store_true", help="really rename (the default only shows what would change)")
    args = ap.parse_args(argv)
    video_dir = Path(os.environ.get("VIDEO_OUT", "videos"))
    migrate(se.DB_PATH, video_dir, se.OUT_DIR, args.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
