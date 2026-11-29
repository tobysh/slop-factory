"""Publish queue, limits, and the YouTube request flow. Offline: no network, no real accounts."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publisher


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.con = publisher.open_db(str(self.dir / "s.db"))
        self.addCleanup(self.con.close)
        self.cfg = {**publisher.DEFAULTS, "max_per_day": 2}
        self.log = []

    def render(self, sid, files=True, **meta):
        self.con.execute("INSERT INTO videos (story_id, path, fmt, created) VALUES (?,?,?,0)", (sid, "x", "vertical"))
        self.con.commit()
        if files:
            (self.dir / f"{sid:05d}.mp4").write_bytes(b"video")
            (self.dir / f"{sid:05d}.json").write_text(json.dumps({"title": f"T{sid}", **meta}))

    def status(self, sid):
        return self.con.execute("SELECT status FROM uploads WHERE story_id=?", (sid,)).fetchone()[0]

    def run_queue(self, upload, **kw):
        return publisher.run_queue(self.con, upload, self.cfg, self.dir, log=self.log.append, **kw)

    def test_review_is_required_by_default_and_skipped_without_files(self):
        self.render(1)
        self.render(2, files=False)
        self.assertEqual(publisher.sync_queue(self.con, True, self.dir), [1])
        self.assertEqual(self.status(1), "review")
        self.assertEqual(publisher.sync_queue(self.con, True, self.dir), [])   # idempotent

    def test_review_off_queues_as_approved(self):
        self.render(1)
        publisher.sync_queue(self.con, False, self.dir)
        self.assertEqual(self.status(1), "approved")

    def test_unapproved_videos_are_never_uploaded(self):
        self.render(1)
        calls = []
        self.assertEqual(self.run_queue(lambda *a: calls.append(a)), [])
        self.assertEqual(calls, [])

    def test_approve_then_upload_and_daily_limit(self):
        for sid in (1, 2, 3):
            self.render(sid)
        publisher.sync_queue(self.con, True, self.dir)
        self.assertEqual(publisher.set_status(self.con, [1, 2, 3], "approved"), [1, 2, 3])
        uploaded = self.run_queue(lambda meta, path, cfg: f"yt{meta['title']}", now=lambda: 1000.0)
        self.assertEqual(uploaded, [1, 2])                      # max_per_day = 2
        self.assertEqual(self.status(3), "approved")
        self.assertEqual(self.run_queue(lambda *a: "x", now=lambda: 1000.0 + 3600), [])   # same rolling day
        self.assertEqual(self.run_queue(lambda *a: "later", now=lambda: 1000.0 + 25 * 3600), [3])
        self.assertEqual(self.con.execute("SELECT remote_id FROM uploads WHERE story_id=1").fetchone()[0], "ytT1")

    def test_dry_run_changes_nothing(self):
        self.render(1)
        publisher.sync_queue(self.con, False, self.dir)
        calls = []
        self.run_queue(lambda *a: calls.append(a), dry_run=True)
        self.assertEqual(calls, [])
        self.assertEqual(self.status(1), "approved")

    def test_failures_count_up_then_stop_retrying(self):
        self.render(1)
        publisher.sync_queue(self.con, False, self.dir)

        def boom(*args):
            raise publisher.PublishError("nope")
        for _ in range(publisher.MAX_ATTEMPTS):
            self.run_queue(boom)
        self.assertEqual(self.status(1), "failed")
        self.assertEqual(self.run_queue(lambda *a: "x"), [])          # failed videos are not retried automatically
        publisher.set_status(self.con, [1], "approved")               # approving again retries
        self.assertEqual(self.run_queue(lambda *a: "x"), [1])

    def test_quota_stops_the_run_and_keeps_videos_queued(self):
        for sid in (1, 2):
            self.render(sid)
        publisher.sync_queue(self.con, False, self.dir)

        def quota(*args):
            raise publisher.QuotaExceeded("limit")
        self.assertEqual(self.run_queue(quota), [])
        self.assertEqual((self.status(1), self.status(2)), ("approved", "approved"))
        self.assertEqual(self.con.execute("SELECT attempts FROM uploads WHERE story_id=1").fetchone()[0], 0)

    def test_setup_errors_abort_without_using_up_attempts(self):
        self.render(1)
        publisher.sync_queue(self.con, False, self.dir)

        def not_signed_in(*args):
            raise publisher.SetupError("Not signed in")
        with self.assertRaises(publisher.SetupError):
            self.run_queue(not_signed_in)
        self.assertEqual(self.con.execute("SELECT attempts, status FROM uploads WHERE story_id=1").fetchone(), (0, "approved"))

    def test_skipped_videos_are_left_alone(self):
        self.render(1)
        publisher.sync_queue(self.con, True, self.dir)
        publisher.set_status(self.con, [1], "skipped")
        self.assertEqual(self.run_queue(lambda *a: "x"), [])


class YouTubeTests(unittest.TestCase):
    CFG = {**publisher.DEFAULTS}

    def test_resource_marks_synthetic_media_private_and_adds_shorts_tag(self):
        meta = {"title": "x" * 150, "description": "A story.", "tags": ["a"] * 30, "shorts_eligible": True,
                "synthetic_media_disclosure": True}
        resource = publisher.video_resource(meta, self.CFG)
        self.assertEqual(len(resource["snippet"]["title"]), 100)
        self.assertEqual(len(resource["snippet"]["tags"]), 15)
        self.assertIn("#Shorts", resource["snippet"]["description"])
        self.assertEqual(resource["status"]["privacyStatus"], "private")
        self.assertIs(resource["status"]["containsSyntheticMedia"], True)
        self.assertIs(resource["status"]["selfDeclaredMadeForKids"], False)

    def test_upload_flow_uses_resumable_session(self):
        calls = []

        def fake(method, url, headers=None, data=None, timeout=0):
            calls.append((method, url, headers, data))
            if method == "POST":
                return 200, {"Location": "https://upload.example/session"}, b"{}"
            return 200, {}, json.dumps({"id": "abc123"}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "a.mp4"
            video.write_bytes(b"12345")
            vid = publisher.upload_youtube({"title": "T"}, video, self.CFG, request=fake, token="tok")
        self.assertEqual(vid, "abc123")
        self.assertEqual(calls[0][2]["Authorization"], "Bearer tok")
        self.assertEqual(calls[0][2]["X-Upload-Content-Length"], "5")
        self.assertEqual((calls[1][0], calls[1][1], calls[1][3]), ("PUT", "https://upload.example/session", b"12345"))

    def test_error_mapping(self):
        quota = json.dumps({"error": {"message": "q", "errors": [{"reason": "quotaExceeded"}]}}).encode()
        with self.assertRaises(publisher.QuotaExceeded):
            publisher._raise_for(403, quota)
        with self.assertRaises(publisher.PublishError):
            publisher._raise_for(500, b"not json")
        publisher._raise_for(200, b"")

    def test_settings_validation_and_defaults(self):
        with patch.object(publisher.app_config, "load", return_value={}):
            self.assertEqual(publisher.settings()["youtube"]["privacy"], "private")
            self.assertTrue(publisher.settings()["require_review"])
        with patch.object(publisher.app_config, "load", return_value={"publish": {"youtube": {"privacy": "everyone"}}}):
            with self.assertRaises(ValueError):
                publisher.settings()
        with patch.object(publisher.app_config, "load", return_value={"publish": {"max_per_day": 5, "youtube": {"category": "22"}}}):
            got = publisher.settings()
            self.assertEqual((got["max_per_day"], got["youtube"]["category"], got["youtube"]["privacy"]), (5, "22", "private"))

    def test_token_file_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secrets" / "t.json"
            publisher._write_private(path, {"refresh_token": "r"})
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_missing_credentials_give_actionable_errors(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(publisher, "CLIENT_FILE", Path(tmp) / "none.json"), \
             patch.object(publisher, "TOKEN_FILE", Path(tmp) / "none2.json"):
            with self.assertRaisesRegex(publisher.SetupError, "Not signed in"):
                publisher._access_token()
            with self.assertRaisesRegex(publisher.PublishError, "OAuth client"):
                publisher._client()


if __name__ == "__main__":
    unittest.main()
