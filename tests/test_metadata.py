"""Titles, hashtags and captions for finished videos. Offline: the model call is faked."""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import metadata
import publisher
import story_engine as se


def fake_ask(title="Night Guard Never Counts The Cars In Bay Nine", tag="#nightshift", keywords=None):
    reply = {"title": title, "specific_hashtag": tag, "keywords": keywords or ["night shift horror", "parking garage story"]}
    return lambda *a, **k: reply


class HashtagTests(unittest.TestCase):
    def test_order_cap_and_shorts_tag(self):
        tags = metadata.build_hashtags("horror", "#nightshift", ["#storytok", "#newtrend"], vertical=True)
        self.assertEqual(tags[0], "#nightshift")
        self.assertIn("#storytok", tags[:4])
        self.assertEqual(tags[-1], "#shorts")
        self.assertLessEqual(len(tags), metadata.HASHTAG_LIMIT)
        self.assertEqual(len(set(tags)), len(tags))

    def test_horizontal_has_no_shorts_tag_and_may_use_the_extra_slot(self):
        tags = metadata.build_hashtags("horror", "#nightshift", [], vertical=False)
        self.assertNotIn("#shorts", tags)
        self.assertEqual(len(tags), metadata.HASHTAG_LIMIT)

    def test_duplicate_and_empty_tags_are_dropped(self):
        tags = metadata.build_hashtags("aita", "#AITA!", ["#storytime", ""], vertical=False)
        self.assertEqual(tags.count("#aita"), 1)
        self.assertEqual(tags.count("#storytime"), 1)

    def test_unknown_genre_still_gets_tags(self):
        self.assertIn("#storytime", metadata.build_hashtags("other", None, [], True))

    def test_normalise_tag(self):
        self.assertEqual(metadata.normalise_tag("#Night Shift!"), "#nightshift")
        self.assertEqual(metadata.normalise_tag("#"), "")
        self.assertEqual(metadata.normalise_tag("x" * 40), "")

    def test_keywords_are_deduped_and_within_youtube_limit(self):
        words = metadata.build_keywords("horror", ["scary stories"], ["a b"] * 3 + [f"phrase number {i}" for i in range(80)])
        self.assertEqual(len(words), len(set(words)))
        self.assertLessEqual(sum(len(w) + 1 for w in words), 450)


class TitleTests(unittest.TestCase):
    def test_accepts_a_good_title(self):
        self.assertTrue(metadata.title_ok("The Night Guard Told Me Never To Count The Cars"))

    def test_rejects_false_spammy_shouting_emoji_and_wrong_length(self):
        for bad in ("THIS IS A TRUE STORY ABOUT A NIGHT GUARD", "A true story about a night guard and cars",
                    "Please subscribe for more night guard stories", "Night guard stories #horror", "Short",
                    "Night guard \U0001F631 never counts the cars", "THE NIGHT GUARD NEVER COUNTS THE CARS AGAIN", "x " * 60):
            self.assertFalse(metadata.title_ok(bad), bad)

    def test_fallback_shortens_long_headlines_at_a_word(self):
        long = "My Boss " * 30
        result = metadata.fallback_title(long)
        self.assertLessEqual(len(result), metadata.TITLE_MAX)
        self.assertTrue(result.endswith("..."))
        self.assertEqual(metadata.fallback_title("Short headline here."), "Short headline here.")


