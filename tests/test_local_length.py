"""Measured expansion for local drafts without relaxing acceptance limits."""
import unittest
from unittest.mock import patch
import story_engine as se


def draft(n):
    return {'title': 'The Door', 'body': ' '.join(['word'] * n), 'comment_bait': []}


class LocalLengthTests(unittest.TestCase):
    def test_short_local_story_gets_measured_expansion(self):
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'WPM', 170), patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.0), patch.object(se.STOP, 'is_set', return_value=False), \
             patch.object(se, 'ask_json', side_effect=[draft(120), draft(450)]) as ask:
            result = se.write_story('horror', {'premise': 'A door moves.', 'twist': 'It follows her.'}, 459)
        self.assertEqual(len(result['body'].split()), 450)
        self.assertIn('averaging 76 words', ask.call_args_list[0].args[1])
        self.assertIn('add about 339 words', ask.call_args.args[1])
        self.assertIn('COMPLETE expanded draft', ask.call_args.args[1])

    def test_in_range_and_api_drafts_do_not_expand(self):
        for backend, n in [('local', 400), ('api', 100)]:
            with self.subTest(backend=backend), patch.object(se, 'BACKEND', backend), patch.object(se, 'WPM', 170), \
                 patch.object(se, 'ask_json') as ask:
                original = draft(n)
                self.assertEqual(se.expand_local_draft(original, 459, '', se.STORY_SCHEMA), original)
                ask.assert_not_called()

    def test_worse_expansion_is_discarded_and_metadata_survives(self):
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'WPM', 170), patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.0), patch.object(se.STOP, 'is_set', return_value=False), \
             patch.object(se, 'ask_json', return_value=draft(900)):
            self.assertEqual(se.expand_local_draft(draft(120), 459, '', se.STORY_SCHEMA), draft(120))
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'WPM', 170), patch.object(se, 'LOCAL_WORD_OVERSHOOT', 1.0), patch.object(se.STOP, 'is_set', return_value=False), \
             patch.object(se, 'ask_json', return_value={'body': draft(450)['body']}):
            self.assertEqual(se.expand_local_draft(draft(120), 459, '', se.STORY_SCHEMA)['title'], 'The Door')
