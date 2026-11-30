"""Card, imported-story detection and atomic output of video_stage, with no ffmpeg or network."""
import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import naming
import story_engine as se
import video_stage as vs


def make_args(**kw):
    base = dict(format="vertical", tts="silent", voice=None, rate="+0%", max_seconds=180.0, read_title=False,
                whisper_model="tiny", device="cpu", card="off", card_name="Stories", title_secs=0.0,
                cuts="continuous", clip_min=18.0, clip_max=40.0, max_wait=15.0, crop_x=0.5, music_volume=0.1,
                font="Sans")
    base.update(kw)
    return SimpleNamespace(**base)


class CardTests(unittest.TestCase):
    def test_card_renders(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("pillow required")
        with tempfile.TemporaryDirectory() as tmp:
            out = vs.make_card("A short headline for the card", 1080, "Stories", Path(tmp) / "card.png")
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


class MakeVideoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.vdir = root / "videos"
        for p in (patch.object(vs, "VIDEO_DIR", self.vdir), patch.object(se, "DB_PATH", root / "s.db"),
                  patch.object(vs, "synth", side_effect=lambda *a, **k: (root / "a.wav", [])),
                  patch.object(vs, "duration", return_value=10.0),
                  patch.object(vs, "plan_segments", return_value=[(Path("f.mp4"), 0.0, 10.6)]),
                  # metadata.enrich makes a model call; tests must never reach a real backend
                  patch.object(vs.metadata, "enrich", side_effect=self.fake_enrich)):
            p.start()
            self.addCleanup(p.stop)
        self.con = se.open_db(se.DB_PATH)
        self.con.close()

    @staticmethod
    def fake_enrich(meta, genre, body, *args, **kwargs):
        meta.update(upload_title="Fake Title", hashtags=["#horrorstories", "#shorts"], title_source="model")
        return meta

    def test_rerender_replaces_files_that_used_the_old_name(self):
        sid = self.add_story("{}")
        self.vdir.mkdir(parents=True, exist_ok=True)
        (self.vdir / f"{sid:05d}.mp4").write_bytes(b"old")
        (self.vdir / f"{sid:05d}.json").write_text("{}")
        with patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"new")):
            self.run_video(sid)
        self.assertEqual(sorted(p.name for p in self.vdir.iterdir()),
                         [f"{sid:05d}-horror-title.json", f"{sid:05d}-horror-title.mp4"])

    def test_metadata_is_stored_in_the_video_json(self):
        sid = self.add_story("{}")
        with patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"v")):
            self.run_video(sid)
        meta = json.loads(naming.find(self.vdir, sid, ".json").read_text())
        self.assertEqual((meta["upload_title"], meta["hashtags"]), ("Fake Title", ["#horrorstories", "#shorts"]))

    def test_metadata_failure_never_loses_the_video(self):
        sid = self.add_story("{}")
        with patch.object(vs.metadata, "enrich", side_effect=RuntimeError("model offline")), \
             patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"v")):
            self.run_video(sid)
        self.assertTrue(naming.find(self.vdir, sid, ".mp4").is_file())
        self.assertNotIn("upload_title", json.loads(naming.find(self.vdir, sid, ".json").read_text()))

    def add_story(self, scores):
        con = se.open_db(se.DB_PATH)
        cur = con.execute("INSERT INTO stories (genre, title, body, status, scores) VALUES (?,?,?,?,?)",
                          ("horror", "Title", "one two three", "approved", scores))
        con.commit()
        sid = cur.lastrowid
        con.close()
        return sid

    def run_video(self, sid, args=None):
        return vs.make_video(sid, args or make_args(), "cpu", [], [Path("f.mp4")], {}, [], random.Random(1))

    def test_disabling_fit_keeps_configured_speed_even_for_near_miss(self):
        sid = self.add_story("{}")
        args = make_args(tts="kokoro", max_seconds=0, speed=1.3)
        with patch.object(vs, "duration", return_value=190), \
             patch.object(vs, "style_voice", return_value=(Path("voice.wav"), [])) as style, \
             patch.object(vs, "voiced") as revoice, \
             patch.object(vs, "whisper_words", return_value=[]), \
             patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"v")):
            out = self.run_video(sid, args)
        style.assert_called_once()
        self.assertEqual(style.call_args.args[2], 1.3)
        revoice.assert_not_called()
        meta = json.loads(out.with_suffix(".json").read_text())
        self.assertEqual(meta["voice_speed"], 1.3)
        self.assertFalse(meta["shorts_eligible"])

    def test_render_failure_leaves_nothing(self):
        sid = self.add_story("{}")

        def boom(*a, **k):
            Path(a[8]).write_bytes(b"partial")
            raise RuntimeError("ffmpeg failed")
        with patch.object(vs, "render", side_effect=boom), self.assertRaises(RuntimeError):
            self.run_video(sid)
        self.assertEqual(list(self.vdir.iterdir()), [])

    def test_render_success_publishes_mp4_and_json(self):
        sid = self.add_story("{}")
        seen = {}

        def ok(*a, **k):
            seen["out"] = Path(a[8])
            seen["out"].write_bytes(b"video")
        with patch.object(vs, "render", side_effect=ok):
            out = self.run_video(sid)
        self.assertEqual(out.name, f"{sid:05d}-horror-title.mp4")
        self.assertNotEqual(seen["out"].name, out.name)
        self.assertEqual(sorted(p.name for p in self.vdir.iterdir()), [f"{sid:05d}-horror-title.json", f"{sid:05d}-horror-title.mp4"])
        meta = json.loads(naming.find(self.vdir, sid, ".json").read_text())
        self.assertEqual(meta["file"], out.name)
        self.assertTrue(meta["shorts_eligible"])

    def imported_meta(self, scores):
        sid = self.add_story(scores)
        with patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"v")):
            self.run_video(sid)
        return json.loads(naming.find(self.vdir, sid, ".json").read_text())["description"]

    def test_imported_detection(self):
        self.assertIn("Narrated by a synthetic voice.", self.imported_meta(json.dumps({"source": "imported"})))
        for bad in (None, "", "not json", "[]", json.dumps({"note": "imported"}), json.dumps({"source": "x"})):
            self.assertIn("work of fiction", self.imported_meta(bad), bad)

    def test_over_limit_vertical_not_short(self):
        sid = self.add_story("{}")
        with patch.object(vs, "duration", return_value=300.0), \
             patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"v")), \
             patch("builtins.print") as pr:
            self.run_video(sid)
        self.assertFalse(json.loads(naming.find(self.vdir, sid, ".json").read_text())["shorts_eligible"])
        self.assertTrue(any("NOT count" in str(c.args[0]) for c in pr.call_args_list if c.args))


if __name__ == "__main__":
    unittest.main()
