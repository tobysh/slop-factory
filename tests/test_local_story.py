"""Local mode stays local, preserves schemas, and accounts for actual model usage."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import local_story
import story_engine as se
import webui


class LocalStoryTests(unittest.TestCase):
    def test_request_preserves_schema_and_separates_prompts(self):
        reply = {'done': True, 'message': {'content': '{"ok":true}'}, 'eval_count': 12, 'prompt_eval_count': 80}
        schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}}
        with patch.object(local_story, 'request_json', return_value=reply) as request:
            self.assertEqual(local_story.chat('http://127.0.0.1:11434', 'qwen3:8b', 16384,
                                             'system', 'user', schema, 16000, 'score', 900), reply)
        payload = request.call_args.args[2]
        self.assertEqual(payload['format'], schema)
        self.assertFalse(payload['stream'])
        self.assertFalse(payload['think'])
        self.assertEqual(payload['options']['num_predict'], 1024)
        self.assertEqual(payload['messages'][0]['role'], 'system')

    def test_local_ask_never_constructs_anthropic_client_and_records_tokens(self):
        reply = {'done': True, 'done_reason': 'stop', 'model': 'qwen3:8b',
                 'message': {'content': '{"ok":true}'}, 'prompt_eval_count': 120, 'eval_count': 30}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, STORY_USAGE_LOG=str(Path(tmp) / 'usage.jsonl')):
            tracker = se.UsageLog()
            se._usage_context.tracker = tracker
            self.addCleanup(setattr, se._usage_context, 'tracker', None)
            with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'LOCAL_MODELS', {}), \
                 patch.object(local_story, 'chat', return_value=reply) as chat, \
                 patch.object(se, '_client', None), contextlib.redirect_stdout(io.StringIO()):
                data = se.ask_json('system', 'user', {'type': 'object'}, 'low', model='claude-example', stage='score')
            self.assertEqual(data, {'ok': True})
            self.assertIsNone(se._client)
            self.assertEqual(chat.call_args.args[1], se.LOCAL_MODEL)
            event = json.loads(tracker.path.read_text())
            self.assertEqual(event['backend'], 'local')
            self.assertEqual(event['input_tokens'], 120)
            self.assertEqual(event['output_tokens'], 30)

    def test_truncation_and_connection_failures_are_actionable(self):
        with patch.object(local_story, 'chat', return_value={'done_reason': 'length', 'message': {'content': 'partial'}}):
            with self.assertRaises(se.LLMTruncated):
                se.ask_local('s', 'u', 100, None, 'write')
        with patch.object(local_story, 'chat', side_effect=RuntimeError('Start ollama serve')):
            with self.assertRaisesRegex(se.LLMError, 'ollama serve'):
                se.ask_local('s', 'u', 100, None, 'write')

    def test_cloud_models_and_remote_endpoints_are_rejected(self):
        for url, model in [('https://example.com', 'qwen3:8b'),
                           ('http://127.0.0.1:11434', 'qwen3:cloud'),
                           ('http://127.0.0.1:11434', 'qwen3:8b-cloud')]:
            with self.assertRaises(ValueError):
                local_story.validate_options(url, model, 16384)

    def test_connection_check_reports_missing_model_without_saving(self):
        handler = webui.Handler.__new__(webui.Handler)
        body = json.dumps({'local': {'model': 'qwen3:8b'}}).encode()
        handler.path = '/api/local/check'
        handler.headers = {'Content-Type': 'application/json', 'Content-Length': str(len(body))}
        handler.rfile = io.BytesIO(body)
        with patch.object(handler, '_host_ok', return_value=True), patch.object(handler, '_json') as send, \
             patch.object(local_story, 'installed_models', return_value=[]):
            handler.do_POST()
        result = send.call_args.args[0]
        self.assertFalse(result['installed'])
        self.assertIn('ollama pull qwen3:8b', result['message'])

    def test_settings_keep_claude_and_local_model_names_separate(self):
        before = se.BACKEND, se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_CONTEXT
        claude_models = dict(se.MODELS)
        try:
            webui.apply_settings({'backend': 'local', 'local': {'url': 'http://localhost:11434', 'model': 'qwen3:8b', 'context': 8192}})
            self.assertEqual(webui.settings()['backend'], 'local')
            self.assertEqual(webui.settings()['local']['context'], 8192)
            self.assertEqual(se.MODELS, claude_models)
        finally:
            se.BACKEND, se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_CONTEXT = before
