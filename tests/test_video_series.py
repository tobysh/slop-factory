"""Series continuity, title reuse, batch discovery and deletion without model calls."""
import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import admin
import naming
import video_stage as vs
import webui


class RangeTests(unittest.TestCase):
    def test_no_gaps_ten_second_overlap_and_maximum_length(self):
        words = [('word', float(i), i + .8) for i in range(600)]
        ranges = vs.split_ranges(words, 0, 600, 174, 4)
        self.assertEqual(ranges[0][0], 0)
        self.assertEqual(ranges[-1][1], 600)
        for i, (start, stop) in enumerate(ranges):
            self.assertLessEqual(4 + stop - start, 174)
            if i:
                previous_end = ranges[i - 1][1]
                self.assertAlmostEqual(previous_end - start, 10, delta=1)
                self.assertGreater(stop, previous_end)

    def test_short_story_does_not_get_a_spurious_next_part(self):
        self.assertEqual(vs.split_ranges([('x', 0, 5)], 0, 5, 174, 4), [(0, 5)])

    def test_long_title_cannot_create_an_infinite_split_loop(self):
        with self.assertRaises(ValueError):
            vs.split_ranges([('x', 0, 30)], 0, 30, 30, 20)

    def test_next_part_caption_is_exactly_last_three_seconds(self):
        args = SimpleNamespace(format='vertical', font='Sans')
        words = [('early', 4, 5), ('hidden', 98, 99)]
        ass = vs.series_ass(words, 1080, 1920, args, 'Title', 3, 100, 3, 1)
        self.assertIn('0:01:37.00,0:01:40.00,Default', ass)
        self.assertIn('part 3 on profile', ass)
        self.assertNotIn('hidden', ass)
        final = vs.series_ass(words, 1080, 1920, args, 'Title', 3, 100, None, 1)
        self.assertNotIn('on profile', final)
        self.assertIn('hidden', final)


class SeriesExportTests(unittest.TestCase):
    def test_every_part_reuses_title_and_original_narration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'series' / naming.stem(1, 'horror', 'A title')
            output.mkdir(parents=True)
            args = SimpleNamespace(output_dir=output, split_minutes=1, format='vertical',
                tts='silent', voice=None, rate='+0%', card='text', card_name='Stories',
                font='Sans', crop_x=.5, cuts='continuous', clip_min=18, clip_max=40,
                max_wait=15, music_volume=.1)
            con = Mock()
            def render(*a):
                Path(a[8]).write_bytes(b'video')
            vs.se.STOP.clear()
            with patch.object(vs, 'VIDEO_DIR', root), \
                 patch.object(vs, 'voiced', return_value=(root / 'title.wav', [])) as title_voice, \
                 patch.object(vs, 'duration', return_value=3), \
                 patch.object(vs, 'sh') as ffmpeg, \
                 patch.object(vs, 'plan_segments', return_value=[(root / 'f.mp4', 0, 60)]), \
                 patch.object(vs.metadata, 'enrich') as enrich, \
                 patch.object(vs, 'render', side_effect=render) as renderer:
                out = vs.make_series(1, 'horror', 'A title', 'body', False, args,
                    root / 'source.wav', [('word', i, i + .8) for i in range(130)],
                    0, 130, 1, 0, [], [], {}, [], random.Random(1), {}, root, con)
            meta = json.loads(out.with_suffix('.json').read_text())
            parts = meta['series_parts']
            self.assertGreater(len(parts), 1)
            self.assertEqual(renderer.call_count, len(parts))
            title_voice.assert_called_once()
            enrich.assert_called_once()
            self.assertEqual(ffmpeg.call_count, len(parts))
            for call in ffmpeg.call_args_list:
                command = call.args[0]
                self.assertIn(str(root / 'title.wav'), command)
                self.assertIn(str(root / 'source.wav'), command)
            self.assertEqual(parts[-1]['source_end'], 130)
            for item in parts:
                path = output / item['file']
                self.assertTrue(path.is_file())
                part_meta = json.loads(path.with_suffix('.json').read_text())
                self.assertEqual(part_meta['part'], item['part'])
                self.assertTrue(part_meta['shorts_eligible'])
            self.assertEqual(naming.find(root, 1, '.mp4'), out)
            self.assertEqual(len(naming.files_for(root, 1, ('.mp4',))), len(parts))
            self.assertTrue(out.name.endswith('-part-01.mp4'))
            self.assertTrue(all((output / item['file']).parent == output for item in parts))
            con.commit.assert_called_once()


class BatchLookupTests(unittest.TestCase):
    def test_batch_files_and_auxiliaries_are_found_but_symlinked_batches_are_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'videos'
            batch = root / 'batches' / 'batch-test'
            for folder in (batch, batch / 'parts', batch / 'shorts'):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / '00001-horror-title.mp4').write_bytes(b'video')
            outside = Path(tmp) / 'outside'
            outside.mkdir()
            (outside / '00002.mp4').write_bytes(b'private')
            (root / 'batches' / 'batch-link').symlink_to(outside, target_is_directory=True)
            self.assertEqual(naming.find(root, 1, '.mp4').parent, batch)
            self.assertIsNone(naming.find(root, 2, '.mp4'))
            loc = admin.Locations(video_dir=root, db_path=Path(tmp) / 'none.db', out_dir=Path(tmp) / 'out')
            self.assertEqual(admin.inventory(loc)['videos']['count'], 3)
            admin.wipe(['videos'], loc, 'DELETE', log=lambda _: None)
            self.assertIsNone(naming.find(root, 1, '.mp4'))
            self.assertFalse((batch / 'parts' / '00001-horror-title.mp4').exists())
            self.assertTrue((outside / '00002.mp4').is_file())

    def test_series_folder_lookup_and_deletion_include_every_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'videos'
            folder = root / 'series' / naming.stem(7, 'horror', 'A story')
            folder.mkdir(parents=True)
            for n in (1, 2, 3):
                path = folder / (naming.part_stem(7, 'horror', 'A story', n) + '.mp4')
                path.write_bytes(b'video')
            primary = naming.find(root, 7, '.mp4')
            self.assertTrue(primary.name.endswith('-part-01.mp4'))
            loc = admin.Locations(video_dir=root, db_path=Path(tmp) / 'none.db', out_dir=Path(tmp) / 'out')
            self.assertEqual(admin.inventory(loc)['videos']['count'], 3)
            admin.wipe(['videos'], loc, 'DELETE', log=lambda _: None)
            self.assertEqual(list(folder.iterdir()), [])

    def test_invalid_split_options_are_rejected_before_launch(self):
        for minutes in (-1, .1, 41, float('nan')):
            with self.assertRaises(ValueError):
                webui.start_job('horror', 1, 500, 1, split_minutes=minutes)
        with self.assertRaises(ValueError):
            webui.start_job('horror', 1, 500, 1, fmt='youtube_pair', split_minutes=2.9)
