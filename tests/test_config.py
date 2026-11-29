import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app_config


class ConfigTests(unittest.TestCase):
    def test_save_preserves_other_settings_and_merges_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text('{"minutes": 1.5, "narration": {"rate": "+0%"}}')
            app_config.save({'narration': {'local_voice': 'bm_george'}}, path)
            self.assertEqual(app_config.load(path), {
                'minutes': 1.5, 'narration': {'rate': '+0%', 'local_voice': 'bm_george'}})
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_environment_overrides_config_and_booleans_are_supported(self):
        defaults = {'workers': 5, 'continuity': False, 'local': {'model': 'example:8b'}}
        with patch.object(app_config, 'DEFAULTS', defaults), patch.dict(os.environ, {'STORY_WORKERS': '2'}, clear=True):
            app_config.install_defaults()
            self.assertEqual(os.environ['STORY_WORKERS'], '2')
            self.assertEqual(os.environ['STORY_CONTINUITY'], '0')
            self.assertEqual(os.environ['STORY_LOCAL_MODEL'], 'example:8b')

    def test_bad_config_has_helpful_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            for data in ('{', '[]', '{"narration": false}'):
                path.write_text(data)
                with self.assertRaisesRegex(ValueError, 'config.json'):
                    app_config.load(path)

    def test_missing_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(app_config.load(Path(directory) / 'missing.json'), {})
