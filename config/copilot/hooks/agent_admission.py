"""Count Copilot work admitted through the tool lifecycle hooks."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from uuid import uuid4

import agent_caps

SUBAGENT_TERMINAL = {"subagent.completed", "subagent.failed"}
TRANSCRIPT_TAIL_BYTES = 1024 * 1024
SESSION_DISPATCH = {"create_session", "send_session_message"}
SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def call_id(event: dict) -> str:
    """Read the invocation ID where the host supplies it."""
    native, alternate = event.get("toolCallId"), event.get("tool_use_id")
    if native is not None and alternate is not None and native != alternate:
        return ""
    value = native if native is not None else alternate
    return value if isinstance(value, str) else ""


def transcript_path(session: str) -> Path:
    """Locate the canonical event transcript for one Copilot session."""
    session = session.removeprefix("copilot-")
    if not re.fullmatch(r"[\w-]+", session):
        raise ValueError("Missing or unsafe Copilot transcript session ID")
    return agent_caps.USER_HOME / ".copilot/session-state" / session / "events.jsonl"


def transcript_position(path: Path) -> dict:
    """Record the file identity and end offset before the tool runs."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return {}
    return {"device": info.st_dev, "inode": info.st_ino, "offset": info.st_size}


def transcript_tail(slot: dict) -> bytes:
    """Read full lines from the pinned transcript or a late transcript."""
    position = slot.get("position")
    if position is None or not slot.get("call"):
        return b""
    path = transcript_path(slot["owner"])
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if position and (info.st_dev, info.st_ino) != (
                position["device"], position["inode"],
            ):
                return b""
            offset = position.get("offset", 0)
            start = max(offset, info.st_size - TRANSCRIPT_TAIL_BYTES)
            if info.st_size <= start:
                return b""
            if start:
                stream.seek(start - 1)
            aligned = start == 0 or stream.read(1) == b"\n"
            tail = stream.read(info.st_size - start)
    except FileNotFoundError:
        return b""
    return tail if aligned else tail.partition(b"\n")[2]


def terminal(slot: dict) -> bool:
    """Require a start and a terminal event for the same call and agent."""
    if slot["task"] in SESSION_DISPATCH:
        return False
    agent = None
    state = None
    has_execution_start = bool(slot.get("position"))
    tool = "task" if slot["task"] == "Agent" else slot["task"]
    for line in transcript_tail(slot).split(b"\n")[:-1]:
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            return False
        data = record.get("data") if isinstance(record, dict) else None
        if not isinstance(data, dict) or data.get("toolCallId") != slot["call"]:
            continue
        kind, observed = record.get("type"), record.get("agentId")
        if kind == "tool.execution_start" and data.get("toolName") == tool:
            has_execution_start = True
        if not has_execution_start:
            continue
        if kind != "subagent.started" and kind not in SUBAGENT_TERMINAL:
            continue
        if not isinstance(observed, str) or not observed or (
            slot.get("agent") and observed != slot["agent"]
        ):
            return False
        if kind == "subagent.started":
            if agent and agent != observed:
                return False
            agent, state = observed, kind
        elif observed == agent and kind in SUBAGENT_TERMINAL:
            state = kind
    return state in SUBAGENT_TERMINAL


def dispatch_refusal(event: dict) -> str | None:
    """Limit queued turns to identifiable requests on the local host."""
    tool, args = event["tool_name"], event["tool_input"]
    if not call_id(event):
        return f"{tool} needs a tool call ID to reserve an agent slot."
    if tool == "create_session":
        if args.get("schedule") is not None:
            return "Scheduled child turns do not have a supported admission path."
        if (args.get("execution_location", "local") != "local" or args.get("detached")
                or args.get("coordinate_with_creator") is False):
            return "Start a coordinated local child session."
    elif not isinstance(args.get("session_id"), str) or not SESSION_ID.fullmatch(
        args["session_id"],
    ):
        return "Send work to a session by its full ID."
    return None


def reserve(event: dict) -> str | None:
    """Charge each invocation that can start a turn."""
    tool, args = event["tool_name"], event["tool_input"]
    if tool == "create_session" and not args.get("kickoff") and args.get("schedule") is None:
        return None
    if tool in SESSION_DISPATCH:
        refusal = dispatch_refusal(event)
        if refusal:
            return refusal
    elif tool not in {"Agent", "write_agent"}:
        return None
    owner = event["session_id"]
    call = call_id(event)
    key = f"{owner}:{call or uuid4().hex}"
    with agent_caps.slot_lock():
        caps = agent_caps.load_caps()
        slots = agent_caps.load_slots()
        if key in slots:
            return "This Copilot request already holds a slot."
        remaining = {
            key: slot for key, slot in slots.items()
            if slot["kind"] != "copilot" or not terminal(slot)
        }
        target = args["session_id"] if tool == "send_session_message" else None
        if target and any(slot.get("target") == target for slot in remaining.values()):
            return f"Session {target} already has a queued-turn reservation."
        refusal = agent_caps.slot_refusal("copilot", caps, remaining)
        if refusal:
            return refusal
        position = None if tool in SESSION_DISPATCH else transcript_position(transcript_path(owner))
        remaining[key] = {
            **agent_caps.new_slot("copilot", tool),
            "owner": owner, "call": call,
            "agent": (args.get("agent_id") or args.get("agentId")) if tool == "write_agent" else None,
            "target": target,
            "position": position,
            "synchronous": tool == "Agent" and args.get("mode") == "sync",
        }
        agent_caps.save_slots(remaining)
    return None


def after_tool(event: dict, *, failed: bool = False) -> None:
    """Release a synchronous task on confirmed completion of its own call."""
    call = call_id(event)
    if failed or not call or event["tool_name"] != "Agent" or (
        event["tool_input"].get("mode") != "sync"
    ):
        return
    response = event.get("tool_response")
    result = response.get("resultType") if isinstance(response, dict) else None
    if event.get("success") is False or result != "success":
        return
    key = f"{event['session_id']}:{call}"
    with agent_caps.slot_lock():
        slots = agent_caps.load_slots()
        slot = slots.get(key)
        if slot and slot["kind"] == "copilot" and slot["task"] == "Agent" and (
            slot.get("synchronous") and "position" in slot and slot.get("call") == call
        ):
            del slots[key]
            agent_caps.save_slots(slots)
