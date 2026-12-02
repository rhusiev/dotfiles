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
RECIPIENT_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/backup/recipient"
GUIDES_SOURCE="/home/rad1an/.local/share/ai-guides"
GUIDES_RECIPIENT_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/backup/ai-guides-recipient"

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

encrypt_paths() {
    local source_root="$1"; shift
    local paths_file="$1"; shift
    local output="$1"; shift
    local recipients=()
    local recipient
    for recipient in "$@"; do
        recipients+=(--recipient "$recipient")
    done
    [[ ${#recipients[@]} -gt 0 ]] || return 1
    local files=()
    local line
    while IFS= read -r line; do
        [[ -z "$line" || "$line" == \#* ]] && continue
        files+=("$line")
    done < "$paths_file"
    [[ ${#files[@]} -gt 0 ]] || return 1
    tar -C "$source_root" -cf - "${files[@]}" 2>/dev/null \
        | gpg --batch --yes --trust-model always --encrypt \
            "${recipients[@]}" -o "$output" 2>/dev/null
}

if [[ -f "$RECIPIENT_FILE" && -f "$PATHS_FILE" ]]; then
    recipients=()
    while IFS= read -r recipient; do
        [[ -n "$recipient" && "$recipient" != \#* ]] && recipients+=("$recipient")
    done < "$RECIPIENT_FILE"
    if encrypt_paths / "$PATHS_FILE" "$ARCHIVE/sensitive.tar.gpg" "${recipients[@]}"; then
        echo "ENCRYPTED $ARCHIVE/sensitive.tar.gpg"
    else
        echo "SKIP encrypted archive: recipient or paths invalid"
    fi
else
    echo "SKIP encrypted archive: need $RECIPIENT_FILE and $PATHS_FILE"
fi

if [[ -d "$GUIDES_SOURCE" && -f "$GUIDES_RECIPIENT_FILE" ]]; then
    recipient="$(<"$GUIDES_RECIPIENT_FILE")"
    if [[ -n "$recipient" ]] && tar -C "$(dirname "$GUIDES_SOURCE")" -cf - "$(basename "$GUIDES_SOURCE")" 2>/dev/null \
        | gpg --batch --yes --trust-model always --encrypt \
            --recipient "$recipient" -o "$ARCHIVE/ai-guides.tar.gpg" 2>/dev/null; then
        echo "ENCRYPTED $ARCHIVE/ai-guides.tar.gpg"
    else
        echo "SKIP guides archive: recipient or source invalid"
    fi
else
    echo "SKIP guides archive: need $GUIDES_SOURCE and $GUIDES_RECIPIENT_FILE"
fi

failed=0
if [[ -x /home/rad1an/dotfiles/scripts/backup-browsers.sh ]]; then
    /home/rad1an/dotfiles/scripts/backup-browsers.sh || failed=1
fi

( cd "$STAGE" && find GitBundles Archive -type f -print0 \
    | sort -z | xargs -0 -r sha256sum ) > "$STAGE/SHA256SUMS"
date -Is > "$STAGE/LAST-RUN"
echo "STAGED $STAGE"
exit "$failed"
