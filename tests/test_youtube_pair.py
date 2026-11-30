"""Paired exports reuse opening audio and keep the CTA inside the Shorts cap. Offline."""
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import video_stage as vs


class PairTests(unittest.TestCase):
    def test_word_boundary_reserves_callout_time(self):
        words = [('one', 0, 1), ('two', 172, 173.2), ('three', 173.8, 175)]
        cutoff, total = vs.teaser_timing(words, 4)
        self.assertEqual(cutoff, 173.2)
        self.assertEqual(total, 179)
        self.assertGreaterEqual(total - cutoff, 5)
        cutoff, total = vs.teaser_timing(words, 8)
        self.assertLessEqual(cutoff + 8.5, total)

    def test_vertical_captions_stop_before_vector_arrow_and_callout(self):
        text = vs.teaser_ass([('start', 0, 1), ('excluded', 175, 176)], 'Sans', 174, 179)
        self.assertIn('PlayResY: 1920', text)
        self.assertIn('Full story linked below', text)
        self.assertIn(r'\p1', text)
        self.assertNotIn('excluded', text)
        self.assertIn('0:02:54.00,0:02:59.00', text)

    def test_export_uses_original_audio_and_only_opening_footage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(tts='silent', voice=None, rate='+0%', font='Sans', crop_x=.5)
            def render(*a):
                Path(a[8]).write_bytes(b'video')
            with patch.object(vs, 'VIDEO_DIR', root / 'videos'), \
                 patch.object(vs, 'voiced', return_value=(root / 'cta.wav', [])), \
                 patch.object(vs, 'duration', return_value=3), \
                 patch.object(vs, 'sh') as shell, patch.object(vs, 'render', side_effect=render) as renderer:
                out, cutoff, total = vs.make_teaser(1, 'horror', 'Title', args, root / 'original.wav',
                    [('first', 0, 1), ('last', 173, 174)],
                    [(root / 'footage.mp4', 20, 2000)], [], root, 1, 0)
            self.assertTrue(out.is_file())
            self.assertEqual(out.parent.name, 'shorts')
            self.assertIn(str(root / 'original.wav'), shell.call_args.args[0])
            self.assertIn('atrim=0:174', shell.call_args.args[0][shell.call_args.args[0].index('-filter_complex') + 1])
            self.assertEqual(renderer.call_args.args[0], [(root / 'footage.mp4', 20, 179)])
            self.assertEqual(renderer.call_args.args[4:6], (1080, 1920))
            self.assertEqual((cutoff, total), (174, 179))
            self.assertFalse(out.with_suffix('.part.mp4').exists())
