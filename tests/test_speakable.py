import unittest

import video_stage as vs


class SpeakableTests(unittest.TestCase):
    def test_aita_is_read_as_a_question(self):
        self.assertEqual(vs.spoken_title("AITA for banning my sister?"), "Am I wrong for banning my sister?")
        self.assertEqual(vs.spoken_title("AITAH for explaining this to my son?"), "Am I wrong for explaining this to my son?")
        self.assertEqual(vs.spoken_title("Am I The Asshole For Firing Her?"), "Am I wrong For Firing Her?")
        self.assertEqual(vs.speakable("WIBTA if I left?"), "Would I be wrong if I left?")

    def test_other_text_is_untouched(self):
        self.assertEqual(vs.speakable("The taita arrived."), "The taita arrived.")


if __name__ == "__main__":
    unittest.main()
