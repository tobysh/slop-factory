"""Design settings validate before saving and drive the real ASS/card renderers."""
import io
import json
import shutil
import unittest
from unittest.mock import patch

import video_appearance as va
import video_stage as vs
import webui


class AppearanceTests(unittest.TestCase):
    def test_invalid_colors_numbers_and_ass_injection_are_rejected(self):
        for value in ({'caption_color':'red'}, {'caption_scale':float('nan')}, {'caption_words':2.5},
                      {'font':'Sans,0\\pos(0,0)'}, {'captions':'false'}, {'unknown':1}, {'card_name':'two\nlines'}):
            with self.assertRaises(ValueError, msg=str(value)):
                va.validate(value)

    def test_style_is_applied_to_captions_and_positions(self):
        style = va.validate({'caption_color':'#12AB34','caption_scale':.8,'caption_y':.7,
                             'caption_animation':False,'caption_words':1})
        text = vs.make_ass([('hello',0,1),('world',1,2)],1080,1920,True,'Sans',appearance=style)
        self.assertIn('&H0034AB12',text)
        self.assertIn(r'\pos(540,1344)',text)
        self.assertNotIn(r'\fscx96',text)
        self.assertEqual(sum(line.startswith('Dialogue:') for line in text.splitlines()),2)
        text = vs.make_ass([('hidden',0,1)],1080,1920,True,'Sans',appearance=va.validate({'captions':False}))
        self.assertNotIn('hidden',text)

    def test_style_save_does_not_change_settings_on_validation_failure(self):
        before = dict(vs.APPEARANCE)
        try:
            webui.apply_settings({'video':{'caption_scale':.75,'card_name':'Night Shift'}})
            self.assertEqual(webui.settings()['video']['caption_scale'],.75)
            with self.assertRaises(ValueError):
                webui.apply_settings({'video':{'caption_scale':100}})
            self.assertEqual(vs.APPEARANCE['caption_scale'],.75)
        finally:
            vs.APPEARANCE.clear()
            vs.APPEARANCE.update(before)

    def test_preview_endpoint_returns_png_without_changing_saved_design(self):
        handler=webui.Handler.__new__(webui.Handler)
        body=json.dumps({'video':{'card_name':'Preview'}}).encode()
        handler.path='/api/video/preview'
        handler.headers={'Content-Type':'application/json','Content-Length':str(len(body))}
        handler.rfile=io.BytesIO(body)
        before=dict(vs.APPEARANCE)
        with patch.object(handler,'_host_ok',return_value=True),patch.object(handler,'_send') as send, \
             patch.object(webui.video_preview,'render_preview_layout',return_value=(b'png',{'items':[]})):
            handler.do_POST()
        send.assert_called_once_with(200,b'png','image/png',{'X-Preview-Layout':'{"items": []}'})
        self.assertEqual(vs.APPEARANCE,before)


