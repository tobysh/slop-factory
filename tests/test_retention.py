"""Rejected-draft retention: only old rejected drafts go, after a backup, and never by accident. Offline."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import admin
import app_config
import story_engine as se
import webui

DAY = 86400


def add(con, sid, status, age_days, now):
    con.execute("INSERT INTO stories (id, created, genre, title, body, status, scores) VALUES (?,?,?,?,?,?,?)",
                (sid, None if age_days is None else now - age_days * DAY, "horror", f"Story {sid}", "w w w", status, "{}"))


class RetentionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.loc = admin.Locations(db_path=root / "s.db", video_dir=root / "videos", out_dir=root / "out",
                                   backup_dir=root / "backups")
        self.now = time.time()
        con = se.open_db(str(self.loc.db))
        add(con, 1, "approved", 400, self.now)               # old but approved: never removed
        add(con, 2, "rejected:scored_too_low", 40, self.now)
        add(con, 3, "rejected:continuity", 10, self.now)
        add(con, 4, "rejected:weak_hook", None, self.now)    # unknown age: kept
        add(con, 5, "rejected:length", 31, self.now)
        con.commit()
        con.close()

    def ids(self):
        con = se.open_db(str(self.loc.db))
        try:
            return [r[0] for r in con.execute("SELECT id FROM stories ORDER BY id")]
        finally:
            con.close()

    def test_forever_removes_nothing_and_makes_no_backup(self):
        self.assertEqual(admin.prune_rejected(0, self.loc, now=self.now), {"eligible": 0, "removed": 0, "backup": None})
        self.assertEqual(self.ids(), [1, 2, 3, 4, 5])
        self.assertFalse(self.loc.backups.exists())

    def test_only_old_rejected_drafts_are_removed_after_a_backup(self):
        result = admin.prune_rejected(30, self.loc, now=self.now, log=lambda *_: None)
        self.assertEqual((result["eligible"], result["removed"]), (2, 2))
        self.assertEqual(self.ids(), [1, 3, 4])
        self.assertTrue(Path(result["backup"]).is_file())

    def test_dry_run_counts_without_deleting(self):
        result = admin.prune_rejected(30, self.loc, now=self.now, dry_run=True)
        self.assertEqual((result["eligible"], result["removed"], result["backup"]), (2, 0, None))
        self.assertEqual(self.ids(), [1, 2, 3, 4, 5])

    def test_nothing_eligible_makes_no_backup(self):
        admin.prune_rejected(365, self.loc, now=self.now)
        self.assertFalse(self.loc.backups.exists())

    def test_bad_values_are_refused(self):
        for bad in (-1, 1.5, "30", True, None):
            with self.assertRaises(ValueError):
                admin.prune_rejected(bad, self.loc)


class SettingTests(unittest.TestCase):
    def setUp(self):
        saved = se.REJECT_RETENTION_DAYS
        self.addCleanup(lambda: setattr(se, "REJECT_RETENTION_DAYS", saved))

    def test_default_is_forever(self):
        # The built-in default, not the live value: config.json (the user's own settings) may set a number of days,
        # so load the engine with no config and no environment override.
        import importlib
        import os
        env = {k: v for k, v in os.environ.items() if k != "STORY_REJECT_RETENTION_DAYS"}
        try:
            with patch.dict(os.environ, env, clear=True), patch.object(app_config, "DEFAULTS", {}):
                importlib.reload(se)
                self.assertEqual(se.REJECT_RETENTION_DAYS, 0)
        finally:
            importlib.reload(se)

    def test_setting_round_trips_and_is_validated(self):
        webui.apply_settings({"reject_retention_days": 30})
        self.assertEqual(webui.settings()["reject_retention_days"], 30)
        for bad in (-1, 4000, "30", 2.5, True):
            with self.assertRaises(ValueError):
                webui.apply_settings({"reject_retention_days": bad})
        self.assertEqual(se.REJECT_RETENTION_DAYS, 30)

    def test_auto_prune_does_nothing_when_forever_and_swallows_errors_otherwise(self):
        se.REJECT_RETENTION_DAYS = 0
        with patch.object(admin, "prune_rejected") as prune:
            webui.auto_prune()
        prune.assert_not_called()
        se.REJECT_RETENTION_DAYS = 14
        with patch.object(admin, "prune_rejected", side_effect=OSError("disk full")), patch.object(se, "audit_event") as audit:
            webui.auto_prune()
        audit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
