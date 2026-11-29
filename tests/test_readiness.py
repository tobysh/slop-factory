import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import launcher
import readiness
import story_engine as se
import video_stage as vs


class ReadinessTests(unittest.TestCase):
    def test_missing_local_model_does_not_block_video_readiness(self):
        with patch.object(se, 'BACKEND', 'local'), \
             patch.object(se.local_story, 'installed_models', return_value=[]), \
             patch.object(readiness, 'package_available', return_value=True), \
             patch.object(readiness.shutil, 'which', return_value='/bin/tool'), \
             patch.object(vs.local_tts, 'ready', return_value=True), \
             patch.object(vs, 'list_files', return_value=['clip.mp4']):
            result = readiness.check(se, vs)
        self.assertFalse(result['stories_ready'])
        self.assertTrue(result['videos_ready'])
        self.assertIn('ollama pull', result['checks'][0]['fix'])

    def test_connection_failure_and_missing_renderer_have_fixes(self):
        with patch.object(se, 'BACKEND', 'local'), \
             patch.object(se.local_story, 'installed_models', side_effect=RuntimeError('Offline')), \
             patch.object(readiness, 'package_available', return_value=False), \
             patch.object(readiness.shutil, 'which', return_value=None), \
             patch.object(vs, 'list_files', return_value=[]):
            result = readiness.check(se, vs)
        self.assertFalse(result['stories_ready'])
        self.assertFalse(result['videos_ready'])
        self.assertTrue(all(c['fix'] for c in result['checks'] if c['state'] != 'ready'))

    def test_launcher_reuses_existing_ollama(self):
        with patch.object(se, 'BACKEND', 'local'), \
             patch.object(se.local_story, 'request_json', return_value={}), \
             patch.object(launcher.subprocess, 'Popen') as spawn, contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(launcher.start_ollama(se))
            spawn.assert_not_called()

    def test_launcher_does_not_start_ollama_for_api(self):
        with patch.object(se, 'BACKEND', 'api'), patch.object(launcher.subprocess, 'Popen') as spawn:
            self.assertIsNone(launcher.start_ollama(se))
            spawn.assert_not_called()

    def test_launcher_starts_local_only_server_and_stops_owned_process(self):
        process = Mock()
        process.poll.return_value = None
        with patch.object(se, 'BACKEND', 'local'), \
             patch.object(se.local_story, 'request_json', side_effect=[RuntimeError('Offline'), {}]), \
             patch.object(launcher.shutil, 'which', return_value='/bin/ollama'), \
             patch.object(launcher.subprocess, 'Popen', return_value=process) as spawn, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertIs(launcher.start_ollama(se), process)
        env = spawn.call_args.kwargs['env']
        self.assertEqual(env['OLLAMA_NO_CLOUD'], '1')
        self.assertEqual(env['OLLAMA_MODELS'], str(launcher.ROOT / 'models' / 'ollama'))
        launcher.stop_owned(process)
        process.terminate.assert_called_once()
