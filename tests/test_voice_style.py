"""Post-synthesis voice speed and pitch, and keeping captions locked to the faster audio. Offline (needs ffmpeg)."""
import json
import os
import random
import shutil
import sqlite3
import tempfile
import unittest
import wave
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import story_engine as se
import video_stage as vs
import webui


class FilterTests(unittest.TestCase):
    def test_pitch_factor(self):
        self.assertAlmostEqual(vs.pitch_factor(12), 2.0)
        self.assertAlmostEqual(vs.pitch_factor(0), 1.0)

    def test_atempo_chain_stays_in_range_and_multiplies_out(self):
        for factor in (0.8, 1.3, 2.0, 3.5, 0.3):
            parts = [float(p.split("=")[1]) for p in vs.atempo_chain(factor).split(",")]
            self.assertTrue(all(0.5 <= p <= 2.0 for p in parts), (factor, parts))
            self.assertAlmostEqual(float(np.prod(parts)), factor, places=3)

    def test_rubberband_filter(self):
        f = vs.voice_filter(1.3, 2, 24000, rubberband=True)
        self.assertTrue(f.startswith("rubberband=tempo=1.30000:pitch=1.12246"))

    def test_fallback_filter_nets_the_requested_speed(self):
        f = vs.voice_filter(1.3, 2, 24000, rubberband=False)
        p = vs.pitch_factor(2)
        self.assertIn(f"asetrate={24000 * p:.2f}", f)
        self.assertIn("aresample=24000", f)
        self.assertIn(f"atempo={1.3 / p:.5f}", f)       # asetrate gives speed p; tempo supplies the rest


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg not installed")
class StyleVoiceTests(unittest.TestCase):
    def wav(self, directory, seconds=3.0, rate=24000, freq=200.0):
        path = Path(directory) / "narration.wav"
        t = np.arange(int(rate * seconds)) / rate
        with wave.open(str(path), "wb") as w:
            w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            w.writeframes((np.sin(2 * np.pi * freq * t) * 9000).astype("<i2").tobytes())
        return path

    def test_no_change_returns_the_original_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = self.wav(tmp)
            words = [("a", 0.1, 0.4)]
            self.assertEqual(vs.style_voice(audio, words, 1.0, 0.0), (audio, words))

    def test_speed_shortens_audio_and_rescales_word_times_to_match(self):
        for rubberband in (True, False):
            with self.subTest(rubberband=rubberband), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(vs, "has_rubberband", return_value=rubberband):
                audio = self.wav(tmp, seconds=3.0)
                words = [("one", 0.0, 1.0), ("two", 1.0, 2.0), ("three", 2.0, 3.0)]
                out, scaled = vs.style_voice(audio, words, 1.3, 2.0)
                new = vs.duration(out)
                self.assertAlmostEqual(new, 3.0 / 1.3, delta=0.12)
                self.assertAlmostEqual(scaled[-1][2], new, delta=0.01)          # last word still ends with the audio
                self.assertEqual([w for w, _, _ in scaled], ["one", "two", "three"])
                self.assertTrue(all(a[2] <= b[1] + 1e-9 for a, b in zip(scaled, scaled[1:])))   # order preserved

    def test_pitch_rises_by_the_requested_amount(self):
        def dominant(path):
            with wave.open(str(path)) as w:
                x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float)
                rate = w.getframerate()
            spectrum = np.abs(np.fft.rfft(x * np.hanning(len(x))))
            return np.argmax(spectrum) * rate / len(x)
        for rubberband in (True, False):
            with self.subTest(rubberband=rubberband), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(vs, "has_rubberband", return_value=rubberband):
                audio = self.wav(tmp, seconds=3.0, freq=200.0)
                out, _ = vs.style_voice(audio, None, 1.3, 3.0)
                self.assertAlmostEqual(dominant(out) / dominant(audio), vs.pitch_factor(3.0), delta=0.03)

    def test_voiced_applies_the_effect_after_synthesis(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = self.wav(tmp, seconds=2.0)
            with patch.object(vs, "synth", return_value=(audio, [("hi", 0.0, 2.0)])):
                out, words = vs.voiced("hi", Path(tmp) / "n", "kokoro", "v", "+0%", 1.25, 0.0)
            self.assertAlmostEqual(vs.duration(out), 2.0 / 1.25, delta=0.12)
            self.assertAlmostEqual(words[0][2], vs.duration(out), delta=0.01)


class CaptionAndSettingsTests(unittest.TestCase):
    WORDS = [(f"w{i}", i * 0.3, i * 0.3 + 0.25) for i in range(12)]

    def test_fast_voice_uses_shorter_caption_chunks_without_overlap(self):
        normal = vs.make_ass(self.WORDS, 1080, 1920, True, "Sans", speed=1.0)
        fast = vs.make_ass(self.WORDS, 1080, 1920, True, "Sans", speed=1.3)
        lines = lambda ass: [l for l in ass.splitlines() if l.startswith("Dialogue:")]
        self.assertGreater(len(lines(fast)), len(lines(normal)))
        for line in lines(fast):
            self.assertLessEqual(line.count("\\k"), 2)
        times = [(l.split(",")[1], l.split(",")[2]) for l in lines(fast)]
        for (s1, e1), (s2, e2) in zip(times, times[1:]):
            self.assertLessEqual(e1, s2)

    def test_options_validate_speed_and_pitch(self):
        ok = vs.narration_options({"speed": "1.3", "pitch": 2})
        self.assertEqual((ok["speed"], ok["pitch"]), (1.3, 2.0))
        for bad in ({"speed": 0.9}, {"speed": 2.5}, {"speed": "fast"}, {"pitch": 9}, {"pitch": -5}):
            with self.assertRaises(ValueError):
                vs.narration_options(bad)

    def test_defaults_change_nothing(self):
        self.assertEqual((vs.narration_options({})["speed"], vs.narration_options({})["pitch"]), (1.0, 0.0))

    def test_ui_has_controls_and_preset(self):
        page = (Path(webui.__file__).parent / "web/js/views/setup/voice.js").read_text(encoding="utf-8")
        for needle in ("id: 'tts_speed'", "id: 'tts_pitch'", "id: 'tts_tiktok'", "speed: parseFloat", "/api/narration/preview"):
            self.assertIn(needle, page)

    def test_settings_reports_speed_and_pitch(self):
        self.assertIn("speed", webui.settings()["narration"])
        self.assertIn("pitch", webui.settings()["narration"])


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "videos").mkdir()
        self.db = str(self.root / "s.db")
        db = se.open_db(self.db)
        for i in range(1, 7):
            db.execute("INSERT INTO stories (id, title, body) VALUES (?, 'Two words', ?)", (i, " ".join(["w"] * 198)))
        db.commit()
        db.close()

    def video(self, n, seconds, speed=None):
        meta = {"story_id": n, "duration": seconds + 0.6}
        if speed is not None:
            meta["voice_speed"] = speed
        (self.root / "videos" / f"{n:05d}.json").write_text(json.dumps(meta))

    def calibrate(self, speed):
        env = {"VIDEO_OUT": str(self.root / "videos"), "VIDEO_SPEED": str(speed)}
        with patch.dict(os.environ, env), patch.object(se, "DB_PATH", self.db):
            os.environ.pop("STORY_WPM", None)
            return se.calibrate_wpm()[0]

    def test_videos_at_different_voice_speeds_agree(self):
        for n in (1, 2, 3):
            self.video(n, 60.0)                       # 200 wpm at normal speed
        for n in (4, 5, 6):
            self.video(n, 60.0 / 1.3, speed=1.3)       # same voice, sped up 1.3x: 260 wpm measured
        self.assertEqual(self.calibrate(1.0), 200)     # at today's speed of 1.0, everything normalises to 200
        self.assertEqual(self.calibrate(1.3), 260)     # at 1.3 everything normalises to 260

    def test_story_length_target_follows_the_voice_speed(self):
        for n in range(1, 7):
            self.video(n, 60.0)
        self.assertEqual(self.calibrate(1.3), 260)     # faster voice: the same minutes need more words


