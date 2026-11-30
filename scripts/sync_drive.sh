#!/usr/bin/env bash
# One-way backup of NEW videos to Google Drive with rclone (local is the source of truth).
#   ./scripts/sync_drive.sh            # upload videos not pushed before
#   DRY_RUN=1 ./scripts/sync_drive.sh  # show what would happen
# Setup: install rclone, run `rclone config` and create a Google Drive remote (default name: gdrive).
# Only files missing from the state list (videos/.drive_synced) are uploaded, so removing an old video from
# Drive to free space does not bring it back. With no state file yet, everything already on Drive counts as
# synced; local videos that were never uploaded then need DRIVE_UPLOAD_ALL=1 once. Uses `copy`, never `sync`.
# Drive stays lean: only the newest DRIVE_KEEP stories (default 10, highest story ids) are kept there. Older
# NNNNN* files are removed from Drive after the upload (rclone sends them to the Drive bin, so they can be
# restored for a while); local files are never touched. DRIVE_KEEP=0 turns this off and keeps everything.
set -euo pipefail
cd "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
remote="${DRIVE_REMOTE:-gdrive}"
dest="${DRIVE_PATH:-yt-videos}"
keep="${DRIVE_KEEP:-10}"
state="videos/.drive_synced"
command -v rclone >/dev/null || { echo "rclone is not installed: sudo pacman -S rclone"; exit 1; }
rclone listremotes | grep -qx "$remote:" || { echo "No rclone remote named '$remote'. Run: rclone config"; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
if [ ! -f "$state" ]; then
  if [ -n "${DRIVE_UPLOAD_ALL:-}" ]; then : > "$state"; else rclone lsf -R --files-only "$remote:$dest" 2>/dev/null | sort > "$state"; fi
fi
story_id() { sed -E 's|.*/||; s|^([0-9]{5,}).*|\1|; t; s|.*||'; }   # the leading story id of a file name, or nothing
(cd videos && find . -type f ! -name '*.part.mp4' ! -name '.drive_synced' ! -path './old-titles/*' | sed 's|^\./||' | sort) > "$tmp/local"
if [ "$keep" -gt 0 ]; then   # the newest stories are the highest ids that have a file here
  story_id < "$tmp/local" | grep . | sort -ur | head -n "$keep" > "$tmp/keepids"
  while IFS= read -r f; do grep -qxF "$(echo "$f" | story_id)" "$tmp/keepids" && echo "$f"; done < "$tmp/local" > "$tmp/local.kept" || true
  mv "$tmp/local.kept" "$tmp/local"
  rclone lsf -R --files-only --format sp --separator '|' "$remote:$dest" 2>/dev/null | sort > "$tmp/remote" || true
  : > "$tmp/prune"; prune_bytes=0
  while IFS='|' read -r size path; do
    id=$(echo "$path" | story_id)
    if [ -n "$id" ] && ! grep -qxF "$id" "$tmp/keepids"; then echo "$path" >> "$tmp/prune"; prune_bytes=$((prune_bytes + size)); fi
  done < "$tmp/remote"
else
  : > "$tmp/prune"; prune_bytes=0
fi
sort -u "$state" > "$tmp/done"
comm -23 "$tmp/local" "$tmp/done" > "$tmp/new"
count=$(wc -l < "$tmp/new")
prune_count=$(wc -l < "$tmp/prune")
if [ "$count" -eq 0 ]; then
  echo "[sync] No new videos to upload."
else
  bytes=$(cd videos && xargs -d '\n' stat -c %s < "$tmp/new" | awk '{s+=$1} END {print s+0}')
  free=$(rclone about "$remote:" --json 2>/dev/null | python3 -c 'import sys,json;print(json.load(sys.stdin).get("free",0))')
  echo "[sync] $count new file(s), $((bytes / 1048576)) MiB to upload; $((free / 1048576)) MiB free on Drive."
  if [ "$bytes" -gt $((free + prune_bytes)) ]; then
    echo "[sync] Not enough space on Drive even after removing old videos. Free some space and run again."; exit 1
  fi
  args=(copy videos "$remote:$dest" --files-from "$tmp/new" --transfers 2 --drive-chunk-size 64M --progress)
  if [ -n "${DRY_RUN:-}" ]; then args+=(--dry-run); fi
  rclone "${args[@]}"
  [ -n "${DRY_RUN:-}" ] || cat "$tmp/new" >> "$state"
fi
if [ "$prune_count" -gt 0 ]; then
  echo "[sync] Keeping the newest $keep stories on Drive; removing $prune_count older file(s) ($((prune_bytes / 1048576)) MiB)."
  while IFS= read -r path; do
    if [ -n "${DRY_RUN:-}" ]; then echo "[dry run] would remove $path"; else rclone deletefile "$remote:$dest/$path"; fi
  done < "$tmp/prune"
fi
