"""Occasional 'wild detail' comment bait: when it appears, how often, and where. Offline."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import story_engine as se


class WildRuleTests(unittest.TestCase):
    def test_rule_only_present_when_requested(self):
        with patch.object(se, "COMMENT_BAIT", True):
            self.assertIn("Wild detail", se.bait_rules(400, "aita", wild=True))
            self.assertNotIn("Wild detail", se.bait_rules(400, "aita"))
        with patch.object(se, "COMMENT_BAIT", False):
            self.assertEqual(se.bait_rules(400, "aita", wild=True), "")

    def test_every_genre_has_a_wild_variant_and_unknown_genres_fall_back(self):
        for genre in se.GENRES:
            self.assertIn(genre, se.WILD_BAIT)
        self.assertIn(se.WILD_BAIT_DEFAULT, se.wild_rule("unknown"))

    def test_rule_keeps_it_deadpan_harmless_and_recorded(self):
        text = se.wild_rule("horror")
        for needle in ("never winks", "never claims the story is true", "politics", "comment_bait"):
            self.assertIn(needle, text)
        self.assertIn("narrator is reliable", text)   # horror variant

    def test_writer_prompt_includes_it_only_when_wild(self):
        premise = {"premise": "p", "twist": "t", "hook": ""}
        prompts = []
        with patch.object(se, "BACKEND", "api"), patch.object(se, "COMMENT_BAIT", True), \
             patch.object(se, "ask_json", side_effect=lambda *a, **k: prompts.append(a[1]) or {"title": "T", "body": "x"}):
            se.write_story("revenge", premise, 400, wild=True)
            se.write_story("revenge", premise, 400)
        self.assertIn("Wild detail", prompts[0])
        self.assertNotIn("Wild detail", prompts[1])

    def test_long_story_gets_it_in_one_part_only(self):
        premise = {"premise": "p", "twist": "t", "hook": ""}
        prompts = []
        with patch.object(se, "BACKEND", "api"), patch.object(se, "COMMENT_BAIT", True), \
             patch.object(se, "ask_json", side_effect=lambda *a, **k: prompts.append(a[1]) or {"title": "T", "body": "x"}):
            se.write_long_story("revenge", premise, 4000, beats="1. a\n2. b\n3. c\n4. d", wild=True)
        self.assertGreaterEqual(len(prompts), 3)
        self.assertEqual(sum("Wild detail" in p for p in prompts), 1)


class PerStoryDecisionTests(unittest.TestCase):
    def run_story(self, roll, drafts):
        premise = {"premise": "A locked door", "twist": "A second key", "hook": ""}
        good = {k: 8 for k in se.SCORE_KEYS}
        good.update(policy_ok=True, notes="")
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            stack.enter_context(patch.dict(os.environ, STORY_USAGE_LOG=str(root / "u.jsonl")))
            stack.enter_context(patch.object(se, "OUT_DIR", root / "out"))
            stack.enter_context(patch.object(se, "get_embedder", return_value=type("E", (), {"embed": lambda self, t: np.array([1, 0], dtype=np.float32)})()))
            stack.enter_context(patch.object(se, "propose_premises", return_value=([premise], 0)))
            stack.enter_context(patch.object(se, "load_samples", return_value=[]))
            writer = stack.enter_context(patch.object(se, "write_story", side_effect=drafts))
            stack.enter_context(patch.object(se, "check_continuity", return_value=[]))
            stack.enter_context(patch.object(se, "score_story", return_value=good))
            stack.enter_context(patch.object(se, "repair_story", side_effect=AssertionError("must not reach the model")))
            stack.enter_context(patch.object(se.random, "random", return_value=roll))
            for name, value in [("CONTINUITY_CHECK", True), ("COMMENT_BAIT", True), ("WILD_BAIT_CHANCE", 0.35),
                                ("BACKEND", "api"), ("MAX_REWRITES", 2), ("WPM", 170), ("PASS_MEAN", 7)]:
                stack.enter_context(patch.object(se, name, value))
            stack.enter_context(contextlib.redirect_stdout(output))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, "tracker", None)
            se.run("horror", 1, 180, db_path=str(root / "s.db"), workers=1)
        return writer, output.getvalue()

    def drafts(self):   # two far-too-short drafts force rewrites, then an acceptable one
        short = {"title": "T", "body": "far too short"}
        return [short, short, {"title": "T", "body": " ".join(["word"] * 180)}]

    def test_low_roll_makes_every_draft_wild_and_says_so(self):
        writer, text = self.run_story(0.1, self.drafts())
        self.assertEqual(writer.call_count, 3)
        self.assertTrue(all(c.kwargs["wild"] is True for c in writer.call_args_list))
        self.assertIn("wild comment-bait detail", text)

    def test_high_roll_never_adds_it(self):
        writer, text = self.run_story(0.9, self.drafts())
        self.assertTrue(all(c.kwargs["wild"] is False for c in writer.call_args_list))
        self.assertNotIn("wild comment-bait detail", text)

    def test_one_roll_per_story_not_per_draft(self):
        writer, _ = self.run_story(0.1, self.drafts())
        self.assertEqual(writer.call_count, 3)
        self.assertEqual(len({c.kwargs["wild"] for c in writer.call_args_list}), 1)


if __name__ == "__main__":
    unittest.main()
