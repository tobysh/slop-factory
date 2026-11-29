"""Admin endpoints refuse to delete during a job and require the confirmation word. Offline."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import admin
import webui


class AdminGuardTests(unittest.TestCase):
    def test_not_allowed_while_a_job_runs(self):
        old = webui.JOB["running"]
        self.addCleanup(webui.JOB.__setitem__, "running", old)
        webui.JOB["running"] = True
        with self.assertRaisesRegex(ValueError, "while a job is running"):
            webui.ensure_not_running("Deleting data")
        webui.JOB["running"] = False
        webui.ensure_not_running("Deleting data")

    def test_page_has_admin_tab_and_confirmation_wiring(self):
        self.assertIn("'admin'", webui.PAGE)
        self.assertIn('id="tab-admin"', webui.PAGE)
        self.assertIn("/api/admin/wipe", webui.PAGE)
        self.assertIn("/api/admin/inventory", webui.PAGE)

    def test_wipe_requires_confirmation_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            loc = admin.Locations(db_path=Path(tmp) / "s.db", video_dir=Path(tmp) / "v", out_dir=Path(tmp) / "o",
                                  backup_dir=Path(tmp) / "b")
            with self.assertRaises(ValueError):
                admin.wipe(["videos"], loc, "nope")


if __name__ == "__main__":
    unittest.main()
