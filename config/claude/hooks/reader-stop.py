#!/usr/bin/env python3
"""Hold a reader subagent until it states its escalations, then store them.

A reader that says nothing about what it could not judge looks exactly like one
that judged everything. Requiring an explicit ESCALATE block - "none" included -
makes the omission visible: a missing block sends the reader back once to add
it. The stored entries are announced to the main agent by escalation-notify.py

Fails open: any error lets the subagent stop
"""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from escalation_state import (  # noqa: E402
    READER_TYPES,
    load,
    parse_block,
    prune_old,
    resolve,
    save,
)

try:
    from agent_caps import release_native
except ImportError:  # pragma: no cover - standalone reader use
    def release_native(owner: str, kinds: tuple = (), call: str | None = None) -> str:
        return ""

ALLOW = 0
MISSING_BLOCK_REASON = (
    "Your answer has no ESCALATE block. End it with 'ESCALATE: none', or with "
    "'ESCALATE:' followed by one line per range: '- absolute/path:start-end - "
    "reason'. Only your final message reaches the caller, so resend your complete "
    "answer with the block as its last section"
)


def started_by(event: dict) -> str:
    """Return the tool call that started a stopped Claude subagent, or "".

    Claude records it beside the subagent transcript.
    """
    transcript = event.get("agent_transcript_path")
    if not isinstance(transcript, str) or not transcript:
        return ""
    try:
        meta = json.loads(Path(transcript).with_suffix(".meta.json").read_text())
        return str(meta.get("toolUseId") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def main() -> None:
    """Free one native slot, then check a reader's final message."""
    event = json.load(sys.stdin)
    session_id = event.get("session_id") or ""
    if isinstance(session_id, str) and session_id:
        with contextlib.suppress(Exception):
            # Codex names no call, so free its oldest. A Claude slot without a
            # named call stays until the next admission reads the transcript.
            call = started_by(event)
            if call:
                release_native(session_id, call=call)
            else:
                release_native(session_id, kinds=("codex",))
    agent_type = event.get("agent_type")
    if agent_type not in READER_TYPES:
        return
    message = event.get("last_assistant_message") or ""
    entries = parse_block(message)
    if entries is None:
        if not event.get("stop_hook_active"):
            print(json.dumps({"decision": "block", "reason": MISSING_BLOCK_REASON}))
        return
    if not entries:
        return
    session_id = event["session_id"]
    cwd = event.get("cwd", "")
    stored = load(session_id)
    for entry in entries:
        entry.update(
            path=resolve(entry["path"], cwd, message),
            agent_type=agent_type,
            is_announced=False,
            denials=0,
        )
        stored.append(entry)
    save(session_id, stored)
    prune_old()


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001 - a broken check must never block work
        sys.exit(ALLOW)
