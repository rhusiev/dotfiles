#!/usr/bin/env python3
"""Adapt the existing Claude plan and reader hooks to Copilot's native events."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

SOURCE = Path.home() / ".config" / "claude"
CONFIG = Path(__file__).resolve().parent.parent
SESSION_PREFIX = "copilot-"
COMPACTION_LOOKBEHIND_BYTES = 512 * 1024
TOOL_NAMES = {
    "view": "Read",
    "edit": "Edit",
    "str_replace_editor": "Edit",
    "apply_patch": "Edit",
    "create": "Write",
    "bash": "Bash",
    "exec_command": "Bash",
    "powershell": "Bash",
    "task": "Agent",
    "rg": "Grep",
    "glob": "Glob",
    "web_fetch": "WebFetch",
    "web_search": "WebSearch",
}


def load_hook(filename: str) -> ModuleType:
    """Load a shared hook without executing its command-line exception handler."""
    path = SOURCE / "hooks" / filename
    spec = importlib.util.spec_from_file_location(
        "copilot_" + path.stem.replace("-", "_"), path,
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load shared hook: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def call_hook(module: ModuleType, event: dict) -> str:
    """Run a shared hook with isolated JSON input and captured output."""
    previous = sys.stdin
    output = io.StringIO()
    try:
        sys.stdin = io.StringIO(json.dumps(event))
        with contextlib.redirect_stdout(output):
            module.main()
    finally:
        sys.stdin = previous
    return output.getvalue().strip()


def result(output: str) -> dict:
    """Translate Claude hook output to Copilot's flat output object."""
    if not output:
        return {}
    parsed = json.loads(output)
    return parsed.get("hookSpecificOutput", parsed)


def normalize(event: dict) -> dict:
    """Translate native tool arguments and isolate Copilot's shared state."""
    session_id = event.get("sessionId") or event.get("session_id")
    if not isinstance(session_id, str) or not re.fullmatch(r"[\w-]+", session_id):
        raise ValueError("Missing or unsafe Copilot session ID")
    name = event.get("toolName", event.get("tool_name", ""))
    if name.startswith("functions."):
        name = name.removeprefix("functions.")
    args = event.get("toolArgs", event.get("tool_input", event.get("arguments"))) or {}
    if isinstance(args, str):
        args = {"input": args} if name == "apply_patch" else json.loads(args)
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be an object")
    args = args.copy()
    if name == "exec_command" and "cmd" in args:
        args.setdefault("command", args["cmd"])
    if "path" in args:
        args.setdefault("file_path", args["path"])
    span = args.get("view_range")
    if span is not None:
        first, last = span
        args["offset"] = first
        if last != -1:
            args["limit"] = last - first + 1
    response = event.get("toolResult", event.get("tool_response"))
    if response is None and event.get("success") is True:
        native_result = event.get("result")
        if isinstance(native_result, dict) and isinstance(native_result.get("content"), str):
            response = {
                "resultType": "success",
                "textResultForLlm": native_result["content"],
                "truncated": native_result.get("truncated", False),
            }
    return {
        **event,
        "session_id": SESSION_PREFIX + session_id.removeprefix(SESSION_PREFIX),
        "tool_name": TOOL_NAMES.get(name, name),
        "tool_input": args,
        "_copilot_native_view": name == "view",
        "_copilot_native_bash": name == "bash",
        "_copilot_native_patch": name == "apply_patch",
        "cwd": event.get("cwd", event.get("workingDirectory", "")),
        "agent_id": event.get("agentId", event.get("agent_id")),
        "agent_type": event.get("agentName") or event.get("agentType")
        or event.get("agent_type", ""),
        "last_assistant_message": event.get(
            "response", event.get("last_assistant_message", ""),
        ),
        "tool_response": response,
    }


