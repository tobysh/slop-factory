"""Human overrides retain the draft and feedback; all checks stay offline."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import story_engine as se
import webui


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for target, attr, value in [(se, 'DB_PATH', root / 'stories.db'),
                                    (se, 'OUT_DIR', root / 'out')]:
            p = patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.dict(webui.JOB, running=False)
        p.start()
        self.addCleanup(p.stop)
        con = webui.db()
        con.execute("INSERT INTO stories (id, genre, title, body, premise, status, scores, story_emb) "
                    "VALUES (1, 'horror', 'The Door', 'A complete draft.', 'A door opens.', ?, ?, ?)",
                    ('rejected:scored_too_low', json.dumps({'notes': 'Weak ending', 'policy_ok': True}), b'embed'))
        con.commit()
        con.close()

    def test_override_preserves_identity_feedback_and_exports(self):
        self.assertEqual(webui.list_stories(), [])
        self.assertEqual(webui.list_stories(True)[0]['status'], 'rejected:scored_too_low')
        webui.override_rejection(1)
        story = webui.get_story(1)
        self.assertEqual(story['status'], 'approved')
        self.assertEqual(story['body'], 'A complete draft.')
        self.assertEqual(story['scores']['notes'], 'Weak ending')
        self.assertTrue(story['scores']['policy_ok'])
        self.assertEqual(story['scores']['human_override']['previous_status'], 'rejected:scored_too_low')
        self.assertEqual(len(webui.list_stories()), 1)
        self.assertEqual(len(list(se.OUT_DIR.glob('*.txt'))), 1)
        exported = json.loads(next(se.OUT_DIR.glob('*.json')).read_text())
        self.assertEqual(exported['id'], 1)
        self.assertEqual(exported['scores'], story['scores'])
        con = webui.db()
        self.assertEqual(con.execute('SELECT story_emb FROM stories WHERE id=1').fetchone()[0], b'embed')
        con.close()
        with self.assertRaises(ValueError):
            webui.override_rejection(1)

    def test_missing_empty_and_running_job_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'not found'):
            webui.override_rejection(999)
        webui.JOB['running'] = True
        with self.assertRaisesRegex(ValueError, 'job is running'):
            webui.override_rejection(1)
        webui.JOB['running'] = False
        con = webui.db()
        con.execute("UPDATE stories SET body='' WHERE id=1")
        con.commit()
        con.close()
        with self.assertRaisesRegex(ValueError, 'empty'):
            webui.override_rejection(1)

    def post(self, route, payload):
        handler = webui.Handler.__new__(webui.Handler)
        body = json.dumps(payload).encode()
        handler.path = route
        handler.headers = {'Content-Type': 'application/json', 'Content-Length': str(len(body))}
        handler.rfile = io.BytesIO(body)
        with patch.object(handler, '_host_ok', return_value=True), patch.object(handler, '_json') as response:
            handler.do_POST()
        return response.call_args.args[0]

    def test_endpoint_and_render_guard(self):
        with patch.object(webui, 'start_job') as start:
            self.assertIn('error', self.post('/api/story/render', {'id': 1}))
            start.assert_not_called()
            self.assertEqual(self.post('/api/story/override', {'id': 1}), {'ok': True})
            self.assertEqual(self.post('/api/story/render', {'id': 1}), {'ok': True})
            self.assertEqual(start.call_args.kwargs['video_ids'], [1])

    def test_early_rejection_without_embedding_can_be_approved(self):
        con = webui.db()
        con.execute("UPDATE stories SET story_emb=X'' WHERE id=1")
        con.commit()
        webui.override_rejection(1)
        self.assertEqual(se.all_story_embs(con), [])
        self.assertEqual(con.execute("SELECT id FROM stories WHERE status='approved'").fetchall(), [(1,)])
        con.close()
