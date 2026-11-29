"""Whisper must receive audio decoded by ffmpeg, not by faster-whisper's PyAV path. Offline (needs ffmpeg)."""
import shutil
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
import video_stage as vs


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class CaptionTimingTests(unittest.TestCase):
    def make_wav(self, directory, seconds=1.0, rate=24000):
        path = Path(directory) / "a.wav"
        with wave.open(str(path), "wb") as w:
            w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            t = np.arange(int(rate * seconds)) / rate
            w.writeframes((np.sin(2 * np.pi * 440 * t) * 8000).astype("<i2").tobytes())
        return path

    def test_load_audio_16k_returns_mono_float_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            samples = vs.load_audio_16k(self.make_wav(tmp, seconds=1.0))
        self.assertEqual(samples.dtype, np.float32)
        self.assertAlmostEqual(len(samples) / 16000, 1.0, delta=0.05)
        self.assertGreater(float(np.abs(samples).max()), 0.1)

    def test_load_audio_16k_reports_bad_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.wav"
            bad.write_bytes(b"not audio")
            with self.assertRaises(RuntimeError):
                vs.load_audio_16k(bad)

    def test_whisper_receives_decoded_array_not_a_path(self):
        word = types.SimpleNamespace(word=" hi", start=0.1, end=0.3)
        seen = {}

        class FakeModel:
            def __init__(self, *args, **kwargs):
                pass

            def transcribe(self, audio, **kwargs):
                seen["audio"] = audio
                return [types.SimpleNamespace(words=[word])], None

        fake = types.ModuleType("faster_whisper")
        fake.WhisperModel = FakeModel
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"faster_whisper": fake}), \
             patch.dict(vs._WHISPER, clear=True), patch.object(vs, "_WHISPER_FAILED", set()):
            words = vs.whisper_words(self.make_wav(tmp), "tiny.en", "cpu")
        self.assertIsInstance(seen["audio"], np.ndarray)
        self.assertEqual(words, [("hi", 0.1, 0.3)])


if __name__ == "__main__":
    unittest.main()