def instruction_status(session_id: str) -> str:
    """Report changes to the entry point and all three shared instruction files."""
    from instruction_state import fingerprint
    from plan_state import remember_instructions

    paths = [
        CONFIG / "copilot-instructions.md",
        SOURCE / "CLAUDE.md",
        SOURCE / "work.md",
        SOURCE / "ste.md",
    ]
    current = hashlib.blake2b(
        json.dumps({str(path): fingerprint(path) for path in paths}).encode(),
    ).hexdigest()[:12]
    previous = remember_instructions(session_id, current)
    verdict = (
        "CHANGED - follow the separate freshness read requirements"
        if previous and previous != current
        else "observed digest unchanged - see the separate freshness status"
    )
    return (
        f"GLOBAL INSTRUCTIONS: {', '.join(str(path) for path in paths)} "
        f"(blake2b {current}), {verdict}"
    )


def startup(event: dict, *, injected: bool = False) -> str:
    """Generate the shared recovery header without pruning other sessions' data."""
    from instruction_state import startup_status

    if event["agent_id"]:
        return ""
    module = load_hook("session-start.py")
    module.prune_bindings = lambda: 0
    module.prune_topics = lambda: []
    module.instructions_line = instruction_status
    module.print_imported_instructions = lambda: None
    header = call_hook(module, event)
    if "GLOBAL INSTRUCTIONS:" not in header and event.get("source") != "compact":
        header += "\n" + instruction_status(event["session_id"])
    return header + "\n" + startup_status(
        {**event, "instructions_injected": injected}, "copilot",
    )


def recovery_path(event: dict) -> Path:
    """Locate a pending post-compaction recovery header."""
    from plan_state import ROOT

    return ROOT / ".copilot-recovery" / f"{event['session_id']}.json"


