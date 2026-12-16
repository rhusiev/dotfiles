#!/usr/bin/env bash
# Bring lost Remote Control sessions back: resume each local transcript in a
# detached tmux session with Remote Control on. Each one shows up in
# claude.ai/code as a new session that holds the old conversation and title.
# Run it by hand: the list also shows sessions that are still alive.
#
#   rc-resume.sh list [hours]   conversations, newest first; [hours] limits by last change.
#                               Worker sessions started by scripts are left out
#   rc-resume.sh <uuid>...      resume these local session UUIDs
#   rc-resume.sh hide <uuid>... leave these out of the list, e.g. sessions archived
#                               on claude.ai; this laptop cannot see that state
#
# Attach with `tmux attach -t rc-<first 8 of uuid>`. Stop with `tmux kill-session`.
set -euo pipefail

CLAUDE="${CLAUDE:-$HOME/.local/bin/claude}"
PROJECTS="${CLAUDE_CONFIG_DIR:-$HOME/.config/claude}/projects"
PREVIEW_CHARS=70
HIDDEN="${XDG_STATE_HOME:-$HOME/.local/state}/rc-resume/hidden"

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

list_recent() {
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
            state="$(date -r "$file" '+%m-%d %H:%M')"
            tmux has-session -t "rc-${uuid:0:8}" 2>/dev/null && state="resumed"
            printf '%s  %-11s  %s  %s\n' "$uuid" "$state" "$(cwd_of "$file")" "$label"
        done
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
    title="$(title_of "$file")"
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
