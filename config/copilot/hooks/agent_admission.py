"""Count Copilot work admitted through the tool lifecycle hooks."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import agent_caps

WORK_TOOLS = {"Agent", "write_agent", "create_session"}
REPORT_PURPOSES = {"progress", "handoff", "needs_input", "error"}
SUBAGENT_TERMINAL = {"subagent.completed", "subagent.failed", "subagent.idle"}
SESSION_TERMINAL = {"session.idle", "session.shutdown"}
SESSION_ACTIVE = {
    "session.start", "session.resume", "user.message",
    "assistant.turn_start", "tool.execution_start",
}
TRANSCRIPT_TAIL_BYTES = 1024 * 1024
SESSION_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def identifier(value: object) -> str:
    """Return a string identifier or an empty string."""
    return value if isinstance(value, str) else ""


def session_id(value: object) -> str:
    """Match raw and normalized Copilot session IDs."""
    return identifier(value).removeprefix("copilot-")


def call_id(event: dict) -> str:
    """Read the tool invocation ID where the host supplies it."""
    return identifier(event.get("toolCallId") or event.get("tool_use_id"))


def argument_key(tool: str, args: dict) -> str:
    """Pair callbacks without retaining the work prompt."""
    payload = json.dumps([tool, args], sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def transcript_path(session: str) -> Path:
    """Locate Copilot's event transcript for one session."""
    session = session_id(session)
    if not re.fullmatch(r"[\w-]+", session):
        raise ValueError("Missing or unsafe Copilot transcript session ID")
    return agent_caps.USER_HOME / ".copilot/session-state" / session / "events.jsonl"


def events(path: Path, offset: int = 0) -> Iterator[dict]:
    """Read complete records from a bounded tail of the event transcript."""
    try:
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            start = max(offset, end - TRANSCRIPT_TAIL_BYTES)
            stream.seek(start)
            tail = stream.read(TRANSCRIPT_TAIL_BYTES)
    except OSError:
        return
    if start > offset:
        _, _, tail = tail.partition(b"\n")
    for line in tail.split(b"\n")[:-1]:
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(record, dict) and isinstance(record.setdefault("data", {}), dict):
            yield record


def reserves_work(tool: str, args: dict) -> bool:
    """Charge tasks, kickoff work and writes that can start a turn."""
    if tool == "Agent":
        return True
    if tool == "write_agent":
        return identifier(args.get("purpose")) not in REPORT_PURPOSES and bool(
            identifier(args.get("message")).strip()
        )
    return tool == "create_session" and bool(identifier(args.get("kickoff")).strip())


def created_session(response: dict, name: str) -> str:
    """Extract the ID from a structured creation result or desktop receipt."""
    if target := session_id(response.get("sessionId") or response.get("session_id")):
        return target if re.fullmatch(r"[\w-]+", target) else ""
    content = identifier(response.get("textResultForLlm") or response.get("content"))
    title = re.escape(name) if name else r"[^'\n]*"
    match = re.match(rf"Created session '{title}' \(id: ({SESSION_UUID})\)", content)
    if match:
        return match[1]
    try:
        result = json.loads(content)
    except ValueError:
        return ""
    return created_session(result, name) if isinstance(result, dict) and (
        "sessionId" in result or "session_id" in result
    ) else ""


def task_matches(slot: dict, records: list[dict]) -> set[str]:
    """Find a task's invocation ID from its reservation or tool start event."""
    if call := slot.get("call"):
        return {call}
    matching_calls = set()
    for record in records:
        data = record["data"]
        args = data.get("arguments")
        if (record.get("type") == "tool.execution_start" and data.get("toolName") == "task"
                and isinstance(args, dict)
                and argument_key("Agent", args) == slot.get("digest")
                and data.get("toolCallId")):
            matching_calls.add(data["toolCallId"])
    return matching_calls if len(matching_calls) == 1 else set()


