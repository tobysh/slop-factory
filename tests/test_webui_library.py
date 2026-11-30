"""Web UI at library scale: one folder scan, paging, incremental polling, the job queue and the Publish tab."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import naming
import publisher
import story_engine as se
import webui


def add_story(con, sid, title, genre="horror", words=3, scores=None, rating=None, status="approved"):
    con.execute("INSERT INTO stories (id, created, genre, title, body, status, scores, human_rating) VALUES (?,?,?,?,?,?,?,?)",
                (sid, 0, genre, title, " ".join(["w"] * words), status, json.dumps(scores or {}), rating))


class TempLibrary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.videos = self.root / "videos"
        self.videos.mkdir()
        self.db = str(self.root / "s.db")
        for target, name, value in ((webui.vs, "VIDEO_DIR", self.videos), (se, "DB_PATH", self.db),
                                    (webui, "LOG_DIR", self.root / "logs")):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        webui.WORDS.clear()

    def con(self):
        return se.open_db(self.db)


class NamingIndexTests(TempLibrary):
    def test_one_scan_finds_newest_file_per_story_and_skips_parts_and_symlinks(self):
        old, new = self.videos / "00001.mp4", self.videos / "00001-horror-x.mp4"
        old.write_bytes(b"a")
        new.write_bytes(b"b")
        os.utime(old, (1, 1))
        (self.videos / "00002-horror-y.part.mp4").write_bytes(b"c")
        (self.videos / "00003-horror-z.json").write_text("{}")
        (self.videos / "00004-horror-link.mp4").symlink_to(new)
        self.assertEqual(naming.index(self.videos, ".mp4"), {1: new})
        self.assertEqual(naming.index(self.root / "missing", ".mp4"), {})


class LibraryTests(TempLibrary):
    def make_library(self):
        con = self.con()
        add_story(con, 1, "Alpha", words=10, scores={"a": 6, "b": 8}, rating=7)
        add_story(con, 2, "bravo", genre="aita", words=20, scores={"a": 9})
        add_story(con, 3, "Charlie", words=30)
        add_story(con, 4, "Rejected", status="rejected:length")
        con.commit()
        con.close()
        (self.videos / "00002-aita-bravo.mp4").write_bytes(b"v")

    def test_list_stories_scans_the_video_folder_once(self):
        self.make_library()
        with patch.object(webui.naming, "find", side_effect=AssertionError("per-story scan")):
            rows = webui.list_stories()
        self.assertEqual([r["id"] for r in rows], [3, 2, 1])
        self.assertEqual({r["id"]: r["has_video"] for r in rows}, {1: False, 2: True, 3: False})
        self.assertEqual({r["id"]: r["words"] for r in rows}, {1: 10, 2: 20, 3: 30})
        self.assertEqual(rows[2]["model_mean"], 7.0)

    def test_word_counts_are_cached_until_the_body_changes(self):
        self.make_library()
        webui.list_stories()
        con = self.con()
        con.execute("UPDATE stories SET body='one two' WHERE id=1")
        con.commit()
        con.close()
        self.assertEqual({r["id"]: r["words"] for r in webui.list_stories()}[1], 2)

    def test_query_filters_sorts_and_pages(self):
        self.make_library()
        q = webui.query_stories
        self.assertEqual([r["id"] for r in q({"q": "RAV"})["rows"]], [2])
        self.assertEqual([r["id"] for r in q({"q": "#3"})["rows"]], [3])
        self.assertEqual([r["id"] for r in q({"genre": "horror"})["rows"]], [3, 1])
        self.assertEqual([r["id"] for r in q({"video": "yes"})["rows"]], [2])
        self.assertEqual([r["title"] for r in q({"sort": "title", "dir": "asc"})["rows"]], ["Alpha", "bravo", "Charlie"])
        # stories without a score go last in both directions
        self.assertEqual([r["id"] for r in q({"sort": "model_mean", "dir": "asc"})["rows"]], [1, 2, 3])
        self.assertEqual([r["id"] for r in q({"sort": "model_mean"})["rows"]], [2, 1, 3])
        page = q({"per": "10", "page": "9"})
        self.assertEqual((page["page"], page["pages"], page["total"], page["everything"]), (1, 1, 3, 3))
        self.assertEqual(q({"sort": "body; DROP"})["sort"], "id")

    def test_paging_splits_a_large_library(self):
        con = self.con()
        for sid in range(1, 121):
            add_story(con, sid, f"Story {sid}")
        con.commit()
        con.close()
        page = webui.query_stories({"page": "3"})
        self.assertEqual((page["pages"], len(page["rows"]), page["rows"][0]["id"]), (3, 20, 20))


class IncrementalLogTests(unittest.TestCase):
    def test_snapshot_sends_only_new_events_and_lines(self):
        log = webui.LogBuf()
        log.write("[ok] one\nplain\n")
        first = log.snapshot()
        self.assertTrue(first["full"])
        self.assertEqual(len(first["events"]), 2)
        log.write("[warn] three\n")
        later = log.snapshot(first["generation"], first["events"][-1]["id"], first["line_total"])
        self.assertFalse(later["full"])
        self.assertEqual([e["title"] for e in later["events"]], ["three"])
        self.assertEqual(later["lines"], ["[warn] three"])
        log.reset()
        fresh = log.snapshot(first["generation"], 99, 99)
        self.assertTrue(fresh["full"])
        self.assertEqual((fresh["events"], fresh["lines"]), ([], []))

    def test_status_endpoint_is_incremental(self):
        log = webui.LogBuf()
        log.write("[ok] one\n")
        handler = webui.Handler.__new__(webui.Handler)
        handler.path = f"/api/status?gen={log.generation}&after=1&lines=1"
        with patch.object(webui, "LOG", log), patch.object(handler, "_host_ok", return_value=True), \
                patch.object(webui, "settings", return_value={}), patch.object(handler, "_json") as send:
            handler.do_GET()
        body = send.call_args.args[0]
        self.assertEqual((body["activity"]["events"], body["log"], body["queue"]), ([], [], []))

    def test_settings_probes_are_cached(self):
        with patch.dict(webui.PROBES, at=None, value=None), \
                patch.object(webui.shutil, "which", return_value="/bin/x") as which:
            webui.settings()
            webui.settings()
        self.assertEqual(which.call_count, 2)  # claude and ffmpeg, once each


class JobQueueTests(TempLibrary):
    def setUp(self):
        super().setUp()
        saved = dict(webui.JOB)
        self.addCleanup(lambda: (webui.JOB.clear(), webui.JOB.update(saved), webui.QUEUE.clear(), se.STOP.clear()))
        webui.QUEUE.clear()
        webui.JOB["running"] = True

    def test_jobs_queue_behind_a_running_job_and_renders_are_not_duplicated(self):
        self.assertEqual(webui.start_job("horror", 2, 300, 1), 1)
        self.assertEqual(webui.start_job("", 0, 0, 1, render=True), 2)
        self.assertEqual(webui.start_job("", 0, 0, 1, render=True), 2)
        self.assertEqual(webui.start_job("", 0, 0, 1, render=True, fmt="horizontal"), 3)
        self.assertEqual([j["label"] for j in webui.queue_view()],
                         ["2 horror stories", "Render missing videos (vertical)", "Render missing videos (horizontal)"])
        self.assertTrue(webui.remove_queued(webui.queue_view()[0]["id"]))
        self.assertEqual(len(webui.queue_view()), 2)
        webui.stop_all()
        self.assertEqual(webui.queue_view(), [])
        self.assertTrue(se.STOP.is_set())

    def test_full_queue_is_refused_with_a_clear_message(self):
        for _ in range(webui.QUEUE_MAX):
            webui.start_job("horror", 1, 300, 1)
        with self.assertRaises(ValueError) as ctx:
            webui.start_job("horror", 1, 300, 1)
        self.assertIn("queue is full", str(ctx.exception))

    def test_finished_job_starts_the_next_one_and_closes_its_log(self):
        webui.QUEUE.append({"id": 99, "kind": "render", "label": "next", "fmt": "vertical"})
        handle = (self.root / "job.log").open("w")
        webui.LOG.reset(handle)
        with patch.object(webui, "run_publish"), patch.object(webui, "_launch") as launch:
            webui.job_main({"kind": "publish", "id": 1, "label": "Upload"})
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0]["id"], 99)
        self.assertFalse(webui.JOB["running"])
        self.assertTrue(handle.closed)
        self.assertIn("--- Upload ---", (self.root / "job.log").read_text())

    def test_each_job_gets_a_log_file_and_old_ones_are_pruned(self):
        logs = self.root / "logs"
        logs.mkdir()
        for i in range(webui.LOG_KEEP + 3):
            (logs / f"job-20250101-0000{i:02d}-{i}-batch.log").write_text("old")
        (logs / "notes.txt").write_text("keep")
        handle = webui._open_log({"id": 7, "kind": "render"})
        handle.write("hello\n")
        handle.close()
        names = [entry["name"] for entry in webui.list_logs()]
        self.assertEqual(len(names), webui.LOG_KEEP)
        self.assertTrue(names[0].endswith("-7-render.log"))
        self.assertTrue((logs / "notes.txt").exists())
        self.assertEqual(webui.safe_log_path(names[0]).read_text(), "hello\n")
        for bad in ("../stories.db", "notes.txt", ""):
            with self.assertRaises(ValueError):
                webui.safe_log_path(bad)

    def test_story_delete_is_refused_while_a_job_runs(self):
        handler = webui.Handler.__new__(webui.Handler)
        handler.path = "/api/story/delete"
        handler.headers = {"Content-Type": "application/json", "Content-Length": "8"}
        handler.rfile = __import__("io").BytesIO(b'{"id":1}')
        with patch.object(handler, "_host_ok", return_value=True), patch.object(webui, "delete_story") as delete, \
                patch.object(handler, "_json") as send:
            handler.do_POST()
        delete.assert_not_called()
        self.assertIn("while a job is running", send.call_args.args[0]["error"])


class PublishTabTests(TempLibrary):
    CFG = {"require_review": True, "max_per_day": 3, "youtube": {"privacy": "private", "category": "24"}}

    def setUp(self):
        super().setUp()
        patcher = patch.object(publisher, "settings", return_value=self.CFG)
        patcher.start()
        self.addCleanup(patcher.stop)
        con = publisher.open_db(self.db)
        for sid in (1, 2, 3):
            add_story(con, sid, f"Story {sid}")
            con.execute("INSERT INTO videos VALUES (?, 'x', 'vertical', 0)", (sid,))
            (self.videos / f"{sid:05d}-horror-story-{sid}.mp4").write_bytes(b"v")
            (self.videos / f"{sid:05d}-horror-story-{sid}.json").write_text(json.dumps({"title": f"Story {sid}"}))
        con.commit()
        con.close()

    def test_state_queues_new_videos_for_review(self):
        state = webui.publish_state()
        self.assertEqual([r["id"] for r in state["rows"]], [3, 2, 1])
        self.assertEqual(state["counts"], {"review": 3})
        self.assertEqual(state["privacy"], "private")
        self.assertTrue(all(r["status"] == "review" and r["has_video"] for r in state["rows"]))

    def test_actions_change_only_allowed_statuses(self):
        webui.publish_state()
        self.assertEqual(webui.publish_set([1], "skip"), [1])
        self.assertEqual(sorted(webui.publish_set("waiting", "approve")), [2, 3])
        self.assertEqual(webui.publish_set([1], "review"), [1])
        con = publisher.open_db(self.db)
        con.execute("UPDATE uploads SET status='uploaded' WHERE story_id=3")
        con.commit()
        con.close()
        self.assertEqual(webui.publish_set([3], "skip"), [])  # an uploaded video stays uploaded
        self.assertEqual(webui.publish_state({"status": "approved"})["total"], 1)
        with self.assertRaises(ValueError):
            webui.publish_set([1], "delete")
        with self.assertRaises(ValueError):
            webui.publish_set(["1; x"], "approve")

    def test_upload_job_does_not_count_uploads_as_approved_stories(self):
        webui.publish_state()
        webui.publish_set("waiting", "approve")
        log = webui.LogBuf()
        with patch.object(publisher, "upload_youtube", return_value="abc"), patch.object(webui, "LOG", log), \
                patch.dict(webui.JOB, running=True), patch.object(webui, "_launch"):
            webui.job_main({"kind": "publish", "id": 5, "label": "Upload approved videos"})
        self.assertEqual(webui.publish_state()["counts"], {"uploaded": 3})
        self.assertNotIn("approved", log.activity()["counts"])
        self.assertTrue(any("youtube.com/watch?v=abc" in line for line in log.tail()))


if __name__ == "__main__":
    unittest.main()
