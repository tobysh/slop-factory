"""Weak premises stop early instead of burning rewrites that measured +0.05 on average."""
import unittest
from unittest.mock import patch

import story_engine as se


def scores(**over):
    d = {k: 7 for k in se.SCORE_KEYS}
    d.update(structure=7, policy_ok=True, notes="")
    d.update(over)
    return d


class DraftBudgetTests(unittest.TestCase):
    def test_low_mean_is_unsalvageable(self):
        with patch.object(se, "DROP_MEAN", 5.5):
            self.assertTrue(se.premise_unsalvageable(scores(hook=4, twist=5, pacing=5, voice=5, tts=6, structure=5)))

    def test_broken_plot_is_unsalvageable_even_with_good_prose(self):
        self.assertTrue(se.premise_unsalvageable(scores(hook=9, voice=9, tts=9, pacing=8, structure=3)))

    def test_near_miss_and_weak_hook_stay_repairable(self):
        self.assertFalse(se.premise_unsalvageable(scores(hook=4)))
        self.assertFalse(se.premise_unsalvageable(scores(twist=6, structure=6, voice=6)))

    def test_missing_scores_are_not_judged(self):
        self.assertFalse(se.premise_unsalvageable({"hook": 3, "policy_ok": True}))


if __name__ == "__main__":
    unittest.main()