@contextlib.contextmanager
def recovery_lock(pending: Path) -> Iterator[None]:
    """Serialize checkpoint creation and recovery claims for this session."""
    pending.parent.mkdir(parents=True, exist_ok=True)
    with pending.with_suffix(".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def compaction_event(raw: bytes) -> tuple[str, str, bool] | None:
    """Read only complete Copilot lifecycle records with an attempt ID."""
    if not raw.endswith(b"\n") or b"session.compaction_" not in raw:
        return None
    try:
        record = json.loads(raw)
    except (ValueError, UnicodeError):
        return None
    if not isinstance(record, dict):
        return None
    data = record.get("data")
    if not isinstance(data, dict):
        return None
    kind, attempt = record.get("type"), data.get("compactionAttemptId")
    if kind not in {"session.compaction_start", "session.compaction_complete"}:
        return None
    if not isinstance(attempt, str) or not re.fullmatch(r"[\w-]{1,128}", attempt):
        return None
    return kind, attempt, data.get("success") is True


def compaction_cursor(transcript: Path) -> dict:
    """Record the log position and any start just before this callback."""
    with transcript.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        start = max(0, stat.st_size - COMPACTION_LOOKBEHIND_BYTES)
        stream.seek(start)
        if start:
            stream.readline(stat.st_size - start)
        offset, attempt = stream.tell(), None
        for raw in stream.read(stat.st_size - offset).splitlines(keepends=True):
            if not raw.endswith(b"\n"):
                break
            offset += len(raw)
            lifecycle = compaction_event(raw)
            if lifecycle:
                kind, identifier, _ = lifecycle
                if kind == "session.compaction_start":
                    attempt = identifier
                elif identifier == attempt:
                    attempt = None
    return {"transcript": str(transcript), "device": stat.st_dev,
            "inode": stat.st_ino, "offset": offset, "attempt": attempt}


def completed_compaction(state: dict, session_id: str) -> bool:
    """Merge messages up to the matching successful completion before recovery."""
    if "transcript" not in state:
        return False
    try:
        stream = Path(state["transcript"]).open("rb")
    except FileNotFoundError:
        return False
    with stream:
        stat = os.fstat(stream.fileno())
        offset, attempt = state["offset"], state["attempt"]
        if (stat.st_dev, stat.st_ino) != (state["device"], state["inode"]):
            return False
        if stat.st_size < offset:
            return False
        stream.seek(offset)
        for raw in iter(stream.readline, b""):
            lifecycle = compaction_event(raw)
            if lifecycle is None:
                continue
            kind, identifier, succeeded = lifecycle
            if kind == "session.compaction_start":
                attempt = attempt or identifier
            elif identifier == attempt:
                if succeeded:
                    load_hook("pre-compact.py").append_checkpoint(
                        session_id, stream, offset, stream.tell() - len(raw), identifier,
                    )
                return succeeded
    return False


def pre_compact(event: dict) -> dict:
    """Save transcript state without touching the active context."""
    from plan_state import write_atomically

    if event["agent_id"]:
        return {}
    transcript = event.get("transcriptPath") or event.get("transcript_path")
    if not transcript:
        session_id = event["session_id"].removeprefix(SESSION_PREFIX)
        transcript = CONFIG / "session-state" / session_id / "events.jsonl"
    pending = recovery_path(event)
    with recovery_lock(pending):
        path = Path(transcript)
        cursor = compaction_cursor(path)
        load_hook("pre-compact.py").save_checkpoint(
            event["session_id"], path, end_offset=cursor["offset"],
        )
        write_atomically(pending, json.dumps(cursor).encode())
    return {}


def pending_recovery(event: dict) -> str:
    """Run compact-start recovery when Copilot next calls a model-facing hook."""
    pending = recovery_path(event)
    if not pending.is_file():
        return ""
    with recovery_lock(pending):
        if not pending.is_file() or not completed_compaction(
            json.loads(pending.read_bytes()), event["session_id"],
        ):
            return ""
        header = startup({**event, "source": "compact"})
        pending.unlink()
        return header


def with_recovery(output: dict, header: str) -> dict:
    """Attach a compact-start header to one model-facing hook result."""
    if not header:
        return output
    updated = output.copy()
    reason = updated.get("permissionDecisionReason")
    if reason:
        updated["permissionDecisionReason"] = "\n\n".join((reason, header))
    else:
        updated["additionalContext"] = "\n\n".join(
            text for text in (header, updated.get("additionalContext", "")) if text
        )
    return updated


def edit_paths(event: dict) -> list[str]:
    """Return all targets, including both sides of a patch move."""
    args = event["tool_input"]
    paths = [args[key] for key in ("file_path", "notebook_path") if args.get(key)]
    patch = args.get("input") or args.get("patch") or args.get("patch_text")
    if isinstance(patch, str):
        paths.extend(re.findall(
            r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$",
            patch, re.MULTILINE,
        ))
    return list(dict.fromkeys(paths))


def plan_recovery_help(event: dict) -> str:
    """Describe native Copilot recovery while keeping the plan read gate armed."""
    from plan_gate import PLAN_MAX_BYTES, plan_size
    from plan_state import load_gate

    gate = load_gate(event["session_id"])
    if not gate or plan_size(Path(gate["plan"])) <= PLAN_MAX_BYTES:
        return ""
    return (
        "Copilot: call bash with the exact quoted here-document shown below. "
        "Copy the absolute command header exactly; do not substitute $HOME. "
        "Replace the placeholder with your complete compacted plan, not an empty "
        "body. Keep live decisions, dependencies and evidence references. "
        "Write is a shared-runtime tool name, not a Copilot tool. "
        "apply_patch, redirected files, process substitutions, pipelines and "
        "empty replacements are not supported recovery commands. "
        "Then use view to read the entire replacement from disk. "
        "If safe compaction is blocked, report the blocker and call task_complete "
        "once to end this turn; the plan gate stays armed."
    )


def pre_tool(event: dict) -> dict:
    """Enforce the plan gate, large-read routing, and escalated-file edit gate."""
    from agent_caps import tool_refusal

    refusal = tool_refusal(event)
    if refusal:
        return {"permissionDecision": "deny", "permissionDecisionReason": refusal}
    if event["agent_id"]:
        return result(call_hook(load_hook("pre-tool-use.py"), event))
    from instruction_state import before_tool

    recovery = pending_recovery(event)
    try:
        plan_help = plan_recovery_help(event)
    except (OSError, ValueError, TypeError, KeyError):
        # Optional recovery hints must not block the tool needed to repair state.
        plan_help = ""
    if event["tool_name"] == "task_complete":
        return with_recovery(
            {"additionalContext": "Any unread plan is still required on the next turn."},
            recovery,
        )
    if recovery:
        return {"permissionDecision": "deny", "permissionDecisionReason": recovery}
    try:
        freshness = before_tool(event, "copilot") or {}
    except (OSError, ValueError, KeyError, TypeError) as error:
        from instruction_state import READ_ONLY_TOOLS, read_path

        message = f"INSTRUCTION FRESHNESS FAILED: {type(error).__name__}: {error}"
        print(message, file=sys.stderr)
        freshness = (
            {} if event["tool_name"] in READ_ONLY_TOOLS or read_path(event)
            else {"permissionDecision": "deny", "permissionDecisionReason": message}
        )
    if freshness.get("permissionDecision") == "deny":
        return freshness
    output = result(call_hook(load_hook("pre-tool-use.py"), event))
    if output.get("permissionDecision") == "deny":
        if plan_help:
            output["permissionDecisionReason"] = (
                plan_help + "\n\n" + output["permissionDecisionReason"]
            )
        return output
    if event["tool_name"] == "Bash":
        return with_recovery(freshness, output.get("additionalContext", ""))
    if event["tool_name"] == "Read":
        module = load_hook("large-read-gate.py")
        module.EXEMPT_ROOTS += (CONFIG,)
        output = result(call_hook(module, event))
        if output.get("permissionDecision") == "deny":
            output["permissionDecisionReason"] = (
                output["permissionDecisionReason"]
                .replace("Agent with subagent_type", "the custom-agent tool with")
                .replace(
                    "Read again with offset/limit",
                    "use view again with view_range",
                )
            )
        return output
    if event["tool_name"] in {"Edit", "Write", "MultiEdit", "NotebookEdit"}:
        module = load_hook("escalation-edit-gate.py")
        reasons = []
        for path in edit_paths(event):
            candidate = {**event, "tool_input": {**event["tool_input"], "file_path": path}}
            output = result(call_hook(module, candidate))
            if output.get("permissionDecision") == "deny":
                reasons.append(output["permissionDecisionReason"])
        if reasons:
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": "\n".join(reasons),
            }
    return freshness