class EnrichTests(unittest.TestCase):
    META = {"story_id": 5, "title": "My Boss Kept Putting My Designs On Menus For A Cafe", "format": "vertical",
            "description": "My Boss Kept Putting My Designs On Menus\n\nThis is a work of fiction.\n\n#horror #storytime #fiction #shorts",
            "tags": ["horror", "storytime"], "synthetic_media_disclosure": True}
    CFG = {"trending_tags": ["#storytok"]}

    def test_adds_everything_and_keeps_the_original_headline(self):
        meta = metadata.enrich(dict(self.META), "horror", "A story body " * 50, self.CFG, fake_ask())
        self.assertEqual(meta["title"], self.META["title"])
        self.assertEqual(meta["upload_title"], "Night Guard Never Counts The Cars In Bay Nine")
        self.assertEqual(meta["title_source"], "model")
        self.assertEqual(meta["hashtags"][0], "#nightshift")
        self.assertIn("night shift horror", meta["search_tags"])
        self.assertIn("horror", meta["search_tags"])
        self.assertTrue(meta["description"].endswith(" ".join(meta["hashtags"])))
        self.assertIn("This is a work of fiction.", meta["description"])      # disclosure survives
        self.assertNotIn("#fiction", meta["description"])
        self.assertIn(meta["upload_title"], meta["captions"]["tiktok"])
        self.assertLessEqual(len(meta["upload_title"]), 100)

    def test_bad_model_title_uses_the_fallback(self):
        meta = metadata.enrich(dict(self.META), "horror", "body", self.CFG, fake_ask(title="A TRUE STORY YOU WON'T BELIEVE"))
        self.assertEqual(meta["title_source"], "fallback")
        self.assertEqual(meta["upload_title"], self.META["title"])

    def test_model_failure_still_produces_hashtags(self):
        def boom(*a, **k):
            raise se.LLMError("offline")
        meta = metadata.enrich(dict(self.META), "horror", "body", self.CFG, boom)
        self.assertEqual(meta["title_source"], "fallback")
        self.assertIn("#horrorstories", meta["hashtags"])

    def test_prompt_contains_rules_and_no_story_ending(self):
        seen = {}

        def capture(system, user, *a, **k):
            seen["user"] = user
            return {"title": "Night Guard Never Counts The Cars In Bay Nine", "specific_hashtag": "#x1", "keywords": []}
        body = " ".join(f"w{i}" for i in range(400))
        metadata.generate("Headline", "horror", body, capture)
        self.assertIn("w149", seen["user"])
        self.assertNotIn("w150", seen["user"])                     # only the opening is sent
        for needle in ("sensational", "curiosity gap", "give away the ending", "true, real"):
            self.assertIn(needle, seen["user"])

    def test_metadata_is_a_cheap_stage_in_hybrid_mode(self):
        with patch.object(se, "BACKEND", "hybrid"):
            self.assertEqual(se.backend_for_stage("metadata"), "local")
        self.assertIn("metadata", se.MODELS)


class UploadUsesItTests(unittest.TestCase):
    def test_publisher_prefers_upload_title_and_search_tags(self):
        meta = {"title": "Long on-screen headline " * 5, "upload_title": "Night Guard Never Counts The Cars",
                "tags": ["old"], "search_tags": ["night shift horror"], "description": "d"}
        resource = publisher.video_resource(meta, publisher.DEFAULTS)
        self.assertEqual(resource["snippet"]["title"], "Night Guard Never Counts The Cars")
        self.assertEqual(resource["snippet"]["tags"], ["night shift horror"])

    def test_publisher_still_works_with_older_metadata(self):
        resource = publisher.video_resource({"title": "Old title", "tags": ["a"], "description": "d"}, publisher.DEFAULTS)
        self.assertEqual((resource["snippet"]["title"], resource["snippet"]["tags"]), ("Old title", ["a"]))


class CommandLineTests(unittest.TestCase):
    def test_backfills_existing_videos_once_and_force_redoes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "s.db"
            con = se.open_db(str(db))
            con.execute("INSERT INTO stories (id, created, genre, title, body, status) VALUES (5, 0, 'horror', 'T', 'a body of words', 'approved')")
            con.commit()
            con.close()
            video_dir = root / "videos"
            video_dir.mkdir()
            (video_dir / "00005.json").write_text(json.dumps(TestMeta.META))
            with patch.dict(os.environ, {"VIDEO_OUT": str(video_dir)}), patch.object(se, "DB_PATH", str(db)), \
                 patch.object(metadata, "settings", return_value={"trending_tags": []}), \
                 patch.object(metadata.se, "ask_json", fake_ask()):
                self.assertEqual(metadata.main(["--all"]), 0)
                first = json.loads((video_dir / "00005.json").read_text())
                self.assertEqual(first["upload_title"], "Night Guard Never Counts The Cars In Bay Nine")
                with patch.object(metadata.se, "ask_json", fake_ask(title="A Different Title For The Same Story")):
                    metadata.main(["--all"])
                    self.assertEqual(json.loads((video_dir / "00005.json").read_text())["upload_title"], first["upload_title"])
                    metadata.main(["--all", "--force"])
                    self.assertEqual(json.loads((video_dir / "00005.json").read_text())["upload_title"],
                                     "A Different Title For The Same Story")


class TestMeta:
    META = EnrichTests.META


if __name__ == "__main__":
    unittest.main()
