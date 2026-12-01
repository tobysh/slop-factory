"""File naming: slugs, lookup of old and new names, migration, and the places that use them. Offline."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import admin
import naming
import publisher
import story_engine as se
import webui


class SlugTests(unittest.TestCase):
    def test_slug_basics(self):
        self.assertEqual(naming.slug("My Boss Kept Putting My Designs On Menus!"), "my-boss-kept-putting-my-designs-on-menus")
        self.assertEqual(naming.slug("It's a Café — don’t go"), "its-a-cafe-dont-go")
        self.assertEqual(naming.slug("—— !!"), "")

    def test_slug_cuts_at_a_word_and_handles_one_huge_word(self):
        long = naming.slug("the night guard told me never to count the cars in bay nine " * 3)
        self.assertLessEqual(len(long), naming.SLUG_MAX)
        self.assertFalse(long.endswith("-"))
        self.assertTrue(long.startswith("the-night-guard"))
        self.assertEqual(len(naming.slug("x" * 200)), naming.SLUG_MAX)

    def test_stem_orders_id_genre_title_and_avoids_repeating_the_genre(self):
        self.assertEqual(naming.stem(129, "horror", "The Night Guard"), "00129-horror-the-night-guard")
        self.assertEqual(naming.stem(7, "aita", "AITA For Telling My Husband"), "00007-aita-for-telling-my-husband")
        self.assertEqual(naming.stem(5), "00005")
        self.assertEqual(naming.stem(5, "horror", "!!"), "00005-horror")

    def test_stems_sort_by_id(self):
        names = sorted([naming.stem(10, "x", "a"), naming.stem(9, "z", "b"), naming.stem(100, "a", "c")])
        self.assertEqual([n[:5] for n in names], ["00009", "00010", "00100"])


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def touch(self, *names):
        for n in names:
            (self.dir / n).write_bytes(b"x")

    def test_finds_old_and_new_names_but_not_other_stories(self):
        self.touch("00002.mp4", "00020-horror-x.mp4", "00200-horror-y.mp4", "notes.mp4", "00002.json")
        self.assertEqual(naming.find(self.dir, 2, ".mp4").name, "00002.mp4")
        self.assertEqual(naming.find(self.dir, 20, ".mp4").name, "00020-horror-x.mp4")
        self.assertIsNone(naming.find(self.dir, 3, ".mp4"))

    def test_part_files_are_not_mistaken_for_finished_videos(self):
        self.touch("00002-horror-x.part.mp4")
        self.assertIsNone(naming.find(self.dir, 2, ".mp4"))
        self.assertEqual([p.name for p in naming.files_for(self.dir, 2)], ["00002-horror-x.part.mp4"])

    def test_files_for_returns_everything_for_one_story(self):
        self.touch("00002.mp4", "00002-horror-x.json", "00002-horror-x.json.tmp", "00002-horror-x.txt", "00003-a.mp4")
        self.assertEqual(len(naming.files_for(self.dir, 2)), 4)

    def test_symlinks_are_ignored(self):
        target = self.dir / "precious.bin"
        target.write_bytes(b"x")
        (self.dir / "00009-horror-x.mp4").symlink_to(target)
        self.assertEqual(naming.files_for(self.dir, 9), [])

    def test_remove_others_keeps_only_the_new_stem(self):
        self.touch("00002.mp4", "00002.json", "00002-horror-new.mp4", "00002-horror-new.json", "00003.mp4")
        naming.remove_others(self.dir, 2, self.dir / "00002-horror-new.mp4")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["00002-horror-new.json", "00002-horror-new.mp4", "00003.mp4"])


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.db, self.videos, self.out = root / "s.db", root / "videos", root / "out"
        self.videos.mkdir()
        self.out.mkdir()
        con = publisher.open_db(str(self.db))
        con.execute("INSERT INTO stories (id, created, genre, title, body, status) VALUES (3, 0, 'horror', 'The Night Guard', 'b', 'approved')")
        con.execute("INSERT INTO videos VALUES (3, ?, 'vertical', 0)", (str(self.videos / "00003.mp4"),))
        con.commit()
        con.close()
        (self.videos / "00003.mp4").write_bytes(b"v")
        (self.videos / "00003.json").write_text(json.dumps({"story_id": 3, "file": "00003.mp4"}))
        (self.videos / "00099.mp4").write_bytes(b"orphan")      # no such story: left alone
        (self.out / "00003.txt").write_text("body")
        (self.out / "usage.jsonl").write_text("x")

    def test_dry_run_changes_nothing(self):
        naming.migrate(self.db, self.videos, self.out, apply=False, log=lambda *_: None)
        self.assertTrue((self.videos / "00003.mp4").exists())

    def test_apply_renames_updates_database_and_json_and_leaves_the_rest(self):
        naming.migrate(self.db, self.videos, self.out, apply=True, log=lambda *_: None)
        self.assertEqual(sorted(p.name for p in self.videos.iterdir()),
                         ["00003-horror-the-night-guard.json", "00003-horror-the-night-guard.mp4", "00099.mp4"])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["00003-horror-the-night-guard.txt", "usage.jsonl"])
        meta = json.loads((self.videos / "00003-horror-the-night-guard.json").read_text())
        self.assertEqual(meta["file"], "00003-horror-the-night-guard.mp4")
        with closing(sqlite3.connect(self.db)) as con:
            self.assertTrue(con.execute("SELECT path FROM videos WHERE story_id=3").fetchone()[0].endswith("00003-horror-the-night-guard.mp4"))
        self.assertEqual(naming.plan_migration(self.db, self.videos, self.out), [])       # idempotent


class ConsumerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "videos").mkdir()
        (self.root / "out").mkdir()

    def test_save_approved_names_story_files_with_genre_and_title(self):
        con = se.open_db(str(self.root / "s.db"))
        with patch.object(se, "OUT_DIR", self.root / "out"):
            sid = se.save_approved(con, "horror", {"premise": "p", "twist": "t"}, {"title": "The Night Guard", "body": "b"},
                                   {}, __import__("numpy").zeros(2), __import__("numpy").zeros(2))
        con.close()
        # model_logs/ is the audit trail the pipeline writes beside the story files; only the story files are checked here
        self.assertEqual(sorted(p.name for p in (self.root / "out").iterdir() if p.name != "model_logs"),
                         [f"{sid:05d}-horror-the-night-guard.json", f"{sid:05d}-horror-the-night-guard.txt"])

    def test_webui_finds_and_deletes_new_style_files(self):
        videos, out = self.root / "videos", self.root / "out"
        (videos / "00004-horror-x.mp4").write_bytes(b"v")
        (videos / "00004-horror-x.json").write_text("{}")
        (out / "00004-horror-x.txt").write_text("b")
        (videos / "00005-horror-keep.mp4").write_bytes(b"v")
        con = se.open_db(str(self.root / "s.db"))
        con.execute("INSERT INTO stories (id, created, genre, title, body, status) VALUES (4, 0, 'horror', 'x', 'b', 'approved')")
        con.commit()
        con.close()
        with patch.object(webui.vs, "VIDEO_DIR", videos), patch.object(se, "OUT_DIR", out), patch.object(se, "DB_PATH", str(self.root / "s.db")):
            self.assertEqual(webui.video_path(4).name, "00004-horror-x.mp4")
            self.assertEqual(webui.get_story(4)["video_file"], "00004-horror-x.mp4")
            self.assertEqual(webui.get_story(4)["file_stem"], "00004-horror-x")
            webui.delete_story(4)
        self.assertEqual([p.name for p in videos.iterdir()], ["00005-horror-keep.mp4"])
        self.assertEqual(list(out.iterdir()), [])

    def test_admin_recognises_new_style_names_and_still_spares_others(self):
        videos = self.root / "videos"
        for name in ("00004-horror-x.mp4", "00004-horror-x.json", "00005.mp4", "footage-clip.mp4", "00006-x.part.mp4"):
            (videos / name).write_bytes(b"v")
        self.assertEqual(sorted(p.name for p in admin._files(videos, admin.VIDEO_FILE)),
                         ["00004-horror-x.json", "00004-horror-x.mp4", "00005.mp4", "00006-x.part.mp4"])

    def test_publisher_queues_and_reads_new_style_files(self):
        videos = self.root / "videos"
        (videos / "00004-horror-x.mp4").write_bytes(b"v")
        (videos / "00004-horror-x.json").write_text(json.dumps({"title": "T"}))
        con = publisher.open_db(str(self.root / "s.db"))
        con.execute("INSERT INTO videos VALUES (4, 'x', 'vertical', 0)")
        con.commit()
        self.assertEqual(publisher.sync_queue(con, False, videos), [4])
        seen = {}
        publisher.run_queue(con, lambda meta, path, cfg: seen.setdefault("path", path.name) and "id",
                            {**publisher.DEFAULTS}, videos, log=lambda *_: None)
        con.close()
        self.assertEqual(seen["path"], "00004-horror-x.mp4")


if __name__ == "__main__":
    unittest.main()
