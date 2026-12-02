#!/usr/bin/env bash
# Reattach git history to working trees that a sync client restored without
# their .git directories. Reads MANIFEST.tsv written by backup-stage.sh.
#
# Usage: restore-git-from-bundles.sh [bundles-dir] [drive-root]
#
# An existing working tree keeps its files: local edits show up as
# uncommitted changes. A missing one is checked out from the bundle.
# A path that already has .git is left alone.
set -euo pipefail

BUNDLES="${1:-/hdd/drive/Backups/staged/GitBundles}"
DRIVE_ROOT="${2:-/hdd/drive}"
MANIFEST="$BUNDLES/MANIFEST.tsv"

restore_remotes() {
    local repo="$1" remotes="$2" name url kind
    [[ -f "$remotes" ]] || return 0
    while read -r name url kind; do
        [[ "$kind" == "(fetch)" ]] && git -C "$repo" remote add "$name" "$url"
    done < "$remotes"
    return 0
}

restore_branch_config() {
    local repo="$1" branches="$2" key value
    [[ -f "$branches" ]] || return 0
    while read -r key value; do
        git -C "$repo" config "$key" "$value"
    done < "$branches"
}

# Fetch every ref, local branches included, into a fresh repository.
# A plain clone would turn the bundle's branches into remote-tracking ones.
build_git_dir() {
    local tmp="$1" bundle="$2" head="$3"
    git init -q "$tmp"
    git -C "$tmp" fetch -q --update-head-ok "$bundle" '+refs/*:refs/*'
    if [[ "$head" == refs/* ]]; then
        git -C "$tmp" symbolic-ref HEAD "$head"
    else
        git -C "$tmp" update-ref --no-deref HEAD "$head"
    fi
}

restore_one() {
    local rel="$1" name="$2" head="$3" target tmp
    target="$DRIVE_ROOT/$rel"
    if [[ -e "$target/.git" ]]; then
        echo "SKIP has .git: $rel"
        return 0
    fi
    tmp="$(mktemp -d)"
    build_git_dir "$tmp" "$BUNDLES/$name.bundle" "$head"
    restore_remotes "$tmp" "$BUNDLES/$name.remotes"
    restore_branch_config "$tmp" "$BUNDLES/$name.branches"
    mkdir -p "$target"
    mv "$tmp/.git" "$target/.git"
    rmdir "$tmp"
    if [[ -z "$(ls -A "$target" | grep -vx .git)" ]]; then
        git -C "$target" checkout -q -f
        echo "CHECKOUT $rel"
    else
        git -C "$target" reset -q
        echo "ATTACH $rel ($(git -C "$target" status --porcelain | wc -l) changed paths)"
    fi
}

[[ -f "$MANIFEST" ]] || { echo "No manifest: $MANIFEST" >&2; exit 1; }
while IFS=$'\t' read -r rel name head; do
    restore_one "$rel" "$name" "$head"
done < "$MANIFEST"
