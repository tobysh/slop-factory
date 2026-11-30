"""Token reductions retain valid lengths and unchanged approval rules. Offline."""
import json
import unittest
from unittest.mock import patch
import story_engine as se


class EfficiencyTests(unittest.TestCase):
    def test_shorten_returns_only_ids_and_preserves_hook_ending_and_bait(self):
        sentences = [' '.join([f'word{i}'] * 10) + '.' for i in range(10)]
        story = {'title': 'Title', 'body': ' '.join(sentences), 'comment_bait': ['a key']}
        def ask(*args, **kwargs):
            self.assertEqual(kwargs['max_tokens'], 512)
            self.assertEqual(kwargs['tries'], 1)
            data = {'drop': [2, 3]}
            kwargs['validate'](data)
            return data
        with patch.object(se, 'ask_json', side_effect=ask), patch.object(se, 'length_ok', side_effect=lambda words, title, body: len(body.split()) == 80):
            result = se.repair_story('horror', story, 80, 'Too long', shorten=True)
        self.assertEqual(result['body'], ' '.join(sentences[:1] + sentences[3:]))
        self.assertEqual(result['comment_bait'], ['a key'])
        self.assertEqual(story['body'], ' '.join(sentences))
        self.assertLess(len(json.dumps({'drop': [2, 3]})), 30)

    def test_bad_deletions_and_out_of_bounds_lengths_are_refused(self):
        story = {'title': 'Title', 'body': 'First. Middle. Last.'}
        for data in ({'drop': [1]}, {'drop': [3]}, {'drop': [2, 2]}, {'drop': [True]}, {'drop': []}, {'drop': [99]}):
            with self.subTest(data=data), patch.object(se, 'ask_json', return_value=data):
                with self.assertRaises(ValueError):
                    se.shorten_story('horror', story, 50)
        with patch.object(se, 'ask_json', return_value={'drop': [2]}), patch.object(se, 'length_ok', return_value=False):
            with self.assertRaisesRegex(ValueError, 'accepted length'):
                se.shorten_story('horror', story, 50)

    def test_ranges_are_applied_against_original_even_when_out_of_order(self):
        story = {'title': 'Title', 'body': 'One. Two. Three. Four.'}
        edits = {'edits': [{'field': 'body', 'start': 3, 'end': 3, 'new': 'Third.'},
                           {'field': 'body', 'start': 1, 'end': 1, 'new': 'First.'}]}
        with patch.object(se, 'ask_json', return_value=edits):
            self.assertEqual(se.repair_story('horror', story, 80, 'Fix')['body'], 'First. Two. Third. Four.')
        edits['edits'].append({'field': 'body', 'start': 1, 'end': 2, 'new': 'Overlap.'})
        with patch.object(se, 'ask_json', return_value=edits), self.assertRaisesRegex(ValueError, 'overlap'):
            se.repair_story('horror', story, 80, 'Fix')

    def test_comparisons_stop_only_when_result_is_decided(self):
        for minimum, results, expected, calls in [(1, [(True, '')], True, 1),
                                                 (1, [(False, 'weak'), (True, '')], True, 2),
                                                 (2, [(False, 'weak')], False, 1)]:
            with self.subTest(minimum=minimum, results=results), patch.object(se, 'PAIRWISE_ROUNDS', 2), \
                 patch.object(se, 'PAIRWISE_MIN_WINS', minimum), patch.object(se, 'judge_vs_sample', side_effect=results) as judge:
                passed, _, _ = se.pairwise_gate('horror', {'body': 'Story'}, ['sample 1', 'sample 2'])
                self.assertEqual(passed, expected)
                self.assertEqual(judge.call_count, calls)
