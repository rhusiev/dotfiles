#!/usr/bin/env bash
# Commit everything in a repository, merge the remote, and push.
# Usage: sync-repo.sh dotfiles|conspectus
# Stops at the first failing step, so a failed pull never commits a merge
# on top or reports success.
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")/.." && pwd)"

case "${1:-}" in
    dotfiles)
        repo="$HOME/dotfiles"
        "$SCRIPTS/sync_flatpak_dotfiles.sh"
        ;;
    conspectus) repo="$HOME/Drive/conspectus/Conspectus" ;;
    *) echo "usage: $0 dotfiles|conspectus" >&2; exit 2 ;;
esac

cd "$repo"
git add -A
if ! git diff --cached --quiet; then
    git commit -q -m "Regular backup $(date '+%Y.%m.%d %T')"
fi
git pull --no-rebase --no-edit
git push
echo "SYNCED $repo"