def agent_event(slot: dict, records: list[dict]) -> dict:
    """Find the last state observed for this invocation or idle write target."""
    if slot["task"] == "Agent":
        invocations = task_matches(slot, records)
    else:
        call = slot.get("call")
        invocations = {call} if call else set()
    agent = slot.get("agent")
    result = {}
    for record in records:
        kind = record.get("type")
        if kind != "subagent.started" and kind not in SUBAGENT_TERMINAL:
            continue
        if record["data"].get("toolCallId") in invocations:
            agent = record.get("agentId") or agent
            result = record
        elif agent and record.get("agentId") == agent and (
            result or kind == "subagent.started"
        ):
            # A resumed write needs its own start or call match.
            result = record
    return result


def launch_target(slot: dict, records: list[dict]) -> str:
    """Find the new session even when the post-tool result was elided."""
    if target := slot.get("target_session"):
        return target
    if not slot.get("call"):
        return ""
    for record in reversed(records):
        data = record["data"]
        if (record.get("type") == "tool.execution_complete"
                and data.get("toolCallId") == slot["call"] and data.get("success") is True
                and isinstance(data.get("result"), dict)):
            return created_session(data["result"], slot.get("name", ""))
    return ""


def session_idle(target: str) -> bool:
    """Check for explicit idle or shutdown after the last top-level activity."""
    state = None
    for record in events(transcript_path(target)):
        if record.get("agentId"):
            continue
        kind = record.get("type")
        if kind in SESSION_ACTIVE or kind in SESSION_TERMINAL:
            state = kind
    return state in SESSION_TERMINAL


def read_slot_events(slot: dict, path: Path) -> list[dict]:
    """Ignore transcript history that predates a reservation."""
    offset = slot.get("offset", 0) if slot.get("transcript") == str(path) else 0
    return list(events(path, offset))


def slot_events(slot: dict) -> list[dict]:
    """Use the host transcript when available, including for legacy entries."""
    transcript = slot.get("transcript")
    path = Path(transcript) if transcript else transcript_path(slot["owner"])
    return read_slot_events(slot, path)


def reconcile(slots: dict) -> None:
    """Release Copilot reservations with terminal transcript evidence."""
    released = []
    for key, slot in slots.items():
        if slot["kind"] != "copilot" or not slot.get("owner"):
            continue
        records = slot_events(slot)
        if slot["task"] == "create_session":
            target = launch_target(slot, records)
            done = bool(target and session_idle(target))
        elif slot["task"] == "Agent" or (slot["task"] == "write_agent" and "offset" in slot):
            done = agent_event(slot, records).get("type") in SUBAGENT_TERMINAL
        else:
            continue
        if done:
            released.append(key)
    if released:
        for key in released:
            del slots[key]
        agent_caps.save_slots(slots)


def holds_agent(slots: dict, owner: str, agent: str) -> bool:
    """Check if the write target already holds a reservation."""
    if not agent:
        return False
    for slot in slots.values():
        if slot["kind"] != "copilot" or slot.get("owner") != owner:
            continue
        if slot.get("agent") == agent:
            return True
        if slot["task"] == "Agent":
            latest = agent_event(slot, slot_events(slot))
            if latest.get("type") == "subagent.started" and latest.get("agentId") == agent:
                return True
    return False


