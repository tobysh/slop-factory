"""The new front end under web/: safe static serving, colour contrast, and no hidden dependencies. Offline."""
import importlib.util
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import webui

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
spec = importlib.util.spec_from_file_location("check_contrast", ROOT / "scripts" / "check_contrast.py")
contrast = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contrast)


class StaticFileTests(unittest.TestCase):
    def test_serves_the_shell_and_its_assets(self):
        for rel in ("", "index.html", "tokens.css", "js/app.js", "js/views/make.js", "fonts/instrument-sans-latin-wght-normal.woff2"):
            self.assertIsNotNone(webui.static_file(rel), rel)

    def test_refuses_anything_outside_web(self):
        for rel in ("../webui.py", "%2e%2e/webui.py", "js/../../webui.py", "..\\webui.py", "js/%2e%2e/%2e%2e/config.json",
                    "/etc/passwd", "js/", "js", "nope.js", "js/app.js\0.txt", ".hidden", "js/.x"):
            self.assertIsNone(webui.static_file(rel), rel)

    def test_symlinks_and_unknown_types_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "web"
            (root / "sub").mkdir(parents=True)
            (root / "ok.css").write_text("a{}")
            (root / "secret.py").write_text("x")
            outside = Path(tmp) / "outside.css"
            outside.write_text("secret")
            (root / "link.css").symlink_to(outside)
            (root / "dirlink").symlink_to(Path(tmp))
            self.assertIsNotNone(webui.static_file("ok.css", root))
            for rel in ("link.css", "dirlink/outside.css", "secret.py", "sub"):
                self.assertIsNone(webui.static_file(rel, root), rel)

    def get(self, path, host_ok=True):
        handler = webui.Handler.__new__(webui.Handler)
        handler.path = path
        handler.headers = {"Host": "127.0.0.1:8000"}
        handler.wfile = io.BytesIO()
        handler.send_response, handler.send_header, handler.end_headers = MagicMock(), MagicMock(), MagicMock()
        with patch.object(handler, "_host_ok", return_value=host_ok):
            handler.do_GET()
        return handler

    def test_route_serves_files_with_a_type_and_refuses_the_rest(self):
        ok = self.get("/app/js/app.js")
        ok.send_response.assert_called_with(200)
        self.assertIn(("Content-Type", "text/javascript; charset=utf-8"), [c.args for c in ok.send_header.call_args_list])
        self.assertIn(("X-Content-Type-Options", "nosniff"), [c.args for c in ok.send_header.call_args_list])
        self.assertIn(b"import", ok.wfile.getvalue())
        self.get("/app/../webui.py").send_response.assert_called_with(404)
        self.get("/app/%2e%2e/webui.py").send_response.assert_called_with(404)
        self.get("/app/js/app.js", host_ok=False).send_response.assert_called_with(403)

    def test_the_root_opens_the_new_app_and_the_old_page_is_gone(self):
        root = self.get("/")
        root.send_response.assert_called_with(301)
        self.assertIn(("Location", "/app/"), [c.args for c in root.send_header.call_args_list])
        self.get("/legacy").send_response.assert_called_with(404)
        self.assertFalse(hasattr(webui, "PAGE"))
        self.get("/app/").send_response.assert_called_with(200)


class RunStateTests(unittest.TestCase):
    def test_run_state_has_what_the_indicator_needs(self):
        state = webui.run_state()
        self.assertEqual(set(state), {"job", "queue", "counts"})
        self.assertIn("running", state["job"])


class ContrastTests(unittest.TestCase):
    def test_every_token_pair_passes_in_both_themes(self):
        self.assertEqual(contrast.check(), [])

    def test_a_bad_palette_is_caught(self):
        css = (WEB / "tokens.css").read_text().replace("--edge:#7a8397", "--edge:#2c3137", 1)
        problems = contrast.check(css)
        self.assertTrue(any("--edge" in p and "dark" in p for p in problems), problems)

    def test_ratio_matches_known_values(self):
        self.assertAlmostEqual(contrast.ratio("#000000", "#ffffff"), 21.0, places=1)
        self.assertAlmostEqual(contrast.ratio("#767676", "#ffffff"), 4.54, places=1)  # the classic AA grey


class ShellIntegrityTests(unittest.TestCase):
    def texts(self, pattern):
        return {p: p.read_text(encoding="utf-8") for p in WEB.rglob(pattern)}

    def test_everything_the_shell_references_exists(self):
        html = (WEB / "index.html").read_text()
        for ref in re.findall(r'(?:href|src)="([^"#]+)"', html):
            if ref.startswith("/"):
                continue  # a link to the current page
            self.assertTrue((WEB / ref).is_file(), ref)
        for path, text in self.texts("*.css").items():
            for ref in re.findall(r'url\("([^"]+)"\)', text):
                self.assertTrue((path.parent / ref).is_file(), ref)
        for path, text in self.texts("*.js").items():
            for ref in re.findall(r"from '(\./[^']+|\.\./[^']+)'", text):
                self.assertTrue((path.parent / ref).is_file(), f"{path.name}: {ref}")

    def test_nothing_is_fetched_from_the_internet(self):
        for path, text in {**self.texts("*.html"), **self.texts("*.css"), **self.texts("*.js")}.items():
            for url in re.findall(r"https?://[^\s\"')]+", text):
                if url.startswith("https://www.youtube.com/watch?v="):
                    continue  # the "Open on YouTube" link: followed only when clicked, never loaded by the page
                self.assertEqual(url, "http://www.w3.org/2000/svg", f"{path.name}: {url}")

    def test_data_is_never_turned_into_markup(self):
        for path, text in self.texts("*.js").items():
            for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
                self.assertNotIn(banned, text, f"{path.name} uses {banned}")

    def test_every_api_path_the_front_end_calls_exists_in_the_server(self):
        server = (ROOT / "webui.py").read_text(encoding="utf-8")
        for path, text in self.texts("*.js").items():
            for route in set(re.findall(r"/api/[a-z./-]+[a-z]", text)):
                self.assertIn(f'"{route}"', server, f"{path.name} calls {route}, which webui.py does not serve")

    def test_the_page_has_the_basics_screen_readers_need(self):
        html = (WEB / "index.html").read_text()
        self.assertIn('<html lang="en">', html)
        self.assertIn('class="skip-link" href="#main"', html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('id="announce"', html)
        self.assertIn("<dialog", html)
        self.assertIn("width=device-width", html)

    def test_font_licences_are_bundled_with_the_fonts(self):
        for name in ("OFL-InstrumentSans.txt", "OFL-SourceSerif4.txt"):
            self.assertIn("SIL Open Font License", (WEB / "fonts" / name).read_text())
        for font in (WEB / "fonts").glob("*.woff2"):
            self.assertEqual(font.read_bytes()[:4], b"wOF2")


if __name__ == "__main__":
    unittest.main()
