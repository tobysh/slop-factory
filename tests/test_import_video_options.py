"""Import rendering choices are explicit, saved, and isolated to the imported story."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import story_engine as se
import video_stage as vs
import webui


class ImportOptionsTests(unittest.TestCase):
    def test_single_full_length_defaults_to_no_extra_speedup(self):
        self.assertEqual(webui.import_video_options({}),
                         {'fmt':'vertical','split_minutes':0,'fit_to_short':False})
        self.assertTrue(webui.import_video_options({'allow_extra_speedup':True})['fit_to_short'])

    def test_split_and_pair_keep_speed_and_route_correctly(self):
        split=webui.import_video_options({'video_mode':'split','part_minutes':2.5,'format':'horizontal'})
        self.assertEqual(split,{'fmt':'horizontal','split_minutes':2.5,'fit_to_short':False})
        pair=webui.import_video_options({'video_mode':'pair','allow_extra_speedup':True})
        self.assertEqual(pair,{'fmt':'youtube_pair','split_minutes':0,'fit_to_short':False})
        for data in ({'video_mode':'bad'},{'video_mode':'split','part_minutes':0},
                     {'video_mode':'split','part_minutes':float('nan')},{'allow_extra_speedup':'false'}):
            with self.assertRaises(ValueError):
                webui.import_video_options(data)

    def test_saved_choices_do_not_mutate_batch_defaults(self):
        args=SimpleNamespace(format='vertical',youtube_pair=False,split_minutes=0,max_seconds=178)
        updated=vs.saved_import_args(args,webui.import_video_options({'video_mode':'pair'}))
        self.assertEqual(updated.format,'horizontal')
        self.assertTrue(updated.youtube_pair)
        self.assertEqual(updated.max_seconds,0)
        self.assertEqual(args.format,'vertical')
        self.assertEqual(args.max_seconds,178)

    def test_job_renders_only_requested_id_and_turns_off_fit(self):
        before=dict(webui.JOB)
        try:
            with patch.object(vs,'main') as render:
                webui.job_main({'kind':'render','id':1,'label':'Render','render':True,'fmt':'vertical','video_ids':[42],'fit_to_short':False})
            self.assertEqual(render.call_args.args[0],['--id','42','--format','vertical','--max-seconds','0'])
        finally:
            webui.JOB.clear();webui.JOB.update(before)

    def test_import_saves_choices_and_later_render_uses_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'stories.db'
            con=se.open_db(path)
            con.execute("INSERT INTO stories (id,genre,title,body,status,scores) VALUES (42,'horror','Title','body','approved',?)",
                        (json.dumps({'source':'imported'}),))
            con.commit();con.close()
            def post(route, payload):
                handler=webui.Handler.__new__(webui.Handler)
                body=json.dumps(payload).encode()
                handler.path=route
                handler.headers={'Content-Type':'application/json','Content-Length':str(len(body))}
                handler.rfile=io.BytesIO(body)
                with patch.object(handler,'_host_ok',return_value=True),patch.object(handler,'_json') as response:
                    handler.do_POST()
                return response.call_args.args[0]
            with patch.object(se,'DB_PATH',path),patch.object(se,'import_story',return_value=(42,[])), \
                 patch.object(webui,'start_job') as start:
                response=post('/api/story/import',{'genre':'horror','title':'Title','body':'body','render':False,
                                                  'video_mode':'split','part_minutes':2.5})
                self.assertEqual(response['id'],42)
                start.assert_not_called()
                post('/api/story/render',{'id':42})
                self.assertEqual(start.call_args.kwargs['video_ids'],[42])
                self.assertEqual(start.call_args.kwargs['split_minutes'],2.5)
                self.assertFalse(start.call_args.kwargs['fit_to_short'])
