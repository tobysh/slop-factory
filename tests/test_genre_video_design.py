"""Per-genre video designs: overrides, render-time application and settings. Offline."""
import unittest
from types import SimpleNamespace

import video_stage as vs


class GenreLookTests(unittest.TestCase):
    def setUp(self):
        saved = dict(vs.GENRE_APPEARANCE)
        self.addCleanup(lambda: (vs.GENRE_APPEARANCE.clear(), vs.GENRE_APPEARANCE.update(saved)))
        vs.GENRE_APPEARANCE.clear()
        vs.GENRE_APPEARANCE["horror"] = {"card_background": "#000000", "card_text": "#FF0000", "card_name": "Night Shift"}

    def test_genre_overrides_sit_on_top_of_the_default(self):
        horror, other = vs.appearance_for("horror"), vs.appearance_for("aita")
        self.assertEqual(horror["card_background"], "#000000")
        self.assertEqual(horror["font"], vs.APPEARANCE["font"])
        self.assertEqual(other, vs.APPEARANCE)

    def test_look_is_applied_during_the_render_and_restored_after(self):
        before = dict(vs.APPEARANCE)
        args = SimpleNamespace(card=before["card"], card_name=before["card_name"], font=before["font"],
                               title_secs=before["title_secs"], read_title=before["read_title"])
        with vs.genre_look("horror", args):
            self.assertEqual(vs.APPEARANCE["card_text"], "#FF0000")
            self.assertEqual(args.card_name, "Night Shift")
        self.assertEqual(vs.APPEARANCE, before)
        self.assertEqual(args.card_name, before["card_name"])

    def test_a_command_line_value_beats_the_genre_design(self):
        args = SimpleNamespace(card="text", card_name="From the flag", font=vs.APPEARANCE["font"],
                               title_secs=vs.APPEARANCE["title_secs"], read_title=vs.APPEARANCE["read_title"])
        with vs.genre_look("horror", args):
            self.assertEqual(args.card_name, "From the flag")
            self.assertEqual(args.card, "text")

    def test_restored_even_if_the_render_fails(self):
        before = dict(vs.APPEARANCE)
        with self.assertRaises(RuntimeError):
            with vs.genre_look("horror", SimpleNamespace()):
                raise RuntimeError("ffmpeg failed")
        self.assertEqual(vs.APPEARANCE, before)


class GenreSettingsTests(unittest.TestCase):
    def setUp(self):
        import webui
        self.webui = webui
        saved = dict(vs.GENRE_APPEARANCE)
        self.addCleanup(lambda: (vs.GENRE_APPEARANCE.clear(), vs.GENRE_APPEARANCE.update(saved)))
        vs.GENRE_APPEARANCE.clear()

    def test_saving_stores_only_the_differences_and_an_empty_design_clears_it(self):
        look = dict(vs.APPEARANCE, card_background="#101010")
        self.webui.apply_settings({"video_genres": {"horror": look}})
        self.assertEqual(vs.GENRE_APPEARANCE, {"horror": {"card_background": "#101010"}})
        self.assertEqual(self.webui.settings()["video_genres"], {"horror": {"card_background": "#101010"}})
        self.webui.apply_settings({"video_genres": {"horror": dict(vs.APPEARANCE)}})
        self.assertEqual(vs.GENRE_APPEARANCE, {})

    def test_bad_genre_or_colour_is_refused(self):
        with self.assertRaises(ValueError):
            self.webui.apply_settings({"video_genres": {"nonsense": {}}})
        with self.assertRaises(ValueError):
            self.webui.apply_settings({"video_genres": {"horror": {"card_text": "red"}}})
        self.assertEqual(vs.GENRE_APPEARANCE, {})


if __name__ == "__main__":
    unittest.main()
