"""Import clean-up and per-genre video designs. Everything is offline: the model call is mocked."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import story_cleaner
import story_engine as se
import video_stage as vs


class SwapTests(unittest.TestCase):
    def test_swaps_keep_case_and_report_counts(self):
        text, found = story_cleaner.swap_profanity("Fuck this. It was FUCKING bullshit, and what a Bitch. Class and assistant stay.")
        self.assertEqual(text, "Frick this. It was FREAKING nonsense, and what a Jerk. Class and assistant stay.")
        self.assertEqual(found, {"fuck": 1, "fucking": 1, "bullshit": 1, "bitch": 1})

    def test_clean_text_is_untouched(self):
        self.assertEqual(story_cleaner.swap_profanity("A calm story about hello."), ("A calm story about hello.", {}))


class CleanStoryTests(unittest.TestCase):
    story = {"title": "Damn Good Shit", "body": "He was an asshole. Then something graphic happened."}

    def test_without_the_model_only_swaps(self):
        with patch.object(se, "repair_story") as repair:
            out, report = story_cleaner.clean_story("aita", self.story, ask=False)
        repair.assert_not_called()
        self.assertEqual(out["title"], "Damn Good Crap")
        self.assertIn("jerk", out["body"])
        self.assertEqual(len(report), 2)

    def test_model_passes_stop_when_nothing_changes(self):
        edits = [{**self.story, "body": "He was a jerk. Then something scary happened."}]
        with patch.object(se, "repair_story", side_effect=lambda g, s, w, f, allow_none=False: edits.pop(0) if edits else s) as repair:
            out, report = story_cleaner.clean_story("aita", self.story)
        self.assertEqual(out["body"], "He was a jerk. Then something scary happened.")
        self.assertEqual(repair.call_count, 2)
        self.assertTrue(repair.call_args.kwargs["allow_none"])
        self.assertTrue(any("edit pass 1" in line for line in report))

    def test_model_failure_keeps_the_swapped_story(self):
        with patch.object(se, "repair_story", side_effect=RuntimeError("model offline")):
            out, report = story_cleaner.clean_story("aita", self.story)
        self.assertIn("jerk", out["body"])
        self.assertTrue(any("skipped" in line for line in report))

    def test_a_swear_the_model_reintroduces_is_swapped_again(self):
        with patch.object(se, "repair_story", side_effect=[{**self.story, "body": "What the fuck."}, {**self.story, "body": "What the fuck."}]):
            out, _ = story_cleaner.clean_story("aita", self.story)
        self.assertEqual(out["body"], "What the frick.")


class ImportCleanTests(unittest.TestCase):
    def setUp(self):
        embedder = type("E", (), {"embed": lambda self, text: np.array([1, 0], dtype=np.float32)})()
        patcher = patch.object(se, "get_embedder", return_value=embedder)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_import_with_clean_saves_the_cleaned_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "s.db")
            body = "He was a total asshole at work every single day. " * 6
            with patch.object(se, "repair_story", side_effect=lambda g, s, w, f, allow_none=False: s):
                sid, warnings = se.import_story("aita", "My Shitty Boss", body, db_path=db, clean=True)
            con = se.open_db(db)
            title, saved, scores = con.execute("SELECT title, body, scores FROM stories WHERE id=?", (sid,)).fetchone()
            con.close()
        self.assertEqual(title, "My Crummy Boss")
        self.assertNotIn("asshole", saved)
        self.assertTrue(json.loads(scores)["cleaned"])
        self.assertTrue(warnings)

    def test_import_without_clean_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "s.db")
            body = "He was a total asshole at work every single day. " * 6
            with patch.object(se, "repair_story") as repair:
                sid, _ = se.import_story("aita", "My Boss", body, db_path=db)
            repair.assert_not_called()
            con = se.open_db(db)
            saved = con.execute("SELECT body FROM stories WHERE id=?", (sid,)).fetchone()[0]
            con.close()
        self.assertIn("asshole", saved)


if __name__ == "__main__":
    unittest.main()
