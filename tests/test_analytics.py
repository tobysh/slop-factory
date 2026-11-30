"""YouTube Analytics refresh, storage and the genre/hook/voice comparison. Offline: requests are faked."""
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import analytics
import publisher
import webui

DAY = 24 * 3600
NOW = 1_800_000_000.0


def report(headers, rows):
    return json.dumps({"columnHeaders": [{"name": h} for h in headers], "rows": rows}).encode()


class FakeYouTube:
    """Answers the two report shapes analytics.py asks for, and records every call."""
    def __init__(self, totals=None, curves=None, fail=None):
        self.totals, self.curves, self.fail, self.calls = totals or {}, curves or {}, fail or {}, []

    def __call__(self, method, url, headers=None, data=None, timeout=None):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
        self.calls.append(q)
        assert headers["Authorization"] == "Bearer tok"
        if q["dimensions"] == "video":
            ids = q["filters"].split("==", 1)[1].split(",")
            rows = [[vid] + [self.totals[vid].get(m, 0) for m in analytics.METRICS] for vid in ids if vid in self.totals]
            return 200, {}, report(["video", *analytics.METRICS], rows)
        vid = q["filters"].split("==", 1)[1]
        if vid in self.fail:
            return self.fail[vid]
        return 200, {}, report(["elapsedVideoTimeRatio", "audienceWatchRatio"], self.curves.get(vid, []))


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.con = analytics.open_db(str(self.dir / "s.db"))
        self.addCleanup(self.con.close)
        self.log = []

    def upload(self, sid, remote, genre="horror", body="The door opened by itself. Then more.", meta=None, status="uploaded"):
        self.con.execute("INSERT INTO stories (id, genre, title, body, status) VALUES (?,?,?,?, 'approved')",
                         (sid, genre, f"Story {sid}", body))
        self.con.execute("INSERT INTO uploads (story_id, platform, status, remote_id, uploaded) VALUES (?,?,?,?,?)",
                         (sid, "youtube", status, remote if status == "uploaded" else None, NOW - 5 * DAY))
        self.con.commit()
        (self.dir / f"{sid:05d}.json").write_text(json.dumps({"title": "t", "duration": 70, **(meta or {})}))

    def refresh(self, yt, **kw):
        at = kw.pop("at", NOW)
        return analytics.refresh(self.con, request=yt, token="tok", now=lambda: at, log=self.log.append, **kw)

    def stats(self, sid):
        return self.con.execute("SELECT views, avg_view_pct, retention FROM video_stats WHERE story_id=?", (sid,)).fetchone()

    def test_refresh_stores_totals_and_only_fetches_retention_for_viewed_videos(self):
        self.upload(1, "aaa")
        self.upload(2, "bbb")
        self.upload(3, "ccc", status="review")      # not uploaded: never asked about
        yt = FakeYouTube(totals={"aaa": {"views": 120, "averageViewPercentage": 87.5, "likes": 6}},
                         curves={"aaa": [[0.5, 0.62], [0.01, 1.1], [1.0, 0.4]]})
        self.assertEqual(self.refresh(yt), [1, 2])
        views, pct, curve = self.stats(1)
        self.assertEqual((views, pct), (120, 87.5))
        self.assertEqual(json.loads(curve)[0], [0.01, 1.1])          # sorted by elapsed share
        self.assertEqual(self.stats(2), (0, 0.0, None))               # no data yet is stored as zero
        self.assertEqual([c["dimensions"] for c in yt.calls], ["video", "elapsedVideoTimeRatio"])
        self.assertEqual(yt.calls[0]["filters"], "video==aaa,bbb")
        self.assertEqual(yt.calls[0]["ids"], "channel==MINE")

    def test_recent_stats_are_not_fetched_again_unless_forced(self):
        self.upload(1, "aaa")
        yt = FakeYouTube(totals={"aaa": {"views": 1}})
        self.refresh(yt)
        calls = len(yt.calls)
        self.assertEqual(self.refresh(yt, at=NOW + 3600), [])
        self.assertEqual(len(yt.calls), calls)
        self.assertEqual(self.refresh(yt, at=NOW + 3600, force=True), [1])

    def test_one_failed_retention_fetch_keeps_the_old_curve_and_the_batch_going(self):
        self.upload(1, "aaa")
        self.upload(2, "bbb")
        totals = {"aaa": {"views": 10}, "bbb": {"views": 20}}
        self.refresh(FakeYouTube(totals=totals, curves={"aaa": [[0.5, 0.7]], "bbb": [[0.5, 0.3]]}))
        broken = FakeYouTube(totals=totals, curves={"bbb": [[0.5, 0.35]]},
                             fail={"aaa": (500, {}, b'{"error": {"message": "backend error"}}')})
        self.assertEqual(self.refresh(broken, force=True), [1, 2])
        self.assertEqual(json.loads(self.stats(1)[2]), [[0.5, 0.7]])
        self.assertEqual(json.loads(self.stats(2)[2]), [[0.5, 0.35]])
        self.assertTrue(any("00001" in line for line in self.log))

    def test_missing_permission_and_disabled_api_are_setup_errors(self):
        self.upload(1, "aaa")
        scope = (403, {}, json.dumps({"error": {"message": "Request had insufficient authentication scopes.",
                                                "errors": [{"reason": "insufficientPermissions"}]}}).encode())
        with self.assertRaisesRegex(publisher.SetupError, "publisher.py auth youtube"):
            self.refresh(lambda *a, **k: scope)
        disabled = (403, {}, json.dumps({"error": {"message": "YouTube Analytics API has not been used in project 1",
                                                   "errors": [{"reason": "accessNotConfigured"}]}}).encode())
        with self.assertRaisesRegex(publisher.SetupError, "enable 'YouTube Analytics API'"):
            self.refresh(lambda *a, **k: disabled)
        self.assertIsNone(self.stats(1))

    def test_nothing_uploaded_needs_no_sign_in(self):
        with patch.object(publisher, "_access_token", side_effect=AssertionError("should not sign in")):
            self.assertEqual(analytics.refresh(self.con, log=self.log.append), [])
        self.assertIn("No uploaded videos", self.log[0])

    def test_sign_in_asks_for_the_analytics_permission(self):
        self.assertIn("yt-analytics.readonly", publisher.SCOPE)
        self.assertIn("youtube.upload", publisher.SCOPE)

    def test_hooks_and_voices_are_labelled(self):
        self.assertEqual(analytics.hook_of("I buried it twice. It came back.")["length"], "short (8 words or fewer)")
        self.assertEqual(analytics.hook_of("Why does my sister keep counting the stairs every night?")["kind"], "question")
        self.assertEqual(analytics.hook_of("“Don't open it,” Mum said. I did.")["kind"], "dialogue")
        self.assertEqual(analytics.hook_of("")["length"], "unknown")
        self.assertEqual(analytics.voice_label({"tts": "kokoro", "voice": "am_adam", "voice_speed": 1.2}), "kokoro:am_adam @ 1.2x")
        self.assertEqual(analytics.voice_label({"voice_speed": 1.0}), "not recorded")

    def test_compare_groups_by_genre_hook_and_voice(self):
        kokoro = {"tts": "kokoro", "voice": "af_heart"}
        self.upload(1, "a", "horror", "It moved. I screamed.", kokoro)
        self.upload(2, "b", "horror", "It moved again. I ran.", {"tts": "edge", "voice": "en-US-Guy"})
        self.upload(3, "c", "revenge", "My landlord kept a spare key to my flat and used it every Tuesday at noon.", kokoro)
        self.upload(4, "d", "revenge")    # uploaded but never fetched: listed, not counted
        self.refresh(FakeYouTube(totals={"a": {"views": 100, "averageViewPercentage": 90, "likes": 5},
                                         "b": {"views": 300, "averageViewPercentage": 70, "likes": 3},
                                         "c": {"views": 50, "averageViewPercentage": 40}},
                                 curves={"a": [[0.5, 0.8]], "b": [[0.5, 0.6]], "c": [[0.5, 0.2]]}))
        self.con.execute("DELETE FROM video_stats WHERE story_id=4")
        data = analytics.summary(self.con, self.dir)
        self.assertEqual((len(data["videos"]), data["with_stats"]), (4, 3))
        genre = {g["value"]: g for g in data["groups"]["genre"]}
        self.assertEqual(genre["horror"]["videos"], 2)
        self.assertEqual(genre["horror"]["median_views"], 200)
        self.assertEqual(genre["horror"]["avg_view_pct"], 80)
        self.assertEqual(genre["horror"]["kept_at_half"], 70)
        self.assertEqual(genre["horror"]["likes_per_1k"], 20)
        self.assertEqual(data["groups"]["genre"][0]["value"], "horror")     # best median views first
        voices = {g["value"]: g["videos"] for g in data["groups"]["voice"]}
        self.assertEqual(voices, {"kokoro:af_heart": 2, "edge:en-US-Guy": 1})
        lengths = {g["value"] for g in data["groups"]["hook_length"]}
        self.assertEqual(lengths, {"short (8 words or fewer)", "long (13+ words)"})
        report_lines = []
        analytics._print_report(data, report_lines.append)
        self.assertTrue(any("horror" in line for line in report_lines))

    def test_web_ui_has_performance_panel_and_endpoints(self):
        self.assertIn('id="perf"', webui.PAGE)
        self.assertIn("/api/analytics/refresh", webui.PAGE)
        self.assertIn("/api/analytics'", webui.PAGE)

    def test_web_ui_refuses_a_second_refresh_while_one_runs(self):
        webui.STATS_LOCK.acquire()
        self.addCleanup(webui.STATS_LOCK.release)
        with self.assertRaisesRegex(ValueError, "already being fetched"):
            webui.refresh_stats()

    def test_story_views_show_in_the_library(self):
        self.upload(1, "aaa")
        self.refresh(FakeYouTube(totals={"aaa": {"views": 42}}))
        self.assertEqual(webui.story_stats(self.con)[1]["views"], 42)
        self.assertEqual(webui.story_stats(self.con, 2), {})


if __name__ == "__main__":
    unittest.main()
