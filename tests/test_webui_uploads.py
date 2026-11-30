"""Upload queue endpoints and the incremental job poll used by the web UI. Offline, temp database only."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publisher
import story_engine as se
import video_stage as vs
import webui


class UploadQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.videos = root / "videos"
        self.videos.mkdir()
        for name, value in (("DB_PATH", str(root / "s.db")),):
            patcher = patch.object(se, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(vs, "VIDEO_DIR", self.videos)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(publisher, "settings", return_value={
            "require_review": True, "max_per_day": 3, "youtube": {"privacy": "private", "category": "24"}})
        patcher.start()
        self.addCleanup(patcher.stop)
        con = publisher.open_db()
        con.execute("INSERT INTO stories (id, genre, title, body, status) VALUES (7, 'horror', 'The Night Guard', 'words here', 'approved')")
        con.execute("INSERT INTO videos (story_id, path, fmt, created) VALUES (7, 'x', 'vertical', 0)")
        con.commit()
        con.close()
        (self.videos / "00007-horror-the-night-guard.mp4").write_bytes(b"")
        (self.videos / "00007-horror-the-night-guard.json").write_text(json.dumps({"upload_title": "Guard", "duration": 70.2}))

    def test_list_queues_rendered_videos_for_review(self):
        data = webui.list_uploads()
        self.assertEqual([(i["id"], i["status"], i["upload_title"], i["duration"]) for i in data["items"]],
                         [(7, "review", "Guard", 70.2)])
        self.assertEqual((data["max_per_day"], data["uploaded_24h"]), (3, 0))

    def test_status_changes_and_validation(self):
        webui.list_uploads()
        self.assertEqual(webui.set_upload_status([7], "approved"), [7])
        self.assertEqual(webui.list_uploads()["items"][0]["status"], "approved")
        with self.assertRaises(ValueError):
            webui.set_upload_status([7], "uploaded")
        with self.assertRaises(ValueError):
            webui.set_upload_status([], "approved")

    def test_queue_is_locked_during_uploads(self):
        old = dict(webui.JOB)
        self.addCleanup(lambda: (webui.JOB.clear(), webui.JOB.update(old)))
        webui.JOB.update(running=True, kind="upload")
        with self.assertRaisesRegex(ValueError, "uploads are running"):
            webui.set_upload_status([7], "approved")

    def test_library_rows_carry_upload_status(self):
        webui.list_uploads()
        row = next(r for r in webui.list_stories() if r["id"] == 7)
        self.assertEqual(row["upload"], "review")


class LogSinceTests(unittest.TestCase):
    def test_only_new_events_are_returned(self):
        log = webui.LogBuf()
        with patch.object(se, "audit_event"):
            log.write("[stage] Drafting | One\n[stage] Scoring | One\n")
            first = log.since(0)
            log.write("[ok] One | scores\n")
            later = log.since(first["sequence"])
        self.assertEqual(len(first["events"]), 2)
        self.assertEqual([e["id"] for e in later["events"]], [3])
        self.assertEqual(log.since(99)["sequence"], 3)  # a stale id (after a reset) returns the recent tail


if __name__ == "__main__":
    unittest.main()
