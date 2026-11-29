"""A rambling local plan must not kill the premise or stop the batch. Offline."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import local_story
import story_engine as se


def _unit():
    """A random unit vector, like the real embedder returns (cosine similarity must stay within -1..1)."""
    v = np.random.default_rng().normal(size=64).astype("float32")
    return v / np.linalg.norm(v)


class PlanBeatsTests(unittest.TestCase):
    PREMISE = {"premise": "p", "twist": "t", "hook": ""}

    def run_plan(self, replies):
        out = io.StringIO()
        with patch.object(se, "ask", side_effect=replies) as ask, contextlib.redirect_stdout(out):
            return se.plan_beats("horror", self.PREMISE, 459), ask.call_count, out.getvalue()

    def test_one_runaway_is_retried(self):
        plan, calls, text = self.run_plan([se.LLMTruncated("long"), "1. beat"])
        self.assertEqual((plan, calls), ("1. beat", 2))
        self.assertIn("1/2", text)

    def test_two_runaways_fall_back_to_no_plan(self):
        plan, calls, text = self.run_plan([se.LLMTruncated("long"), se.LLMTruncated("long")])
        self.assertEqual((plan, calls), ("", 2))
        self.assertIn("without a story plan", text)

    def test_other_errors_are_not_swallowed(self):
        with patch.object(se, "ask", side_effect=se.LLMError("offline")), self.assertRaises(se.LLMError):
            se.plan_beats("horror", self.PREMISE, 459)


class LocalOptionsTests(unittest.TestCase):
    def options_for(self, stage):
        seen = {}

        def fake(url, path, payload=None, timeout=0):
            seen.update(payload)
            return {"done": True, "message": {"content": "x"}}
        with patch.object(local_story, "request_json", side_effect=fake):
            local_story.chat("http://127.0.0.1:11434", "qwen3:8b", 16384, "s", "u", None, 16000, stage, 5)
        return seen["options"]

    def test_plans_have_a_small_budget_and_anti_loop_settings(self):
        beats = self.options_for("beats")
        self.assertEqual((beats["num_predict"], beats["temperature"], beats["repeat_penalty"]), (2048, 0.5, 1.1))

    def test_other_stages_are_unchanged(self):
        write = self.options_for("write")
        self.assertEqual((write["temperature"], write["num_predict"]), (0.8, 8192))
        self.assertNotIn("repeat_penalty", write)
        self.assertEqual(self.options_for("score")["temperature"], 0.2)


class StreakTests(unittest.TestCase):
    def test_truncated_replies_do_not_trip_the_failure_streak(self):
        premises = [{"premise": f"p{i}", "twist": "t", "hook": ""} for i in range(se.MAX_FAILURE_STREAK + 3)]
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            stack.enter_context(patch.dict(os.environ, STORY_USAGE_LOG=str(root / "u.jsonl")))
            stack.enter_context(patch.object(se, "OUT_DIR", root / "out"))
            stack.enter_context(patch.object(se, "get_embedder", return_value=type("E", (), {"embed": lambda self, t: _unit()})()))
            stack.enter_context(patch.object(se, "propose_premises", return_value=(premises, 0)))
            stack.enter_context(patch.object(se, "load_samples", return_value=[]))
            stack.enter_context(patch.object(se, "plan_beats", return_value=""))
            writer = stack.enter_context(patch.object(se, "write_story", side_effect=se.LLMTruncated("cut off")))
            stack.enter_context(patch.object(se, "BACKEND", "api"))
            stack.enter_context(patch.object(se, "PREMISE_SIM_MAX", 1.1))
            stack.enter_context(contextlib.redirect_stdout(out))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, "tracker", None)
            se.run("horror", 1, 400, db_path=str(root / "s.db"), workers=1)
        self.assertNotIn("[stop]", out.getvalue())
        self.assertGreater(writer.call_count, se.MAX_FAILURE_STREAK)     # every premise was tried
        self.assertIn("'truncated':", out.getvalue())

    def test_real_outages_still_stop_the_run(self):
        premises = [{"premise": f"q{i}", "twist": "t", "hook": ""} for i in range(se.MAX_FAILURE_STREAK + 3)]
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            stack.enter_context(patch.dict(os.environ, STORY_USAGE_LOG=str(root / "u.jsonl")))
            stack.enter_context(patch.object(se, "OUT_DIR", root / "out"))
            stack.enter_context(patch.object(se, "get_embedder", return_value=type("E", (), {"embed": lambda self, t: _unit()})()))
            stack.enter_context(patch.object(se, "propose_premises", return_value=(premises, 0)))
            stack.enter_context(patch.object(se, "load_samples", return_value=[]))
            stack.enter_context(patch.object(se, "plan_beats", return_value=""))
            stack.enter_context(patch.object(se, "write_story", side_effect=se.LLMError("backend down")))
            stack.enter_context(patch.object(se, "BACKEND", "api"))
            stack.enter_context(patch.object(se, "PREMISE_SIM_MAX", 1.1))
            stack.enter_context(contextlib.redirect_stdout(out))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, "tracker", None)
            se.run("horror", 1, 400, db_path=str(root / "s.db"), workers=1)
        self.assertIn("[stop]", out.getvalue())


if __name__ == "__main__":
    unittest.main()
