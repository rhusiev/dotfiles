"""Shared state for reader escalations: parsing, storage and range matching.

A reader subagent ends every answer with an ESCALATE block naming the ranges it
could not judge at its level. Those ranges are stored per session so the main
agent is told about them even when the reader ran in the background, and so an
edit to an escalated file can be held until the main agent has read the range
itself
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from plan_state import ROOT, write_atomically

ESCALATIONS = ROOT / ".escalations"
READER_TYPES = frozenset({"bulk-reader", "careful-reader", "deep-reader"})
STATE_MAX_AGE_S = 30 * 86400
EDIT_MAX_DENIALS = 2

_HEADER = re.compile(
    r"^[\W\d_]*ESCALATE\b[*_#\s]*:?[*_\s]*(?P<rest>.*)$",
    re.IGNORECASE,
)
_ENTRY = re.compile(
    r"^\s*[-*\d.)]*\s*`?(?P<path>[^\s`:\[\]]*[./][^\s`:\[\]]*):"
    r"(?P<ranges>\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*)`?"
    r"\s*[-:]*\s*(?P<reason>.*)$",
)
_NONE = re.compile(r"^\W*none\b", re.IGNORECASE)
_ABSOLUTE = re.compile(r"(?<![\w.])(/[^\s`:,;()\[\]]+)")


def parse_block(message: str) -> list[dict] | None:
    """Escalations from a reader's final message.

    Returns:
        The entries (possibly empty for "ESCALATE: none"), or None when the
        message has no ESCALATE block at all
    """
    lines = message.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        header = _HEADER.match(lines[index])
        if header and _is_block_start(header.group("rest")):
            return _entries(header.group("rest"), lines[index + 1 :])
    return None


def _is_block_start(rest: str) -> bool:
    """Whether the text after ESCALATE opens a block, not a prose sentence."""
    return not rest.strip() or bool(_NONE.match(rest) or _ENTRY.match(rest))


def _entries(rest: str, following: list[str]) -> list[dict]:
    """Parse the entries of one ESCALATE block."""
    if _NONE.match(rest):
        return []
    entries = []
    for line in [rest, *following]:
        match = _ENTRY.match(line)
        if not match:
            continue
        for span in match.group("ranges").split(","):
            first, _, last = span.partition("-")
            start = int(first)
            entries.append(
                {
                    "path": match.group("path"),
                    "start": start,
                    "end": int(last) if last else start,
                    "reason": match.group("reason").strip(),
                },
            )
    return entries


def resolve(path: str, cwd: str, mentioned: str = "") -> str:
    """Absolute form of a path as the tools would see it.

    A relative path that does not exist under cwd is matched against the
    absolute paths named in ``mentioned`` (the reader's message), because
    readers often shorten a path they quoted in full elsewhere
    """
    candidate = Path(path).expanduser()
    if candidate.is_absolute():
        return str(candidate.resolve())
    joined = Path(cwd or ".") / candidate
    if not joined.exists():
        suffix = "/" + str(candidate).removeprefix("./")
        known = {match.rstrip(".") for match in _ABSOLUTE.findall(mentioned)}
        matches = {absolute for absolute in known if absolute.endswith(suffix)}
        if len(matches) == 1:
            return str(Path(matches.pop()).resolve())
    return str(joined.resolve())


def state_path(session_id: str) -> Path:
    """Where this session's escalations live."""
    return ESCALATIONS / f"{session_id}.json"


def load(session_id: str) -> list[dict]:
    """This session's stored escalations, or an empty list."""
    try:
        return json.loads(state_path(session_id).read_text())
    except (OSError, json.JSONDecodeError):
        return []


def save(session_id: str, entries: list[dict]) -> None:
    """Persist this session's escalations, dropping the file when empty."""
    if not entries:
        state_path(session_id).unlink(missing_ok=True)
        return
    write_atomically(state_path(session_id), json.dumps(entries).encode())


def prune_old() -> None:
    """Drop state left behind by sessions that ended long ago."""
    if not ESCALATIONS.is_dir():
        return
    cutoff = time.time() - STATE_MAX_AGE_S
    for entry in ESCALATIONS.glob("*.json"):
        if entry.stat().st_mtime < cutoff:
            entry.unlink(missing_ok=True)


def covers(entry: dict, offset: int | None, limit: int | None) -> bool:
    """Whether a read includes the entire escalated range."""
    if offset is None and limit is None:
        return True
    first = offset or 1
    if limit is None:
        return first <= entry["start"]
    return first <= entry["start"] and first + limit - 1 >= entry["end"]


def describe(entry: dict) -> str:
    """One line naming an escalated range and why."""
    return f"{entry['path']}:{entry['start']}-{entry['end']} ({entry['agent_type']}): {entry['reason']}"
