#!/bin/sh

# macism
set -eu
version=4.0.0
case "$(uname -m)" in
    arm64) checksum=36f367a206ce475840afed51fba0f9d286871cbb88cd2299f21801776bbf788b ;;
    x86_64) checksum=b3a7dabc4ba49a51beab999d9ee8cc10bdeb3e0c5978a9cf917dd15a8e9147b5 ;;
    *) printf 'Unsupported macOS architecture\n' >&2; exit 1 ;;
esac
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
agent_source="$script_dir/../config/macism/local.macism.plist"
plutil -lint "$agent_source"
download=$(mktemp "${TMPDIR:-/tmp}/macism.XXXXXX")
trap 'rm -f "$download"' EXIT HUP INT TERM
curl --fail --location --proto '=https' --tlsv1.2 \
    "https://github.com/laishulu/macism/releases/download/v$version/macism-$(uname -m)" \
    --output "$download"
printf '%s  %s\n' "$checksum" "$download" | shasum -a 256 --check
domain="gui/$(id -u)"
agent="$HOME/Library/LaunchAgents/local.macism.plist"
if launchctl print "$domain/local.macism" >/dev/null 2>&1; then
    launchctl bootout "$domain/local.macism"
fi
mkdir -p "$HOME/.local/bin" "$HOME/Library/LaunchAgents"
install -m 755 "$download" "$HOME/.local/bin/macism"
install -m 644 "$agent_source" "$agent"
launchctl bootstrap "$domain" "$agent"
printf 'Installed macism %s and registered its login agent\n' "$version"