if __name__ == "__main__":
    unittest.main()


class VoiceSpeedIsTheWholeSpeedUpTests(unittest.TestCase):
    """The voice speed must not multiply with the older speaking rate or with the fit-to-length step."""

    def test_rate_is_ignored_when_a_voice_speed_is_set(self):
        seen = []
        with patch.object(vs, "synth", side_effect=lambda t, b, backend, voice, rate: seen.append(rate) or (Path("a.wav"), None)), \
             patch.object(vs, "style_voice", side_effect=lambda a, w, s, p: (a, w)):
            vs.voiced("t", Path("n"), "kokoro", "v", "+10%", 1.3, 0.0)
            vs.voiced("t", Path("n"), "kokoro", "v", "+10%", 1.0, 0.0)
        self.assertEqual(seen, ["+0%", "+10%"])          # the rate still applies at normal voice speed

    def make_video(self, speed, raw_seconds, limit=180.0):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        styled, synth_rates, out = [], [], StringIO()
        con = se.open_db(str(root / "s.db"))
        con.execute("INSERT INTO stories (genre, title, body, status, scores) VALUES ('horror','Title','one two three','approved','{}')")
        con.commit()
        con.close()
        args = SimpleNamespace(format="vertical", tts="silent", voice=None, rate="+10%", max_seconds=limit, read_title=False,
                               whisper_model="tiny", device="cpu", card="off", card_name="S", title_secs=0.0, cuts="continuous",
                               clip_min=18.0, clip_max=40.0, max_wait=15.0, crop_x=0.5, music_volume=0.1, font="Sans",
                               speed=speed, pitch=2.0)

        def fake_style(raw, words, s, p):
            styled.append(s)
            return raw, words
        with patch.object(vs, "VIDEO_DIR", root / "v"), patch.object(se, "DB_PATH", root / "s.db"), \
             patch.object(vs, "synth", side_effect=lambda t, b, be, v, rate: synth_rates.append(rate) or (root / "a.wav", [])), \
             patch.object(vs, "style_voice", side_effect=fake_style), \
             patch.object(vs, "duration", side_effect=lambda p: raw_seconds / styled[-1]), \
             patch.object(vs, "plan_segments", return_value=[(Path("f.mp4"), 0.0, 10.6)]), \
             patch.object(vs, "render", side_effect=lambda *a, **k: Path(a[8]).write_bytes(b"v")), \
             patch.object(vs.metadata, "enrich", side_effect=lambda m, *a, **k: m.update(upload_title="T", hashtags=[]) or m), \
             patch("sys.stdout", out):
            vs.make_video(1, args, "cpu", [], [Path("f.mp4")], {}, [], random.Random(1))
        return styled, synth_rates, out.getvalue(), json.loads(next((root / "v").glob("*.json")).read_text())

    def test_the_set_speed_is_the_final_speed_and_rate_does_not_stack(self):
        styled, rates, _, meta = self.make_video(1.3, raw_seconds=170 * 1.3)      # 170 s at 1.3x: fits
        self.assertEqual((styled, rates), ([1.3], ["+0%"]))
        self.assertEqual(meta["voice_speed"], 1.3)

    def test_too_long_raises_the_voice_speed_from_the_same_audio_without_resynthesising(self):
        styled, rates, text, meta = self.make_video(1.3, raw_seconds=200 * 1.3)   # 200 s at 1.3x: over the limit
        self.assertEqual(len(rates), 1)                         # synthesised once
        self.assertEqual(len(styled), 2)
        self.assertGreater(styled[1], 1.3)
        self.assertLessEqual(260 / styled[1] + vs.TAIL_SECONDS, 180.0)
        self.assertEqual(meta["voice_speed"], styled[1])        # the speed actually used is what is recorded
        self.assertIn("raising the voice speed", text)

    def test_a_story_far_too_long_for_a_short_is_not_forced_faster(self):
        styled, _, text, meta = self.make_video(1.3, raw_seconds=400 * 1.3)
        self.assertEqual(styled, [1.3])                   # posts as a regular video; the voice speed stays as set
        self.assertIn("long-form", text)
        self.assertEqual(meta["voice_speed"], 1.3)


class FootageSpeedTests(unittest.TestCase):
    def test_footage_is_never_time_scaled(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return SimpleNamespace(returncode=0, stderr="")
        segs = [(Path("a.mp4"), 3.0, 20.0), (Path("b.mp4"), 1.0, 15.0)]
        with patch.object(vs.subprocess, "run", side_effect=fake_run):
            vs.render(segs, Path("voice.wav"), None, "subs.ass", 1080, 1920, 0.5, ["-c:v", "libx264"], Path("out.mp4"),
                      35.0, Path("."), 0.08)
        cmd = captured["cmd"]
        graph = cmd[cmd.index("-filter_complex") + 1]
        for forbidden in ("setpts", "minterpolate", "atempo", "framerate"):
            self.assertNotIn(forbidden, graph)
        for flag in ("-itsscale", "-r"):
            self.assertNotIn(flag, cmd)
        self.assertEqual(graph.count("fps=30"), 2)         # one constant frame-rate conversion per clip, nothing else
        for i in range(2):                                        # each clip is read at its real length from its real start
            at = cmd.index(str(segs[i][0]))
            self.assertEqual(cmd[at - 6: at - 1], ["-ss", f"{segs[i][1]:.3f}", "-t", f"{segs[i][2]:.3f}", "-an"])
