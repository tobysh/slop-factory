import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

import video_stage as vs


class VideoMetaJsonTests(unittest.TestCase):
    def test_numpy_scalars_are_written_as_plain_json(self):
        duration = np.float64(86.8)  # a duration measured from audio is a numpy float
        meta = {"shorts_eligible": duration <= 178, "duration": duration, "n": np.int64(3)}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "00001.json"
            vs.write_video_meta(path, meta)
            self.assertEqual(json.loads(path.read_text()), {"shorts_eligible": True, "duration": 86.8, "n": 3})

    def test_other_objects_still_fail_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(TypeError):
                vs.write_video_meta(Path(tmp) / "x.json", {"bad": object()})


if __name__ == "__main__":
    unittest.main()
