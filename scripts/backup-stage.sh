#!/usr/bin/env bash
# Stage a third backup: git bundles plus encrypted archives.
# Run manually or from the two-day backup-stage.timer. Copying to a flash
# drive stays a deliberate manual step.
set -uo pipefail

STAGE=/hdd/backup-staging
BUNDLES="$STAGE/GitBundles"
ARCHIVE="$STAGE/Archive"
CONFIG_DIR=/hdd/drive/Backups/backup-config
REPOS_FILE="$STAGE/repos.txt"
[[ -f "$REPOS_FILE" ]] || REPOS_FILE="$CONFIG_DIR/repos.txt"
PATHS_FILE="$STAGE/encrypted-paths.txt"
[[ -f "$PATHS_FILE" ]] || PATHS_FILE="$CONFIG_DIR/encrypted-paths.txt"
RECIPIENT_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/backup/recipient"
GUIDES_SOURCE="/home/rad1an/.local/share/ai-guides"
GUIDES_RECIPIENT_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/backup/ai-guides-recipient"

mkdir -p "$BUNDLES" "$ARCHIVE"

if [[ -f "$REPOS_FILE" ]]; then
    while IFS= read -r repo; do
        [[ -z "$repo" || "$repo" == \#* ]] && continue
        if [[ ! -d "$repo/.git" ]]; then
            echo "SKIP no .git: $repo"
            continue
        fi
        name="$(basename "$repo")"
        if ! git -C "$repo" bundle create "$BUNDLES/$name.bundle" --all 2>/dev/null; then
            echo "SKIP bundle failed: $repo"
            continue
        fi
        git -C "$repo" remote -v > "$BUNDLES/$name.origin.txt"
        echo "BUNDLE $name"
    done < "$REPOS_FILE"
fi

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

if [[ -x /home/rad1an/dotfiles/scripts/backup-browsers.sh ]]; then
    /home/rad1an/dotfiles/scripts/backup-browsers.sh
fi

( cd "$STAGE" && find GitBundles Archive -type f -print0 \
    | sort -z | xargs -0 -r sha256sum ) > "$STAGE/SHA256SUMS"
date -Is > "$STAGE/LAST-RUN"
echo "STAGED $STAGE"
