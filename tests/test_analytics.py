"""Viewer-number sync and report. Offline: the Analytics call is a stub."""
import json
import tempfile
import unittest
from pathlib import Path

import analytics
import publisher

DAY = 86400


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.con = analytics.open_db(str(Path(tmp.name) / "s.db"))
        self.addCleanup(self.con.close)

    def story(self, sid, genre="horror", words=10, uploaded=0, remote=None, hook=5.0, status="uploaded"):
        self.con.execute("INSERT INTO stories (id, genre, title, body, status, scores) VALUES (?,?,?,?,?,?)",
                         (sid, genre, f"T{sid}", " ".join(["w"] * words), "approved", json.dumps({"hook": hook, "policy_ok": True})))
        self.con.execute("INSERT INTO uploads (story_id, platform, status, remote_id, uploaded) VALUES (?,?,?,?,?)",
                         (sid, publisher.PLATFORM, status, remote, uploaded))
        self.con.commit()

    def fake(self, views=500, pct=60.0, rows=None):
        calls = []

        def request(method, url, headers, data, timeout):
            calls.append(url)
            ids = url.split("video%3D%3D")[1].split("&")[0].split("%2C")
            cols = ["video", "views", "averageViewDuration", "averageViewPercentage", "estimatedMinutesWatched", "likes",
                    "comments", "subscribersGained"]
            body = {"columnHeaders": [{"name": c} for c in cols],
                    "rows": [[i, views, 30, pct, 10, 1, 0, 0] for i in ids if rows is None or i in rows]}
            return 200, {}, json.dumps(body).encode()
        request.calls = calls
        return request

    def test_only_aged_videos_are_fetched_and_stored(self):
        now = 100 * DAY
        self.story(1, uploaded=now - DAY, remote="young")      # too new
        self.story(2, uploaded=now - 5 * DAY, remote="ok")
        self.story(3, uploaded=now - 90 * DAY, remote="old")   # settled
        req = self.fake()
        self.assertEqual(analytics.sync(self.con, lambda: now, "tok", req, log=lambda *_: None), [2])
        self.assertEqual(self.con.execute("SELECT views, avg_view_pct FROM video_stats WHERE story_id=2").fetchone(), (500, 60.0))
        self.assertEqual(len(req.calls), 1)

    def test_refreshes_at_most_once_a_day(self):
        now = 100 * DAY
        self.story(2, uploaded=now - 5 * DAY, remote="ok")
        analytics.sync(self.con, lambda: now, "tok", self.fake(), log=lambda *_: None)
        self.assertEqual(analytics.due(self.con, now + 3600), [])
        self.assertEqual(len(analytics.due(self.con, now + 2 * DAY)), 1)

    def test_missing_row_is_skipped_not_fatal(self):
        now = 100 * DAY
        self.story(2, uploaded=now - 5 * DAY, remote="ok")
        self.story(3, uploaded=now - 5 * DAY, remote="empty")
        done = analytics.sync(self.con, lambda: now, "tok", self.fake(rows={"ok"}), log=lambda *_: None)
        self.assertEqual(done, [2])

    def test_rejected_credentials_ask_for_sign_in_again(self):
        now = 100 * DAY
        self.story(2, uploaded=now - 5 * DAY, remote="ok")
        denied = lambda *a: (403, {}, b"{}")
        with self.assertRaises(publisher.SetupError):
            analytics.sync(self.con, lambda: now, "tok", denied, log=lambda *_: None)

    def test_report_ignores_low_view_videos_and_never_touches_ratings(self):
        now = 100 * DAY
        for sid, hook, pct, views in [(1, 4, 40, 900), (2, 6, 55, 900), (3, 8, 70, 900), (4, 9, 10, 5)]:
            self.story(sid, hook=hook, uploaded=now - 5 * DAY, remote=f"r{sid}")
            self.con.execute("INSERT INTO video_stats VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (sid, publisher.PLATFORM, now, views, 30, pct, 5, 0, 0, 0))
        self.con.commit()
        data = analytics.report_data(self.con)
        self.assertEqual([r["id"] for r in data["rows"]], [1, 2, 3])
        self.assertGreater(data["correlations"]["hook"], 0.9)
        self.assertIsNone(self.con.execute("SELECT human_rating FROM stories WHERE id=1").fetchone()[0])
        lines = []
        analytics.print_report(data, lines.append)
        self.assertTrue(any("horror" in line for line in lines))

    def test_empty_report_explains_what_to_do(self):
        lines = []
        analytics.print_report(analytics.report_data(self.con), lines.append)
        self.assertIn("sync", lines[0])


if __name__ == "__main__":
    unittest.main()
