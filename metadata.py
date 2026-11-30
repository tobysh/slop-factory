#!/usr/bin/env python3
"""metadata.py - upload title, hashtags, search tags and captions for each finished video.

The render step calls enrich() and stores the result in videos/NNNNN.json:
    upload_title   short, front-loaded hook (about 70 characters) for the platform title
    hashtags       3-5 tags: one story-specific, evergreen genre tags, and your trending_tags
    search_tags    keyword phrases for YouTube's tag field
    captions       ready-to-paste text for TikTok and Instagram (those are posted by hand)
The original headline stays in "title". publisher.py uses upload_title when it is present.

Nothing here can see what is trending right now. Keep "metadata.trending_tags" in config.json
up to date (TikTok Creative Center and YouTube's trending page show what is rising) and they are
mixed in automatically. Titles come from one short model call; if it fails, a safe fallback is used.

    python metadata.py --all            # add metadata to every video that lacks it
    python metadata.py --id 3 --force   # redo one
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import app_config
import story_engine as se

ROOT = Path(__file__).resolve().parent
TITLE_MAX = 100          # YouTube's hard limit
TITLE_TARGET = 70        # feeds cut longer titles off; the hook must sit in the first ~40 characters
HASHTAG_LIMIT = 5        # a few relevant tags beat many; YouTube ignores every tag if a video has more than 15

# Evergreen tags that describe each genre. Specific and relevant: platforms penalise misleading tags.
BASE_HASHTAGS = {
    "horror": ["#horrorstories", "#scarystories", "#storytime", "#creepystories", "#nosleep"],
    "aita": ["#aita", "#amitheasshole", "#redditstories", "#storytime", "#relationshipdrama"],
    "revenge": ["#pettyrevenge", "#maliciouscompliance", "#revengestories", "#storytime", "#redditstories"],
    "mystery": ["#mysterystories", "#storytime", "#shortstory", "#plottwist", "#mystery"],
    "askreddit": ["#askreddit", "#redditstories", "#storytime", "#reddit", "#stories"],
}
BASE_KEYWORDS = {
    "horror": ["scary stories", "horror stories", "creepypasta", "nosleep stories", "psychological horror"],
    "aita": ["aita stories", "reddit stories", "am i the asshole", "relationship drama"],
    "revenge": ["petty revenge", "malicious compliance", "revenge stories", "reddit stories"],
    "mystery": ["mystery stories", "short story", "plot twist", "storytime"],
    "askreddit": ["askreddit stories", "reddit stories", "storytime", "reddit"],
}
# Claims that would be false (the stories are fiction) or that platforms treat as spam.
BAD_TITLE = re.compile(r"true story|real story|really happened|actually happened|\bnot clickbait\b|"
                       r"\bshare\b|\bsubscribe\b|\blike (and|&)\b|#|\bpart \d", re.I)
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")

SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "specific_hashtag": {"type": "string"},
                   "keywords": {"type": "array", "items": {"type": "string"}}},
    "required": ["title", "specific_hashtag", "keywords"], "additionalProperties": False,
}


def settings():
    cfg = app_config.load().get("metadata", {})
    if not isinstance(cfg, dict):
        raise ValueError("config.json: metadata must be an object.")
    tags = cfg.get("trending_tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ValueError("config.json: metadata.trending_tags must be a list of strings.")
    return {"trending_tags": [normalise_tag(t) for t in tags if normalise_tag(t)]}


def normalise_tag(tag):
    """'#Night Shift!' -> '#nightshift'; empty string if nothing usable is left."""
    word = re.sub(r"[^a-z0-9]", "", str(tag).lower())
    return "#" + word if 2 <= len(word) <= 30 else ""


def clean_title(title):
    title = " ".join(str(title).replace("\n", " ").split()).strip(" \"'“”")
    return title


def title_ok(title):
    """A usable platform title: right length, no emojis, no shouting, no false or spammy claims."""
    if not 12 <= len(title) <= TITLE_MAX or BAD_TITLE.search(title) or EMOJI.search(title):
        return False
    letters = [c for c in title if c.isalpha()]
    return not (letters and sum(c.isupper() for c in letters) / len(letters) > 0.6)


def fallback_title(headline):
    headline = clean_title(headline)
    if len(headline) <= TITLE_TARGET + 20:
        return headline
    cut = headline[:TITLE_MAX - 3].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "..."


def build_hashtags(genre, specific=None, trending=(), vertical=True):
    """Priority: the story's own tag, two genre tags, one trending tag, the rest of the genre tags."""
    base = BASE_HASHTAGS.get(genre, ["#storytime", "#stories"])
    ordered = ([normalise_tag(specific)] if specific else []) + base[:2] + list(trending)[:1] + base[2:] + list(trending)[1:]
    tags = []
    for tag in ordered:
        if tag and tag not in tags:
            tags.append(tag)
    tags = tags[:HASHTAG_LIMIT - 1 if vertical else HASHTAG_LIMIT]
    return tags + (["#shorts"] if vertical else [])


