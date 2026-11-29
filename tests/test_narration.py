"""Verify paragraph assembly and caption timing without contacting TTS services."""
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import local_narration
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


class ClosingQuestionPauseTests(unittest.TestCase):
    def test_final_short_question_is_split_off(self):
        text = 'The door was open.\n\nI never closed it.\n\nWould you have gone inside?'
        body, question = local_narration.closing_question(text)
        self.assertEqual(question, 'Would you have gone inside?')
        self.assertEqual(body, 'The door was open.\n\nI never closed it.')

    def test_not_split_when_not_a_question_or_too_long_or_only_paragraph(self):
        self.assertEqual(local_narration.closing_question('One.\n\nTwo.')[1], None)
        self.assertEqual(local_narration.closing_question('Only a question?')[1], None)
        long = ' '.join(['word'] * 40) + '?'
        self.assertEqual(local_narration.closing_question('Start.\n\n' + long)[1], None)
        self.assertEqual(local_narration.closing_question('Start.\n\nHe asked "why?" and left.')[1], None)

    def test_question_follows_a_longer_pause_than_other_blocks(self):
        text = 'First part.\n\nSecond part.\n\nWhat would you have done?'
        plan = local_narration.speech_plan(text, pause=0.12, question_pause=1.1)
        self.assertEqual(plan[-1], ('What would you have done?', 1.1))
        self.assertEqual(plan[0][1], 0.0)
        self.assertTrue(all(silence == 0.12 for _, silence in plan[1:-1]))

    def test_question_is_never_merged_into_a_story_block(self):
        plan = local_narration.speech_plan('Short one.\n\nWhat now?', merge=True)
        self.assertEqual([t for t, _ in plan], ['Short one.', 'What now?'])

    def test_paragraph_mode_keeps_paragraphs_for_edge(self):
        plan = local_narration.speech_plan('A.\n\nB.\n\nC?', pause=0.18, question_pause=1.0, merge=False)
        self.assertEqual(plan, [('A.', 0.0), ('B.', 0.18), ('C?', 1.0)])
