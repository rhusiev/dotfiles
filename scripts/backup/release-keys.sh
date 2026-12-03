#!/usr/bin/env bash
# Keep release keystores encrypted with an age passphrase (scrypt) and open
# them only in RAM for a signed build.
#
#   release-keys.sh wrap <file>...  encrypt each file to <file>.age, asks a passphrase
#   release-keys.sh open <key>      decrypt a key into RAM and start a subshell with
#                                   its path in $RELEASE_KEY; exit it to delete the key.
#                                   <key> is a path or name, with or without .age
#
# The key store is /hdd/drive/Backups/keys. Delete a plaintext original
# yourself after `open` has been tested on its .age file.
set -euo pipefail

AGE="${AGE:-/usr/bin/age}"
KEY_STORE=/hdd/drive/Backups/keys
RAM_DIR="${XDG_RUNTIME_DIR:-/dev/shm}/release-keys"
# Global, not local: the EXIT trap runs after open_key has returned
opened_key=""

wrap() {
    local file
    mkdir -p "$KEY_STORE"
    for file in "$@"; do
        "$AGE" -p -o "$KEY_STORE/$(basename "$file").age" "$file"
        echo "WRAPPED $KEY_STORE/$(basename "$file").age"
    done
}

open_key() {
    local name
    name="$(basename "$1")"
    name="${name%.age}"
    umask 077
    mkdir -p "$RAM_DIR"
    opened_key="$RAM_DIR/$name"
    # A closed terminal sends SIGHUP; turn it into a normal exit so the
    # EXIT trap deletes the key
    trap 'rm -f "$opened_key"' EXIT
    trap exit HUP INT TERM
    "$AGE" -d -o "$opened_key" "$KEY_STORE/$name.age"
    echo "$opened_key"
    echo "Opened in RAM. Starting a subshell; exit it to delete the key." >&2
    RELEASE_KEY="$opened_key" "${SHELL:-bash}" || true
}

case "${1:-}" in
    wrap) shift; wrap "$@" ;;
    open) open_key "${2:?key name}" ;;
    *) sed -n '5,9p' "$0"; exit 2 ;;
esac
