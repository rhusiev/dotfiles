#!/usr/bin/env python3
"""Return a denial when the admission check fails or runs past its deadline."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

CHECK_TIMEOUT_S = 10


def denial(backend: str, reason: str) -> dict:
    """Return a denial in the runtime's hook format."""
    decision = {"permissionDecision": "deny", "permissionDecisionReason": reason}
    if backend == "copilot":
        return decision
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision}}


def check(backend: str) -> dict:
    """Run the access checks in a process the watchdog can stop.

    A broken check never bricks an ordinary tool call: only turn-starting
    tools can be denied, and only with a reason. Counting stays exact
    because every native spawn still passes through reserve_native.
    """
    from agent_caps import (
        NATIVE_COUNTED,
        NATIVE_DENIED,
        reserve_native,
        tool_refusal,
    )

    event = json.load(sys.stdin)
    if not isinstance(event.get("tool_name"), str) or not event["tool_name"]:
        raise ValueError("Missing or invalid tool name")
    norm = event["tool_name"].removeprefix("functions.")
    counted = (
        norm in NATIVE_COUNTED.get(backend, ())
        or norm in NATIVE_DENIED.get(backend, ())
    )
    try:
        reason = tool_refusal(event)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        if counted:
            reason = f"Agent admission refused: {type(error).__name__}"
        else:
            print(f"agent-cap-hook: check failed open for {norm}: {error!r}",
                  file=sys.stderr)
            reason = None
    if reason is None:
        try:
            reason = reserve_native(backend, event)
        except (OSError, ValueError) as error:
            reason = f"Agent admission refused: {error}"
    return denial(backend, reason) if reason else {}


def supervise(backend: str, command: list[str]) -> dict:
    """Bound admission work, including imports, I/O and transcript scans."""
    try:
        completed = subprocess.run(
            [sys.executable, "-B", *command], check=True, stdout=subprocess.PIPE,
            timeout=CHECK_TIMEOUT_S,
        )
        envelope = json.loads(completed.stdout)
        decision = envelope.get("decision") if isinstance(envelope, dict) else None
        if not isinstance(decision, dict):
            raise ValueError("Missing completed admission decision")
        return decision
    except subprocess.TimeoutExpired:
        return denial(backend, "Agent admission check timed out. Retry the tool.")
    except ValueError as error:
        return denial(backend, f"Agent admission refused: {error}")
    except (OSError, subprocess.SubprocessError) as error:
        return denial(backend, f"Agent admission check failed ({type(error).__name__}).")


def main(argv: list[str]) -> None:
    """Run the check or its host-facing watchdog."""
    backend, *args = argv
    if args == ["--check"]:
        result = {"decision": check(backend)}
    else:
        command = (
            [args[0], "preToolUse", "--admission-check"] if backend == "copilot" else
            [str(Path(__file__)), backend, "--check"]
        )
        result = supervise(backend, command)
    print(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv[1:])
