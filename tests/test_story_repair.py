import contextlib
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import story_engine as se


class StoryRepairTests(unittest.TestCase):
    def test_small_edits_preserve_untouched_text(self):
        story = {'title': 'The Door', 'body': 'I opened it. He laughed.', 'comment_bait': ['a key']}
        edits = {'edits': [{'field': 'body', 'start': 2, 'end': 2, 'new': 'My brother laughed.'}]}
        with patch.object(se, 'ask_json', return_value=edits) as ask:
            result = se.repair_story('horror', story, 80, 'Identify speaker')
        self.assertEqual(result['body'], 'I opened it. My brother laughed.')
        self.assertEqual(story['body'], 'I opened it. He laughed.')
        self.assertEqual(result['title'], story['title'])
        self.assertEqual(ask.call_args.kwargs['max_tokens'], 2048)

    def test_ambiguous_edits_are_rejected(self):
        with patch.object(se, 'ask_json', return_value={'edits': [{'field': 'body', 'start': 9, 'end': 9, 'new': 'Hello.'}]}):
            with self.assertRaises(ValueError):
                se.repair_story('horror', {'title': 'Hello', 'body': 'Hi. Hi.'}, 80, 'Fix voice')

    def test_weak_or_incomplete_scores_need_rewrite(self):
        with patch.object(se, 'PASS_MEAN', 7), patch.object(se, 'PASS_MIN', 5):
            self.assertFalse(se.worth_repairing({key: 4 for key in se.SCORE_KEYS}))
            scores = {key: 8 for key in se.SCORE_KEYS}
            scores.update(policy_ok=False)
            self.assertFalse(se.worth_repairing(scores))
            scores.update(policy_ok=True, voice=4)
            self.assertTrue(se.worth_repairing(scores))
            scores['hook'] = None
            self.assertFalse(se.worth_repairing(scores))

    def test_run_repairs_then_rechecks_and_approves(self):
        premise = {'premise': 'A locked door', 'twist': 'A second key', 'hook': ''}
        original = {'title': 'The Door', 'body': ' '.join(['word'] * 180)}
        repaired = dict(original, body=' '.join(['fixed'] * 180))
        low = {key: 8 for key in se.SCORE_KEYS}
        low.update(policy_ok=True, voice=4, notes='Identify the speaker')
        good = dict(low, voice=8)
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            stack.enter_context(patch.dict(os.environ, STORY_USAGE_LOG=str(root / 'usage.jsonl')))
            stack.enter_context(patch.object(se, 'OUT_DIR', root / 'out'))
            stack.enter_context(patch.object(se, 'get_embedder', return_value=type('Embed', (), {'embed': lambda self, text: np.array([1, 0], dtype=np.float32)})()))
            stack.enter_context(patch.object(se, 'propose_premises', return_value=([premise], 0)))
            stack.enter_context(patch.object(se, 'load_samples', return_value=[]))
            writer = stack.enter_context(patch.object(se, 'write_story', return_value=original))
            repair = stack.enter_context(patch.object(se, 'repair_story', return_value=repaired))
            scorer = stack.enter_context(patch.object(se, 'score_story', side_effect=[low, good]))
            continuity = stack.enter_context(patch.object(se, 'check_continuity', return_value=[]))
            for name, value in [('CONTINUITY_CHECK', True), ('PASS_MIN', 5), ('PASS_MEAN', 7), ('BACKEND', 'api'), ('MAX_REWRITES', 2), ('WPM', 170)]:
                stack.enter_context(patch.object(se, name, value))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, 'tracker', None)
            path = str(root / 'stories.db')
            self.assertEqual(se.run('horror', 1, 180, db_path=path, workers=1), 1)
            writer.assert_called_once()
            repair.assert_called_once()
            self.assertEqual(scorer.call_count, 2)
            self.assertEqual(continuity.call_count, 1)  # only drafts that pass scoring are checked
            with contextlib.closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT body FROM stories WHERE status='approved'").fetchone()[0], repaired['body'])
