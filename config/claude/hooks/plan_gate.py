"""Full-read coverage for the plan gate.

A path mention never clears the gate. Only verified, gap-free coverage of one
plan version does, built from supported reads whose returned text matches the
file bytes. The instruction-freshness verifiers decide what a read proves
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import sys
from pathlib import Path

from instruction_state import (
    RUNTIMES,
    add_coverage,
    artifact_path,
    metadata_matches,
    native_view_request,
    read_key,
    read_path,
    requested_span,
    response_text,
    returned_range_matches,
    sources,
)
from plan_state import disarm_gate, gate_path, load_gate, plan_for, write_atomically
from plan_decisions import compare as compare_decisions

COPILOT_CHUNK_BYTES = 15_000
PLAN_MAX_BYTES = 56_000
PLAN_INPUT_END = "END_COMPACTED_PLAN"


def plan_size(plan: Path) -> int:
    """Return the plan size, leaving a missing plan to the normal recovery path."""
    try:
        return plan.stat().st_size
    except FileNotFoundError:
        return 0


def compaction_reason(plan: Path, size: int, session_id: str) -> str:
    """Explain how to recover without loading the oversized plan."""
    return (
        f"Plan is {size:,} bytes, over the {PLAN_MAX_BYTES:,}-byte limit. "
        f"Compact {plan} first. Do not read the whole oversized plan. "
        f"Read only needed sections, at most {COPILOT_CHUNK_BYTES:,} bytes per "
        f"Read/view call, or use `{prefix_command(plan)}` for the prefix. "
        f"Preserve live state in a plan of at most {PLAN_MAX_BYTES:,} bytes. "
        "Use Write on the bound plan, or replace it atomically with this shell form:\n"
        f"{replace_header(session_id)}\ncompacted plan text\n{PLAN_INPUT_END}\n"
        "Then read the entire compacted version from disk."
    )


def prefix_command(plan: Path) -> str:
    """Return the exact shell command accepted for a bounded plan preview."""
    return shlex.join(("head", "-c", str(COPILOT_CHUNK_BYTES), str(plan)))


def replace_header(session_id: str) -> str:
    """Return the fixed command and quoted here-document opener."""
    command = shlex.join(("python3", str(Path(__file__).absolute()), session_id))
    return f"{command} <<'{PLAN_INPUT_END}'"


def valid_replacement(text: str) -> bool:
    """Require a nonempty replacement that fits the plan limit."""
    return bool(text.strip()) and "\0" not in text and len(text.encode()) <= PLAN_MAX_BYTES


def is_replacement_command(command: object, session_id: str) -> bool:
    """Allow one literal here-document, without substitutions or trailing commands."""
    if not isinstance(command, str):
        return False
    header, _, payload = command.partition("\n")
    text, separator, end = payload.removesuffix("\n").rpartition("\n")
    return (
        header == replace_header(session_id)
        and bool(separator)
        and end == PLAN_INPUT_END
        and PLAN_INPUT_END not in text.split("\n")
        and valid_replacement(text + "\n")
    )


def is_instruction_read(event: dict, path: Path) -> bool:
    """Allow reads needed to clear a separate instruction-freshness refusal."""
    path = path.resolve()
    for runtime in RUNTIMES:
        for source in sources(runtime, event.get("cwd")):
            diff = artifact_path(event, runtime, source, "diff").resolve()
            if path in (source.resolve(), diff):
                return True
    return False


def is_bound_regular_plan(session_id: str, plan: Path) -> bool:
    """Whether the gate and current session binding select this regular file."""
    gate = load_gate(session_id)
    try:
        bound = plan_for(session_id)
    except (OSError, ValueError):
        return False
    return (
        gate is not None
        and gate.get("plan") == str(plan)
        and bound == plan
        and not plan.is_symlink()
        and plan.is_file()
    )


def allows_compaction_tool(event: dict, plan: Path) -> bool:
    """Allow only bounded previews, plan updates, and instruction recovery."""
    name = event.get("tool_name")
    args = event.get("tool_input") or {}
    if not isinstance(args, dict):
        return False
    if name == "Write":
        text = args.get("content")
        if (
            not is_bound_regular_plan(event["session_id"], plan)
            or args.get("file_path") != str(plan)
            or not isinstance(text, str)
            or not valid_replacement(text)
        ):
            return False
        try:
            compare_decisions(plan.read_text(), text)
        except ValueError:
            return False
        return True
    if name in {"Bash", "exec_command"}:
        command = args.get("command", args.get("cmd"))
        if command == prefix_command(plan):
            return is_bound_regular_plan(event["session_id"], plan)
        if is_replacement_command(command, event["session_id"]):
            return is_bound_regular_plan(event["session_id"], plan)

    path = read_path(event)
    if path is None:
        return False
    if path.resolve() != plan.resolve():
        return is_instruction_read(event, path)
    if (
        not is_bound_regular_plan(event["session_id"], plan)
        or name != "Read"
        or args.get("limit") is None
    ):
        return False
    try:
        start, end, _ = requested_span(event, plan.read_bytes())
    except ValueError:
        return False
    return end - start <= COPILOT_CHUNK_BYTES


def save_gate(session_id: str, gate: dict) -> None:
    """Persist gate coverage and pending reads."""
    write_atomically(gate_path(session_id), json.dumps(gate).encode())


def is_plan_read(event: dict, gate: dict) -> bool:
    """Whether this call is a supported read request for the gated plan."""
    path = read_path(event)
    return path is not None and path.resolve() == Path(gate["plan"]).resolve()


def record_read(event: dict, gate: dict) -> None:
    """Record the exact byte span this plan read must return."""
    data = Path(gate["plan"]).read_bytes()
    start, end, first = requested_span(event, data)
    gate.setdefault("pending", {})[read_key(event)] = {
        "path": gate["plan"],
        "digest": hashlib.sha256(data).hexdigest(),
        "start": start,
        "end": end,
        "first": first,
    }
    save_gate(event["session_id"], gate)


def verify_read(event: dict, runtime: str) -> None:
    """Add verified coverage; disarm only when the current version is fully read."""
    session_id = event.get("session_id", "")
    gate = load_gate(session_id)
    if gate is None or "plan" not in gate:
        return
    pending = gate.get("pending", {}).pop(read_key(event), None)
    if pending is None:
        return
    if runtime == "copilot":
        pending["copilot_view_slice"] = native_view_request(event)
        pending["copilot_native_bash"] = event.get("_copilot_native_bash") is True
    text = response_text(event, runtime)
    data = Path(gate["plan"]).read_bytes()
    if (
        isinstance(text, str)
        and hashlib.sha256(data).hexdigest() == pending["digest"]
        and metadata_matches(event, text, data, pending["first"])
        and returned_range_matches(event, runtime, pending, text, data)
        and add_coverage(gate, pending, len(data))
    ):
        disarm_gate(session_id)
        return
    save_gate(session_id, gate)


def _line_at(data: bytes, offset: int) -> int:
    return data.count(b"\n", 0, offset) + 1


def unread_summary(gate: dict) -> str:
    """Name the plan size and the line ranges of its current version not yet verified."""
    data = Path(gate["plan"]).read_bytes()
    coverage = gate.get("coverage", {}).get(gate["plan"], {})
    current = coverage.get("digest") == hashlib.sha256(data).hexdigest()
    gaps, cursor = [], 0
    for start, end in coverage.get("intervals", []) if current else []:
        if start > cursor:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < len(data):
        gaps.append((cursor, len(data)))
    last_line = _line_at(data, len(data.rstrip(b"\n")))
    ranges = ", ".join(
        f"{_line_at(data, start)}-{min(last_line, _line_at(data, end - 1))}"
        for start, end in gaps
    )
    return (
        f"Plan is {len(data)} bytes, {last_line} lines. Unread lines: {ranges}. "
        f"Copilot: view_range chunks of at most ~{COPILOT_CHUNK_BYTES} bytes"
    )


def replace_plan(session_id: str, text: str) -> None:
    """Atomically replace only the bound, oversized plan with a smaller version."""
    if not re.fullmatch(r"[\w-]+", session_id):
        raise SystemExit("Invalid session ID")
    try:
        plan = plan_for(session_id)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    if (
        plan is None
        or not is_bound_regular_plan(session_id, plan)
        or plan_size(plan) <= PLAN_MAX_BYTES
    ):
        raise SystemExit("No oversized regular plan is bound to this session")
    if not valid_replacement(text):
        raise SystemExit(
            f"Replacement must be nonempty and at most {PLAN_MAX_BYTES:,} bytes",
        )
    try:
        compare_decisions(plan.read_text(), text)
    except ValueError as error:
        raise SystemExit(f"Plan decision check: {error}") from error
    write_atomically(plan, text.encode())


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: plan_gate.py SESSION_ID < compacted-plan.md")
    data = sys.stdin.buffer.read(PLAN_MAX_BYTES + 1)
    if len(data) > PLAN_MAX_BYTES:
        raise SystemExit(f"Replacement exceeds {PLAN_MAX_BYTES:,} bytes")
    try:
        text = data.decode()
    except UnicodeDecodeError as error:
        raise SystemExit("Replacement must be UTF-8 text") from error
    replace_plan(sys.argv[1], text)
