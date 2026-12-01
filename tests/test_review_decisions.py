"""Approve, Needs work, Reject and Undo on engine-approved stories, plus the one lifecycle status. Offline."""
import json
import unittest
from unittest.mock import patch

import publisher
import story_engine as se
import webui
from test_webui_library import TempLibrary, add_story


class DecisionTests(TempLibrary):
    def setUp(self):
        super().setUp()
        con = self.con()
        add_story(con, 1, "Waiting")
        add_story(con, 2, "Rated", rating=8)
        add_story(con, 3, "Rejected", status="rejected:continuity")
        con.commit()
        con.close()
        patcher = patch.object(se, "audit_event")
        patcher.start()
        self.addCleanup(patcher.stop)

    def row(self, sid):
        return next(r for r in webui.list_stories(include_rejected=True) if r["id"] == sid)

    def test_approve_removes_the_story_from_the_inbox_and_keeps_the_rating(self):
        webui.decide_story(1, "approve", rating=9)
        self.assertEqual(self.row(1)["human_rating"], 9)
        self.assertEqual(self.row(1)["lifecycle"], "approved")
        self.assertEqual(webui.query_stories({"show": "unrated"})["rows"], [])

    def test_reject_and_needs_work_move_the_story_to_the_library_with_the_note(self):
        webui.decide_story(1, "needs_work", note="Ending drags")
        self.assertEqual(self.row(1)["status"], "rejected:needs_work")
        self.assertEqual(webui.get_story(1)["human_review"]["note"], "Ending drags")
        webui.decide_story(2, "reject")
        self.assertEqual(self.row(2)["lifecycle"], "rejected")
        self.assertEqual(webui.query_stories({"show": "unrated"})["counts"]["review"], 0)

    def test_rejection_reasons_are_saved_trimmed_and_limited(self):
        webui.decide_story(1, "reject", note="", reasons=["Weak hook", "weak hook", "  Slow   middle ", ""] + [f"r{i}" for i in range(12)])
        saved = webui.get_story(1)["human_review"]["reasons"]
        self.assertEqual(saved[:3], ["Weak hook", "weak hook", "Slow middle"])
        self.assertEqual(len(saved), webui.REASON_MAX)
        with self.assertRaises(ValueError):
            webui.decide_story(2, "reject", reasons="weak hook")

    def test_undo_restores_status_rating_and_inbox_membership(self):
        webui.decide_story(2, "reject", rating=3)
        webui.decide_story(2, "undo")
        row = self.row(2)
        self.assertEqual((row["status"], row["human_rating"], row["decision"]), ("approved", 8, None))
        webui.decide_story(1, "approve")
        webui.decide_story(1, "undo")
        self.assertEqual(self.row(1)["lifecycle"], "needs_review")

    def test_bad_requests_are_refused_with_a_reason(self):
        for args in ((3, "approve"), (1, "bogus"), (1, "undo"), (99, "approve"), (1, "approve", "", 11)):
            with self.assertRaises(ValueError, msg=args):
                webui.decide_story(*args)
        webui.decide_story(1, "approve")
        with self.assertRaises(ValueError):
            webui.decide_story(1, "reject")

    def test_rescuing_a_rejected_story_returns_it_to_the_inbox(self):
        webui.decide_story(1, "reject")
        with patch.object(se, "OUT_DIR", self.root / "out"):
            webui.override_rejection(1)
        self.assertEqual(self.row(1)["lifecycle"], "needs_review")

    def test_rejecting_a_story_skips_its_upload_and_undo_restores_it(self):
        con = publisher.open_db(self.db)
        con.execute("INSERT INTO uploads (story_id, platform, status) VALUES (1, ?, 'approved')", (publisher.PLATFORM,))
        con.commit()
        con.close()
        webui.decide_story(1, "reject")
        self.assertEqual(webui.upload_states()[1], "skipped")
        webui.decide_story(1, "undo")
        self.assertEqual(webui.upload_states()[1], "approved")


class LifecycleTests(unittest.TestCase):
    def test_one_vocabulary_from_story_video_and_upload_state(self):
        base = {"status": "approved", "human_rating": 7, "has_video": False}
        cases = [({"status": "rejected:length"}, None, "rejected"), ({"human_rating": None}, None, "needs_review"),
                 ({}, None, "approved"), ({"has_video": True}, None, "ready"), ({"has_video": True}, "review", "ready"),
                 ({"has_video": True}, "approved", "queued"), ({"has_video": True}, "uploaded", "uploaded"),
                 ({"has_video": True}, "failed", "failed")]
        for change, upload, expected in cases:
            self.assertEqual(webui.lifecycle({**base, **change}, upload), expected, (change, upload))


if __name__ == "__main__":
    unittest.main()
