"""Offline routing and readiness regression checks; no model calls or story writes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_config
import launcher
import readiness
import story_engine as se
import webui


class HybridChecks(unittest.TestCase):
    def test_stage_routing(self):
        with patch.object(se, 'BACKEND', 'hybrid'), \
             patch.object(se, 'ask_local', return_value='local') as local, \
             patch.object(se, 'ask_cli', return_value='claude') as cli:
            for stage in ('premises', 'beats', 'continuity', 'score', 'compare'):
                self.assertEqual(se.ask('system', 'user', stage=stage), 'local')
            self.assertEqual(se.ask('system', 'user', stage='write'), 'claude')
            self.assertEqual(local.call_count, 5)
            cli.assert_called_once_with('system', 'user', 'write')
            with self.assertRaises(ValueError):
                se.ask('system', 'user', stage='typo')

    def test_local_failure_never_calls_claude(self):
        with patch.object(se, 'BACKEND', 'hybrid'), \
             patch.object(se, 'ask_local', side_effect=se.LLMError('offline')), \
             patch.object(se, 'ask_cli') as cli:
            with self.assertRaises(se.LLMError):
                se.ask('system', 'user', stage='score')
            cli.assert_not_called()

    def test_existing_backends(self):
        for backend in ('api', 'cli', 'local'):
            with patch.object(se, 'BACKEND', backend):
                for stage in ('write', 'score'):
                    self.assertEqual(se.backend_for_stage(stage), backend)

    def test_readiness_requires_both_services(self):
        for installed, claude, expected in ((True, True, True), (False, True, False), (True, False, False)):
            with self.subTest(installed=installed, claude=claude), \
                 patch.object(se, 'BACKEND', 'hybrid'), \
                 patch.object(se.local_story, 'installed_models', return_value=[se.LOCAL_MODEL] if installed else []), \
                 patch('readiness.shutil.which', side_effect=lambda name: None if name == 'claude' and not claude else '/bin/' + name):
                result = readiness.check(se, webui.vs)
                self.assertEqual(result['stories_ready'], expected)
                self.assertEqual(len([c for c in result['checks'] if c['scope'] == 'stories']), 2)

    def test_launcher_checks_ollama_for_hybrid(self):
        with patch.object(se, 'BACKEND', 'hybrid'), \
             patch.object(se.local_story, 'request_json', return_value={}) as request:
            self.assertIsNone(launcher.start_ollama(se))
            request.assert_called_once()

    def test_settings_round_trip(self):
        with patch.object(se, 'BACKEND', 'local'):
            webui.apply_settings({'backend': 'hybrid'})
            self.assertEqual(webui.settings()['backend'], 'hybrid')
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'config.json'
                app_config.save({'backend': 'hybrid', 'local': webui.settings()['local']}, path)
                self.assertEqual(app_config.load(path)['backend'], 'hybrid')


if __name__ == '__main__':
    unittest.main()
