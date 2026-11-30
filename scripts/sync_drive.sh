#!/usr/bin/env bash
# One-way backup of NEW videos to Google Drive with rclone (local is the source of truth).
#   ./scripts/sync_drive.sh            # upload videos not pushed before
#   DRY_RUN=1 ./scripts/sync_drive.sh  # show what would happen
# Setup: install rclone, run `rclone config` and create a Google Drive remote (default name: gdrive).
# Only files missing from the state list (videos/.drive_synced) are uploaded, so removing an old video from
# Drive to free space does not bring it back. With no state file yet, everything already on Drive counts as
# synced; local videos that were never uploaded then need DRIVE_UPLOAD_ALL=1 once. Uses `copy`, never `sync`.
set -euo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
remote="${DRIVE_REMOTE:-gdrive}"
dest="${DRIVE_PATH:-yt-videos}"
state="videos/.drive_synced"
command -v rclone >/dev/null || { echo "rclone is not installed: sudo pacman -S rclone"; exit 1; }
rclone listremotes | grep -qx "$remote:" || { echo "No rclone remote named '$remote'. Run: rclone config"; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
if [ ! -f "$state" ]; then
  if [ -n "${DRIVE_UPLOAD_ALL:-}" ]; then : > "$state"; else rclone lsf -R --files-only "$remote:$dest" 2>/dev/null | sort > "$state"; fi
fi
(cd videos && find . -type f ! -name '*.part.mp4' ! -name '.drive_synced' | sed 's|^\./||' | sort) > "$tmp/local"
sort -u "$state" > "$tmp/done"
comm -23 "$tmp/local" "$tmp/done" > "$tmp/new"
count=$(wc -l < "$tmp/new")
[ "$count" -eq 0 ] && { echo "[sync] No new videos to upload."; exit 0; }
bytes=$(cd videos && xargs -d '\n' stat -c %s < "$tmp/new" | awk '{s+=$1} END {print s+0}')
free=$(rclone about "$remote:" --json 2>/dev/null | python3 -c 'import sys,json;print(json.load(sys.stdin).get("free",0))')
echo "[sync] $count new file(s), $((bytes / 1048576)) MiB to upload; $((free / 1048576)) MiB free on Drive."
if [ "$bytes" -gt "$free" ]; then
  echo "[sync] Not enough space on Drive. Free some space (old videos, other files) and run again."; exit 1
fi
args=(copy videos "$remote:$dest" --files-from "$tmp/new" --transfers 2 --drive-chunk-size 64M --progress)
if [ -n "${DRY_RUN:-}" ]; then args+=(--dry-run); fi
rclone "${args[@]}"
[ -n "${DRY_RUN:-}" ] || cat "$tmp/new" >> "$state"
