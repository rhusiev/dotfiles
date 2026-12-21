#!/usr/bin/env python3
"""List the sessions in the claude.ai/code sidebar that have a local transcript.

Used by rc-resume.sh. The sidebar (titles you set, archived or not) exists only on
claude.ai. This script reads it through the sessions API with the login token of
the Claude CLI, then finds the local transcript of each session. Local files do
not store the claude.ai session ID, so a transcript matches a session by:

1. a `bridge-session` record in the transcript (exact), else
2. its first message time within MATCH_WINDOW_S of the session's creation, else
3. its last message time within MATCH_WINDOW_S of the session's last update.

Prints one line per match, newest update first: "uuid<TAB>connected|disconnected<TAB>title".
Sessions without a local transcript, such as cloud sessions, go to stderr.
Exits 1 with a reason on stderr when the sidebar cannot be read.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

API_URL = "https://api.anthropic.com/v1/sessions"
# The sidebar hides archived sessions; every other status is shown
ARCHIVED = "archived"
PAGE_SIZE = 100
MAX_PAGES = 10
REQUEST_TIMEOUT_S = 20
MATCH_WINDOW_S = 60
HEAD_LINES = 50
TAIL_BYTES = 256 * 1024
BRIDGE_PREFIX = "cse_"
SESSION_PREFIX = "session_"

CONFIG_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".config/claude"))


class SidebarError(Exception):
    """The sidebar could not be read; the message says why."""


def read_token() -> tuple[str, str]:
    """Return (access token, organization UUID) of the logged-in Claude account."""
    path = CONFIG_DIR / ".credentials.json"
    try:
        oauth = json.loads(path.read_text())["claudeAiOauth"]
        token, org = oauth["accessToken"], oauth["organizationUuid"]
        expires_at_ms = oauth["expiresAt"]
    except (OSError, ValueError, KeyError) as exc:
        raise SidebarError(f"no Claude login in {path}: {exc!r}") from exc
    if expires_at_ms <= time.time() * 1000:
        raise SidebarError("login token expired; start claude once to refresh it")
    return token, org


def fetch_sessions(token: str, org: str) -> list[dict]:
    """Return every non-archived session of the account, newest update first."""
    headers = {
        "Authorization": f"Bearer {token}",
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "ccr-byoc-2025-07-29",
        "x-organization-uuid": org,
    }
    sessions: list[dict] = []
    query = f"limit={PAGE_SIZE}"
    for _ in range(MAX_PAGES):
        request = urllib.request.Request(f"{API_URL}?{query}", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_S) as reply:
                page = json.load(reply)
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise SidebarError(f"sessions API failed: {exc!r}") from exc
        sessions += [s for s in page["data"] if s["session_status"] != ARCHIVED]
        if not page["has_more"]:
            break
        query = f"limit={PAGE_SIZE}&after_id={page['last_id']}"
    else:
        raise SidebarError(f"more than {MAX_PAGES} pages of sessions")
    return sorted(sessions, key=lambda s: s["updated_at"], reverse=True)


def parse_time(text: str) -> float:
    """Convert a UTC ISO-8601 timestamp to epoch seconds."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


class Transcript:
    """What a local transcript tells about its claude.ai session."""

    def __init__(self, uuid: str, first: float, last: float, bridge_ids: set[str]):
        self.uuid = uuid
        self.first = first
        self.last = last
        self.bridge_ids = bridge_ids


def read_transcript(path: Path) -> Transcript | None:
    """Read the first and last message time and bridge IDs from the file edges."""
    with path.open("rb") as file:
        head = [file.readline() for _ in range(HEAD_LINES)]
        file.seek(0, os.SEEK_END)
        file.seek(max(0, file.tell() - TAIL_BYTES))
        tail = file.read().splitlines()[1:]
    first = last = None
    bridge_ids: set[str] = set()
    for line in head + tail:
        try:
            record = json.loads(line)
        except ValueError:
            continue  # a cut line at a read edge, or a blank
        if record.get("type") == "bridge-session":
            bridge_ids.add(record["bridgeSessionId"])
        if isinstance(record.get("timestamp"), str):
            moment = parse_time(record["timestamp"])
            first = moment if first is None else min(first, moment)
            last = moment if last is None else max(last, moment)
    return Transcript(path.stem, first, last, bridge_ids) if first else None


def read_transcripts() -> list[Transcript]:
    """Read all top-level transcripts. Subagent transcripts sit one level deeper."""
    found = (read_transcript(p) for p in (CONFIG_DIR / "projects").glob("*/*.jsonl"))
    return [t for t in found if t]


def match(sessions: list[dict], transcripts: list[Transcript]) -> dict[str, str]:
    """Map session ID to local transcript UUID, each transcript used once."""
    matched: dict[str, str] = {}
    taken: set[str] = set()
    by_bridge = {
        SESSION_PREFIX + bridge_id.removeprefix(BRIDGE_PREFIX): t.uuid
        for t in transcripts
        for bridge_id in t.bridge_ids
    }
    for session in sessions:
        if session["id"] in by_bridge:
            matched[session["id"]] = by_bridge[session["id"]]
            taken.add(by_bridge[session["id"]])
    candidates = []
    for session in sessions:
        if session["id"] in matched or session["environment_kind"] != "bridge":
            continue
        created, updated = parse_time(session["created_at"]), parse_time(session["updated_at"])
        for t in transcripts:
            gap = min(abs(t.first - created), abs(t.last - updated))
            if gap <= MATCH_WINDOW_S and t.uuid not in taken:
                candidates.append((gap, session["id"], t.uuid))
    for _, session_id, uuid in sorted(candidates):
        if session_id not in matched and uuid not in taken:
            matched[session_id] = uuid
            taken.add(uuid)
    return matched


def main() -> int:
    try:
        sessions = fetch_sessions(*read_token())
    except SidebarError as exc:
        print(f"rc-sidebar: {exc}", file=sys.stderr)
        return 1
    matched = match(sessions, read_transcripts())
    for session in sessions:
        title = " ".join(session["title"].split())
        if session["id"] in matched:
            print(f"{matched[session['id']]}\t{session['connection_status']}\t{title}")
        else:
            print(f"rc-sidebar: no local transcript for {title!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
