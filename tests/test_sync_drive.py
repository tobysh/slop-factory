"""scripts/sync_drive.sh keeps only the newest stories on Drive. Offline: rclone is a stub that works on a folder."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sync_drive.sh"
STUB = """#!/usr/bin/env bash
remote="$FAKE_REMOTE"
case "$1" in
  listremotes) echo "gdrive:" ;;
  about) echo '{"free": 1000000000000}' ;;
  lsf)
    cd "$remote" && find . -type f | sed 's|^\\./||' | while read -r f; do
      if [[ " $* " == *" sp "* ]]; then echo "$(stat -c %s "$f")|$f"; else echo "$f"; fi
    done ;;
  copy)
    [[ " $* " == *" --dry-run "* ]] && exit 0   # real rclone copies nothing on a dry run
    list=""; while [ $# -gt 0 ]; do [ "$1" = "--files-from" ] && list="$2"; shift; done
    while read -r f; do mkdir -p "$remote/$(dirname "$f")"; cp "videos/$f" "$remote/$f"; done < "$list" ;;
  deletefile) rm -f "$remote/${2#gdrive:yt-videos/}"; echo "$2" >> "$FAKE_REMOTE.deleted" ;;
esac
"""


class SyncDriveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "scripts").mkdir()
        shutil.copy(SCRIPT, self.root / "scripts" / "sync_drive.sh")
        (self.root / "videos").mkdir()
        (self.root / "bin").mkdir()
        stub = self.root / "bin" / "rclone"
        stub.write_text(STUB)
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        self.remote = self.root / "drive"
        self.remote.mkdir()

    def video(self, sid):
        for ext in (".mp4", ".json"):
            (self.root / "videos" / f"{sid:05d}-horror-title{ext}").write_text("x" * 10)

    def on_drive(self):
        return {p.name for p in self.remote.iterdir()}

    def run_sync(self, **env):
        e = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAKE_REMOTE": str(self.remote), **env}
        return subprocess.run(["bash", str(self.root / "scripts" / "sync_drive.sh")], capture_output=True, text=True, env=e)

    def test_only_the_newest_stories_are_uploaded_and_old_ones_removed(self):
        for sid in range(1, 16):
            self.video(sid)
        for sid in (1, 2):   # already on Drive from an earlier run
            for ext in (".mp4", ".json"):
                (self.remote / f"{sid:05d}-horror-title{ext}").write_text("x")
        (self.root / "videos" / ".drive_synced").write_text("")
        r = self.run_sync(DRIVE_KEEP="10")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual({n.split("-")[0] for n in self.on_drive()}, {f"{i:05d}" for i in range(6, 16)})
        self.assertEqual(len(list((self.root / "videos").glob("*.mp4"))), 15)   # local files untouched

    def test_dry_run_changes_nothing(self):
        for sid in range(1, 4):
            self.video(sid)
        (self.remote / "00001-horror-title.mp4").write_text("x")
        (self.root / "videos" / ".drive_synced").write_text("")
        r = self.run_sync(DRIVE_KEEP="2", DRY_RUN="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("would remove 00001-horror-title.mp4", r.stdout)
        self.assertEqual(self.on_drive(), {"00001-horror-title.mp4"})

    def test_keep_zero_keeps_everything(self):
        for sid in range(1, 4):
            self.video(sid)
        (self.root / "videos" / ".drive_synced").write_text("")
        self.run_sync(DRIVE_KEEP="0")
        self.assertEqual(len(self.on_drive()), 6)

    def test_files_without_a_story_id_are_never_removed(self):
        self.video(5)
        (self.remote / "notes.txt").write_text("x")
        (self.root / "videos" / ".drive_synced").write_text("")
        self.run_sync(DRIVE_KEEP="1")
        self.assertIn("notes.txt", self.on_drive())


if __name__ == "__main__":
    unittest.main()
