"""Count Copilot work admitted through the tool lifecycle hooks."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import agent_caps

SUBAGENT_TERMINAL = {"subagent.completed", "subagent.failed"}
TRANSCRIPT_TAIL_BYTES = 1024 * 1024
WRITE_REQUEST_LOOKBACK_BYTES = 64 * 1024
DESKTOP_TRANSCRIPT_BYTES = 8 * TRANSCRIPT_TAIL_BYTES
# A child that worked for hours writes more than the tail bound. Its completion proof needs the whole file.
DESKTOP_COMPLETE_BYTES = 64 * TRANSCRIPT_TAIL_BYTES
DesktopStatus = tuple[float, dict[str, float], frozenset[str]]
SESSION_DISPATCH = {"create_session", "send_session_message"}
SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DESKTOP_RECEIPT = re.compile(
    rf"Message accepted for priority delivery to session [^\n]+\n"
    rf"Session ID: ({SESSION_ID.pattern})\.\s*",
)
DESKTOP_CREATE_RECEIPT = re.compile(
    rf'Created session "[^"\n]+" \(id: ({SESSION_ID.pattern})\) in project "[^"\n]+"\.\x20'
    r"Its kickoff is pending; the session is available now\. "
    r"Link to it with ghapp://sessions/\1\.\s*",
)
DESKTOP_ENVELOPE = re.compile(
    r"^<cross_session_message>\n(.*?)\n</cross_session_message>\n\n",
    re.MULTILINE | re.DOTALL,
)
DESKTOP_FOLDER_REJECTION = {
    "code": "failure",
    "message": "create_session workspace_type must be 'worktree' or 'branch', got 'folder'",
}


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


def desktop_records(
    session: str, limit: int, *, complete: bool = False, keep_header: bool = False,
    growing: bool = False,
) -> bytes:
    """Read whole records, optionally retaining the runtime identity with a bounded tail.

    A growing read serves a live transcript. It cuts at the last whole record
    instead of requiring an unchanged file, which suits proof of past events.
    """
    path = transcript_path(session)
    header = b""
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            start = max(0, info.st_size - limit)
            if start and complete:
                return b""
            if start:
                if keep_header:
                    header = stream.readline(WRITE_REQUEST_LOOKBACK_BYTES)
                    if not header.endswith(b"\n"):
                        return b""
                stream.seek(start - 1)
            aligned = start == 0 or stream.read(1) == b"\n"
            data = stream.read(info.st_size - start)
        if growing:
            data = data[: data.rfind(b"\n") + 1]
        elif complete or keep_header:
            current = path.stat()
            if (not os.path.samestat(info, current) or current.st_size != info.st_size
                    or current.st_mtime_ns != info.st_mtime_ns or not data.endswith(b"\n")):
                return b""
    except FileNotFoundError:
        return b""
    return header + (data if aligned else data.partition(b"\n")[2])


def desktop_events(raw: bytes, match: bytes = b"") -> list[tuple[dict, dict]]:
    """Decode root events. A malformed matching record invalidates the proof."""
    events = []
    try:
        for line in raw.split(b"\n")[:-1]:
            if match not in line:
                continue
            record = json.loads(line)
            if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
                return []
            if record.get("agentId") is None:
                events.append((record, record["data"]))
    except (ValueError, UnicodeError):
        return []
    return events


def desktop_time(record: dict) -> float | None:
    stamp = record.get("timestamp")
    if not isinstance(stamp, str) or not stamp.endswith("Z"):
        return None
    try:
        return datetime.fromisoformat(stamp[:-1] + "+00:00").timestamp()
    except ValueError:
        return None


def desktop_call(slot: dict) -> tuple[dict, dict] | None:
    """Find one start and one completion for the reserved call."""
    if slot.get("position") is None:
        raw = desktop_records(slot["owner"], DESKTOP_TRANSCRIPT_BYTES)
    else:
        prefix, tail = transcript_window(slot, around_write=True)
        raw = prefix + tail
    starts, results = [], []
    for record, data in desktop_events(raw, slot["call"].encode()):
        if data.get("toolCallId") != slot["call"]:
            continue
        if record.get("type") == "tool.execution_start":
            starts.append(data)
        elif record.get("type") == "tool.execution_complete":
            results.append(data)
    if len(starts) != 1 or len(results) != 1:
        return None
    if starts[0].get("toolName") != slot["task"]:
        return None
    return starts[0], results[0]


def desktop_dispatch(slot: dict) -> tuple[str, str] | None:
    """Match the reserved call to the runtime named in its acceptance receipt."""
    events = desktop_call(slot)
    if not events:
        return None
    start, completion = events
    args = start.get("arguments")
    result = completion.get("result")
    if (not isinstance(args, dict)
            or args.get("session_id") != slot.get("target")
            or not isinstance(args.get("message"), str) or not args["message"]
            or completion.get("success") is not True or not isinstance(result, dict)):
        return None
    content = result.get("content")
    receipt = DESKTOP_RECEIPT.fullmatch(content) if isinstance(content, str) else None
    return (receipt[1], args["message"]) if receipt else None


def desktop_kickoff(events: tuple[dict, dict] | None) -> tuple[str, str] | None:
    """Match the kickoff prompt and runtime identified by its exact host receipt."""
    if not events:
        return None
    start, completion = events
    args = start.get("arguments")
    result = completion.get("result")
    kickoff = args.get("kickoff") if isinstance(args, dict) else None
    prompt = kickoff.get("prompt") if isinstance(kickoff, dict) else None
    if (not isinstance(prompt, str) or not prompt
            or completion.get("success") is not True or not isinstance(result, dict)):
        return None
    content = result.get("content")
    receipt = DESKTOP_CREATE_RECEIPT.fullmatch(content) if isinstance(content, str) else None
    return (receipt[1], prompt) if receipt else None


def desktop_idle(owner: str) -> DesktopStatus:
    """Use the last complete status read, with its start time as a lower bound.

    Returns the read time, the idle children and every listed child. A child
    that finished and was archived is absent from the list.
    """
    none = (0.0, {}, frozenset())
    raw = desktop_records(owner, TRANSCRIPT_TAIL_BYTES)
    # The post-tool hook receives an elided result. The host writes the full
    # result after that hook ends.
    events = desktop_events(raw)
    request, at, results = None, None, []
    for record, data in events:
        if (record.get("type") == "tool.execution_start"
                and data.get("toolName") == "get_sessions_status"):
            request, at, results = data.get("toolCallId"), desktop_time(record), []
        elif (request and data.get("toolCallId") == request
                and record.get("type") == "tool.execution_complete"):
            results.append(data.get("result") if data.get("success") is True else None)
    if len(results) != 1:
        return none
    result = results[0]
    if at is None or not isinstance(result, dict) or not isinstance(result.get("content"), str):
        return none
    try:
        status = json.loads(result["content"])
    except ValueError:
        return none
    rows = status.get("sessions") if isinstance(status, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return none
    ids = [row.get("id") for row in rows]
    if not all(isinstance(value, str) for value in ids) or len(set(ids)) != len(ids):
        return none
    idle = {
        row["id"]: at for row in rows
        if row.get("coordinating_creator_session_id") == owner.removeprefix("copilot-")
        and row.get("activity") == {"status": "idle"} and row.get("is_running") is False
        and row.get("awaiting_user_input") is False
        and row.get("awaiting_plan_approval") is False
        and not row.get("was_interrupted") and not row.get("last_error")
    }
    return at, idle, frozenset(ids)


def desktop_delivery(slot: dict, data: dict, message: str) -> bool:
    """Read the call ID from the host envelope, never from the message body."""
    owner = slot["owner"].removeprefix("copilot-")
    text = data.get("transformedContent")
    if (data.get("source") != f"agent-{owner}" or data.get("content") != message
            or data.get("hasSubmittedTask") is not True or not isinstance(text, str)):
        return False
    envelope = DESKTOP_ENVELOPE.search(text)
    if not envelope or not text.startswith(message, envelope.end()):
        return False
    fields = envelope[1].splitlines()
    expected = {"from_session_id: ": owner, "source_tool_call_id: ": slot["call"]}
    return all(
        [line for line in fields if line.startswith(key)] == [key + value]
        for key, value in expected.items()
    )


def desktop_completed(
    slot: dict, runtime: str, message: str, idle_at: float,
) -> bool:
    """Require a successful task completion for the exact consumed interaction."""
    events = desktop_events(desktop_records(runtime, DESKTOP_COMPLETE_BYTES, complete=True))
    if (not events or events[0][0].get("type") != "session.start"
            or events[0][1].get("sessionId") != runtime):
        return False
    origin = interaction = completed_call = None
    autopilot_interaction = None
    can_resume = True
    requests = set()
    done = False
    kickoff = slot.get("task") == "create_session"
    first_input = True
    for record, data in events:
        kind = record.get("type")
        if kind in {"user.message", "assistant.turn_start", "session.task_complete"}:
            at = desktop_time(record)
            if at is None or at >= idle_at:
                return False
        if kind == "user.message":
            if origin:
                can_resume = can_resume and data.get("source") == "autopilot"
                autopilot_interaction = data.get("interactionId") if can_resume else None
            if kickoff:
                owner = slot["owner"].removeprefix("copilot-")
                delivered = (first_input and data.get("source") == f"agent-{owner}"
                             and data.get("content") == message
                             and data.get("hasSubmittedTask") is True)
            else:
                delivered = desktop_delivery(slot, data, message)
            first_input = False
            if delivered:
                if origin is not None or not data.get("messageId") or not data.get("interactionId"):
                    return False
                origin, interaction = data["messageId"], data["interactionId"]
        elif origin and (event_interaction := data.get("interactionId")) and (
            event_interaction in (interaction, autopilot_interaction)
        ):
            if kind == "assistant.message" and data.get("originatingMessageId") == origin:
                tools = data.get("toolRequests", [])
                if not isinstance(tools, list):
                    return False
                requests.update(
                    (event_interaction, request["toolCallId"]) for request in tools
                    if isinstance(request, dict) and request.get("name") == "task_complete"
                    and isinstance(request.get("toolCallId"), str)
                )
            elif (kind == "tool.execution_complete"
                    and (event_interaction, data.get("toolCallId")) in requests
                    and data.get("success") is True):
                if completed_call is not None or not isinstance(record.get("id"), str):
                    return False
                completed_call = record["id"]
        if (kind == "session.task_complete" and completed_call
                and record.get("parentId") == completed_call and data.get("success") is True):
            done = True
    return done


def desktop_terminal(slot: dict, snapshots: dict[str, DesktopStatus]) -> bool:
    if not slot.get("call"):
        return False
    task = slot.get("task")
    if task == "create_session":
        events = desktop_call(slot)
        if not events:
            return False
        start, completion = events
        args = start.get("arguments")
        if (
            isinstance(args, dict) and args.get("workspace_type") == "folder"
            and completion.get("success") is False and completion.get("result") is None
            and completion.get("error") == DESKTOP_FOLDER_REJECTION
        ):
            return True
        dispatch = desktop_kickoff(events)
        if not dispatch:
            return False
    elif task == "send_session_message":
        dispatch = None
    else:
        return False
    owner = slot["owner"]
    if owner not in snapshots:
        snapshots[owner] = desktop_idle(owner)
    read_at, idle, listed = snapshots[owner]
    if task == "send_session_message" and listed:
        dispatch = desktop_dispatch(slot)
    if not dispatch:
        return False
    runtime = dispatch[0]
    if runtime in idle:
        return desktop_completed(slot, *dispatch, idle[runtime])
    # An archived child leaves the status list. Its completion proof still has to predate the read.
    return bool(listed and runtime not in listed and desktop_completed(slot, *dispatch, read_at))


def copilot_capacity(slots: dict[str, dict]) -> dict[str, dict]:
    """Count a consumed message once when its runtime already holds a kickoff slot."""
    messages = [
        (key, slot) for key, slot in slots.items()
        if slot["kind"] == "copilot" and slot.get("task") == "send_session_message"
    ]
    if not messages:
        return slots
    kickoffs = {
        (slot["owner"], dispatch[0])
        for slot in slots.values()
        if slot["kind"] == "copilot" and slot.get("task") == "create_session"
        and (dispatch := desktop_kickoff(desktop_call(slot))) is not None
    }
    if not kickoffs:
        return slots
    counted = dict(slots)
    for key, slot in messages:
        dispatch = desktop_dispatch(slot)
        if not dispatch or (slot["owner"], dispatch[0]) not in kickoffs:
            continue
        runtime, message = dispatch
        events = desktop_events(desktop_records(runtime, DESKTOP_COMPLETE_BYTES, growing=True))
        if (events and events[0][0].get("type") == "session.start"
                and events[0][1].get("sessionId") == runtime
                and sum(record.get("type") == "user.message"
                        and desktop_delivery(slot, data, message)
                        for record, data in events) == 1):
            del counted[key]
    return counted


def dispatch_refusal(event: dict) -> str | None:
    """Limit queued turns to identifiable requests on the local host."""
    tool, args = event["tool_name"], event["tool_input"]
    if not call_id(event):
        return f"{tool} needs a tool call ID to reserve an agent slot."
    if tool == "create_session":
        if args.get("schedule") is not None:
            return "Scheduled child turns do not have a supported admission path."
        if args.get("workspace_type", "worktree") not in ("worktree", "branch"):
            return "Omit workspace_type or use 'worktree' or 'branch'."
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
        snapshots: dict[str, DesktopStatus] = {}
        remaining = {
            key: slot for key, slot in slots.items()
            if slot["kind"] != "copilot" or not (
                terminal(slot) or desktop_terminal(slot, snapshots)
            )
        }
        target = args["session_id"] if tool == "send_session_message" else None
        if target and any(slot.get("target") == target for slot in remaining.values()):
            refusal = (
                f"Session {target} already has a queued-turn reservation. "
                "If the child finished, read get_sessions_status before retrying."
            )
        else:
            refusal = agent_caps.slot_refusal("copilot", caps, remaining)
            if refusal:
                refusal = agent_caps.slot_refusal("copilot", caps, copilot_capacity(remaining))
            if refusal and any(
                slot["kind"] == "copilot" and slot.get("task") == "send_session_message"
                for slot in remaining.values()
            ):
                refusal += " If a Desktop child finished, read get_sessions_status before retrying."
        if refusal:
            if remaining != slots:
                agent_caps.save_slots(remaining)
            return refusal
        position = None if tool == "create_session" else transcript_position(transcript_path(owner))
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
