"""The stories.words column: migration, backfill, parity and new inserts (temp DB only)."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import story_engine as se
import webui

BODIES = ["one two  three\n\nfour\tfive", "", "  lead and trail  ", "single"]


class WordsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def old_db(self):
        path = self.root / "old.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE stories (id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, genre TEXT, "
                    "premise TEXT, twist TEXT, title TEXT, body TEXT, status TEXT, scores TEXT, "
                    "premise_emb BLOB, story_emb BLOB)")
        for b in BODIES:
            con.execute("INSERT INTO stories (genre, title, body, status) VALUES ('horror','T',?,'approved')", (b,))
        con.commit()
        con.close()
        return path

    def test_migration_backfills_exactly(self):
        path = self.old_db()
        db = se.open_db(str(path))
        got = [r[0] for r in db.execute("SELECT words FROM stories ORDER BY id")]
        self.assertEqual(got, [len(b.split()) for b in BODIES])
        db.close()
        se.open_db(str(path)).close()  # idempotent

    def test_new_inserts_set_words(self):
        db = se.open_db(str(self.root / "new.db"))
        story = {"title": "T", "body": "a b  c\nd"}
        prem = {"premise": "p", "twist": "t"}
        emb = np.zeros(3)
        with patch.object(se, "OUT_DIR", self.root / "out"), patch.object(se, "audit_event"):
            se.save_approved(db, "horror", prem, story, {}, emb, emb)
            se.save_rejected(db, "horror", prem, story, {}, "length", emb, None)
        self.assertEqual([r[0] for r in db.execute("SELECT words FROM stories ORDER BY id")], [4, 4])

    def test_list_and_get_match_split(self):
        path = self.root / "web.db"
        db = se.open_db(str(path))
        for b in BODIES:
            db.execute("INSERT INTO stories (genre, title, body, status) VALUES ('horror','T',?,'approved')", (b,))
        db.commit()  # words left NULL: the list falls back and stores it
        db.close()
        with patch.object(se, "DB_PATH", path):
            rows = {r["id"]: r["words"] for r in webui.list_stories()}
            self.assertEqual([rows[i] for i in (1, 2, 3, 4)], [len(b.split()) for b in BODIES])
            self.assertEqual(webui.get_story(1)["words"], 5)
        con = sqlite3.connect(path)
        self.assertEqual([r[0] for r in con.execute("SELECT words FROM stories ORDER BY id")],
                         [len(b.split()) for b in BODIES])
        con.close()


if __name__ == "__main__":
    unittest.main()
