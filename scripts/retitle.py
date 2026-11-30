#!/usr/bin/env python3
"""retitle.py - rewrite the headline question of approved stories into the short, broad style.

    .venv/bin/python scripts/retitle.py            # show old -> new, change nothing
    .venv/bin/python scripts/retitle.py --apply    # back up stories.db, save the new titles, move stale videos aside

Stories already uploaded are never touched (the public video keeps its title). With --apply, a story's old
video and upload details move to videos/old-titles/ so `video_stage.py --all` renders it again with the new
headline (the title is spoken and drawn on the card). Needs the metadata stage model (Ollama, or Claude)."""
import argparse
import json
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import naming  # noqa: E402
import story_engine as se  # noqa: E402
import video_stage as vs  # noqa: E402

SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"], "additionalProperties": False}


def acceptable(title):
    words = title.split()
    return (8 <= len(words) <= 14 and title.endswith("?") and not re.search(r"\d", title)
            and not re.search(r"\band\b", title, re.IGNORECASE))


def needs_new(title):
    """Only forum-style questions that are too long or too specific. Older statement hooks are left as they are."""
    return title.strip().endswith("?") and not acceptable(title)


def new_title(genre, old, body):
    rule = se.HEADLINES.get(genre, se.DEFAULT_HEADLINE)
    system = "You write forum headline questions. Reply with JSON only."
    for _ in range(3):
        user = f"""Rewrite this story headline as {rule}.

Old headline (too specific): {old}
The story opens: {' '.join(body.split()[:90])}\nIt ends: {' '.join(body.split()[-40:])}

Shorten it, do not rewrite it. Keep the old headline's opening words, its question form and who is involved (a roommate stays a roommate), and delete the extra detail clauses (objects, places, times, second ideas after 'and'). Do not add words or ideas that are not in the old headline, and do not change its meaning (best stays best, pettiest stays pettiest). If cutting detail would leave it meaningless, keep the one detail that makes it fit the story.
Return JSON: {{"title": "the new headline"}}"""
        try:
            data = se.ask_json(system, user, SCHEMA, se.EFFORT["metadata"], model=se.MODELS["metadata"], stage="metadata")
            title = str(data.get("title", "")).strip().strip('"')
        except Exception as exc:
            print(f"  [error] {type(exc).__name__}: {str(exc)[:100]}")
            continue
        if acceptable(title):
            return title
    return None


def apply_title(con, sid, genre, new):
    """Save the title, rename and update the story's text files, and move its old video aside to be rendered again."""
    con.execute("UPDATE stories SET title=? WHERE id=?", (new, sid))
    con.commit()
    for path in naming.files_for(se.OUT_DIR, sid, (".json", ".txt")):
        target = path.with_name(naming.stem(sid, genre, new) + path.suffix)
        if path.suffix == ".json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                data["title"] = new
                path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            except (OSError, ValueError):
                pass
        elif path.suffix == ".txt":
            lines = path.read_text(encoding="utf-8").split("\n", 1)
            path.write_text(new + "\n" + (lines[1] if len(lines) > 1 else ""), encoding="utf-8")
        if target != path and not target.exists():
            path.rename(target)
    old_files = naming.files_for(vs.VIDEO_DIR, sid, (".mp4", ".json"))
    if old_files:
        aside = Path(vs.VIDEO_DIR) / "old-titles"
        aside.mkdir(exist_ok=True)
        for path in old_files:
            shutil.move(str(path), str(aside / path.name))
        con.execute("DELETE FROM videos WHERE story_id=?", (sid,))
        con.commit()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--set", action="append", default=[], metavar="ID=TITLE",
                    help="set one title by hand (repeatable), e.g. --set 951='How Did You Turn ...?'")
    ap.add_argument("--limit", type=int, default=0, help="only the first N stories (to test)")
    args = ap.parse_args(argv)
    con = sqlite3.connect(se.DB_PATH, timeout=30)
    if args.set:
        for item in args.set:
            sid_text, _, title = item.partition("=")
            row = con.execute("SELECT genre FROM stories WHERE id=? AND status='approved'", (int(sid_text),)).fetchone()
            if not row or not acceptable(title.strip()):
                print(f"[skip] {sid_text}: not an approved story, or the title is not 8-14 words ending in '?' without 'and'")
                continue
            apply_title(con, int(sid_text), row[0], title.strip())
            print(f"{int(sid_text):05d} -> {title.strip()}")
        return 0
    uploaded = {r[0] for r in con.execute("SELECT story_id FROM uploads WHERE status='uploaded'")}
    rows = [r for r in con.execute("SELECT id, genre, title, body FROM stories WHERE status='approved' ORDER BY id")
            if r[0] not in uploaded and r[1] != "askreddit" and needs_new(r[2])]
    if args.limit:
        rows = rows[:args.limit]
    print(f"{len(rows)} story title(s) to rewrite ({len(uploaded)} uploaded ones are left alone).")
    if args.apply and rows:
        import admin
        print("Backup:", admin.backup_db(admin.Locations()))
    done = 0
    for sid, genre, old, body in rows:
        new = new_title(genre, old, body)
        if not new:
            print(f"[skip] {sid:05d} no acceptable title after 3 tries: {old}")
            continue
        print(f"{sid:05d} {old}\n      -> {new}")
        if not args.apply:
            continue
        apply_title(con, sid, genre, new)
        done += 1
    con.close()
    if args.apply:
        print(f"\nRewrote {done}. Old videos were moved to {Path(vs.VIDEO_DIR) / 'old-titles'}. "
              "Render them again with: .venv/bin/python video_stage.py --all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
