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
WRITE_REQUEST_LOOKBACK_BYTES = 64 * 1024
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


def transcript_window(slot: dict, *, around_write: bool = False) -> tuple[bytes, bytes]:
    """Read bounded full lines from the pinned or late transcript."""
    position = slot.get("position")
    if position is None or not slot.get("call"):
        return b"", b""
    path = transcript_path(slot["owner"])
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if position and (info.st_dev, info.st_ino) != (
                position["device"], position["inode"],
            ):
                return b"", b""
            offset = position.get("offset", 0)
            if around_write:
                # The host logs the parent request before the admission hook.
                start = max(0, offset - WRITE_REQUEST_LOOKBACK_BYTES)
                end = min(info.st_size, offset + TRANSCRIPT_TAIL_BYTES)
            else:
                start = max(offset, info.st_size - TRANSCRIPT_TAIL_BYTES)
                end = info.st_size
            if end <= start or info.st_size <= offset:
                return b"", b""
            if start:
                stream.seek(start - 1)
            aligned = start == 0 or stream.read(1) == b"\n"
            prefix = stream.read(offset - start) if around_write else b""
            tail = stream.read(end - max(start, offset))
    except FileNotFoundError:
        return b"", b""
    if prefix:
        if not prefix.endswith(b"\n"):
            return b"", b""
        return (prefix if aligned else prefix.partition(b"\n")[2]), tail
    return b"", (tail if aligned else tail.partition(b"\n")[2])


def is_single_write(data: dict, call: str, agent: str) -> bool:
    """Reject ambiguous attribution when an assistant message dispatches a batch."""
    tools = data.get("toolRequests")
    if not isinstance(tools, list) or len(tools) != 1 or not isinstance(tools[0], dict):
        return False
    tool = tools[0]
    args = tool.get("arguments")
    return (
        tool.get("name") == "write_agent" and tool.get("toolCallId") == call
        and isinstance(args, dict) and (args.get("agent_id") or args.get("agentId")) == agent
    )


def resumed_write_terminal(slot: dict) -> bool:
    """Match the dispatch, consumed input, final reply and host notice."""
    agent = slot.get("agent")
    if not agent or not slot.get("position") or not slot.get("call"):
        return False
    sender = f"agent-{slot['owner'].removeprefix('copilot-')}"
    request = interaction = message = reply = None
    prefix, tail = transcript_window(slot, around_write=True)
    first_post_admission = prefix.count(b"\n")
    for index, line in enumerate((prefix + tail).split(b"\n")[:-1]):
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            return False
        data = record.get("data") if isinstance(record, dict) else None
        if not isinstance(data, dict):
            continue
        kind, observed = record.get("type"), record.get("agentId")
        if (kind == "assistant.message" and observed is None
                and is_single_write(data, slot["call"], agent)):
            request = data.get("messageId")
        if index < first_post_admission:
            continue
        if (request and kind == "tool.execution_complete" and observed is None
                and data.get("toolCallId") == slot["call"] and data.get("success") is True):
            interaction = data.get("interactionId")
        if (interaction and observed == agent
                and data.get("interactionId") == interaction):
            if (kind == "user.message" and data.get("source") == sender
                    and data.get("causalDependencies") == [request]):
                message = data.get("messageId")
                reply = None
            elif (message and kind == "assistant.message"
                    and data.get("phase") == "final_answer"
                    and data.get("originatingMessageId") == message
                    and data.get("toolRequests") == []):
                reply = data.get("messageId")
        if (reply and kind == "system.notification" and observed is None
                and data.get("causalDependencies") == [reply]):
            notice = data.get("kind")
            if isinstance(notice, dict) and notice.get("type") == "agent_idle":
                return notice.get("agentId") == agent
    return False


def terminal(slot: dict) -> bool:
    """Require a start and a terminal event for the same call and agent."""
    if slot.get("task") in SESSION_DISPATCH or not slot.get("call"):
        return False
    agent = None
    state = None
    has_execution_start = bool(slot.get("position"))
    tool = "task" if slot["task"] == "Agent" else slot["task"]
    _, tail = transcript_window(slot)
    for line in tail.split(b"\n")[:-1]:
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
    return state in SUBAGENT_TERMINAL or (
        tool == "write_agent" and resumed_write_terminal(slot)
    )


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
            refusal = f"Session {target} already has a queued-turn reservation."
        else:
            refusal = agent_caps.slot_refusal("copilot", caps, remaining)
        if refusal:
            if remaining != slots:
                agent_caps.save_slots(remaining)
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
