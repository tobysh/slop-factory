"""WPM calibration, spoken-time length acceptance, local overshoot, env precedence. Offline."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import story_engine as se


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = str(self.root / 'test.db')
        (self.root / 'videos').mkdir()
        db = se.open_db(self.db_path)
        for i in range(1, 5):
            db.execute("INSERT INTO stories (id, title, body) VALUES (?, 'Two words', ?)", (i, ' '.join(['w'] * 198)))
        db.commit()
        db.close()

    def video(self, n, duration):
        (self.root / 'videos' / f'{n:05d}.json').write_text(json.dumps({'story_id': n, 'duration': duration}))

    def calibrate(self, **env):
        env = {'VIDEO_OUT': str(self.root / 'videos'), 'VIDEO_SPEED': '1.0', **env}  # not the local config's speed
        with patch.dict(os.environ, env), patch.object(se, 'DB_PATH', self.db_path):
            os.environ.pop('STORY_WPM', None) if 'STORY_WPM' not in env else None
            return se.calibrate_wpm()

    def test_median_of_measured(self):
        for n, d in [(1, 60.6), (2, 60.6), (3, 60.6)]:  # 200 words in 60s = 200 wpm
            self.video(n, d)
        self.assertEqual(self.calibrate(), (200, 3))

    def test_needs_three_valid_samples(self):
        self.video(1, 60.6)
        self.video(2, 60.6)
        self.video(3, 5.0)              # 2400 wpm: implausible
        (self.root / 'videos' / '00004.json').write_text('not json')
        self.video(9, 60.6)             # story missing from db
        self.assertEqual(self.calibrate(), (se.DEFAULT_WPM, 0))

    def test_env_override_and_missing_dir(self):
        for n in (1, 2, 3):
            self.video(n, 60.6)
        self.assertEqual(self.calibrate(STORY_WPM='150'), (150, 0))
        self.assertEqual(self.calibrate(VIDEO_OUT=str(self.root / 'nope')), (se.DEFAULT_WPM, 0))

    def test_default_rate_follows_voice_speed(self):
        self.assertEqual(self.calibrate(), (se.DEFAULT_WPM, 0))
        self.assertEqual(self.calibrate(VIDEO_SPEED='1.3'), (round(se.DEFAULT_WPM * 1.3), 0))

    def test_measured_rate_is_converted_to_the_current_speed(self):
        for n in (1, 2, 3):  # rendered at 1.0x: 200 wpm
            (self.root / 'videos' / f'{n:05d}.json').write_text(json.dumps(
                {'story_id': n, 'duration': 60.6, 'voice_speed': 1.0}))
        self.assertEqual(self.calibrate(VIDEO_SPEED='1.5'), (300, 3))

    def test_apply_voice_speed_refreshes_rate_and_short_form_limit(self):
        with patch.dict(os.environ, {'VIDEO_SPEED': '1.0'}), patch.object(se, 'DB_PATH', self.db_path), \
                patch.object(se, 'WPM', 0), patch.object(se, 'SHORT_FORM_MAX_WORDS', 0), \
                patch.dict(os.environ, {'VIDEO_OUT': str(self.root / 'nope')}):
            os.environ.pop('STORY_WPM', None)
            se.apply_voice_speed(1.2)
            self.assertEqual(se.WPM, round(se.DEFAULT_WPM * 1.2))
            self.assertEqual(se.SHORT_FORM_MAX_WORDS, 3 * se.WPM)


class AcceptanceTests(unittest.TestCase):
    def test_reported_range_is_the_enforced_one(self):
        lo_s, hi_s = se.accepted_seconds()
        with patch.object(se, 'WPM', 120), patch.object(se, 'SHORT_FORM_MAX_WORDS', 1000):  # 2 words per second
            top = se.length_bounds(360, 'T')[1]  # 360 words: the time limit, not the target share, is the cap
            self.assertAlmostEqual(se.spoken_seconds('T', ' '.join(['w'] * top)), hi_s, delta=1.5)
            self.assertTrue(se.length_ok(360, 'T', ' '.join(['w'] * top)))
            self.assertFalse(se.length_ok(360, 'T', ' '.join(['w'] * (top + 1))))
        self.assertEqual(lo_s, se.SHORT_FORM_SECONDS[0])
        self.assertGreater(hi_s, se.SHORT_FORM_SECONDS[1])

    def test_short_form_seconds_boundaries(self):
        with patch.object(se, 'WPM', 120):  # 2 words per second
            body = lambda n: ' '.join(['w'] * n)
            # title 1 word: seconds = (1+n)/2 + 0.6, so the platform limits are 122-349 body words
            self.assertFalse(se.length_ok(200, 'T', body(121)))   # 61.6s: under the platform minimum
            self.assertTrue(se.length_ok(200, 'T', body(122)))    # 62.1s
            self.assertEqual(se.length_bounds(200, 'T'), (122, 250))  # upper bound: 125% of target
            self.assertFalse(se.length_ok(200, 'T', body(251)))
            self.assertEqual(se.length_bounds(459, 'T'), (276, 385))  # lower: 60% of target; upper: platform + 10% speed-up
            self.assertFalse(se.length_ok(459, 'T', body(275)))
            self.assertTrue(se.length_ok(459, 'T', body(385)))    # 193.6s = 176s x 1.1
            self.assertFalse(se.length_ok(459, 'T', body(386)))

    def test_long_form_keeps_word_tolerance(self):
        words = 3000
        self.assertTrue(se.length_ok(words, 'T', ' '.join(['w'] * 2500)))
        self.assertFalse(se.length_ok(words, 'T', ' '.join(['w'] * 2400)))


class LocalOvershootTests(unittest.TestCase):
    def test_local_adjustment_is_clamped_below_short_form_limit(self):
        premise = {'premise': 'A door moves.', 'twist': 'It follows her.'}
        story = {'title': 'The Door', 'body': ' '.join(['w'] * 450), 'comment_bait': []}
        for backend, expected in [('local', '526 BODY words'), ('api', '404 BODY words')]:
            with self.subTest(backend=backend), patch.object(se, 'BACKEND', backend), patch.object(se, 'WPM', 170), \
                 patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.35), patch.object(se, 'ask_json', return_value=story) as ask:
                se.write_story('horror', premise, 459)
                self.assertIn(expected, ask.call_args_list[0].args[1])

    def test_claude_is_asked_for_the_full_target_on_long_stories_but_less_on_short_ones(self):
        with patch.object(se, 'BACKEND', 'api'), patch.object(se, 'WPM', 170):
            self.assertEqual(se.prompt_words(1700), 1700)  # long-form: asking for 88% put drafts at the edge of the range
            self.assertLess(se.prompt_words(459), 459)    # short-form: Claude overshoots, so it is still asked for less

    def test_long_part_prompt_uses_overshoot(self):
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.5):
            self.assertEqual(se.prompt_words(1000), 1500)
            self.assertIn('1500 BODY words', se.local_length_plan(1000))


class EnvPrecedenceTests(unittest.TestCase):
    def test_pass_mean_env_beats_defaults(self):
        import importlib
        with patch.dict(os.environ, {'STORY_PASS_MEAN': '8.5', 'STORY_PREMISE_SIM': '0.6'}):
            try:
                importlib.reload(se)
                self.assertEqual((se.PASS_MEAN, se.PREMISE_SIM_MAX), (8.5, 0.6))
            finally:
                pass
        importlib.reload(se)


if __name__ == '__main__':
    unittest.main()
