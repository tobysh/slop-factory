"""Usage accounting checks; no network calls or model usage required."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import story_engine as se


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, STORY_USAGE_LOG=str(Path(self.tmp.name) / 'usage.jsonl'))
        env.start()
        self.addCleanup(env.stop)
        self.log = se.UsageLog()
        se._usage_context.tracker = self.log
        self.addCleanup(setattr, se._usage_context, 'tracker', None)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def response(self, text, stop='end_turn'):
        return NS(usage=NS(input_tokens=100, output_tokens=20,
                          cache_creation_input_tokens=30, cache_read_input_tokens=40),
                  model='test-model', stop_reason=stop, content=[NS(type='text', text=text)])

    def events(self):
        return [json.loads(line) for line in self.log.path.read_text().splitlines()]

    def test_retry_counts_both_replies_and_cache(self):
        client = NS(messages=NS(create=unittest.mock.Mock(side_effect=[
            self.response('unfinished', 'max_tokens'), self.response('{"ok":true}')])) )
        with patch.object(se, '_client', client), patch.object(se, 'BACKEND', 'api'):
            self.assertEqual(se.ask_json('system', 'user', {}, 'low', stage='write'), {'ok': True})
        self.log.summary(1)
        events = self.events()
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]['status'], 'max_tokens')
        self.assertEqual(events[-1]['reported_tokens'], 380)
        self.assertEqual(events[-1]['tokens_per_approved'], 380)
        self.assertEqual(events[-1]['stages']['write']['calls'], 2)

    def test_cli_metadata_unwrapped(self):
        reply = {'result': '{"ok":true}', 'usage': {'input_tokens': 12, 'output_tokens': 4},
                 'modelUsage': {'actual-model': {}}, 'is_error': False}
        with patch.object(se.subprocess, 'run', return_value=NS(returncode=0, stdout=json.dumps(reply), stderr='')):
            self.assertEqual(se.ask_cli('system', 'user', 'score'), '{"ok":true}')
        self.assertEqual(self.events()[0]['model'], 'actual-model')
        self.assertEqual(self.events()[0]['input_tokens'], 12)

    def test_errors_are_unknown_not_zero_and_zero_approved(self):
        client = NS(messages=NS(create=unittest.mock.Mock(side_effect=RuntimeError('offline'))))
        with patch.object(se, '_client', client), patch.object(se, 'BACKEND', 'api'):
            with self.assertRaises(RuntimeError):
                se.ask('system', 'user', stage='compare')
        self.log.summary(0)
        event, summary = self.events()
        self.assertFalse(event['usage_available'])
        self.assertNotIn('input_tokens', event)
        self.assertIsNone(summary['tokens_per_approved'])
        self.assertEqual(summary['unknown_calls'], 1)

    def test_concurrent_calls_keep_every_event(self):
        def record(_):
            self.log.record('score', 'test', 'api', {'input_tokens': 2, 'output_tokens': 3}, 0.1, 'ok')
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(record, range(50)))
        self.log.summary(2)
        self.assertEqual(len(self.events()), 51)
        self.assertEqual(self.events()[-1]['reported_tokens'], 250)
        self.assertEqual(self.events()[-1]['tokens_per_approved'], 125)


if __name__ == '__main__':
    unittest.main()
