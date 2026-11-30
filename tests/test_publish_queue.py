"""Publish queue listing: model_mean per item. Offline, temp database only."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publisher
import webui


class ListUploadsTests(unittest.TestCase):
    def test_items_carry_model_mean(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = publisher.open_db(str(Path(tmp) / "s.db"))
            ins = "INSERT INTO stories (id, genre, title, body, status, scores) VALUES (?,?,?,?,?,?)"
            con.execute(ins, (1, "horror", "A", "x", "approved", json.dumps({"hook": 8, "plot": 6})))
            con.execute(ins, (2, "drama", "B", "x", "approved", None))
            con.execute(ins, (3, "drama", "C", "x", "approved", "{bad"))
            for sid in (1, 2, 3):
                con.execute("INSERT INTO uploads (story_id, platform, status) VALUES (?,?, 'review')",
                            (sid, publisher.PLATFORM))
            con.commit()
            con.close()
            path, real_open = str(Path(tmp) / "s.db"), publisher.open_db
            with patch.object(publisher, "open_db", side_effect=lambda: real_open(path)), \
                    patch.object(publisher, "sync_queue", return_value=[]), \
                    patch.object(webui.vs, "VIDEO_DIR", Path(tmp)):
                items = {i["id"]: i for i in webui.list_uploads()["items"]}
        self.assertEqual(items[1]["model_mean"], 7.0)
        self.assertEqual(items[1]["genre"], "horror")
        self.assertIsNone(items[2]["model_mean"])
        self.assertIsNone(items[3]["model_mean"])


if __name__ == "__main__":
    unittest.main()
