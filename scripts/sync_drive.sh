#!/usr/bin/env bash
# One-way backup of videos/ to Google Drive with rclone (local is the source of truth).
#   ./scripts/sync_drive.sh            # copy new/changed files up
#   DRY_RUN=1 ./scripts/sync_drive.sh  # show what would happen
# Setup: install rclone, run `rclone config` and create a Google Drive remote (default name: gdrive).
# Uses `copy`, not `sync`, so deleting a video locally never deletes it from Drive.
set -euo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
remote="${DRIVE_REMOTE:-gdrive}"
dest="${DRIVE_PATH:-yt-videos}"
command -v rclone >/dev/null || { echo "rclone is not installed: sudo pacman -S rclone"; exit 1; }
rclone listremotes | grep -qx "$remote:" || { echo "No rclone remote named '$remote'. Run: rclone config"; exit 1; }
args=(copy videos "$remote:$dest" --exclude '*.part.mp4' --transfers 2 --drive-chunk-size 64M --progress)
[ -n "${DRY_RUN:-}" ] && args+=(--dry-run)
rclone "${args[@]}"
