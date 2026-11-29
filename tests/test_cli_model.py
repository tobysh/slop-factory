"""claude -p must use the configured per-stage model, not Claude Code's own default. Offline."""
import json
import unittest
from unittest.mock import patch

import story_engine as se


class CliModelTests(unittest.TestCase):
    def test_write_stage_passes_configured_model(self):
        reply = type('R', (), {'returncode': 0, 'stderr': '',
                               'stdout': json.dumps({'result': 'ok', 'usage': {}, 'modelUsage': {}})})()
        with patch.object(se.subprocess, 'run', return_value=reply) as run, \
             patch.dict(se.MODELS, write='claude-sonnet-5-5'):
            self.assertEqual(se.ask_cli('system', 'user', 'write'), 'ok')
        command = run.call_args.args[0]
        self.assertEqual(command[command.index('--model') + 1], 'claude-sonnet-5-5')

    def test_unknown_stage_falls_back_to_default_model(self):
        reply = type('R', (), {'returncode': 0, 'stderr': '', 'stdout': json.dumps({'result': 'ok'})})()
        with patch.object(se.subprocess, 'run', return_value=reply) as run, patch.object(se, 'MODEL', 'claude-haiku-5-5'):
            se.ask_cli('system', 'user', 'unknown')
        command = run.call_args.args[0]
        self.assertEqual(command[command.index('--model') + 1], 'claude-haiku-5-5')


if __name__ == '__main__':
    unittest.main()
