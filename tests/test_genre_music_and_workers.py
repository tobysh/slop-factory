"""Genre music folders, and how many stories run at once on each backend. Offline."""
import tempfile
import unittest
from pathlib import Path

import story_engine as se
import video_stage as vs


class GenreMusicTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "horror").mkdir()
        (self.root / "aita").mkdir()
        (self.root / "horror" / "drone.mp3").write_bytes(b"x")
        (self.root / "horror" / "notes.txt").write_text("not audio")
        (self.root / "shared.mp3").write_bytes(b"x")
        self.general = vs.list_files(self.root, vs.AUDIO_EXT)

    def test_a_genre_folder_with_tracks_replaces_the_shared_ones(self):
        self.assertEqual([p.name for p in vs.music_for("horror", self.general, self.root)], ["drone.mp3"])

    def test_empty_or_missing_genre_folders_fall_back_to_shared_tracks(self):
        for genre in ("aita", "revenge", "", None, "../etc", "Horror/.."):
            self.assertEqual(vs.music_for(genre, self.general, self.root), self.general, genre)


class WorkerTests(unittest.TestCase):
    def test_claude_code_routes_overlap_a_few_stories_and_local_does_not(self):
        self.assertEqual(se.effective_workers("local", 4), 1)
        self.assertEqual(se.effective_workers("cli", 5), 2)
        self.assertEqual(se.effective_workers("hybrid", 5), 2)
        self.assertEqual(se.effective_workers("hybrid", 1), 1)
        self.assertEqual(se.effective_workers("api", 5), 5)
        self.assertEqual(se.effective_workers("api", 0), 1)


if __name__ == "__main__":
    unittest.main()
