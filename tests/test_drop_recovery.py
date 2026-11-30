"""Conflicting length prompts and repeated rewrites from distinct small defects regressions."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import story_engine as se


class DropRecoveryTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(se, "MAX_PARTS", 1)   # these cover the single-video limit
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_short_prompt_never_exceeds_acceptance_ceiling(self):
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'WPM', 200), patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.0):
            self.assertEqual(se.prompt_words(540), 540)
        for wpm in (120, 170, 200):
            with self.subTest(wpm=wpm), patch.object(se, 'BACKEND', 'local'), patch.object(se, 'WPM', wpm), \
                 patch.object(se, 'SHORT_FORM_MAX_WORDS', wpm * 3), patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.35):
                for words in (250, 350, 360):
                    self.assertLessEqual(se.prompt_words(words), se.length_bounds(words)[1])

    def test_length_repair_does_not_force_rewrite_for_new_continuity_issue(self):
        premise = {'premise': 'A locked door.', 'twist': 'The second key.'}
        original = {'title': 'Door', 'body': ' '.join(['word'] * 700)}
        fixed = dict(original, body=' '.join(['fixed'] * 550))
        final = dict(original, body=' '.join(['final'] * 550))
        scores = {key: 8 for key in se.SCORE_KEYS}
        scores.update(policy_ok=True, notes='')
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            for name, value in [('OUT_DIR', root / 'out'), ('WPM', 200), ('BACKEND', 'api'),
                                ('CONTINUITY_CHECK', True), ('MAX_REWRITES', 2), ('PASS_MEAN', 7), ('PASS_MIN', 5)]:
                stack.enter_context(patch.object(se, name, value))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            embed = type('Embed', (), {'embed': lambda self, text: np.array([1, 0], dtype=np.float32)})()
            for name, value in [('get_embedder', embed), ('propose_premises', ([premise], 0)),
                                ('load_samples', []), ('plan_beats', ''), ('score_story', scores), ('hook_problem', None)]:
                stack.enter_context(patch.object(se, name, return_value=value))
            writer = stack.enter_context(patch.object(se, 'write_story', return_value=original))
            repair = stack.enter_context(patch.object(se, 'repair_story', side_effect=[fixed, final]))
            continuity = stack.enter_context(patch.object(se, 'check_continuity', return_value=['Clarify who returned the key.']))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, 'tracker', None)
            self.assertEqual(se.run('revenge', 1, 540, db_path=root / 'stories.db', workers=1), 1)
            writer.assert_called_once()
            self.assertEqual(repair.call_count, 2)
            self.assertTrue(repair.call_args_list[0].kwargs['shorten'])
            self.assertTrue(repair.call_args_list[1].kwargs['allow_none'])
            continuity.assert_called_once()
