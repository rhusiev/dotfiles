#!/usr/bin/env bash
# Keep release keystores encrypted with an age passphrase (scrypt) and open
# them only in RAM for a signed build.
#
#   release-keys.sh wrap <file>...  encrypt each file to <file>.age, asks a passphrase
#   release-keys.sh open <name>     decrypt <name>.age from the key store into RAM,
#                                   print the path, delete it when the shell exits
#
# The key store is /hdd/drive/Backups/keys. Delete a plaintext original
# yourself after `open` has been tested on its .age file.
set -euo pipefail

AGE="${AGE:-/usr/bin/age}"
KEY_STORE=/hdd/drive/Backups/keys
RAM_DIR="${XDG_RUNTIME_DIR:-/dev/shm}/release-keys"

wrap() {
    local file
    mkdir -p "$KEY_STORE"
    for file in "$@"; do
        "$AGE" -p -o "$KEY_STORE/$(basename "$file").age" "$file"
        echo "WRAPPED $KEY_STORE/$(basename "$file").age"
    done
}

open_key() {
    local name="$1" out
    umask 077
    mkdir -p "$RAM_DIR"
    out="$RAM_DIR/$name"
    "$AGE" -d -o "$out" "$KEY_STORE/$name.age"
    echo "$out"
    echo "Opened in RAM. Starting a subshell; exit it to delete the key." >&2
    trap 'rm -f "$out"' EXIT
    RELEASE_KEY="$out" "${SHELL:-bash}"
}

case "${1:-}" in
    wrap) shift; wrap "$@" ;;
    open) open_key "$2" ;;
    *) sed -n '5,9p' "$0"; exit 2 ;;
esac
