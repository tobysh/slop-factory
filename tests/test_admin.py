"""Wipe/reset behaviour on throwaway data. Nothing here touches the real database or folders."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import admin
import publisher


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.loc = admin.Locations(db_path=root / "s.db", video_dir=root / "videos", out_dir=root / "out",
                                   backup_dir=root / "backups")
        self.loc.videos.mkdir()
        self.loc.out.mkdir()
        con = publisher.open_db(str(self.loc.db))
        for sid, status in [(1, "approved"), (2, "approved"), (3, "rejected:wrong_length"), (4, "rejected:continuity")]:
            con.execute("INSERT INTO stories (id, created, genre, title, body, status, scores) VALUES (?,?,?,?,?,?,?)",
                        (sid, 0, "horror", f"T{sid}", "body", status, "{}"))
        con.execute("INSERT INTO premises (created, genre, premise, twist) VALUES (0,'horror','p','t')")
        for sid in (1, 2):
            con.execute("INSERT INTO videos VALUES (?,?,?,0)", (sid, "x", "vertical"))
        for sid, status in [(1, "uploaded"), (2, "review")]:
            con.execute("INSERT INTO uploads (story_id, platform, status) VALUES (?, 'youtube', ?)", (sid, status))
        con.commit()
        con.close()
        for name in ("00001.mp4", "00001.json", "00002.mp4", "00002.json", "00002.part.mp4", "notes.txt", "keep.mp4"):
            (self.loc.videos / name).write_bytes(b"v")
        for name in ("00001.json", "00001.txt", "usage.jsonl", "ollama.log", "local-mode-check.json"):
            (self.loc.out / name).write_text("x\n")
        self.loc.usage = self.loc.out / "usage.jsonl"

    def count(self, sql):
        with closing(sqlite3.connect(self.loc.db)) as con:
            return con.execute(sql).fetchone()[0]

    def names(self, folder):
        return sorted(p.name for p in folder.iterdir())

    def test_inventory_counts(self):
        inv = admin.inventory(self.loc)
        self.assertEqual((inv["stories"]["count"], inv["rejected"]["count"], inv["premises"]["count"],
                          inv["videos"]["count"], inv["history"]["count"]), (2, 2, 1, 2, 1))
        self.assertGreater(inv["videos"]["bytes"], 0)

    def test_confirmation_word_is_required_and_nothing_changes_without_it(self):
        for bad in (None, "", "delete", "yes"):
            with self.assertRaises(ValueError):
                admin.wipe(["videos"], self.loc, bad, log=lambda *_: None)
        self.assertEqual(self.count("SELECT COUNT(*) FROM videos"), 2)
        self.assertFalse(self.loc.backups.exists())

    def test_unknown_or_empty_selection_is_rejected(self):
        for bad in ([], ["stories", "bogus"]):
            with self.assertRaises(ValueError):
                admin.wipe(bad, self.loc, "DELETE", log=lambda *_: None)

    def test_videos_only_keeps_stories_and_uploaded_history(self):
        report = admin.wipe(["videos"], self.loc, "DELETE", log=lambda *_: None)
        self.assertEqual(self.names(self.loc.videos), ["keep.mp4", "notes.txt"])      # only NNNNN.* files removed
        self.assertEqual(self.count("SELECT COUNT(*) FROM videos"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM stories"), 4)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE status='uploaded'"), 1)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE status='review'"), 0)
        self.assertIn("00001.txt", self.names(self.loc.out))
        self.assertTrue(Path(report["backup"]).is_file())

    def test_stories_also_removes_their_videos_and_text_files(self):
        admin.wipe(["stories"], self.loc, "DELETE", log=lambda *_: None)
        self.assertEqual(self.count("SELECT COUNT(*) FROM stories WHERE status='approved'"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM stories WHERE status LIKE 'rejected:%'"), 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM videos"), 0)
        self.assertEqual(self.names(self.loc.videos), ["keep.mp4", "notes.txt"])
        self.assertEqual(self.names(self.loc.out), ["local-mode-check.json", "ollama.log", "usage.jsonl"])

    def test_rejected_premises_usage_and_history_are_independent(self):
        admin.wipe(["rejected", "premises", "usage"], self.loc, "DELETE", log=lambda *_: None)
        self.assertEqual(self.count("SELECT COUNT(*) FROM stories"), 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM premises"), 0)
        self.assertFalse((self.loc.out / "usage.jsonl").exists())
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 2)
        admin.wipe(["history"], self.loc, "DELETE", log=lambda *_: None)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 0)

    def test_everything_resets_numbering_and_spares_everything_else(self):
        admin.wipe(["everything"], self.loc, "DELETE", log=lambda *_: None)
        for table in ("stories", "premises", "videos", "uploads"):
            self.assertEqual(self.count(f"SELECT COUNT(*) FROM {table}"), 0)
        with closing(sqlite3.connect(self.loc.db)) as con:
            con.execute("INSERT INTO stories (created, genre, title, body, status) VALUES (0,'horror','T','b','approved')")
            self.assertEqual(con.execute("SELECT id FROM stories").fetchone()[0], 1)
        self.assertEqual(self.names(self.loc.videos), ["keep.mp4", "notes.txt"])
        self.assertEqual(self.names(self.loc.out), ["local-mode-check.json", "ollama.log"])

    def test_numbering_continues_when_history_is_kept(self):
        admin.wipe(["stories", "rejected"], self.loc, "DELETE", log=lambda *_: None)
        with closing(sqlite3.connect(self.loc.db)) as con:
            con.execute("INSERT INTO stories (created, genre, title, body, status) VALUES (0,'horror','T','b','approved')")
            self.assertEqual(con.execute("SELECT id FROM stories").fetchone()[0], 5)   # no clash with upload history

    def test_backup_contains_the_data_that_was_deleted(self):
        report = admin.wipe(["everything"], self.loc, "DELETE", log=lambda *_: None)
        with closing(sqlite3.connect(report["backup"])) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM stories").fetchone()[0], 4)

    def test_missing_folders_and_database_are_fine(self):
        empty = admin.Locations(db_path=Path(self.tmp.name) / "none.db", video_dir=Path(self.tmp.name) / "nv",
                                out_dir=Path(self.tmp.name) / "no", backup_dir=Path(self.tmp.name) / "nb")
        self.assertEqual(admin.inventory(empty)["stories"]["count"], 0)
        self.assertIsNone(admin.wipe(["everything"], empty, "DELETE", log=lambda *_: None)["backup"])

    def test_symlinks_are_not_followed(self):
        target = Path(self.tmp.name) / "precious.mp4"
        target.write_bytes(b"keep me")
        (self.loc.videos / "00009.mp4").symlink_to(target)
        admin.wipe(["videos"], self.loc, "DELETE", log=lambda *_: None)
        self.assertTrue(target.is_file())


if __name__ == "__main__":
    unittest.main()
