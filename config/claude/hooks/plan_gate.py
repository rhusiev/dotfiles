"""Full-read coverage for the plan gate.

A path mention never clears the gate. Only verified, gap-free coverage of one
plan version does, built from supported reads whose returned text matches the
file bytes. The instruction-freshness verifiers decide what a read proves
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from instruction_state import (
    add_coverage,
    metadata_matches,
    native_view_request,
    read_key,
    read_path,
    requested_span,
    response_text,
    returned_range_matches,
)
from plan_state import disarm_gate, gate_path, load_gate, write_atomically

COPILOT_CHUNK_BYTES = 15_000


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
