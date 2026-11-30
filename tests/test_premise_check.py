"""Premise screening: drops broken mechanics before drafting, and never blocks a batch."""
import unittest
from unittest.mock import patch

import story_engine as se

ITEMS = [{"premise": f"P{i}", "twist": f"T{i}", "hook": ""} for i in range(1, 4)]


class PremiseCheckTests(unittest.TestCase):
    def check(self, reply=None, genre="revenge", error=None):
        def fake(*a, **k):
            if error:
                raise error
            return reply
        with patch.object(se, "ask_json", fake), patch.object(se, "PREMISE_CHECK", True):
            return se.check_premises(genre, list(ITEMS))

    def test_flawed_premise_is_dropped_with_reason(self):
        kept, flawed = self.check({"verdicts": [{"n": 1, "ok": True, "problem": ""},
                                                {"n": 2, "ok": False, "problem": "magic script"},
                                                {"n": 3, "ok": True, "problem": ""}]})
        self.assertEqual([p["premise"] for p in kept], ["P1", "P3"])
        self.assertEqual(flawed[0][1], "magic script")

    def test_errors_and_garbage_keep_everything(self):
        self.assertEqual(self.check(error=RuntimeError("down"))[0], ITEMS)
        self.assertEqual(self.check("nonsense")[0], ITEMS)

    def test_rejecting_everything_keeps_everything(self):
        every = {"verdicts": [{"n": i, "ok": False, "problem": "x"} for i in (1, 2, 3)]}
        self.assertEqual(self.check(every)[0], ITEMS)

    def test_horror_and_disabled_skip_the_call(self):
        with patch.object(se, "ask_json", side_effect=AssertionError("called")):
            self.assertEqual(se.check_premises("horror", ITEMS)[0], ITEMS)
            with patch.object(se, "PREMISE_CHECK", False):
                self.assertEqual(se.check_premises("revenge", ITEMS)[0], ITEMS)


if __name__ == "__main__":
    unittest.main()
