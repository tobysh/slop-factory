"""Hook rules in prompts, the opener check, and the cheap repair route. Offline."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import horror_seeds
import metadata
import story_engine as se


class HookCheckTests(unittest.TestCase):
    def test_accepts_short_shocking_openers(self):
        for body in ("At 3:07 a.m. my daughter told me who was standing behind me. I did not turn around.",
                     "My brother's funeral was on Tuesday. He called me on Monday.",
                     "I counted the guests at my own wedding. There was one too many."):
            self.assertEqual(se.hook_problem(body), "", body)

    def test_rejects_long_openers(self):
        body = " ".join(["word"] * 25) + ". Then it got worse."
        self.assertIn("25 words", se.hook_problem(body))

    def test_rejects_filler_openers(self):
        for body in ("So, I need to tell you something. It was bad.", "My name is Dana and I am a nurse. It started.",
                     "I woke up to the sound of knocking. Nobody was there.", "Last summer my family moved away.",
                     "It started on a Tuesday. Nothing happened.", "“So this is my story.” He nodded.",
                     "I never thought it would happen to me. It did."):
            self.assertTrue(se.hook_problem(body), body)

    def test_does_not_flag_words_that_merely_start_alike(self):
        for body in ("Something was breathing in the vent. I held still.", "Okayama station had one platform too many.",
                     "Sorry was the last thing he said to me. He was smiling."):
            self.assertEqual(se.hook_problem(body), "", body)

    def test_unjudgeable_and_askreddit_openings_are_left_alone(self):
        self.assertEqual(se.hook_problem(" ".join(["word"] * 180)), "")        # no sentence end: cannot judge
        self.assertEqual(se.hook_problem("Story 1. So I worked nights at a hospital. It was strange.", "askreddit"), "")


class PromptTests(unittest.TestCase):
    def prompt(self, fn, *args, **kwargs):
        seen = []
        with patch.object(se, "ask_json", side_effect=lambda *a, **k: seen.append(a[1]) or {"title": "T", "body": "x", "premises": []}), \
             patch.object(se, "ask", side_effect=lambda *a, **k: seen.append(a[1]) or "plan"), patch.object(se, "BACKEND", "api"):
            try:
                fn(*args, **kwargs)
            except Exception:
                pass
        return seen[0]

    def test_writer_gets_the_cold_open_rules_for_every_genre(self):
        premise = {"premise": "p", "twist": "t", "hook": ""}
        for genre in ("horror", "revenge", "aita"):
            text = " ".join(self.prompt(se.write_story, genre, premise, 400).split())
            self.assertIn("cold open", text, genre)
            self.assertIn("twelve words or fewer", text)
            self.assertIn("never be graphic or gory", text)
            self.assertIn("I told myself it was just", text)

    def test_only_the_first_part_of_a_long_story_gets_the_hook_rules(self):
        premise = {"premise": "p", "twist": "t", "hook": ""}
        seen = []
        with patch.object(se, "BACKEND", "api"), \
             patch.object(se, "ask_json", side_effect=lambda *a, **k: seen.append(a[1]) or {"title": "T", "body": "x"}):
            se.write_long_story("revenge", premise, 4000, beats="1. a\n2. b\n3. c\n4. d")
        self.assertIn("cold open", seen[0])
        self.assertTrue(all("cold open" not in s for s in seen[1:]))

    def test_premise_and_beat_prompts_ask_for_a_cold_open(self):
        self.assertIn("cold-open first line", self.prompt(se.propose_premises, "revenge", 3, []))
        self.assertIn("Beat 1 is the cold open", self.prompt(se.plan_beats, "revenge", {"premise": "p", "twist": "t"}, 400))

    def test_headlines_stay_broad_and_honest(self):
        # The headline names the kind of situation; the shocking specifics belong to the story's cold open.
        for text in (se.DEFAULT_HEADLINE, horror_seeds.HEADLINE):
            self.assertIn("never the plot", text)
            self.assertIn("8-14 words", text)
            self.assertIn("really", text)
        self.assertIn("not be gory", horror_seeds.HEADLINE)

    def test_rubric_marks_quiet_openers_down(self):
        self.assertIn("Score 4 or below if the story opens with scene-setting", se.RUBRIC)

    def test_horror_opens_on_the_wrongness(self):
        self.assertIn("Open on the wrongness itself", horror_seeds.CRAFT)
        self.assertNotIn("Open on the ordinary", horror_seeds.CRAFT)


class RepairRouteTests(unittest.TestCase):
    def run_story(self, drafts, repaired):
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
            repair = stack.enter_context(patch.object(se, "repair_story", return_value=repaired))
            stack.enter_context(patch.object(se, "repair_hook", repair))   # hook repairs share the mock
            stack.enter_context(patch.object(se, "check_continuity", return_value=[]))
            stack.enter_context(patch.object(se, "score_story", return_value=good))
            stack.enter_context(patch.object(se.random, "random", return_value=0.9))
            for name, value in [("CONTINUITY_CHECK", True), ("BACKEND", "api"), ("MAX_REWRITES", 2), ("WPM", 170), ("PASS_MEAN", 7)]:
                stack.enter_context(patch.object(se, name, value))
            stack.enter_context(contextlib.redirect_stdout(output))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, "tracker", None)
            made = se.run("horror", 1, 180, db_path=str(root / "s.db"), workers=1)
        return made, writer, repair, output.getvalue()

    BODY = " ".join(["word"] * 175) + "."

    def test_weak_opening_gets_a_one_sentence_repair_not_a_rewrite(self):
        weak = {"title": "T", "body": "So, I need to tell you something. " + self.BODY}
        fixed = {"title": "T", "body": "At 3:07 a.m. my daughter said who stood behind me. " + self.BODY}
        made, writer, repair, text = self.run_story([weak], fixed)
        self.assertEqual(made, 1)
        writer.assert_called_once()
        repair.assert_called_once()
        self.assertIn("Change only the opening", repair.call_args.args[3])
        self.assertIn("weak hook", text)
        self.assertIn("| targeted repair", text)

    def test_good_opening_is_untouched(self):
        good = {"title": "T", "body": "I counted the guests at my own wedding. There was one too many. " + self.BODY}
        made, writer, repair, _ = self.run_story([good], None)
        self.assertEqual(made, 1)
        repair.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class RepairHookTests(unittest.TestCase):
    BODY = "Jorey slammed his palm on my desk. He shouted that I was fired. " + " ".join(["word"] * 100) + "."

    def test_opening_is_replaced_and_rest_kept(self):
        story = {"title": "T", "body": self.BODY}
        with patch.object(se, "ask_json", side_effect=lambda *a, **k: k["validate"] and {"opening": "The recording started playing in front of everyone. Jorey went white."} ) as ask:
            ask.side_effect = lambda *a, **k: {"opening": "The recording started playing in front of everyone. Jorey went white."}
            result = se.repair_hook("revenge", story, 180, "Opening is scene-setting.", "Recording plays")
        self.assertTrue(result["body"].startswith("The recording started playing"))
        self.assertIn("word word", result["body"])
        self.assertNotIn("slammed", result["body"])

    def test_weak_replacement_is_rejected(self):
        story = {"title": "T", "body": self.BODY}
        with patch.object(se, "ask_json", side_effect=lambda *a, **k: {"opening": "So, let me tell you what happened."}):
            with self.assertRaises(ValueError):
                se.repair_hook("revenge", story, 180, "weak")
