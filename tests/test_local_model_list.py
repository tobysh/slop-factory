"""Read-only model discovery for the Settings pickers."""
import unittest
from unittest.mock import patch

import local_story
import story_engine as se
import webui


class LocalModelListTests(unittest.TestCase):
    def request(self, path):
        handler = webui.Handler.__new__(webui.Handler)
        handler.path = path
        with patch.object(handler, '_host_ok', return_value=True), patch.object(handler, '_json') as send:
            handler.do_GET()
        return send.call_args

    def test_lists_models_on_unsaved_local_address_without_changing_settings(self):
        before = se.LOCAL_URL, se.LOCAL_MODEL, dict(se.LOCAL_MODELS)
        with patch.object(local_story, 'installed_models', return_value=['gemma:4b', 'qwen:8b']) as installed:
            response = self.request('/api/local/models?url=http%3A%2F%2Flocalhost%3A11435')
        installed.assert_called_once_with('http://localhost:11435')
        self.assertEqual(response.args[0], {'models': ['gemma:4b', 'qwen:8b']})
        self.assertEqual((se.LOCAL_URL, se.LOCAL_MODEL, se.LOCAL_MODELS), before)

    def test_remote_address_rejected_before_network_request(self):
        with patch.object(local_story, 'request_json') as request:
            response = self.request('/api/local/models?url=https%3A%2F%2Fexample.com')
        request.assert_not_called()
        self.assertEqual(response.args[1], 400)
        self.assertIn('local address', response.args[0]['error'])

    def test_ollama_failure_is_returned_to_picker(self):
        with patch.object(local_story, 'installed_models', side_effect=RuntimeError('Start Ollama')):
            response = self.request('/api/local/models')
        self.assertEqual(response.args, ({'error': 'Start Ollama'}, 400))

    def test_discovery_excludes_cloud_models(self):
        with patch.object(local_story, 'request_json', return_value={'models': [
            {'name': 'gemma:4b'}, {'name': 'qwen:8b'}, {'name': 'example:cloud'}]}):
            self.assertEqual(local_story.installed_models('http://localhost:11434'), ['gemma:4b', 'qwen:8b'])
