#!/usr/bin/env python3
"""Require the session plan read, refuse blocking waits and unchecked pushes.

An instruction can be overlooked; a wall cannot. SessionStart arms a gate
whenever a plan is bound, and this hook denies tool calls until one of them
reads the whole plan file, verified byte for byte. Oversized plans must be
compacted first with bounded recovery tools

The full-read gate fails open after a few refused batches or an hour. Refusals
of one parallel batch count once. Internal errors also fail open
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from agent_caps import reserve_native, tool_refusal
from plan_state import (  # noqa: E402
    GATE_BATCH_WINDOW_S,
    GATE_MAX_AGE_S,
    GATE_MAX_DENIALS,
    disarm_gate,
    load_gate,
    write_atomically,
)
from plan_state import gate_path as gate_file  # noqa: E402
from plan_gate import (  # noqa: E402
    PLAN_MAX_BYTES,
    allows_compaction_tool,
    compaction_reason,
    is_plan_read,
    plan_size,
    record_read,
    save_gate,
    unread_summary,
)

ALLOW = 0
MAX_SYNC_SLEEP_S = 30
SLEEP_PREFIX = r"(?:^|[;&|()\n])\s*(?:/[\w./-]+/)?sleep"
SLEEP_INVOCATION = re.compile(SLEEP_PREFIX + r"(?:\s|$)")
SLEEP_COMMAND = re.compile(
    SLEEP_PREFIX + r"\s+"
    r"(?P<duration>\d+(?:\.\d+)?)(?P<unit>[smhd]?)(?=$|[\s;&|()])",
)
POLLING_LOOP = re.compile(
    r"\b(?:while|until)\b.*?\bdo\b(?P<body>.*?)\bdone\b", re.DOTALL,
)
SLEEP_UNITS_S = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
MAX_READ_WAIT_S = 60
MAX_SYNC_INITIAL_WAIT_S = 300
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
GIT_PUSH = re.compile(r"\bgit(?:\s+-[Cc]\s+\S+)*\s+push\b")
UNCHECKED_SEPARATOR = re.compile(r";|\|\||\n")


def has_blocking_sleep(event: dict) -> bool:
    """Check literal shell patterns, not shell syntax or execution semantics."""
    if event.get("tool_name") != "Bash":
        return False
    args = event.get("tool_input") or {}
    if event.get("_copilot_native_bash"):
        if args.get("mode") == "async":
            return False
    elif args.get("run_in_background") is True:
        return False
    command = args.get("command", "")
    for loop in POLLING_LOOP.finditer(command):
        if SLEEP_INVOCATION.search(loop["body"]):
            return True
    return any(
        float(match["duration"]) * SLEEP_UNITS_S[match["unit"]] > MAX_SYNC_SLEEP_S
        for match in SLEEP_COMMAND.finditer(command)
    )


def has_long_wait(event: dict) -> bool:
    """A Copilot read_bash or synchronous bash call that blocks for minutes."""
    args = event.get("tool_input") or {}
    if event.get("tool_name") == "read_bash":
        return _seconds(args.get("delay")) > MAX_READ_WAIT_S
    if event.get("_copilot_native_bash") and args.get("mode") != "async":
        return _seconds(args.get("initial_wait")) > MAX_SYNC_INITIAL_WAIT_S
    return False


def _seconds(value: object) -> float:
    """A numeric wait argument, or zero when it is absent or malformed."""
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def long_wait_reason() -> str:
    """Explain how to wait for a job without hiding incoming messages."""
    return (
        f"BLOCKED: read_bash delays above {MAX_READ_WAIT_S} s and synchronous "
        f"bash initial_wait above {MAX_SYNC_INITIAL_WAIT_S} s block this agent and "
        "hide incoming messages. Keep the job in an async shell, end the turn, and "
        "act on the completion notification. A quick status check may use a short "
        "read_bash delay. Shared rule: \"Never wait in a blocking call\"."
    )


def has_unchecked_push(event: dict) -> bool:
    """A git push that runs even when an earlier command in the call failed."""
    if event.get("tool_name") != "Bash":
        return False
    command = QUOTED.sub("''", (event.get("tool_input") or {}).get("command", ""))
    push = GIT_PUSH.search(command)
    return bool(push and UNCHECKED_SEPARATOR.search(command[: push.start()]))


def unchecked_push_reason() -> str:
    """Explain how to push only after a passing check."""
    return (
        "BLOCKED: this git push follows ';', '||' or a newline, so it runs even if "
        "an earlier check fails. Run the check, read its result, then push in its "
        "own call, or join the steps with '&&'. Shared rule: \"Never chain a push "
        "after a check\"."
    )


def blocking_sleep_reason(event: dict) -> str:
    """Explain how to receive completion without blocking the main agent."""
    option = (
        'mode: "async"' if event.get("_copilot_native_bash")
        else "run_in_background: true"
    )
    return (
        "BLOCKED: synchronous shell calls cannot sleep longer than 30 s "
        "or poll in a while/until loop containing sleep. "
        f"Run it as an async/background shell with {option}, end the turn, "
        "and get the completion notification. Shared rule: "
        '"Start a long job detached ... Wait on its PID in a background waiter"; '
        '"Prefer completion events to polling".'
    )


def deny(reason: str) -> None:
    """Refuse this tool call and tell the agent exactly how to clear the gate."""
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                },
            },
        ),
    )


def denial_reason(gate: dict) -> str:
    """The message the agent sees in place of its tool result."""
    plan = gate["plan"]
    tail = gate.get("tail")
    lines = [
        "BLOCKED: you have not read this session's plan from disk yet.",
        f"Read all of it now, and nothing else first: {plan}",
    ]
    if tail:
        lines.append(
            f"Then read {tail}, merge current task state into the plan, "
            "and delete that checkpoint.",
        )
    if gate.get("source") == "compact":
        lines.append(
            "This session was compacted. The plan file outranks the summary "
            "and outranks your recollection.",
        )
    lines.append(
        "The plan body is not in your context: the SessionStart channel "
        "truncates, so it was never sent. This gate clears only after verified, "
        "gap-free reads of the whole current version. A path mention, a partial "
        "or truncated read, or a read of an older version does not count. "
        + unread_summary(gate),
    )
    return " ".join(lines)


def pre_tool_refusal(event: dict) -> str | None:
    """Apply the shared pre-tool gates before charging a native launch."""
    refusal = tool_refusal(event)
    if refusal:
        return refusal
    if has_unchecked_push(event):
        return unchecked_push_reason()
    if event.get("agent_id"):
        return None
    if has_long_wait(event):
        return long_wait_reason()
    if has_blocking_sleep(event):
        return blocking_sleep_reason(event)
    session_id = event.get("session_id", "")
    gate = load_gate(session_id)
    if gate is None or "plan" not in gate:
        return None

    plan = Path(gate["plan"])
    size = plan_size(plan)
    now = datetime.now().timestamp()
    if size > PLAN_MAX_BYTES:
        if not gate.get("compaction_required"):
            gate["compaction_required"] = True
            save_gate(session_id, gate)
        if not allows_compaction_tool(event, plan):
            return f"BLOCKED: {compaction_reason(plan, size, session_id)}"
        return None

    if gate.pop("compaction_required", False):
        for key in ("pending", "coverage", "batch_started_at"):
            gate.pop(key, None)
        gate.update(armed_at=now, denials=0)
        save_gate(session_id, gate)

    age_s = now - gate.get("armed_at", 0)
    if age_s > GATE_MAX_AGE_S:
        disarm_gate(session_id)
        return None

    if is_plan_read(event, gate):
        record_read(event, gate)
        return None

    same_batch = now - gate.get("batch_started_at", 0) < GATE_BATCH_WINDOW_S
    denials = int(gate.get("denials", 0)) + (0 if same_batch else 1)
    if denials > GATE_MAX_DENIALS:
        disarm_gate(session_id)
        print(
            "PLAN READ GATE gave up after "
            f"{GATE_MAX_DENIALS} refused batches - proceeding unguarded. "
            f"You still have not read {gate['plan']}",
            file=sys.stderr,
        )
        return None

    gate["denials"] = denials
    if not same_batch:
        gate["batch_started_at"] = now
    write_atomically(gate_file(session_id), json.dumps(gate).encode())
    return denial_reason(gate)


def main(backend: str = "") -> None:
    """Allow or deny one tool call and charge native launches."""
    event = json.load(sys.stdin)
    refusal = pre_tool_refusal(event) or reserve_native(backend, event)
    if refusal:
        deny(refusal)


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else "")
    except BaseException:  # noqa: BLE001 - a broken gate must never block work
        sys.exit(ALLOW)
