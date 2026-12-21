#!/usr/bin/env bash
# Bring lost Remote Control sessions back: resume each local transcript in a
# detached tmux session with Remote Control on. Each one shows up in
# claude.ai/code as a new session that holds the old conversation and title.
# Run it by hand: the list also shows sessions that are still alive.
#
#   rc-resume.sh list [hours]   sessions of the claude.ai/code sidebar that have a local
#                               transcript, newest first, under their sidebar titles.
#                               [hours] limits by last change. State "live" means the
#                               session is still connected. If claude.ai cannot be read,
#                               lists all local conversations without worker sessions
#   rc-resume.sh <uuid>...      resume these local session UUIDs
#   rc-resume.sh hide <uuid>... leave these out of the list
#
# Attach with `tmux attach -t rc-<first 8 of uuid>`. Stop with `tmux kill-session`.
set -euo pipefail

CLAUDE="${CLAUDE:-$HOME/.local/bin/claude}"
PROJECTS="${CLAUDE_CONFIG_DIR:-$HOME/.config/claude}/projects"
PREVIEW_CHARS=70
HIDDEN="${XDG_STATE_HOME:-$HOME/.local/state}/rc-resume/hidden"
SIDEBAR="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/rc-sidebar.py"

transcript_of() {
    local matches=("$PROJECTS"/*/"$1".jsonl)
    [[ -f "${matches[0]}" ]] || { echo "no transcript for $1" >&2; return 1; }
    printf '%s\n' "${matches[0]}"
}

# jq ends with SIGPIPE when head stops reading; with pipefail that is no error
cwd_of() {
    jq -r 'select(.cwd) | .cwd' "$1" | head -1 || true
}

title_of() {
    jq -r 'select(.type == "custom-title") | .customTitle' "$1" | tail -1
}

# A worker started by a script gets its prompts from the SDK, never from a person
is_worker() {
    local sources
    sources="$(jq -r 'select(.type == "user") | "\(.promptSource) \(.origin.kind)"' "$1" 2>/dev/null \
        | sort -u)" || true
    grep -q '^sdk ' <<< "$sources" && ! grep -q -e ' human$' -e '^typed ' <<< "$sources"
}

first_prompt_of() {
    jq -r 'select(.type == "user" and (.message.content | type) == "string")
        | .message.content' "$1" 2>/dev/null | head -1 | tr '\n' ' ' | cut -c1-"$PREVIEW_CHARS" || true
}

# Print "uuid<TAB>connection<TAB>title" of the sidebar sessions that have a local transcript
sidebar_rows() {
    "$SIDEBAR"
}

sidebar_title_of() {
    sidebar_rows 2>/dev/null | awk -F'\t' -v uuid="$1" '$1 == uuid { print $3 }'
}

print_row() {
    local uuid="$1" file="$2" state="$3" label="$4"
    tmux has-session -t "rc-${uuid:0:8}" 2>/dev/null && state="resumed"
    printf '%s  %-11s  %s  %s\n' "$uuid" "$state" "$(cwd_of "$file")" "$label"
}

list_sidebar() {
    local rows="$1" hours="${2:-}" uuid connection title file state
    while IFS=$'\t' read -r uuid connection title; do
        grep -qxF "$uuid" "$HIDDEN" 2>/dev/null && continue
        file="$(transcript_of "$uuid")" || continue
        if [[ -n "$hours" && -z "$(find "$file" -mmin -"$(( hours * 60 ))")" ]]; then
            continue
        fi
        state="$(date -r "$file" '+%m-%d %H:%M')"
        [[ "$connection" == connected ]] && state="live"
        print_row "$uuid" "$file" "$state" "$title"
    done <<< "$rows"
}

list_local() {
    local age=() file uuid label state
    [[ -n "${1:-}" ]] && age=(-mmin -"$(( $1 * 60 ))")
    # Subagent transcripts sit one level deeper and are left out
    find "$PROJECTS" -mindepth 2 -maxdepth 2 -name '*.jsonl' "${age[@]}" -printf '%T@ %p\n' \
        | sort -rn | while read -r _ file; do
            is_worker "$file" && continue
            uuid="$(basename "$file" .jsonl)"
            grep -qxF "$uuid" "$HIDDEN" 2>/dev/null && continue
            label="$(title_of "$file")"
            [[ -n "$label" ]] || label="$(first_prompt_of "$file")"
            [[ -n "$label" ]] || continue
            print_row "$uuid" "$file" "$(date -r "$file" '+%m-%d %H:%M')" "$label"
        done
}

list_recent() {
    local rows
    if rows="$(sidebar_rows)"; then
        list_sidebar "$rows" "${1:-}"
    else
        echo "rc-resume: sidebar unavailable, listing local conversations" >&2
        list_local "${1:-}"
    fi
}

resume_one() {
    local uuid="$1" file cwd name title
    file="$(transcript_of "$uuid")" || return 1
    cwd="$(cwd_of "$file")"
    name="rc-${uuid:0:8}"
    if tmux has-session -t "$name" 2>/dev/null; then
        echo "SKIP $uuid: tmux session $name already runs"
        return 0
    fi
    title="$(sidebar_title_of "$uuid")"
    [[ -n "$title" ]] || title="$(title_of "$file")"
    # Its own scope: a tmux server started inside a service dies when that service stops
    systemd-run --user --scope --quiet --collect tmux new-session -d -s "$name" -c "$cwd" \
        "$CLAUDE" --resume "$uuid" --remote-control ${title:+"$title"}
    echo "RESUMED $uuid in $cwd as tmux $name${title:+, title \"$title\"}"
}

case "${1:-}" in
    ""|-h|--help) sed -n '7,12p' "$0" ;;
    list) list_recent "${2:-}" ;;
    hide) shift; mkdir -p "$(dirname "$HIDDEN")"; printf '%s\n' "$@" >> "$HIDDEN" ;;
    *) status=0; for uuid in "$@"; do resume_one "$uuid" || status=1; done; exit "$status" ;;
esac