class ExtendedDesignTests(unittest.TestCase):
    def test_old_saved_designs_still_validate_and_get_new_defaults(self):
        old = {k: v for k, v in va.DEFAULTS.items() if not k.startswith(('watermark', 'progress', 'caption_box'))}
        style = va.validate({}, old)
        self.assertFalse(style['progress_bar'])
        self.assertEqual(style['watermark'], '')

    def test_new_fields_are_validated(self):
        for value in ({'card_radius': 2.5}, {'card_align': 'right'}, {'caption_highlight': 'glow'},
                      {'watermark': 'x' * 41}, {'watermark': 'two\nlines'}, {'caption_font': 'Bad{font}'},
                      {'progress_color': 'yellow'}, {'caption_box_opacity': 2}):
            with self.assertRaises(ValueError, msg=str(value)):
                va.validate(value)

    def test_caption_options_reach_the_ass_styles(self):
        style = va.validate({'caption_box': True, 'caption_box_color': '#102030', 'caption_box_opacity': 1,
                             'caption_uppercase': True, 'caption_highlight': 'off', 'caption_bold': False,
                             'caption_font': 'DejaVu Sans'})
        text = vs.make_ass([('hello', 0, 1)], 1080, 1920, True, 'Noto Sans', appearance=style)
        default = next(l for l in text.splitlines() if l.startswith('Style: Default'))
        self.assertIn('DejaVu Sans', default)
        self.assertIn('&H00302010', default)        # box colour as the outline, fully opaque
        self.assertEqual(default.split(',')[7], '0')  # not bold
        self.assertEqual(default.split(',')[15], '3')  # BorderStyle 3: opaque box
        self.assertIn('HELLO', text)
        self.assertNotIn(r'\k', text)

    def test_watermark_and_progress_bar_span_the_video(self):
        style = va.validate({'watermark': '@night{shift}', 'progress_bar': True, 'progress_position': 'bottom',
                             'progress_height': 10, 'progress_color': '#FF0000'})
        text = vs.make_ass([('hi', 0, 1)], 1080, 1920, True, 'Sans', appearance=style, total=62.5)
        mark = next(l for l in text.splitlines() if ',Mark,' in l)
        self.assertIn('0:01:02.50', mark)
        self.assertIn('@nightshift', mark)               # ASS override characters are stripped
        bar = next(l for l in text.splitlines() if r'\clip' in l)
        self.assertIn(r'\clip(0,1910,0,1920)', bar)
        self.assertIn(r'\t(0,62500,\clip(0,1910,1080,1920))', bar)
        self.assertIn(r'\1c&H0000FF&', bar)

    def test_card_options_render(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest('Pillow is not installed')
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            style = va.validate({'card_avatar': False, 'card_awards': False, 'card_footer': False,
                                 'card_handle': '@me', 'card_align': 'center', 'card_opacity': .5, 'card_shadow': 0})
            plain = vs.make_card('A title that wraps onto a couple of lines', 1080, 'Name', Path(tmp) / 'a.png', appearance=style)
            full = vs.make_card('A title that wraps onto a couple of lines', 1080, 'Name', Path(tmp) / 'b.png',
                                appearance=va.validate({}))
            from PIL import Image
            self.assertLess(Image.open(plain).height, Image.open(full).height)   # no footer or avatar row


class FullControlTests(unittest.TestCase):
    def test_footage_look_and_fit(self):
        self.assertEqual(va.footage_look(va.validate({})), '')        # defaults change nothing
        look = va.footage_look(va.validate({'footage_dim': .3, 'footage_blur': 4, 'footage_saturation': .5,
                                            'footage_vignette': True}))
        for part in ('eq=saturation=0.50', 'gblur=sigma=4', 'vignette', 'drawbox=c=black@0.30:t=fill'):
            self.assertIn(part, look)
        self.assertTrue(va.footage_fit(1080, 1920, .3, va.validate({'footage_zoom': 1.2})).startswith('scale=1296:2304'))

    def test_caption_pop_position_italic_and_next_part_text(self):
        style = va.validate({'caption_pop': 5, 'caption_x': .25, 'caption_italic': True,
                             'next_part_text': 'Part {n} is on my page {now}'})
        text = vs.make_ass([('hi', 0, 1)], 1080, 1920, True, 'Sans', appearance=style)
        self.assertIn(r'\fscx90', text)
        self.assertIn(r'\fscx105', text)
        self.assertIn(r'\pos(270,', text)
        self.assertEqual(next(l for l in text.splitlines() if l.startswith('Style: Default')).split(',')[8], '-1')
        args = type('A', (), {'format': 'vertical', 'font': 'Sans'})()
        series = vs.series_ass([('hi', 0, 1)], 1080, 1920, args, '', 0, 10, 2, 1, appearance=style)
        self.assertIn('Part 2 is on my page now', series)

    def test_progress_track_sits_under_the_bar(self):
        style = va.validate({'progress_bar': True, 'progress_track_opacity': .5})
        lines = vs.make_ass([], 1080, 1920, True, 'Sans', appearance=style, total=10).splitlines()
        track = next(l for l in lines if l.startswith('Dialogue: 3') and r'\p1' in l)
        self.assertIn(r'\1a&H80&', track)


@unittest.skipUnless(shutil.which('ffmpeg'), 'needs ffmpeg')
class PreviewLayoutTests(unittest.TestCase):
    """The clickable preview: boxes are measured from the real render and carry the settings a drag changes."""
    def layout(self, **data):
        import video_preview
        png, layout = video_preview.render_preview_layout(data)
        self.assertTrue(png.startswith(b'\x89PNG'))
        return {item['kind']: item for item in layout['items']}

    def test_post_card_parts_sit_inside_the_card_and_drag_card_y(self):
        items = self.layout(stage='title', video={'card_handle': '@me'})
        x, y, w, h = items['card']['box']
        for part in ('card_avatar', 'card_name', 'card_title', 'card_footer'):
            px, py, pw, ph = items[part]['box']
            self.assertTrue(x <= px and y <= py and px + pw <= x + w + 1e-3 and py + ph <= y + h + 1e-3, part)
        self.assertEqual(items['card']['move']['y'][0], 'card_y')
        self.assertGreater(items['card']['move']['y'][1], 1)   # the card's own height shrinks its travel

    def test_caption_and_overlay_boxes_follow_their_settings(self):
        items = self.layout(stage='captions', video={'caption_x': .3, 'caption_y': .7, 'watermark': '@me',
                                                     'watermark_y': .2, 'progress_bar': True, 'progress_position': 'bottom'})
        x, y, w, h = items['captions']['box']
        self.assertAlmostEqual(x + w / 2, .3, delta=.03)
        self.assertAlmostEqual(y + h / 2, .7, delta=.03)
        self.assertEqual(items['captions']['move'], {'x': ['caption_x', 1], 'y': ['caption_y', 1]})
        x, y, w, h = items['watermark']['box']
        self.assertAlmostEqual(y + h / 2, .2, delta=.02)
        self.assertAlmostEqual(sum(items['progress']['box'][1::2]), 1, places=3)   # flush with the bottom

    def test_landscape_captions_drag_their_own_position_and_text_titles_are_found(self):
        items = self.layout(stage='captions', format='horizontal')
        self.assertEqual(items['captions']['move']['y'][0], 'caption_y_horizontal')
        items = self.layout(stage='title', video={'card': 'text'})
        self.assertIn('title_text', items)
        self.assertNotIn('card', items)


if __name__ == '__main__':
    unittest.main()
