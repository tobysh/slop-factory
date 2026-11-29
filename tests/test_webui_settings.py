import unittest
from unittest.mock import patch

import story_engine as se
import webui


class SettingsLockedDuringJobTests(unittest.TestCase):
    def setUp(self):
        self._job_state = dict(webui.JOB)

    def tearDown(self):
        with webui.JOB_LOCK:
            webui.JOB.clear()
            webui.JOB.update(self._job_state)

    def test_ensure_idle_passes_when_no_job_running(self):
        with webui.JOB_LOCK:
            webui.JOB["running"] = False
        webui.ensure_idle()

    def test_ensure_idle_rejects_settings_while_job_running(self):
        with webui.JOB_LOCK:
            webui.JOB["running"] = True
        with patch.object(se, "BACKEND", "api"):
            with self.assertRaises(ValueError) as ctx:
                webui.ensure_idle()
            self.assertIn("job is running", str(ctx.exception))
            self.assertEqual(se.BACKEND, "api")


if __name__ == "__main__":
    unittest.main()