def build_keywords(genre, existing=(), extra=()):
    words, total = [], 0
    for word in list(extra) + list(existing) + BASE_KEYWORDS.get(genre, []):
        word = " ".join(str(word).lower().replace("#", "").split())
        if 2 <= len(word) <= 40 and word not in words and total + len(word) + 1 <= 450:   # YouTube allows 500 characters
            words.append(word)
            total += len(word) + 1
    return words


def generate(headline, genre, body, ask_json=None):
    """One short model call. Returns (title or None, specific hashtag or None, keywords)."""
    ask_json = ask_json or se.ask_json
    opening = " ".join(body.split()[:150])
    system = "You write titles and tags for narrated fiction story videos on YouTube Shorts, TikTok and Instagram Reels. Reply with JSON only."
    user = f"""Write platform metadata for this story video.

Story headline (shown on screen, too long for a title): {headline}
Genre: {genre}
Opening of the story: {opening}

Rules for the title:
- At most {TITLE_TARGET} characters. Put the strongest hook and the most searchable words in the first 40
  characters: feeds cut the rest off.
- Bold and sensational: lead with the most shocking fact or the highest stakes, with one concrete detail (a
  number, a time, an exact phrase) and a curiosity gap. It must be something the story really delivers, never
  a lie or a bait-and-switch, and never graphic. Do not give away the ending.
- If the headline is a question, keep the title a question too, for the same story.
- Plain words, no emojis, no ALL CAPS, no hashtags, no 'Part 1'. Do not say the story is true, real or
  something that happened, and do not ask people to like, share or subscribe.
- No real people or brands.
Also give "specific_hashtag": one lowercase hashtag about this story's subject (for example #nightshift), not a
generic one like #storytime, and "keywords": 8 to 12 lowercase search phrases of two to four words that viewers
could type to find this kind of story.
Return JSON: {{"title": "...", "specific_hashtag": "#...", "keywords": ["..."]}}"""

    def valid(d):
        if not isinstance(d, dict) or not isinstance(d.get("title"), str) or not isinstance(d.get("keywords"), list):
            raise ValueError("bad metadata reply")

    try:
        data = ask_json(system, user, SCHEMA, "low", max_tokens=600, validate=valid, model=se.MODELS.get("metadata"),
                        stage="metadata")
    except (se.LLMError, ValueError, KeyError, TypeError):
        return None, None, []
    title = clean_title(data["title"])
    keywords = [k for k in data["keywords"] if isinstance(k, str)]
    return (title if title_ok(title) else None), (data.get("specific_hashtag") or None), keywords


def enrich(meta, genre, body, cfg=None, ask_json=None):
    """Add upload_title, hashtags, search_tags, captions and a rebuilt description to a video's metadata dict."""
    cfg = cfg or settings()
    headline = meta.get("title", "")
    vertical = meta.get("format", "vertical") == "vertical"
    title, specific, keywords = generate(headline, genre, body, ask_json)
    hashtags = build_hashtags(genre, specific, cfg["trending_tags"], vertical)
    meta["upload_title"] = title or fallback_title(headline)
    meta["title_source"] = "model" if title else "fallback"
    meta["hashtags"] = hashtags
    meta["search_tags"] = build_keywords(genre, meta.get("tags", []), keywords)
    paragraphs = [p for p in str(meta.get("description", "")).split("\n\n")]
    keep = [p for p in paragraphs[:2] if p.strip() and not p.lstrip().startswith("#")]
    meta["description"] = "\n\n".join(keep + [" ".join(hashtags)])
    hook = meta["upload_title"]
    meta["captions"] = {"tiktok": f"{hook} {' '.join(hashtags[:4])}", "instagram": f"{hook}\n\n{' '.join(hashtags)}"}
    return meta


# ----------------------------------------------------------------- command line
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", type=int, nargs="+")
    ap.add_argument("--all", action="store_true", help="every video that has no upload_title yet")
    ap.add_argument("--force", action="store_true", help="redo videos that already have metadata")
    args = ap.parse_args(argv)
    if not (args.id or args.all):
        ap.error("give --id N [N ...] or --all")
    video_dir = Path(os.environ.get("VIDEO_OUT", ROOT / "videos"))
    import naming
    folders = naming.output_folders(video_dir) + naming.output_folders(video_dir / "shorts") + naming.output_folders(video_dir / "parts")
    cfg = settings()
    db = sqlite3.connect(f"file:{se.DB_PATH}?mode=ro", uri=True)
    done = 0
    try:
        for path in sorted(p for folder in folders for p in folder.glob("[0-9]*.json") if not p.is_symlink()):
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
                sid = int(meta["story_id"])
            except (ValueError, KeyError, OSError):
                continue
            if (args.id and sid not in args.id) or ("upload_title" in meta and not args.force):
                continue
            row = db.execute("SELECT genre, body FROM stories WHERE id=?", (sid,)).fetchone()
            if not row:
                continue
            enrich(meta, row[0], row[1], cfg)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            os.replace(tmp, path)
            done += 1
            print(f"{sid:05d} [{meta['title_source']}] {meta['upload_title']}  {' '.join(meta['hashtags'])}")
    finally:
        db.close()
    print(f"Updated {done} video(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
