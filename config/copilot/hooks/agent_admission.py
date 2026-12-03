"""Reserve Copilot turns across hook processes under one ledger lock."""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

import agent_caps
from plan_state import write_atomically

WORK_TOOLS = {"Agent", "write_agent", "send_session_message", "create_session"}
SESSION_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def identifier(value: object) -> str:
    """Return a nonempty string identifier, or an empty string."""
    return value if isinstance(value, str) else ""


def session_id(value: object) -> str:
    """Match raw and normalized Copilot session IDs."""
    return identifier(value).removeprefix("copilot-")


def call_id(event: dict) -> str:
    """Read the tool invocation ID where the host supplies it."""
    return identifier(event.get("toolCallId") or event.get("tool_use_id"))


def argument_key(tool: str, args: dict) -> str:
    """Pair legacy callbacks without retaining the work prompt."""
    payload = json.dumps([tool, args], sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def transcript_path(session: str) -> Path:
    """Locate Copilot's event transcript for one session."""
    return agent_caps.USER_HOME / ".copilot/session-state" / session_id(session) / "events.jsonl"


def request_key(event: dict) -> str:
    """Scope a tool call ID or legacy fingerprint to its parent session."""
    token = call_id(event) or argument_key(event["tool_name"], event["tool_input"])
    return f"{event['session_id']}:{token}"


def save(slots: dict) -> None:
    """Atomically replace the ledger while its lock is held."""
    write_atomically(agent_caps.SLOTS, json.dumps(slots, indent=1).encode())


def transcript_task(event: dict, agent: str) -> tuple[str, str, bool]:
    """Resolve the runtime agent ID to its task call and running state."""
    task, running = "", False
    if not agent:
        return task, "", running
    path = Path(event.get("transcriptPath") or event.get("transcript_path")
                or transcript_path(event["session_id"]))
    arguments = {}
    try:
        with path.open() as stream:
            for line in stream:
                is_task = '"tool.execution_start"' in line and '"task"' in line
                if not is_task and (agent not in line or '"subagent.' not in line):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                data = record.get("data") or {}
                kind = record.get("type")
                if is_task and data.get("toolName") == "task":
                    arguments[data.get("toolCallId")] = data.get("arguments")
                if record.get("agentId") != agent:
                    continue
                if kind == "subagent.started":
                    task = identifier(data.get("toolCallId"))
                    running = True
                elif kind in {"subagent.completed", "subagent.failed"}:
                    running = False
    except FileNotFoundError:
        pass
    args = arguments.get(task)
    legacy = argument_key("Agent", args) if isinstance(args, dict) else ""
    return task, legacy, running


def active_agent_key(event: dict, slots: dict, target: str) -> str | None:
    """Find the slot for the already-running turn that receives a write."""
    owner = event["session_id"]
    task, legacy, running = transcript_task(event, target)
    if running:
        for token in (task, legacy):
            if token and f"{owner}:{token}" in slots:
                return f"{owner}:{token}"
    return next((
        key for key, slot in slots.items()
        if slot.get("owner") == owner and slot.get("agent") == target
        and slot.get("accepted")
    ), None)


def reserve(event: dict) -> str | None:
    """Reserve work after other pre-tool gates allow it."""
    tool, args = event["tool_name"], event["tool_input"]
    if tool not in WORK_TOOLS:
        return None
    if tool == "create_session" and not (args.get("kickoff") or args.get("prompt")):
        return None
    if tool == "send_session_message" and (args.get("session_ids") or args.get("agent_ids")):
        return "Send work to one session at a time so each turn has a slot."
    key = request_key(event)
    agent = identifier(args.get("agent_id") or args.get("agentId"))
    target = session_id(args.get("session_id") or args.get("sessionId")
                        or args.get("targetSessionId"))
    with agent_caps.locked(agent_caps.SLOTS.with_suffix(".lock")):
        slots = agent_caps.load_slots()
        if key in slots:
            return "This Copilot request already holds a slot."
        if tool == "write_agent" and agent:
            active = active_agent_key(event, slots, agent)
            if active:
                slot = slots[active]
                if slot.get("pending_write"):
                    return "Wait for the pending write to this agent."
                slot["pending_write"] = key
                slot["agent"] = agent
                save(slots)
                return None
        if tool == "send_session_message" and target and any(
            slot.get("target_session") == target for slot in slots.values()
        ):
            return "This Copilot session already has work. Wait for its turn to stop."
        refusal = agent_caps.slot_refusal("copilot", slots)
        if refusal:
            return refusal
        slots[key] = {
            "kind": "copilot",
            "task": tool,
            "t": time.strftime("%d %b %H:%M"),
            "owner": event["session_id"],
            "agent": agent if tool == "write_agent" else "",
            "name": identifier(args.get("name")),
            "parent": event["agent_id"],
            "call": call_id(event),
            "target_session": target if tool == "send_session_message" else "",
            "timestamp": event.get("timestamp"),
        }
        save(slots)
    return None


def legacy_request_key(event: dict) -> str:
    """Identify a request whose pre-tool event omitted the invocation ID."""
    digest = argument_key(event["tool_name"], event["tool_input"])
    return f"{event['session_id']}:{digest}"


def created_session(response: dict, name: str) -> str:
    """Extract the ID from a structured creation result or desktop receipt."""
    if target := session_id(response.get("sessionId") or response.get("session_id")):
        return target
    content = identifier(response.get("textResultForLlm") or response.get("content"))
    title = re.escape(name) if name else r"[^'\n]*"
    match = re.match(rf"Created session '{title}' \(id: ({SESSION_UUID})\)", content)
    if match:
        return match[1]
    try:
        result = json.loads(content)
    except ValueError:
        return ""
    if isinstance(result, dict):
        return session_id(result.get("sessionId") or result.get("session_id"))
    return ""


def created_session_from_transcript(slot: dict) -> str:
    """Read the actual receipt when the post-tool result omitted its text."""
    call = slot.get("call")
    if slot.get("task") != "create_session" or not call:
        return ""
    try:
        with transcript_path(slot["owner"]).open() as stream:
            for line in stream:
                if call not in line or '"tool.execution_complete"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                data = record.get("data") or {}
                if data.get("toolCallId") == call and data.get("success") is True:
                    return created_session(data.get("result") or {}, slot["name"])
    except FileNotFoundError:
        return ""
    return ""


def finish_subagent(slots: dict, key: str, event: dict) -> None:
    """Keep admission through an in-flight write that might start another turn."""
    slot = slots[key]
    if slot.get("pending_write"):
        slot["stopped"] = True
        slot["timestamp"] = event.get("timestamp")
    else:
        del slots[key]


def after_tool(event: dict, *, failed: bool = False) -> None:
    """Release a failed launch or a completed synchronous task."""
    tool = event["tool_name"]
    if tool not in WORK_TOOLS:
        return
    response = event.get("tool_response")
    response = response if isinstance(response, dict) else {}
    result = response.get("resultType") or response.get("result_type")
    failed = failed or event.get("success") is False or result in {"failure", "error", "denied"}
    succeeded = result == "success"
    if not (failed or succeeded):
        return
    with agent_caps.locked(agent_caps.SLOTS.with_suffix(".lock")):
        slots = agent_caps.load_slots()
        keys = (request_key(event), legacy_request_key(event))
        key = next((key for key in keys if key in slots), None)
        if key is None:
            for held, slot in slots.items():
                if slot.get("pending_write") in keys:
                    del slot["pending_write"]
                    if slot.pop("stopped", False) and failed:
                        del slots[held]
                    save(slots)
                    break
            return
        if not has_started_before_stop(slots[key], event):
            return
        if failed or (tool == "Agent" and event["tool_input"].get("mode") in (None, "sync")):
            finish_subagent(slots, key, event)
        else:
            slot = slots[key]
            slot["accepted"] = True
            if tool == "create_session":
                slot["target_session"] = created_session(response, slot["name"])
                slot["call"] = slot["call"] or call_id(event)
        save(slots)


def has_started_before_stop(slot: dict, event: dict) -> bool:
    """Keep later work when a delayed stop arrives for an older turn."""
    started, stopped = slot.get("timestamp"), event.get("timestamp")
    return type(started) is not type(stopped) or started is None or started <= stopped


def stop_subagent(event: dict) -> None:
    """Release the counted turn on an accepted subagent stop."""
    agent = identifier(event["agent_id"])
    task, legacy, _ = transcript_task(event, agent)
    owner = event["session_id"]
    invocations = {f"{owner}:{token}" for token in (call_id(event), task, legacy) if token}
    with agent_caps.locked(agent_caps.SLOTS.with_suffix(".lock")):
        slots = agent_caps.load_slots()
        matches = [
            key for key, slot in slots.items()
            if slot.get("owner") == owner and has_started_before_stop(slot, event)
            and (key in invocations or (agent and slot.get("agent") == agent))
        ]
        if not matches and not invocations and event["agent_type"]:
            matches = [
                key for key, slot in slots.items()
                if slot.get("owner") == owner and slot.get("task") == "Agent"
                and slot.get("name") == event["agent_type"]
                and (slot.get("parent") or "") == (event.get("parentAgentId") or "")
                and has_started_before_stop(slot, event)
            ]
        if len(matches) == 1:
            finish_subagent(slots, matches[0], event)
            save(slots)


def stop_session(event: dict) -> None:
    """Release a uniquely matched session turn when the target stops."""
    with agent_caps.locked(agent_caps.SLOTS.with_suffix(".lock")):
        slots = agent_caps.load_slots()
        target = session_id(event["session_id"])
        matches = [
            key for key, slot in slots.items()
            if slot.get("accepted") and has_started_before_stop(slot, event)
            and (slot.get("target_session") or created_session_from_transcript(slot)) == target
        ]
        if len(matches) == 1:
            del slots[matches[0]]
            save(slots)
