"""Exercise real run-loop rejection history without model calls."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import story_engine as se


class RejectionLoggingTests(unittest.TestCase):
    def test_drop_explains_every_attempt_and_persists_feedback(self):
        premise = {'premise': 'A stranger claims the locked room is his.', 'twist': 'He has the original deed.', 'hook': ''}
        scores = {key: 8 for key in se.SCORE_KEYS}
        scores.update(voice=4, policy_ok=True, notes='Dialogue does not identify the speaker.')
        short = {'title': 'The Locked Room', 'body': 'too short'}
        full = {'title': 'The Locked Room', 'body': ' '.join(['word'] * 180)}
        def premises(*args):
            if premises.called:
                se.STOP.set()
                return [], 0
            premises.called = True
            return [premise], 0
        premises.called = False
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, STORY_USAGE_LOG=str(Path(tmp) / 'usage.jsonl')))
            stack.enter_context(patch.object(se, 'get_embedder', return_value=type('Embed', (), {'embed': lambda self, text: np.array([1, 0], dtype=np.float32)})()))
            stack.enter_context(patch.object(se, 'load_samples', return_value=[]))
            stack.enter_context(patch.object(se, 'propose_premises', side_effect=premises))
            stack.enter_context(patch.object(se, 'write_story', side_effect=[short, full, full]))
            stack.enter_context(patch.object(se, 'repair_story', return_value=full))  # continuity -> targeted repair
            stack.enter_context(patch.object(se, 'check_continuity', side_effect=[['The key changes hands without explanation.'], []]))
            stack.enter_context(patch.object(se, 'score_story', return_value=scores))
            stack.enter_context(patch.object(se, 'CONTINUITY_CHECK', True))
            stack.enter_context(patch.object(se, 'MAX_REWRITES', 2))
            stack.enter_context(patch.object(se, 'PASS_MIN', 5))
            stack.enter_context(patch.object(se, 'BACKEND', 'api'))
            stack.enter_context(patch.object(se, 'WPM', 170))
            stack.enter_context(patch.object(se, 'voice_speed', return_value=1.0))  # not the local config's speed
            stack.enter_context(contextlib.redirect_stdout(output))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            db_path = str(Path(tmp) / 'stories.db')
            self.assertEqual(se.run('horror', 1, 180, db_path=db_path, workers=1), 0)
            with contextlib.closing(sqlite3.connect(db_path)) as db:
                rows = db.execute('SELECT scores FROM stories ORDER BY id').fetchall()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(json.loads(row[0])['rejection_feedback'] for row in rows))
        text = output.getvalue()
        self.assertIn('draft 1/3 | wrong length:', text)
        self.assertIn('accepted 62-194 seconds', text)  # the platform limit plus the fit-to-length speed-up
        self.assertNotIn('voice speed;', text)
        self.assertIn('draft 2/3 | continuity:', text)
        self.assertIn('The key changes hands without explanation.', text)
        self.assertIn('scores below minimum 5: voice=4', text)
        self.assertIn('Dialogue does not identify the speaker.', text)
        drop = next(line for line in text.splitlines() if line.startswith('[drop]'))
        self.assertIn('exhausted 3 drafts', drop)
        self.assertIn('wrong length -> continuity -> scored too low', drop)
        self.assertIn('final reason:', drop)

    def test_policy_and_average_failure_are_explicit(self):
        scores = {key: 6 for key in se.SCORE_KEYS}
        scores.update(policy_ok=False, notes='Content boundary breached.')
        with patch.object(se, 'PASS_MEAN', 7):
            reason = se.score_failure_reason(scores)
        self.assertIn('policy_ok=false', reason)
        self.assertIn('average 6.00 below required 7', reason)
        self.assertIn('Content boundary breached.', reason)
