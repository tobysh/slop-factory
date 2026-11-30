"""The Review count and the 'needs your review' filter count only approved, unrated stories."""
import unittest

import webui
from test_webui_library import TempLibrary, add_story


class ReviewInboxTests(TempLibrary):
    def setUp(self):
        super().setUp()
        con = self.con()
        add_story(con, 1, "Rated", rating=8)
        add_story(con, 2, "Waiting for me")
        add_story(con, 3, "Machine rejected", status="rejected:scored_too_low")
        add_story(con, 4, "Machine rejected too", status="rejected:continuity")
        con.commit()
        con.close()

    def test_rejected_drafts_are_not_work_waiting_for_a_human(self):
        page = webui.query_stories({"show": "all"})
        self.assertEqual(page["counts"]["review"], 1)
        self.assertEqual(page["everything"], 4)

    def test_the_unrated_filter_lists_only_approved_unrated_stories(self):
        rows = webui.query_stories({"show": "unrated"})["rows"]
        self.assertEqual([r["id"] for r in rows], [2])

    def test_rejected_drafts_stay_findable(self):
        rows = webui.query_stories({"show": "rejected"})["rows"]
        self.assertEqual(sorted(r["id"] for r in rows), [3, 4])


if __name__ == "__main__":
    unittest.main()