def oversized_plan_warning(session_id: str) -> str:
    """Rearm recovery when a tool leaves an already-read plan over its limit."""
    from plan_gate import PLAN_MAX_BYTES, compaction_reason, plan_size
    from plan_state import arm_gate, load_gate, plan_for

    if load_gate(session_id) is not None:
        return ""
    plan = plan_for(session_id)
    if plan is None:
        return ""
    size = plan_size(plan)
    if size <= PLAN_MAX_BYTES:
        return ""
    arm_gate(session_id, plan, "tool", None)
    return compaction_reason(plan, size, session_id)


def post_tool(event: dict) -> dict:
    """Announce reader escalations and deliver the saved recovery header."""
    if event["agent_id"]:
        return {}
    from instruction_state import after_tool

    after_tool(event, "copilot")
    from plan_gate import verify_read

    verify_read(event, "copilot")
    output = result(call_hook(load_hook("escalation-notify.py"), event))
    if event["_copilot_native_bash"]:
        response = event.get("tool_response")
        text = response.get("textResultForLlm") if isinstance(response, dict) else None
        if isinstance(text, str) and "\n" in text.rstrip():
            body, footer = text.rstrip().rsplit("\n", 1)
            if re.fullmatch(r"<shellId: [^<>\s]+ completed with exit code -?\d+>", footer):
                if re.search(r"<command (?:started in background with shellId:|with shellId:)", body):
                    output = with_recovery(output, (
                        "Shell audit: this completed command printed another job's status. "
                        "Match display rows to the owning session and structured tool result, "
                        "not to shell IDs inside stdout. Summarize nested receipts without "
                        "printing their raw status markers. Track unresolved display rows."
                    ))
    recovery = pending_recovery(event) or oversized_plan_warning(event["session_id"])
    return with_recovery(output, recovery)


