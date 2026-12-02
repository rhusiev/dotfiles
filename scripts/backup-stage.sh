#!/usr/bin/env bash
# Stage a third backup: git bundles plus encrypted archives, inside the
# Nextcloud and Syncthing tree. Nextcloud skips .git directories, so the
# bundles carry the history. restore-git-from-bundles.sh puts it back.
# Run manually or from backup-stage.timer. Copying to a flash drive stays a
# deliberate manual step.
set -uo pipefail

DRIVE_ROOT=/hdd/drive
STAGE="$DRIVE_ROOT/Backups/staged"
WORK_DIR=/hdd/backup-staging
BUNDLES="$STAGE/GitBundles"
ARCHIVE="$STAGE/Archive"
CONFIG_DIR="$DRIVE_ROOT/Backups/backup-config"
EXCLUDE_FILE="$CONFIG_DIR/repos-exclude.txt"
PATHS_FILE="$CONFIG_DIR/encrypted-paths.txt"
GUIDES_SOURCE="/home/rad1an/.local/share/ai-guides"
# Exported for backup-browsers.sh. The matching identity is in Bitwarden only
export AGE="${AGE:-/usr/bin/age}"
export AGE_RECIPIENT_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/backup/age-recipient"

mkdir -p "$BUNDLES" "$ARCHIVE"

is_excluded() {
    local rel="$1" pattern
    [[ -f "$EXCLUDE_FILE" ]] || return 1
    while IFS= read -r pattern; do
        [[ -z "$pattern" || "$pattern" == \#* ]] && continue
        [[ "$rel" == "$pattern" || "$rel" == "$pattern"/* ]] && return 0
    done < "$EXCLUDE_FILE"
    return 1
}

# Top-level repositories only. Submodules and linked worktrees have a .git
# file, not a directory. A repository nested inside another one is a
# third-party clone or vendored library and is skipped.
list_repos() {
    local roots=() repo root nested
    while IFS= read -r repo; do
        nested=false
        for root in "${roots[@]}"; do
            [[ "$repo" == "$root"/* ]] && nested=true && break
        done
        $nested && continue
        roots+=("$repo")
        printf '%s\n' "$repo"
    done < <(find "$DRIVE_ROOT" -name .git -type d -prune 2>/dev/null \
        | sed 's|/\.git$||' | sort)
}

# Reuse the previous bundle when the refs are unchanged, so an untouched
# repository is not uploaded again.
bundle_repo() {
    local repo="$1" name="$2" out="$3"
    git -C "$repo" show-ref --head > "$out/$name.refs" 2>/dev/null || return 1
    if [[ -f "$BUNDLES/$name.bundle" ]] && cmp -s "$out/$name.refs" "$BUNDLES/$name.refs"; then
        ln "$BUNDLES/$name.bundle" "$out/$name.bundle" 2>/dev/null \
            || cp "$BUNDLES/$name.bundle" "$out/$name.bundle"
        echo "REUSE $name"
    else
        git -C "$repo" bundle create "$out/$name.bundle" --all 2>/dev/null || return 1
        echo "BUNDLE $name"
    fi
    git -C "$repo" remote -v > "$out/$name.remotes"
    git -C "$repo" config --get-regexp '^branch\.' > "$out/$name.branches" || true
}

stage_bundles() {
    # Build outside the synced tree so the sync clients never see a partial set
    local out="$WORK_DIR/GitBundles.new" repo rel name head
    rm -rf "$out"
    mkdir -p "$out"
    while IFS= read -r repo; do
        rel="${repo#"$DRIVE_ROOT"/}"
        if is_excluded "$rel"; then
            echo "SKIP excluded: $rel"
            continue
        fi
        name="${rel//\//__}"
        if ! bundle_repo "$repo" "$name" "$out"; then
            echo "SKIP bundle failed (empty repository?): $rel"
            continue
        fi
        head="$(git -C "$repo" symbolic-ref -q HEAD || git -C "$repo" rev-parse HEAD)"
        printf '%s\t%s\t%s\n' "$rel" "$name" "$head" >> "$out/MANIFEST.tsv"
    done < <(list_repos)
    rm -rf "$WORK_DIR/GitBundles.old"
    mv "$BUNDLES" "$WORK_DIR/GitBundles.old" && mv "$out" "$BUNDLES" \
        && rm -rf "$WORK_DIR/GitBundles.old"
}

stage_bundles

failed=0

# tar from source_root, encrypt to the post-quantum age recipient
encrypt_tar() {
    local source_root="$1" output="$2"; shift 2
    tar -C "$source_root" -cf - "$@" 2>/dev/null \
        | "$AGE" -R "$AGE_RECIPIENT_FILE" -o "$output.tmp" \
        && mv "$output.tmp" "$output"
}

read_paths() {
    local line
    while IFS= read -r line; do
        [[ -z "$line" || "$line" == \#* ]] && continue
        printf '%s\n' "$line"
    done < "$PATHS_FILE"
}

if [[ ! -x "$AGE" || ! -s "$AGE_RECIPIENT_FILE" ]]; then
    echo "FAILED encryption: need $AGE and $AGE_RECIPIENT_FILE"
    failed=1
else
    mapfile -t sensitive_paths < <(read_paths)
    if encrypt_tar / "$ARCHIVE/sensitive.tar.age" "${sensitive_paths[@]}"; then
        echo "ENCRYPTED $ARCHIVE/sensitive.tar.age"
    else
        echo "FAILED sensitive archive"
        failed=1
    fi
    if encrypt_tar "$(dirname "$GUIDES_SOURCE")" "$ARCHIVE/ai-guides.tar.age" \
        "$(basename "$GUIDES_SOURCE")"; then
        echo "ENCRYPTED $ARCHIVE/ai-guides.tar.age"
    else
        echo "FAILED guides archive"
        failed=1
    fi
fi
if [[ -x /home/rad1an/dotfiles/scripts/backup-browsers.sh ]]; then
    /home/rad1an/dotfiles/scripts/backup-browsers.sh || failed=1
fi

( cd "$STAGE" && find GitBundles Archive -type f -print0 \
    | sort -z | xargs -0 -r sha256sum ) > "$STAGE/SHA256SUMS"
date -Is > "$STAGE/LAST-RUN"
echo "STAGED $STAGE"
exit "$failed"
