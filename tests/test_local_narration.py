"""Local voice routing, context grouping and HTTP preview contract checks."""
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import local_narration as local
import video_stage as vs
import webui


class LocalNarrationTests(unittest.TestCase):
    def test_short_turns_retain_context_and_all_text(self):
        text = 'She opened the letter.\n\n"Did you know?"\n\n"No," I said. "Tell me what happened."'
        blocks = list(local.speech_blocks(text))
        self.assertEqual(len(blocks), 1)
        self.assertEqual(' '.join(blocks).split(), text.split())

    def test_invalid_rate_rejected_before_changing_settings(self):
        before = dict(vs.NARRATION)
        with self.assertRaises(ValueError):
            webui.apply_settings({'narration': {'rate': '+999%'}})
        self.assertEqual(vs.NARRATION, before)

    def test_settings_route_voice_to_render_backend(self):
        before = dict(vs.NARRATION)
        try:
            webui.apply_settings({'narration': {'backend': 'kokoro', 'local_voice': 'bf_emma', 'rate': '-10%'}})
            self.assertEqual(webui.settings()['narration']['local_voice'], 'bf_emma')
            with patch.object(local, 'synthesize', return_value=Path('/tmp/local.wav')) as engine:
                path, marks = vs.synth('Example text.', Path('/tmp/example'), 'kokoro', 'bf_emma', '-10%')
            engine.assert_called_once_with('Example text.', Path('/tmp/example.wav'), voice='bf_emma', rate='-10%')
            self.assertIsNone(marks)  # Existing Whisper pass handles alignment.
        finally:
            vs.NARRATION.clear()
            vs.NARRATION.update(before)

    def test_preview_returns_audio_and_does_not_save_selection(self):
        handler = webui.Handler.__new__(webui.Handler)
        data = json.dumps({'narration': {'backend': 'kokoro', 'local_voice': 'bf_emma'},
                           'text': 'This is a voice preview.'}).encode()
        handler.path = '/api/narration/preview'
        handler.headers = {'Host': 'localhost:8000', 'Content-Type': 'application/json', 'Content-Length': str(len(data))}
        handler.rfile = io.BytesIO(data)
        before = dict(vs.NARRATION)
        def synth(text, base, backend, voice, rate):
            path = base.with_suffix('.wav')
            path.write_bytes(b'RIFF-test-audio')
            return path, None
        with patch.object(handler, '_host_ok', return_value=True), patch.object(handler, '_send') as send, \
             patch.object(vs, 'synth', side_effect=synth), patch.dict(webui.JOB, running=False):
            handler.do_POST()
        send.assert_called_once_with(200, b'RIFF-test-audio', 'audio/wav')
        self.assertEqual(vs.NARRATION, before)
