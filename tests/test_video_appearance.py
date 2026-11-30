"""Design settings validate before saving and drive the real ASS/card renderers."""
import io
import json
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
             patch.object(webui.video_preview,'render_preview',return_value=b'png'):
            handler.do_POST()
        send.assert_called_once_with(200,b'png','image/png')
        self.assertEqual(vs.APPEARANCE,before)
