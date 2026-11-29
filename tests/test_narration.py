"""Verify paragraph assembly and caption timing without contacting TTS services."""
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import video_stage as vs


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg required')
class NarrationTests(unittest.TestCase):
    def chunk(self, text, out, voice, rate):
        # Stand-in engine returns exactly one second of PCM and a word event.
        with wave.open(str(out), 'wb') as audio:
            audio.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
            audio.writeframes(b'\0\0' * 24000)
        return [(text, 0.1, 0.8)]

    def test_pause_and_word_offsets_share_audio_clock(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vs, '_edge_synth_chunk', side_effect=self.chunk), \
             patch.dict(os.environ, VIDEO_PARAGRAPH_PAUSE='0.25'):
            out = Path(tmp) / 'voice.wav'
            marks = vs.edge_synth('First.\n\nSecond.', out, 'test', '+0%')
            with wave.open(str(out), 'rb') as audio:
                self.assertEqual(audio.getnframes(), 54000)
            self.assertEqual(marks, [('First.', 0.1, 0.8), ('Second.', 1.35, 2.05)])

    def test_zero_pause_keeps_one_continuous_utterance(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vs, '_edge_synth_chunk', side_effect=self.chunk) as engine, \
             patch.dict(os.environ, VIDEO_PARAGRAPH_PAUSE='0'):
            vs.edge_synth('First.\n\nSecond.', Path(tmp) / 'voice.wav', 'test', '+0%')
            self.assertEqual(engine.call_count, 1)
            self.assertEqual(engine.call_args.args[0], 'First.\n\nSecond.')
