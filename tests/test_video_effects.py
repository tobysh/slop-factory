"""Video effects (cut flashes, fades, graphic timing) and user-supplied graphics: upload, card background, preview."""
import base64
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import video_appearance as va
import video_stage as vs
import webui

try:
    from PIL import Image
except ImportError:   # optional dependency
    Image = None


def png_data_url(size=(40, 20), colour=(255, 0, 0, 128)):
    buf = io.BytesIO()
    Image.new('RGBA', size, colour).save(buf, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


class EffectFilterTests(unittest.TestCase):
    def test_defaults_add_no_filters_so_saved_designs_render_unchanged(self):
        style = va.validate({})
        self.assertEqual(va.cut_filters(style, [2.0, 4.0]), '')
        self.assertEqual(va.video_fades(style, 60), '')
        self.assertNotIn('enable', va.graphic_overlay(style, 3.0))
        self.assertEqual((style['card_image'], style['graphic_timing']), ('', 'always'))

    def test_new_choices_are_validated(self):
        for bad in ({'cut_effect': 'strobe'}, {'graphic_timing': 'sometimes'}, {'video_fade_in': 3},
                    {'video_fade_out': -1}, {'card_image': '../secret.png'}, {'card_image': 'photo.gif'}):
            with self.assertRaises(ValueError, msg=str(bad)):
                va.validate(bad)

    def test_cut_effect_marks_every_cut(self):
        text = va.cut_filters(va.validate({'cut_effect': 'flash'}), [2.0, 5.5])
        self.assertEqual(text.count('drawbox'), 2)   # a faint and a strong layer
        self.assertIn('between(t,1.930,2.070)', text)
        self.assertIn('between(t,5.430,5.570)', text)
        self.assertIn('black', va.cut_filters(va.validate({'cut_effect': 'dip'}), [1.0]))
        self.assertEqual(va.cut_filters(va.validate({'cut_effect': 'dip'}), []), '')

    def test_fades_fit_inside_the_video(self):
        style = va.validate({'video_fade_in': .4, 'video_fade_out': 1.5})
        self.assertEqual(va.video_fades(style, 60), 'fade=t=in:st=0:d=0.40,fade=t=out:st=58.50:d=1.50')
        self.assertIn('fade=t=out:st=0.00:d=1.00', va.video_fades(style, 1.0))

    def test_graphic_timing(self):
        title = va.validate({'graphic_timing': 'title'})
        after = va.validate({'graphic_timing': 'after_title'})
        self.assertIn("enable='lt(t,3.20)'", va.graphic_overlay(title, 3.2))
        self.assertIn("enable='gte(t,3.20)'", va.graphic_overlay(after, 3.2))
        self.assertNotIn('enable', va.graphic_overlay(after, 0.0))   # no card: shown throughout
        self.assertNotIn('enable', va.graphic_overlay(title))        # the preview places it without timing
        self.assertTrue(va.graphic_shown(title, 'title'))
        self.assertFalse(va.graphic_shown(title, 'captions'))
        self.assertFalse(va.graphic_shown(after, 'title'))
        self.assertTrue(va.graphic_shown(va.validate({}), 'captions'))


class RenderCommandTests(unittest.TestCase):
    def render(self, style, segs):
        with patch.object(vs.subprocess, 'run') as run, patch.object(vs, 'graphic_file', return_value=None):
            run.return_value.returncode = 0
            vs.render(segs, Path('voice.wav'), None, 'subs.ass', 1080, 1920, .5, [], Path('out.mp4'), 10.0,
                      Path('.'), 0, appearance=style)
        cmd = run.call_args[0][0]
        return cmd[cmd.index('-filter_complex') + 1]

    def test_cuts_and_fades_reach_the_ffmpeg_graph(self):
        segs = [(Path('a.mp4'), 0, 4.0), (Path('b.mp4'), 0, 6.0)]
        graph = self.render(va.validate({'cut_effect': 'flash', 'video_fade_in': .5}), segs)
        self.assertIn('between(t,3.930,4.070)', graph)
        self.assertIn('ass=subs.ass,fade=t=in:st=0:d=0.50[vout]', graph)
        plain = self.render(va.validate({}), segs)
        self.assertNotIn('drawbox', plain)
        self.assertIn('ass=subs.ass[vout]', plain)


@unittest.skipIf(Image is None, 'needs pillow')
class GraphicFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = patch.object(vs, 'ASSETS_DIR', self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_upload_lists_serves_and_deletes(self):
        name = webui.save_graphic(png_data_url(), '../My Logo!.png')
        self.assertEqual(name, 'My-Logo.png')
        self.assertEqual(webui.save_graphic(png_data_url(), 'My Logo.png'), 'My-Logo-2.png')
        self.assertEqual(vs.graphic_choices(), ['My-Logo-2.png', 'My-Logo.png'])
        with Image.open(self.tmp / 'graphics' / name) as im:
            self.assertEqual((im.mode, im.size), ('RGBA', (40, 20)))   # transparency kept
        webui.delete_graphic(name)
        self.assertEqual(vs.graphic_choices(), ['My-Logo-2.png'])
        with self.assertRaises(ValueError):
            webui.delete_graphic('../../stories.db')

    def test_large_images_are_shrunk_and_bad_files_refused(self):
        name = webui.save_graphic(png_data_url((4000, 1000)), 'wide.png')
        with Image.open(self.tmp / 'graphics' / name) as im:
            self.assertEqual(im.size, (2160, 540))
        for bad in ('not an image', 'data:image/png;base64,bm90IGFuIGltYWdl'):
            with self.assertRaises(ValueError):
                webui.save_graphic(bad, 'x.png')

    def test_symlinked_graphics_are_ignored(self):
        (self.tmp / 'graphics').mkdir()
        (self.tmp / 'graphics' / 'link.png').symlink_to(self.tmp / 'elsewhere.png')
        self.assertIsNone(vs.graphic_file('link.png'))
        self.assertEqual(vs.graphic_choices(), [])

    def test_card_background_image_fills_the_card(self):
        webui.save_graphic(png_data_url((50, 50), (0, 0, 255, 255)), 'bg.png')
        out = self.tmp / 'card.png'
        regions = {}
        vs.make_card('A headline', 1080, 'Chan', out, appearance=va.validate({'card_image': 'bg.png'}), regions=regions)
        x, y, w, h = regions['card']
        with Image.open(out) as im:
            self.assertEqual(im.convert('RGBA').getpixel((x + w - 40, y + h // 2)), (0, 0, 255, 255))
        # a missing file falls back to the plain card colour
        vs.make_card('A headline', 1080, 'Chan', out, appearance=va.validate({'card_image': 'gone.png'}))
        with Image.open(out) as im:
            self.assertEqual(im.convert('RGBA').getpixel((x + w - 40, y + h // 2)), (255, 255, 255, 255))

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg')
    def test_preview_draws_the_graphic_and_makes_it_draggable(self):
        import video_preview
        webui.save_graphic(png_data_url((400, 200)), 'logo.png')
        data = {'stage': 'captions', 'video': {'graphic': 'logo.png', 'graphic_x': .3, 'graphic_y': .6, 'graphic_size': .4}}
        png, layout = video_preview.render_preview_layout(data)
        items = {item['kind']: item for item in layout['items']}
        x, y, w, h = items['graphic']['box']
        self.assertAlmostEqual(x + w / 2, .3, delta=.01)
        self.assertAlmostEqual(y + h / 2, .6, delta=.01)
        self.assertAlmostEqual(w, .4, delta=.01)
        self.assertEqual(items['graphic']['move'], {'x': ['graphic_x', 1], 'y': ['graphic_y', 1]})
        data['video']['graphic_timing'] = 'title'
        _, layout = video_preview.render_preview_layout(data)
        self.assertNotIn('graphic', [item['kind'] for item in layout['items']])


if __name__ == '__main__':
    unittest.main()
