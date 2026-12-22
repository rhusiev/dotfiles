"""Count Copilot work admitted through the tool lifecycle hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import agent_caps
import desktop_proof

SUBAGENT_TERMINAL = {"subagent.completed", "subagent.failed"}
TRANSCRIPT_TAIL_BYTES = 1024 * 1024
OWNER_LOOKUP_MAX_AGE_S = 60
WRITE_REQUEST_LOOKBACK_BYTES = 64 * 1024
SUBAGENT_SCAN_BYTES = 64 * TRANSCRIPT_TAIL_BYTES
DESKTOP_TRANSCRIPT_BYTES = 8 * TRANSCRIPT_TAIL_BYTES
DESKTOP_SCAN_BUDGET_S = 2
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
DESKTOP_PROJECT_REJECTION = "Project '{}' was not found"
DESKTOP_REJECTED_CALL = (
    "tool.execution_start", "external_tool.requested", "tool.execution_complete",
)
DESKTOP_REJECTION_SCAN_BYTES = 64 * TRANSCRIPT_TAIL_BYTES
DESKTOP_REJECTION_LOOKBACK_BYTES = 64 * 1024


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
                end = min(info.st_size, offset + SUBAGENT_SCAN_BYTES)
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


def write_request(data: dict, call: str, agent: str) -> dict | None:
    """Select the exact invocation, not the first tool of a parallel batch."""
    tools = data.get("toolRequests")
    if not isinstance(tools, list) or not all(
        isinstance(t, dict) and t.get("toolCallId") for t in tools
    ):
        return None
    matching = [t for t in tools if t["toolCallId"] == call]
    if len(matching) != 1 or matching[0].get("name") != "write_agent":
        return None
    args = matching[0].get("arguments")
    if (not isinstance(args, dict)
            or (args.get("agent_id") or args.get("agentId")) != agent):
        return None
    # Delivery names the assistant message, not the individual invocation.
    for other in tools:
        if other is matching[0] or other.get("name") != "write_agent":
            continue
        peer = other.get("arguments")
        if (not isinstance(peer, dict)
                or (peer.get("agent_id") or peer.get("agentId")) == agent):
            return None
    return args


def steering_origin(
    slot: dict, steering: dict, scan: dict, deadline: float,
) -> str | None:
    """Resume a bounded backwards search for the receiving task's initial input."""
    task = steering.get("parentAgentTaskId")
    if not isinstance(task, str) or not task:
        raise ValueError("No receiving task")
    position = slot["position"]
    agent = slot["agent"]
    end = scan.get("back", position["offset"])
    limit = max(0, end - SUBAGENT_SCAN_BYTES)
    with transcript_path(slot["owner"]).open("rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino) != (position["device"], position["inode"]):
            raise ValueError("Replaced transcript")
        while end > limit and time.monotonic() < deadline:
            start = max(limit, end - TRANSCRIPT_TAIL_BYTES)
            stream.seek(start)
            chunk = stream.read(end - start)
            # Re-read a split line on the next page. For a single large
            # record extend only to its start, never skip an input.
            while start and b"\n" not in chunk[:-1]:
                if start <= limit or time.monotonic() >= deadline:
                    scan["back"] = end
                    return None
                earlier = max(limit, start - TRANSCRIPT_TAIL_BYTES)
                stream.seek(earlier)
                chunk = stream.read(start - earlier) + chunk
                start = earlier
            if start:
                chunk = chunk.partition(b"\n")[2]
            end -= len(chunk)
            for line in reversed(chunk.splitlines()):
                if b'"user.message"' not in line or agent.encode() not in line:
                    continue
                event = json.loads(line)
                if event.get("type") != "user.message" or event.get("agentId") != agent:
                    continue
                data = event["data"]
                if data.get("hasSubmittedTask") is not True:
                    continue
                if data.get("parentAgentTaskId") != task:
                    if (data.get("delivery") == "idle" and data.get("interactionId")
                            and data["interactionId"] != steering["interactionId"]):
                        raise ValueError("Superseded turn")
                    continue
                if (data.get("interactionId") != steering["interactionId"]
                        or data.get("source") != steering["source"]):
                    raise ValueError("Different interaction or sender")
                if data.get("delivery") == "steering":
                    continue
                if data.get("delivery") != "idle" or not data.get("messageId"):
                    raise ValueError("Ambiguous task origin")
                scan.pop("back", None)
                return data["messageId"]
    if not end:
        raise ValueError("No matching task origin")
    scan["back"] = end
    return None


def _write_event(
    slot: dict, scan: dict, event: dict, before: bool, deadline: float,
) -> bool | None:
    """Return True for terminal proof, None to resume an incomplete origin scan."""
    kind, observed = event.get("type"), event.get("agentId")
    data = event["data"]
    agent = slot["agent"]
    if kind == "assistant.message" and observed is None:
        args = write_request(data, slot["call"], agent)
        if args is not None:
            if scan.get("request") or not before:
                raise ValueError("Ambiguous write request")
            scan["request"] = data.get("messageId")
            text = args.get("message")
            if isinstance(text, str) and text:
                scan["text_hash"] = hashlib.sha256(text.encode()).hexdigest()
    if before or not scan.get("request"):
        return False
    if (kind == "tool.execution_complete" and observed is None
            and data.get("toolCallId") == slot["call"]):
        if scan.get("accepted") or data.get("success") is not True:
            raise ValueError("Ambiguous acceptance")
        scan["accepted"] = data.get("interactionId")
    if (observed == agent and kind == "user.message"
            and data.get("causalDependencies") == [scan["request"]]):
        sender = f"agent-{slot['owner'].removeprefix('copilot-')}"
        if (not scan.get("accepted") or scan.get("message")
                or data.get("source") != sender or not data.get("messageId")
                or not data.get("interactionId")):
            raise ValueError("Ambiguous delivery")
        origin = data["messageId"]
        if "delivery" in data:
            text = data.get("content")
            if data.get("hasSubmittedTask") is not True or not isinstance(text, str):
                raise ValueError("No submitted input")
            if hashlib.sha256(text.encode()).hexdigest() != scan.get("text_hash"):
                raise ValueError("No matching submitted input")
            if data["delivery"] == "steering":
                origin = steering_origin(slot, data, scan, deadline)
                if not origin:
                    return None
            elif (data["delivery"] != "idle"
                  or data["interactionId"] != scan["accepted"]):
                raise ValueError("Wrong interaction")
            scan["confirmed"] = True
        elif data["interactionId"] != scan["accepted"]:
            raise ValueError("Wrong legacy interaction")
        scan.update(message=data["messageId"], origin=origin,
                    interaction=data["interactionId"])
    if (scan.get("message") and observed == agent and kind == "assistant.message"
            and data.get("interactionId") == scan["interaction"]
            and data.get("originatingMessageId") in (scan["message"], scan["origin"])
            and data.get("toolRequests") == []):
        if data.get("phase") == "final_answer":
            scan["reply"] = data.get("messageId")
        elif "phase" not in data and event.get("id") and data.get("turnId") is not None:
            scan["pending"] = [event["id"], data["turnId"], data.get("messageId")]
    if (scan.get("pending") and observed == agent and kind == "assistant.turn_end"
            and [event.get("parentId"), data.get("turnId")] == scan["pending"][:2]):
        scan["reply"] = scan.pop("pending")[2]
    if (scan.get("reply") and kind == "system.notification" and observed is None
            and data.get("causalDependencies") == [scan["reply"]]):
        notice = data.get("kind")
        return (isinstance(notice, dict) and notice.get("type") == "agent_idle"
                and notice.get("agentId") == agent)
    return False


def _native_terminal(slot: dict, scan: dict, event: dict, tool: str) -> bool:
    """A native terminal record counts only after a matching agent start."""
    data = event["data"]
    if data.get("toolCallId") != slot["call"]:
        return False
    kind = event.get("type")
    if kind == "tool.execution_start" and data.get("toolName") == tool:
        scan["started"] = True
    if not scan["started"] or kind not in SUBAGENT_TERMINAL | {"subagent.started"}:
        return False
    observed = event.get("agentId")
    expected = slot.get("agent") or slot.get("runtime_agent")
    if (not isinstance(observed, str) or not observed
            or expected and observed != expected):
        raise ValueError("Conflicting native agent identity")
    if kind == "subagent.started":
        slot["runtime_agent"] = observed
        return False
    return observed == slot.get("runtime_agent")


def terminal(
    slot: dict, delivered: set[tuple[str, str]] | None = None,
    *, deadline: float | None = None,
) -> bool:
    """Advance a pinned cursor, keeping delivery distinct from slot release.

    A busy transcript can grow by more than one scan window per turn. Resume
    only at complete records. Persist identifiers, not transcript content.
    """
    position = slot.get("position")
    if (slot.get("task") in SESSION_DISPATCH or not slot.get("call")
            or not isinstance(position, dict)):
        return False
    if deadline is None:
        deadline = time.monotonic() + DESKTOP_SCAN_BUDGET_S
    if time.monotonic() >= deadline:
        return False
    tool = "task" if slot["task"] == "Agent" else slot["task"]
    write = tool == "write_agent" and slot.get("agent") and bool(position)
    offset = position.get("offset", 0)
    if type(offset) is not int or offset < 0:
        return False
    scan = dict(slot.get("native_scan", {}))
    call = slot["call"].encode()
    agent = (slot.get("agent") or "").encode()
    try:
        with transcript_path(slot["owner"]).open("rb") as stream:
            info = os.fstat(stream.fileno())
            identity = [info.st_dev, info.st_ino]
            if (position and [position.get("device"), position.get("inode")] != identity
                    or scan.get("file", identity) != identity or offset > info.st_size):
                return False
            if not scan:
                start = max(0, offset - WRITE_REQUEST_LOOKBACK_BYTES)
                if start:
                    stream.seek(start - 1)
                    if stream.read(1) != b"\n":
                        stream.readline(offset - start)
                        start = stream.tell()
                scan.update(file=identity, cursor=start, started=bool(position))
            if scan["cursor"] > info.st_size:
                return False
            stream.seek(scan["cursor"])
            end = min(info.st_size, scan["cursor"] + SUBAGENT_SCAN_BYTES)
            while stream.tell() < end:
                if time.monotonic() >= deadline:
                    break
                line = stream.readline(end - stream.tell())
                if not line.endswith(b"\n"):
                    break
                before = stream.tell() <= offset
                if call in line or (write and (
                    agent in line and (b'"user.message"' in line
                                       or b'"assistant.message"' in line
                                       or b'"assistant.turn_end"' in line)
                    or b'"agent_idle"' in line
                )):
                    event = json.loads(line)
                    if isinstance(event.get("data"), dict):
                        if _native_terminal(slot, scan, event, tool):
                            return True
                        if write:
                            finished = _write_event(slot, scan, event, before, deadline)
                            if finished is None:
                                break
                            if finished:
                                return True
                scan["cursor"] = stream.tell()
            slot["native_scan"] = scan
            if (scan["cursor"] == info.st_size and scan.get("confirmed")
                    and delivered is not None):
                delivered.add((slot["owner"], slot["call"]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
    return False


def desktop_records(session: str, limit: int) -> bytes:
    """Read a bounded tail for parent call or status correlation."""
    path = transcript_path(session)
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            start = max(0, info.st_size - limit)
            if start:
                stream.seek(start - 1)
            aligned = start == 0 or stream.read(1) == b"\n"
            data = stream.read(info.st_size - start)
    except FileNotFoundError:
        return b""
    return data if aligned else data.partition(b"\n")[2]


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


def desktop_status_rows(reader: str) -> tuple[float, dict[str, dict]]:
    """Return identified sessions from the reader's last complete host status."""
    none = (0.0, {})
    raw = desktop_records(reader, TRANSCRIPT_TAIL_BYTES)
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
    return at, dict(zip(ids, rows))


def desktop_idle(owner: str, reader: str) -> DesktopStatus:
    """Filter the host snapshot to the dispatch owner's idle children."""
    at, rows = desktop_status_rows(reader)
    idle = {
        row["id"]: at for row in rows.values()
        if row.get("coordinating_creator_session_id") == owner.removeprefix("copilot-")
        and row.get("activity") == {"status": "idle"} and row.get("is_running") is False
        and row.get("awaiting_user_input") is False
        and row.get("awaiting_plan_approval") is False
        and not row.get("was_interrupted") and not row.get("last_error")
    }
    return at, idle, frozenset(rows)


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


def child_proof(slot: dict, runtime: str, message: str, *, deadline: float = 0.0) -> dict:
    def delivered(data: dict) -> bool:
        if slot["task"] == "send_session_message":
            return desktop_delivery(slot, data, message)
        owner = slot["owner"].removeprefix("copilot-")
        return (data.get("source") == f"agent-{owner}" and data.get("content") == message
                and data.get("hasSubmittedTask") is True)

    proof, reason = desktop_proof.scan(transcript_path(runtime), slot, runtime, message,
                                       delivered, desktop_time, deadline=deadline)
    if reason:
        slot["missing"] = reason
    elif proof.get("matches") != 1:
        slot["missing"] = "unique matching child delivery"
    else:
        slot["missing"] = "successful completion for delivered input"
    return proof


def json_identical(left: object, right: object) -> bool:
    """Compare JSON values by type and value: false is not 0, and 1 is not 1.0."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(json_identical(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(map(json_identical, left, right))
    return left == right


def desktop_call_records(slot: dict, raw: bytes) -> list[tuple[str, dict]] | None:
    """Root records of the reserved call in complete lines, or None if a matching line is not JSON."""
    needle, found = slot["call"].encode(), []
    for line in raw.split(b"\n")[:-1]:
        if needle not in line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            return None
        data = record.get("data") if isinstance(record, dict) else None
        if not isinstance(data, dict):
            return None
        if record.get("agentId") is None and data.get("toolCallId") == slot["call"]:
            found.append((record.get("type"), data))
    return found


def desktop_rejection_window(
    slot: dict,
) -> tuple[list[tuple[str, dict]], list[tuple[str, dict]]] | None:
    """Read bounded call records before and after the saved offset.

    Parse only lines that name the exact call. Unrelated transcript growth must not
    leave a proven pre-launch rejection charged forever.
    """
    position = slot.get("position")
    if not isinstance(position, dict):
        return None
    device, inode, offset = (position.get(name) for name in ("device", "inode", "offset"))
    if any(type(value) is not int for value in (device, inode, offset)) or offset < 0:
        return None
    try:
        with transcript_path(slot["owner"]).open("rb") as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != (device, inode):
                return None
            start = max(0, offset - DESKTOP_REJECTION_LOOKBACK_BYTES)
            if offset > info.st_size or info.st_size - start > DESKTOP_REJECTION_SCAN_BYTES:
                return None
            aligned = True
            if start:
                stream.seek(start - 1)
                aligned = stream.read(1) == b"\n"
            needle = slot.get("call", "").encode()
            before, after = [], []
            line_offset = start
            if not aligned:
                line = stream.readline()
                line_offset += len(line)
            while line := stream.readline():
                complete = line.endswith(b"\n")
                if needle in line:
                    try:
                        record = json.loads(line)
                    except (ValueError, UnicodeError):
                        return None
                    data = record.get("data") if isinstance(record, dict) else None
                    if not isinstance(data, dict) or data.get("toolCallId") != slot.get("call"):
                        continue
                    if record.get("agentId") is not None or not complete:
                        return None
                    data = {**data, "_admission_event_at": desktop_time(record)}
                    pair = (record.get("type"), data)
                    (before if line_offset < offset else after).append(pair)
                line_offset += len(line)
    except FileNotFoundError:
        return None
    return before, after


def desktop_project_rejection(slot: dict, key: str) -> bool:
    """Match the host's own lookup failure for the project this call requested.

    The host logs the request once, then fails it before any session exists, so the
    completion has no result and no receipt. The start may precede the saved offset.
    The request and the completion must follow it. The ledger key must name this row.
    """
    owner, call = slot.get("owner"), slot.get("call")
    if (slot.get("task") != "create_session" or not isinstance(owner, str) or not isinstance(call, str)
            or not call or key != f"{owner}:{call}" or not owner.startswith("copilot-")
            or not SESSION_ID.fullmatch(owner.removeprefix("copilot-"))):
        return False
    window = desktop_rejection_window(slot)
    if window is None:
        return False
    before, after = window
    seen = before + after
    if tuple(kind for kind, _ in seen) != DESKTOP_REJECTED_CALL or len(after) < 2:
        reserved_at = slot.get("reserved_at")
        timestamps = [data.get("_admission_event_at") for _, data in seen]
        if (
            len(after) >= 2
            or type(reserved_at) not in (int, float)
            or len(timestamps) != len(DESKTOP_REJECTED_CALL)
            or any(type(value) not in (int, float) for value in timestamps)
            or min(timestamps) < reserved_at - 10
            or max(timestamps) > reserved_at + 300
        ):
            return False
    (_, start), (_, request), (_, completion) = seen
    args = start.get("arguments")
    project = args.get("project_id") if isinstance(args, dict) else None
    if type(project) is not str or not SESSION_ID.fullmatch(project):
        return False
    error = {"code": "failure", "message": DESKTOP_PROJECT_REJECTION.format(project)}
    return (
        start.get("toolName") == "create_session" and request.get("toolName") == "create_session"
        and request.get("sessionId") == owner.removeprefix("copilot-")
        and request.get("hasHandler") is True
        and json_identical(request.get("arguments"), args)
        and completion.get("success") is False and completion.get("result") is None
        and json_identical(completion.get("error"), error)
    )


def desktop_terminal(
    slot: dict, snapshots: dict[tuple[str, str], DesktopStatus], reader: str,
    *, deadline: float = 0.0, key: str = "",
) -> bool:
    if not slot.get("call"):
        return False
    task = slot.get("task")
    if task in SESSION_DISPATCH:
        slot["missing"] = "matching host request and acceptance receipt"
    if task == "create_session":
        if desktop_project_rejection(slot, key):
            return True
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
        dispatch = desktop_dispatch(slot)
    else:
        return False
    if not dispatch:
        return False
    proof = child_proof(slot, *dispatch, deadline=deadline)
    if not proof or proof.get("matches") != 1 or proof.get("invalid"):
        return False
    if slot.get("to_coordinator"):
        return True  # Only the queue guard was held; the report arrived.
    if proof.get("superseded"):
        return True
    owner = slot["owner"]

    def snapshot(source: str) -> DesktopStatus:
        key = (owner, source)
        if key not in snapshots:
            snapshots[key] = desktop_idle(owner, source)
        return snapshots[key]

    read_at, idle, listed = snapshot(owner)
    runtime = dispatch[0]
    if reader != owner:
        peer_at, peer_idle, peer_listed = snapshot(reader)
        # A scoped peer list cannot prove archival. Only use an explicit row.
        if runtime in peer_listed and peer_at >= read_at:
            read_at, idle, listed = peer_at, peer_idle, peer_listed
    slot["missing"] = "fresh status naming the idle child and its coordinator, or owner archive evidence"
    if runtime not in idle and not (listed and runtime not in listed):
        return False
    if proof.get("done") or proof.get("ended_reply"):
        slot["missing"] = "status read after last child activity"
        return bool(proof.get("origin") and proof.get("interaction")
                    and proof["latest"] < idle.get(runtime, read_at))
    return False


def consumed_send(slot: dict) -> str | None:
    """Return the receiving runtime only for one proven delivery of this call."""
    dispatch = desktop_dispatch(slot)
    if not dispatch:
        slot["missing"] = "matching send and host acceptance receipt"
        return None
    proof = child_proof(slot, *dispatch)
    if proof.get("matches") != 1 or proof.get("invalid"):
        return None
    return dispatch[0]


def fresh_owner_lookup(owner: str, target: str) -> bool:
    """Verify the sender's latest host self-lookup for this new report only."""
    sender = owner.removeprefix("copilot-")
    if not SESSION_ID.fullmatch(sender) or sender == target:
        return False
    events = desktop_events(desktop_records(sender, TRANSCRIPT_TAIL_BYTES))
    for record, data in reversed(events):
        if record.get("type") != "tool.execution_start":
            continue
        if data.get("toolName") in {"get_session", "get_sessions_status"}:
            break
    else:
        return False
    call = data.get("toolCallId")
    if (data.get("toolName") != "get_session" or not isinstance(call, str) or not call
            or data.get("arguments") != {"project_session_id": sender}):
        return False
    pair = [(event, body) for event, body in events
            if body.get("toolCallId") == call
            and event.get("type") in {"tool.execution_start", "tool.execution_complete"}]
    if (len(pair) != 2 or pair[0][0] is not record
            or pair[1][0].get("type") != "tool.execution_complete"):
        return False
    end, result = pair[1]
    started, finished = desktop_time(record), desktop_time(end)
    now = time.time()
    if (started is None or finished is None
            or not now - OWNER_LOOKUP_MAX_AGE_S <= started <= finished <= now
            or result.get("success") is not True or result.get("error") is not None):
        return False
    payload = result.get("result")
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        return False
    try:
        row = json.loads(payload["content"])
    except ValueError:
        return False
    return (isinstance(row, dict) and row.get("id") == sender
            and row.get("creator_session_id") == target
            and row.get("coordinating_creator_session_id") == target)


def coordinator_report(slot: dict, parents: dict, snapshots: dict) -> bool:
    """Prove the return route from host receipts or status, never message text."""
    sender = slot["owner"].removeprefix("copilot-")
    target = slot.get("target")
    if not target:
        return False
    if slot.get("to_coordinator"):
        return True
    if parents.get(sender) != target:
        for reader in (target, sender):
            if reader not in snapshots:
                snapshots[reader] = desktop_status_rows(reader)[1]
            row = snapshots[reader].get(sender, {})
            if row.get("coordinating_creator_session_id") == target:
                break
        else:
            return False
    slot["to_coordinator"] = True
    return True


def copilot_capacity(slots: dict[str, dict]) -> dict[str, dict]:
    """Project dispatches onto workers. Keep ambiguous launches separately charged."""
    counted = {}
    workers = set()
    parents = {}
    aliases: dict[str, set[str]] = {}
    runtimes = {}
    snapshots = {}
    for key, slot in slots.items():
        if slot["kind"] != "copilot":
            continue
        if slot["task"] == "create_session" and (d := desktop_kickoff(desktop_call(slot))):
            runtimes[key] = d[0]
            parents[d[0]] = slot["owner"].removeprefix("copilot-")
        elif slot["task"] == "send_session_message" and (d := desktop_dispatch(slot)):
            runtimes[key] = d[0]
            aliases.setdefault(slot["target"], set()).add(d[0])

    for key, slot in slots.items():
        runtime = runtimes.get(key)
        if slot["kind"] == "copilot" and slot["task"] in {"Agent", "write_agent"}:
            agent = slot.get("runtime_agent") or slot.get("agent")
            if agent:
                runtime = (slot["owner"], agent)
        if slot["kind"] == "copilot" and slot["task"] == "send_session_message":
            if coordinator_report(slot, parents, snapshots):
                continue
            target = slot.get("target")
            if target:
                known = aliases.get(target, {target})
                if runtime is None and len(known) == 1:
                    runtime = next(iter(known))
        if runtime:
            if runtime in workers:
                continue
            workers.add(runtime)
        counted[key] = slot
    return counted


def remaining_slots(
    slots: dict, reader: str | None = None, *,
    delivered: set[tuple[str, str]] | None = None,
) -> dict:
    """Reconcile known terminal records; callers own the lock and persistence."""
    snapshots = {}
    deadline = time.monotonic() + DESKTOP_SCAN_BUDGET_S
    return {
        key: slot for key, slot in slots.items()
        if slot["kind"] != "copilot" or key.startswith("worker:") or not (
            terminal(slot, delivered, deadline=deadline) or desktop_terminal(
                slot, snapshots, reader or slot["owner"], deadline=deadline, key=key,
            )
        )
    }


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
    if (tool in {"create_session", "open_pr_session", "open_issue_session"}
            and args.get("coordinate_with_creator") is not False and not args.get("detached")
            and args.get("notify_on_idle") != "always"):
        return 'Set notify_on_idle="always" so follow-up turns also notify the coordinator.'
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
    agent = (args.get("agent_id") or args.get("agentId")) if tool == "write_agent" else None
    if tool == "write_agent" and (not isinstance(agent, str) or not agent
                                  or "agent_ids" in args or "scope" in args):
        return "Send to one identified native worker per call."
    key = f"{owner}:{call or uuid4().hex}"
    agent_caps.ensure_slots()
    with agent_caps.slot_lock():
        caps = agent_caps.load_caps()
        slots = agent_caps.load_slots()
        previous = json.dumps(slots)
        if key in slots:
            return "This Copilot request already holds a slot."
        delivered: set[tuple[str, str]] = set()
        remaining = remaining_slots(slots, owner, delivered=delivered)
        target = args["session_id"] if tool == "send_session_message" else None
        pending = {
            k: v for k, v in remaining.items()
            if (target and v.get("target") == target and not consumed_send(v))
            or (agent and v.get("owner") == owner and v.get("agent") == agent
                and not v.get("runtime_agent")
                and (owner, v.get("call")) not in delivered)
        }
        if pending:
            refusal = f"Worker {target or agent} already has a queued-turn reservation; delivery is unconfirmed."
            counted = pending
        else:
            candidate = {**agent_caps.new_slot("copilot", tool), "owner": owner,
                         "call": call, "target": target, "agent": agent, "position": {}}
            if target and fresh_owner_lookup(owner, target):
                candidate["to_coordinator"] = True
            counted = copilot_capacity({**remaining, key: candidate})
            adds_worker = key in counted
            counted.pop(key, None)
            refusal = agent_caps.slot_refusal("copilot", caps, counted, workers=agent_caps.WORKERS)
            if not adds_worker and caps.get("copilot", 0) > 0:
                refusal = None
            if refusal and any(
                slot["kind"] == "copilot" and slot.get("task") == "send_session_message"
                for slot in remaining.values()
            ):
                refusal += " If a Desktop child finished, read get_sessions_status before retrying."
        if refusal:
            details = [f"{s.get('owner') or 'headless worker'} {s.get('task')} {s.get('call') or '(no call ID)'}: "
                       f"{s.get('missing', 'matching terminal receipt')}"
                       for s in counted.values() if s["kind"] == "copilot"]
            if details:
                refusal += " Held: " + "; ".join(details)
            if json.dumps(remaining) != previous:
                agent_caps.save_slots(remaining)
            return refusal
        position = transcript_position(transcript_path(owner))
        remaining[key] = {
            **candidate,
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
