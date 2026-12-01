"""Queue reordering and grouping rejected attempts by premise. Offline."""
import unittest
from unittest.mock import patch

import webui
from test_webui_library import TempLibrary


class QueueMoveTests(unittest.TestCase):
    def test_jobs_move_one_place_and_stop_at_the_ends(self):
        with patch.object(webui, "QUEUE", [{"id": 1}, {"id": 2}, {"id": 3}]):
            self.assertTrue(webui.move_queued(3, "up"))
            self.assertEqual([s["id"] for s in webui.QUEUE], [1, 3, 2])
            self.assertFalse(webui.move_queued(1, "up"))
            self.assertFalse(webui.move_queued(2, "down"))
            self.assertFalse(webui.move_queued(99, "down"))
            with self.assertRaises(ValueError):
                webui.move_queued(1, "sideways")


class PremiseGroupTests(TempLibrary):
    def test_attempts_at_one_premise_collapse_to_the_newest_with_a_count(self):
        con = self.con()
        for sid, premise in ((1, "A  spine grows"), (2, "a spine grows"), (3, "Other"), (4, "A spine grows")):
            con.execute("INSERT INTO stories (id, created, genre, title, body, status, scores, premise) VALUES (?,?,?,?,?,?,?,?)",
                        (sid, 0, "horror", f"T{sid}", "w", "rejected:length", "{}", premise))
        con.commit()
        con.close()
        page = webui.query_stories({"show": "rejected", "group": "premise"})
        self.assertEqual([(r["id"], r["attempts"]) for r in page["rows"]], [(4, 3), (3, 1)])
        self.assertEqual(page["rows"][0]["attempt_ids"], [4, 2, 1])
        self.assertEqual(webui.query_stories({"show": "rejected"})["total"], 4)


class LifecycleFilterTests(TempLibrary):
    def test_tabs_filter_by_lifecycle_and_report_counts(self):
        con = self.con()
        for sid, status, rating in ((1, "approved", None), (2, "approved", 7), (3, "rejected:length", None)):
            con.execute("INSERT INTO stories (id, created, genre, title, body, status, scores, human_rating) VALUES (?,?,?,?,?,?,?,?)",
                        (sid, 0, "horror", f"T{sid}", "w", status, "{}", rating))
        con.commit()
        con.close()
        page = webui.query_stories({"show": "all", "lifecycle": "needs_review,approved"})
        self.assertEqual(sorted(r["id"] for r in page["rows"]), [1, 2])
        self.assertEqual(page["lifecycles"], {"needs_review": 1, "approved": 1, "rejected": 1})
        self.assertEqual([r["id"] for r in webui.query_stories({"show": "all", "lifecycle": "rejected"})["rows"]], [3])


if __name__ == "__main__":
    unittest.main()
