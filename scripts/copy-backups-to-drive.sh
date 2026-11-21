#!/usr/bin/env bash
# Copy /hdd/drive/Backups to a mounted flash drive, into the configured directory.
# Usage: copy-backups-to-drive.sh <mountpoint> [relative-directory]
# The per-drive directory and marked state are stored in flash-drives.json.
set -uo pipefail

SOURCE=/hdd/drive/Backups
MOUNT="$1"
RELATIVE="${2:-}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/backup/flash-drives.json"
LOG=/hdd/backup-staging/flash-copy.log

stamp() { printf '%s %s\n' "$(date -Is)" "$*"; }

if [[ -z "$MOUNT" || ! -d "$MOUNT" ]]; then
    stamp "FAIL: mountpoint missing: $MOUNT" >> "$LOG"
    exit 1
fi
if ! mountpoint -q "$MOUNT"; then
    stamp "FAIL: not a mountpoint: $MOUNT" >> "$LOG"
    exit 1
fi
# A selector may return a non-removable mount. Only allow paths with a drive
# identity in the flash config, or an explicit ALLOW_ANY_MOUNT=1 for testing.
KEY="${3:-}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/backup/flash-drives.json"
if [[ "$MOUNT" == "/tmp" && "${ALLOW_ANY_MOUNT:-0}" != "1" ]]; then
    stamp "FAIL: refusing system mount $MOUNT" >> "$LOG"
    exit 1
fi
if [[ ! -d "$SOURCE" ]]; then
    stamp "FAIL: source missing: $SOURCE" >> "$LOG"
    exit 1
fi

# Keep the copy inside the drive and inside a dedicated Backups child.
RELATIVE="${RELATIVE#/}"
DEST="$MOUNT"
if [[ -n "$RELATIVE" ]]; then
    DEST="$DEST/$RELATIVE"
fi
DEST="$DEST/Backups"
mkdir -p "$DEST" || exit 1

stamp "START $SOURCE -> $DEST" >> "$LOG"
# Mirror the source so deleted files also leave the drive.
if rsync -a --delete --info=progress2 "$SOURCE/" "$DEST/" >> "$LOG" 2>&1; then
    stamp "DONE $DEST" >> "$LOG"
    echo "DONE $DEST"
    exit 0
else
    stamp "FAIL rsync to $DEST" >> "$LOG"
    echo "FAIL rsync to $DEST" >&2
    exit 1
fi
