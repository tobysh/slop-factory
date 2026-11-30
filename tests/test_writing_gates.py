"""Continuity evidence checks and repair routing for length/continuity failures. Offline."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import story_engine as se

STORY = ("I met Miguel at the cafe on Monday. He said his car went off the coast road three years ago. "
         "By Friday he swore the accident was last spring.")


class VerifiedIssueTests(unittest.TestCase):
    def test_keeps_issue_with_real_quotes(self):
        issue = {"problem": "The accident date changes.", "quote_a": "car went off the coast road three years ago",
                 "quote_b": "the accident was last spring"}
        kept, dropped = se.verified_issues([issue], STORY)
        self.assertEqual(dropped, 0)
        self.assertIn("The accident date changes.", kept[0])
        self.assertIn('"the accident was last spring"', kept[0])

    def test_quotes_match_despite_case_and_punctuation(self):
        issue = {"problem": "x", "quote_a": "He said, his CAR went off", "quote_b": ""}
        self.assertEqual(se.verified_issues([issue], STORY)[1], 0)

    def test_drops_invented_short_duplicate_and_plain_issues(self):
        raw = [{"problem": "Invented.", "quote_a": "she was a part-time data analyst", "quote_b": ""},
               {"problem": "Too short.", "quote_a": "Miguel", "quote_b": ""},
               {"problem": "Same quote.", "quote_a": "met Miguel at the cafe", "quote_b": "met Miguel at the cafe"},
               {"problem": "Second invented.", "quote_a": "met Miguel at the cafe", "quote_b": "a yoga class"},
               "A plain string with no evidence."]
        self.assertEqual(se.verified_issues(raw, STORY), ([], 5))

    def test_check_continuity_filters_reply(self):
        reply = {"ok": False, "issues": [{"problem": "Invented.", "quote_a": "not in the story at all", "quote_b": ""}]}
        with patch.object(se, 'ask_json', return_value=reply), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(se.check_continuity({"title": "T", "body": STORY}), [])
        self.assertIn("Ignored 1 continuity issue", out.getvalue())


class RepairRoutingTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(se, "MAX_PARTS", 1)   # these cover the single-video limit
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_loop(self, drafts, continuity, repaired, scores):
        premise = {'premise': 'A locked door', 'twist': 'A second key', 'hook': ''}
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            stack.enter_context(patch.dict(os.environ, STORY_USAGE_LOG=str(root / 'usage.jsonl')))
            stack.enter_context(patch.object(se, 'OUT_DIR', root / 'out'))
            stack.enter_context(patch.object(se, 'get_embedder', return_value=type('E', (), {'embed': lambda self, t: np.array([1, 0], dtype=np.float32)})()))
            stack.enter_context(patch.object(se, 'propose_premises', return_value=([premise], 0)))
            stack.enter_context(patch.object(se, 'load_samples', return_value=[]))
            writer = stack.enter_context(patch.object(se, 'write_story', side_effect=drafts))
            repair = stack.enter_context(patch.object(se, 'repair_story', return_value=repaired))
            stack.enter_context(patch.object(se, 'repair_hook', repair))   # hook repairs share the mock
            checker = stack.enter_context(patch.object(se, 'check_continuity', side_effect=continuity))
            scorer = stack.enter_context(patch.object(se, 'score_story', **({'side_effect': scores} if isinstance(scores, list) else {'return_value': scores})))
            for name, value in [('CONTINUITY_CHECK', True), ('PASS_MIN', 5), ('PASS_MEAN', 7), ('BACKEND', 'api'),
                                ('MAX_REWRITES', 2), ('WPM', 170)]:
                stack.enter_context(patch.object(se, name, value))
            stack.enter_context(contextlib.redirect_stdout(output))
            se.STOP.clear()
            self.addCleanup(se.STOP.clear)
            self.addCleanup(setattr, se._usage_context, 'tracker', None)
            made = se.run('horror', 1, 180, db_path=str(root / 'stories.db'), workers=1)
        self.scorer = scorer
        return made, writer, repair, checker, output.getvalue()

    good = dict({k: 8 for k in se.SCORE_KEYS}, policy_ok=True, notes='')

    def test_slightly_long_draft_is_edited_not_rewritten(self):
        long = {'title': 'The Door', 'body': ' '.join(['word'] * 260)}   # over the 225-word cap, within slack
        fixed = {'title': 'The Door', 'body': ' '.join(['word'] * 200)}
        made, writer, repair, _, text = self.run_loop([long], [[]], fixed, self.good)
        self.assertEqual(made, 1)
        writer.assert_called_once()
        repair.assert_called_once()
        self.assertIn('cut about', repair.call_args.args[3])
        self.assertFalse(repair.call_args.kwargs['allow_none'])
        self.assertIn('| targeted repair', text)

    def test_far_off_length_is_rewritten(self):
        tiny = {'title': 'The Door', 'body': 'far too short'}
        ok = {'title': 'The Door', 'body': ' '.join(['word'] * 180)}
        made, writer, repair, _, _ = self.run_loop([tiny, ok], [[]], ok, self.good)
        self.assertEqual(made, 1)
        self.assertEqual(writer.call_count, 2)
        repair.assert_not_called()

    def test_continuity_issue_goes_to_declinable_repair_without_recheck(self):
        ok = {'title': 'The Door', 'body': ' '.join(['word'] * 180)}
        made, writer, repair, checker, _ = self.run_loop([ok], [['The key changes hands. ("a" vs "b")']], ok, self.good)
        self.assertEqual(made, 1)
        writer.assert_called_once()
        self.assertTrue(repair.call_args.kwargs['allow_none'])
        checker.assert_called_once()   # the writer adjudicated the report; the checker is not rerun


    def test_hook_only_failure_gets_an_opening_edit_without_continuity_recheck(self):
        ok = {'title': 'The Door', 'body': ' '.join(['word'] * 180)}
        weak_hook = dict(self.good, hook=3, notes='The opening is scene-setting.')
        made, writer, repair, checker, text = self.run_loop([ok], [[]], ok, [weak_hook, self.good])
        self.assertEqual(made, 1)
        writer.assert_called_once()                       # no full rewrite
        repair.assert_called_once()
        self.assertIn('Only the opening is weak', repair.call_args.args[3])
        self.assertIn('scene-setting', repair.call_args.args[3])
        checker.assert_called_once()                      # continuity already passed on this draft
        self.assertEqual(self.scorer.call_count, 2)

    def test_weak_hook_with_other_weak_scores_is_not_an_opening_edit(self):
        self.assertFalse(se.hook_only_failure(dict(self.good, hook=3, twist=6)))
        self.assertTrue(se.hook_only_failure(dict(self.good, hook=3)))
        self.assertFalse(se.hook_only_failure(dict(self.good, hook=3, policy_ok=False)))


class RepairDeclineTests(unittest.TestCase):
    def test_allow_none_accepts_empty_edits(self):
        story = {'title': 'T', 'body': 'Some body text here.'}
        with patch.object(se, 'ask_json', side_effect=lambda *a, **k: (k['validate']({'edits': []}), {'edits': []})[1]):
            self.assertEqual(se.repair_story('horror', story, 100, 'x', allow_none=True), story)
        with patch.object(se, 'ask_json', side_effect=lambda *a, **k: k['validate']({'edits': []})):
            with self.assertRaises(ValueError):
                se.repair_story('horror', story, 100, 'x')


if __name__ == '__main__':
    unittest.main()
