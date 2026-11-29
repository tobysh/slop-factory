"""Activity presentation preserves diagnostic detail and totals across long jobs."""
import io
import unittest
from unittest.mock import patch

import log_events
import webui


class ActivityTests(unittest.TestCase):
    def test_retry_separates_headline_attempt_and_feedback(self):
        raw = '[reject] The Door | draft 2/3 | continuity: The key changes hands. | targeted repair'
        event = log_events.parse_line(raw)
        self.assertEqual(event['kind'], 'retry')
        self.assertEqual(event['title'], 'The Door')
        self.assertEqual(event['stage'], 'draft 2/3')
        self.assertIn('The key changes hands.', event['detail'])
        self.assertIn('targeted repair', event['detail'])
        self.assertEqual(event['raw'], raw)

    def test_token_output_is_separate_from_progress(self):
        self.assertEqual(log_events.parse_line('[usage] write: 10,000 tokens')['kind'], 'usage')
        self.assertEqual(log_events.parse_line('[usage total] 20,000 reported tokens')['kind'], 'usage')
        self.assertEqual(log_events.parse_line('[00123] FAILED: Encoder error')['kind'], 'error')
        self.assertEqual(log_events.parse_line('  done in 15s -> videos/00123.mp4')['stage'], 'Video complete')

    def test_partial_writes_and_reset(self):
        log = webui.LogBuf()
        log.write('[rej')
        self.assertEqual(log.activity()['events'], [])
        log.write('ect] Door | draft 1/3 | weak hook | rewriting\n')
        event = log.activity()['events'][0]
        self.assertEqual(event['kind'], 'retry')
        self.assertTrue(event['time'])
        log.reset()
        self.assertEqual(log.tail(), [])
        self.assertEqual(log.activity(), {'events': [], 'counts': {}})

    def test_totals_survive_bounded_history_and_video_does_not_count_as_story(self):
        log = webui.LogBuf()
        log.write('[ok] #00001 Door  scores={}\n')
        log.write('  done in 10s -> videos/00001.mp4\n')
        for index in range(2100):
            log.write(f'[usage] write: {index} tokens\n')
        activity = log.activity()
        self.assertEqual(len(activity['events']), 400)
        self.assertEqual(len(log.tail(9999)), 2000)
        self.assertEqual(activity['counts']['approved'], 1)
        self.assertEqual(activity['counts']['videos'], 1)
        self.assertEqual(activity['counts']['usage'], 2100)

    def test_download_retains_raw_diagnostics(self):
        handler = webui.Handler.__new__(webui.Handler)
        handler.path = '/api/log.txt'
        log = webui.LogBuf()
        log.write('[error] test diagnostic\n')
        with patch.object(webui, 'LOG', log), patch.object(handler, '_host_ok', return_value=True), patch.object(handler, '_send') as send:
            handler.do_GET()
        self.assertEqual(send.call_args.args[0], 200)
        self.assertEqual(send.call_args.args[1], '[error] test diagnostic')
