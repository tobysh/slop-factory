"""Offline transcripts survive errors, retries, concurrency and UI log resets."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import zipfile

import model_audit
import story_engine as se
import webui


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = patch.dict(os.environ, STORY_MODEL_LOG_DIR=str(self.root / 'logs'))
        env.start()
        self.addCleanup(env.stop)
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)

    def events(self):
        return [json.loads(line) for file in (self.root / 'logs').glob('*.jsonl')
                for line in file.read_text().splitlines()]

    def test_raw_truncation_and_successful_retry_are_linked_to_validation(self):
        def reply(text, reason):
            return NS(model='actual', stop_reason=reason, usage=NS(input_tokens=10, output_tokens=4),
                      content=[NS(type='text', text=text)])
        client = NS(messages=NS(create=Mock(side_effect=[reply('cut off', 'max_tokens'),
                                                       reply('{"ok":true}', 'end_turn')])))
        with patch.object(se, 'BACKEND', 'api'), patch.object(se, '_client', client):
            self.assertEqual(se.ask_json('full system', 'full user', {}, None, stage='score'), {'ok': True})
        events = self.events()
        requests = [e for e in events if e['type'] == 'model_request']
        responses = [e for e in events if e['type'] == 'model_response']
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]['system'], 'full system')
        self.assertEqual(responses[0]['response'], 'cut off')
        self.assertEqual(responses[0]['error_type'], 'LLMTruncated')
        self.assertEqual(responses[0]['usage']['output_tokens'], 4)
        self.assertEqual(responses[0]['call_id'], requests[0]['call_id'])
        self.assertEqual(responses[-1]['actual_model'], 'actual')
        validation = [e for e in events if e['type'] == 'model_validation']
        self.assertEqual([e['status'] for e in validation], ['error', 'ok'])

    def test_cli_and_local_calls_are_logged_once_with_full_text(self):
        text = '£' * 110_000
        result = {'result': text, 'modelUsage': {'actual-cli': {}}, 'usage': {'input_tokens': 3}}
        with patch.object(se, 'BACKEND', 'cli'), patch.object(se.subprocess, 'run',
                return_value=NS(stdout=json.dumps(result), stderr='', returncode=0)):
            self.assertEqual(se.ask('system', 'user', stage='write'), text)
        with patch.object(se, 'BACKEND', 'local'), patch.object(se.local_story, 'chat',
                return_value={'done': True, 'message': {'content': 'local answer'}, 'eval_count': 2, 'prompt_eval_count': 3}):
            self.assertEqual(se.ask('system', 'user', stage='score'), 'local answer')
        events = self.events()
        requests = [e for e in events if e['type'] == 'model_request']
        responses = [e for e in events if e['type'] == 'model_response']
        self.assertEqual(len(requests), 2)
        self.assertEqual(responses[0]['response'], text)
        self.assertEqual(requests[1]['backend'], 'local')
        self.assertEqual(responses[1]['response'], 'local answer')

    def test_partial_stream_is_kept_when_transport_fails(self):
        def chat(*args, **kwargs):
            kwargs['on_chunk']('partial answer')
            raise RuntimeError('connection closed')
        with patch.object(se, 'LOCAL_STREAM_OBSERVER', Mock()), patch.object(se.local_story, 'chat', side_effect=chat):
            with self.assertRaises(se.LLMError):
                se.ask_local('s', 'u', 100, None, 'write')
        response = self.events()[-1]
        self.assertEqual(response['response'], 'partial answer')
        self.assertEqual(response['status'], 'error')

    def test_concurrent_writes_and_export_survive_reset_and_skip_symlinks(self):
        def work(i):
            with model_audit.call(self.root, stage='test', user=str(i)):
                model_audit.capture_response(str(i))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(work, range(20)))
        log = webui.LogBuf()
        log.write('persistent pipeline output\n')
        log.reset()
        self.assertEqual(len(self.events()), 41)
        secret = self.root / 'secret'
        secret.write_text('do not export')
        (self.root / 'logs' / 'symlink.jsonl').symlink_to(secret)
        target = self.root / 'logs.zip'
        model_audit.export(self.root, target)
        with zipfile.ZipFile(target) as archive:
            self.assertFalse(any('symlink' in name for name in archive.namelist()))
            data = [json.loads(line) for name in archive.namelist() if name.endswith('.jsonl')
                    for line in archive.read(name).decode().splitlines()]
        self.assertEqual(len(data), 41)
        self.assertTrue(all((file.stat().st_mode & 0o077) == 0 for file in (self.root / 'logs').glob('*.jsonl') if not file.is_symlink()))

    def test_unwritable_log_does_not_discard_model_output(self):
        with patch.object(model_audit.os, 'open', side_effect=PermissionError('read only')), \
             patch.object(model_audit, '_WARNED', False), patch.object(model_audit.sys, '__stderr__', io.StringIO()):
            with model_audit.call(self.root, stage='write'):
                model_audit.capture_response('answer')