def reserve(event: dict) -> str | None:
    """Reserve work after other pre-tool gates allow it."""
    tool, args = event["tool_name"], event["tool_input"]
    if not reserves_work(tool, args):
        return None
    owner = event["session_id"]
    path = event_path(event)
    agent = identifier(args.get("agent_id") or args.get("agentId"))
    with agent_caps.slot_lock():
        caps = agent_caps.load_caps()
        slots = agent_caps.admission_slots(caps)
        reconcile(slots)
        if tool == "write_agent" and holds_agent(slots, owner, agent):
            return None
        call = call_id(event)
        key = f"{owner}:{call or uuid4().hex}"
        if key in slots:
            return "This Copilot request already holds a slot."
        refusal = agent_caps.slot_refusal("copilot", caps, slots)
        if refusal:
            return refusal
        offset = 0
        if tool == "write_agent":
            try:
                offset = path.stat().st_size
            except FileNotFoundError:
                pass
        slots[key] = {
            **agent_caps.new_slot("copilot", tool),
            "owner": owner, "agent": agent if tool == "write_agent" else "",
            "name": identifier(args.get("name")), "call": call,
            "digest": argument_key(tool, args),
            "transcript": str(path), "offset": offset,
            "synchronous": tool == "Agent" and args.get("mode") in (None, "sync"),
        }
        agent_caps.save_slots(slots)
    return None


def matching_request(slots: dict, event: dict) -> str | None:
    """Pair by call ID or the newest unmatched reservation with the same digest."""
    owner, tool = event["session_id"], event["tool_name"]
    call = call_id(event)
    key = f"{owner}:{call}"
    if call and key in slots and slots[key]["task"] == tool:
        return key
    digest = argument_key(tool, event["tool_input"])
    for key, slot in reversed(slots.items()):
        if (slot.get("owner") == owner and slot["task"] == tool and not slot.get("accepted")
                and (not call or not slot.get("call"))
                and (slot.get("digest") == digest or key == f"{owner}:{digest}")):
            return key
    return None


def after_tool(event: dict, *, failed: bool = False) -> None:
    """Release failed work or a completed synchronous task."""
    tool = event["tool_name"]
    if tool not in WORK_TOOLS or (
        tool == "write_agent" and identifier(event["tool_input"].get("purpose")) in REPORT_PURPOSES
    ):
        return
    response = event.get("tool_response")
    response = response if isinstance(response, dict) else {}
    result = response.get("resultType") or response.get("result_type")
    failed = failed or event.get("success") is False or result in {"failure", "error", "denied"}
    if not failed and result != "success" and event.get("success") is not True:
        return
    with agent_caps.slot_lock():
        slots = agent_caps.load_slots()
        if (key := matching_request(slots, event)) is None:
            return
        slot = slots[key]
        legacy_sync = tool == "Agent" and event["tool_input"].get("mode") == "sync"
        if failed or slot.get("synchronous", legacy_sync):
            del slots[key]
        else:
            slot["accepted"] = True
            slot["call"] = slot.get("call") or call_id(event)
            if tool == "create_session":
                slot["target_session"] = created_session(response, slot.get("name", ""))
        agent_caps.save_slots(slots)


def event_path(event: dict) -> Path:
    """Use the host transcript path when the callback supplies one."""
    path = event.get("transcriptPath") or event.get("transcript_path")
    return Path(path) if path else transcript_path(event["session_id"])


def stop_subagent(event: dict) -> None:
    """Release a task only when the stop identifies its invocation."""
    agent = identifier(event["agent_id"])
    call = call_id(event)
    path = event_path(event)
    with agent_caps.slot_lock():
        slots = agent_caps.load_slots()
        matches = []
        for key, slot in slots.items():
            if slot.get("owner") != event["session_id"] or slot["task"] != "Agent":
                continue
            latest = agent_event(slot, read_slot_events(slot, path))
            if (call and slot.get("call") == call) or (agent and latest.get("agentId") == agent):
                matches.append(key)
        if len(matches) == 1:
            del slots[matches[0]]
            agent_caps.save_slots(slots)


def stop_session(event: dict) -> None:
    """Release the kickoff for a session created by a counted tool call."""
    target = session_id(event["session_id"])
    with agent_caps.slot_lock():
        slots = agent_caps.load_slots()
        for key, slot in slots.items():
            if slot["kind"] != "copilot" or slot["task"] != "create_session":
                continue
            if launch_target(slot, slot_events(slot)) == target:
                del slots[key]
                agent_caps.save_slots(slots)
                return
