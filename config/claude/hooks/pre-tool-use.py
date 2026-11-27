#!/usr/bin/env python3
"""Require the session plan read, refuse blocking waits and unchecked pushes.

An instruction can be overlooked; a wall cannot. SessionStart arms a gate
whenever a plan is bound, and this hook denies tool calls until one of them
names the plan file. That turns "re-read the plan after compaction" from a rule
the agent has to remember into the only move available

The gate fails open on purpose. A deadlocked session is worse than the bug it
prevents, so it arms only when a plan is actually bound, disarms itself after a
few refused batches and after an hour, and treats any internal error as
permission to proceed. The worst case is one wasted round trip. Refusals of one
parallel batch count once, so a single batch cannot spend every denial
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from plan_state import (  # noqa: E402
    GATE_BATCH_WINDOW_S,
    GATE_MAX_AGE_S,
    GATE_MAX_DENIALS,
    disarm_gate,
    load_gate,
    write_atomically,
)
from plan_state import gate_path as gate_file  # noqa: E402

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


def mentions(payload: object, needle: str) -> bool:
    """Whether a tool input names this path anywhere inside it.

    The input is walked rather than string-matched as a whole, so a Read with
    ``file_path`` and a Bash with ``cat <path>`` both satisfy the gate. That is
    deliberate: the point is a forcing function, not an adversarial control.
    """
    if isinstance(payload, str):
        return needle in payload
    if isinstance(payload, dict):
        return any(mentions(value, needle) for value in payload.values())
    if isinstance(payload, list):
        return any(mentions(value, needle) for value in payload)
    return False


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
        f"Read it now, and nothing else first: cat {plan}",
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
        "truncates, so it was never sent. This gate clears as soon as a tool "
        "call names the plan path.",
    )
    return " ".join(lines)


def main() -> None:
    """Allow or deny one tool call, failing open on anything unexpected."""
    event = json.load(sys.stdin)
    if has_unchecked_push(event):
        deny(unchecked_push_reason())
        return
    if event.get("agent_id"):
        return
    if has_long_wait(event):
        deny(long_wait_reason())
        return
    if has_blocking_sleep(event):
        deny(blocking_sleep_reason(event))
        return
    session_id = event.get("session_id", "")
    gate = load_gate(session_id)
    if gate is None or "plan" not in gate:
        return

    now = datetime.now().timestamp()
    age_s = now - gate.get("armed_at", 0)
    if age_s > GATE_MAX_AGE_S:
        disarm_gate(session_id)
        return

    if mentions(event.get("tool_input"), gate["plan"]):
        disarm_gate(session_id)
        return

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
        return

    gate["denials"] = denials
    if not same_batch:
        gate["batch_started_at"] = now
    write_atomically(gate_file(session_id), json.dumps(gate).encode())
    deny(denial_reason(gate))


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001 - a broken gate must never block work
        sys.exit(ALLOW)
