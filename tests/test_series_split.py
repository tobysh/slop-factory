"""Overlong short-form drafts are accepted as a series and split at sentence ends. Offline."""
import unittest
from unittest.mock import patch

import story_engine as se
import video_stage as vs


class SeriesBoundsTests(unittest.TestCase):
    def test_series_raises_upper_bound_but_not_lower(self):
        with patch.object(se, "WPM", 170), patch.object(se, "MAX_PARTS", 1):
            lo1, hi1 = se.length_bounds(459)
        with patch.object(se, "WPM", 170), patch.object(se, "MAX_PARTS", 3):
            lo3, hi3 = se.length_bounds(459)
        self.assertEqual(lo1, lo3)
        self.assertGreater(hi3, hi1)
        self.assertLessEqual(hi3, 459 * se.SERIES_MAX_SHARE)

    def test_needs_series_only_above_single_video_limit(self):
        with patch.object(se, "WPM", 170), patch.object(se, "MAX_PARTS", 3):
            self.assertFalse(se.needs_series(459, "T", "word " * 500))
            self.assertTrue(se.needs_series(459, "T", "word " * 800))
            self.assertTrue(se.length_ok(459, "T", "word " * 800))
            self.assertFalse(se.length_ok(459, "T", "word " * 1000))


class SplitTests(unittest.TestCase):
    def words(self, n=420):
        return [(f"w{i}" + ("." if i % 12 == 11 else ""), i * 0.5, i * 0.5 + 0.4) for i in range(n)]

    def test_auto_part_seconds(self):
        self.assertEqual(vs.auto_part_seconds(500, 5.0, 3), 0.0)
        self.assertGreater(vs.auto_part_seconds(250, 5.0, 3), 0)
        self.assertLessEqual(vs.auto_part_seconds(250, 5.0, 3), 176.0)

    def test_snapped_parts_end_on_sentences(self):
        words = self.words()
        ranges = vs.split_ranges(words, 0, words[-1][2], 150.0, 5.0, snap=True)
        self.assertGreaterEqual(len(ranges), 2)
        ends = {b for w, a, b in words if w.endswith(".")}
        for _, stop in ranges[:-1]:
            self.assertIn(stop, ends)


if __name__ == "__main__":
    unittest.main()