def agent_stop(event: dict) -> dict:
    """Force one recovery turn when compaction ended without a tool call."""
    if event["agent_id"]:
        return {}
    header = pending_recovery(event)
    if not header:
        return {}
    return {"decision": "block", "reason": header}


def reader_stop(event: dict) -> dict:
    """Require an explicit escalation block, with at most one retry per reader."""
    from escalation_state import READER_TYPES, parse_block
    from plan_state import ROOT, write_atomically

    if event["agent_type"] not in READER_TYPES:
        return {}
    agent_id = event["agent_id"] or event["agent_type"]
    token = hashlib.blake2b(str(agent_id).encode()).hexdigest()[:16]
    retry = ROOT / ".copilot-reader-retries" / f"{event['session_id']}-{token}"
    has_block = parse_block(event["last_assistant_message"]) is not None
    event["stop_hook_active"] = retry.exists()
    output = result(call_hook(load_hook("reader-stop.py"), event))
    if output.get("decision") == "block":
        write_atomically(retry, b"retried\n")
    elif has_block:
        retry.unlink(missing_ok=True)
    return output


def main() -> None:
    """Dispatch one native hook and report adapter errors without deadlocking."""
    action = sys.argv[1]
    event = {}
    try:
        sys.path.insert(0, str(SOURCE / "hooks"))
        event = normalize(json.load(sys.stdin))
        import agent_admission

        if action == "sessionStart":
            output = {"additionalContext": startup(event, injected=True)}
        elif action == "preCompact":
            output = pre_compact(event)
        elif action == "preToolUse":
            if not event["tool_name"]:
                raise ValueError("Missing Copilot tool name")
            output = pre_tool(event)
            if output.get("permissionDecision") != "deny":
                try:
                    refusal = agent_admission.reserve(event)
                except (OSError, ValueError, TypeError, KeyError) as error:
                    refusal = f"Agent admission refused: {error}"
                if refusal:
                    output.update(permissionDecision="deny", permissionDecisionReason=refusal)
        elif action == "postToolUse":
            agent_admission.after_tool(event)
            output = post_tool(event)
        elif action == "postToolUseFailure":
            agent_admission.after_tool(event, failed=True)
            output = {}
        elif action == "agentStop":
            output = agent_stop(event)
        elif action == "subagentStop":
            output = reader_stop(event)
        else:
            raise ValueError(f"Unsupported hook event: {action}")
    except Exception as error:
        hook = "ADMISSION" if action == "preToolUse" else "PLAN"
        message = f"COPILOT {hook} HOOK FAILED ({action}): {type(error).__name__}: {error}"
        print(message, file=sys.stderr)
        if action == "preToolUse" and event.get("tool_name") in {
            "Read", "Glob", "Grep", "task_complete",
        }:
            output = {"additionalContext": message}
        elif action == "preToolUse":
            output = {"permissionDecision": "deny", "permissionDecisionReason": message}
        elif action in {"sessionStart", "postToolUse", "postToolUseFailure"}:
            output = {"additionalContext": message}
        else:
            output = {}
    if action == "preToolUse" and sys.argv[2:] == ["--admission-check"]:
        output = {"decision": output}
    print(json.dumps(output))


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
