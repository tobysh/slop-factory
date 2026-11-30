"""Local task overrides survive settings and route calls without cloud fallback."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import app_config
import local_story
import readiness
import story_engine as se
import video_stage as vs
import webui


class LocalTaskModelsTests(unittest.TestCase):
    def setUp(self):
        self.overrides = patch.object(se, 'LOCAL_MODELS', {stage: '' for stage in se.LOCAL_STAGES})
        self.overrides.start()
        self.addCleanup(self.overrides.stop)

    def test_task_selection_and_repair_inherit_writing_until_overridden(self):
        reply = {'message': {'content': 'ok'}, 'done_reason': 'stop'}
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'LOCAL_MODEL', 'default:8b'), \
             patch.object(se, 'record_usage') as usage, patch.object(local_story, 'chat', return_value=reply) as chat:
            se.LOCAL_MODELS.update(premises='gemma:4b', write='writer:8b', repair='qwen:8b')
            for stage, expected in [('premises', 'gemma:4b'), ('write', 'writer:8b'), ('repair', 'qwen:8b'), ('score', 'default:8b')]:
                self.assertEqual(se.ask('s', 'u', stage=stage), 'ok')
                self.assertEqual(chat.call_args.args[1], expected)
                self.assertEqual(usage.call_args.args[1], expected)
            se.LOCAL_MODELS['repair'] = ''
            se.ask('s', 'u', stage='repair')
            self.assertEqual(chat.call_args.args[1], 'writer:8b')

    def test_failed_override_never_falls_back_and_live_events_name_selected_model(self):
        observer = Mock()
        se.LOCAL_MODELS['repair'] = 'qwen:8b'
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'LOCAL_STREAM_OBSERVER', observer), \
             patch.object(local_story, 'chat', side_effect=RuntimeError('model missing')) as chat, \
             patch.object(se, 'ask_cli') as cli, patch.object(se, 'record_usage') as usage:
            with self.assertRaisesRegex(se.LLMError, 'model missing'):
                se.ask('s', 'u', stage='repair')
        chat.assert_called_once()
        cli.assert_not_called()
        self.assertEqual(usage.call_args.args[1], 'qwen:8b')
        self.assertTrue(all(call.args[0]['model'] == 'qwen:8b' for call in observer.call_args_list))

    def test_hybrid_keeps_corrections_on_claude_and_ignores_inactive_local_models(self):
        se.LOCAL_MODELS.update(write='writer:8b', repair='qwen:8b', metadata='gemma:4b')
        with patch.object(se, 'BACKEND', 'hybrid'), patch.object(se, 'ask_cli', return_value='fixed') as cli:
            self.assertEqual(se.ask('s', 'u', stage='repair'), 'fixed')
            cli.assert_called_once_with('s', 'u', 'repair')
            self.assertNotIn('repair', se.local_stage_models())
            self.assertNotIn('write', se.local_stage_models())
            self.assertEqual(se.local_stage_models()['metadata'], 'gemma:4b')

    def test_copy_editor_uses_corrections_stage(self):
        with patch.object(se, 'ask_json', return_value={'edits': [{'field': 'body', 'start': 1, 'end': 1, 'new': 'An new phrase remains.'}]}) as ask:
            result = se.repair_story('horror', {'title': 'Title', 'body': 'An old phrase remains.'}, 10, 'Fix phrase')
        self.assertEqual(result['body'], 'An new phrase remains.')
        self.assertEqual(ask.call_args.kwargs['stage'], 'repair')
        self.assertEqual(ask.call_args.kwargs['model'], se.MODELS['write'])

    def test_invalid_override_rejects_all_model_changes(self):
        with self.assertRaises(ValueError):
            webui.apply_settings({'local_models': {'score': 'gemma:4b', 'repair': 'qwen:cloud'}})
        self.assertFalse(any(se.LOCAL_MODELS.values()))
        with self.assertRaisesRegex(ValueError, 'Unknown local task'):
            webui.apply_settings({'local_models': {'typo': 'gemma:4b'}})

    def test_settings_round_trip_and_environment_precedence(self):
        webui.apply_settings({'local_models': {'repair': 'qwen:8b', 'metadata': 'gemma:4b'}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.json'
            app_config.save({'local_models': webui.settings()['local_models']}, path)
            defaults = app_config.load(path)
            with patch.object(app_config, 'DEFAULTS', defaults), patch.dict(os.environ, {'STORY_LOCAL_MODEL_REPAIR': 'other:8b'}, clear=True):
                app_config.install_defaults()
                self.assertEqual(os.environ['STORY_LOCAL_MODEL_REPAIR'], 'other:8b')
                self.assertEqual(os.environ['STORY_LOCAL_MODEL_METADATA'], 'gemma:4b')
        webui.apply_settings({'local_models': {'repair': ''}})
        self.assertEqual(se.LOCAL_MODELS['repair'], '')

    def test_readiness_reports_missing_task_model(self):
        se.LOCAL_MODELS['repair'] = 'qwen:8b'
        with patch.object(se, 'BACKEND', 'local'), patch.object(se, 'LOCAL_MODEL', 'gemma:4b'), \
             patch.object(local_story, 'installed_models', return_value=['gemma:4b']), \
             patch.object(readiness, 'package_available', return_value=True), \
             patch.object(readiness.shutil, 'which', return_value='/bin/tool'), \
             patch.object(vs, 'gpu_status', return_value=(None, '')), \
             patch.object(vs.local_tts, 'ready', return_value=True), patch.object(vs, 'list_files', return_value=['clip.mp4']):
            result = readiness.check(se, vs)
        self.assertFalse(result['stories_ready'])
        self.assertIn('ollama pull qwen:8b', result['checks'][0]['fix'])
        self.assertNotIn('ollama pull gemma:4b', result['checks'][0]['fix'])


if __name__ == '__main__':
    unittest.main()
