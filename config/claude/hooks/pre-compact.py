#!/usr/bin/env python3
"""Checkpoint a bounded tail of the active transcript before compaction."""

from collections import deque
from collections.abc import Iterable, Iterator
import json
import sys
from pathlib import Path
from typing import BinaryIO

sys.path.insert(0, str(Path(__file__).parent))

from plan_state import (  # noqa: E402
    CHECKPOINT_FILENAME,
    topic_dir_for,
    write_atomically,
)

CHECKPOINT_MAX_BYTES = 8 * 1024
ENTRY_MAX_BYTES = 1024
ENTRY_LIMIT = 16
SCAN_MAX_BYTES = 512 * 1024


def text_from_content(content: object) -> str:
    """Extract user-visible text while excluding tool and reasoning payloads."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for item in content:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind and kind not in {"text", "input_text", "output_text"}:
            continue
        text = item.get("text")
        if isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)


def conversation_entry(record: object) -> dict[str, str] | None:
    """Project one runtime transcript record into a small conversation entry."""
    if not isinstance(record, dict):
        return None
    kind = record.get("type")
    data = record.get("data")
    if kind in {"user.message", "assistant.message"} and isinstance(data, dict):
        return {
            "role": "user" if kind == "user.message" else "assistant",
            "text": text_from_content(data.get("content")),
        }
    message = record.get("message")
    if kind in {"user", "assistant"} and isinstance(message, dict):
        return {
            "role": "user" if kind == "user" else "assistant",
            "text": text_from_content(message.get("content")),
        }
    payload = record.get("payload")
    if kind == "response_item" and isinstance(payload, dict):
        if payload.get("type") == "message" and payload.get("role") == "user":
            return {
                "role": "user",
                "text": text_from_content(payload.get("content")),
            }
        if payload.get("type") in {"message", "agent_message"}:
            return {
                "role": "assistant",
                "text": text_from_content(payload.get("content")),
            }
    return None


def bounded_text(text: str) -> str:
    """Fit one checkpoint entry below its byte cap without splitting UTF-8."""
    encoded = text.encode()
    if len(encoded) <= ENTRY_MAX_BYTES:
        return text
    shortened = encoded[: ENTRY_MAX_BYTES - 3].decode(errors="ignore")
    return shortened + "..."


def rows_before(stream: BinaryIO, end_offset: int) -> Iterator[bytes]:
    """Read whole log records without crossing a known byte boundary."""
    while stream.tell() < end_offset:
        raw = stream.readline(end_offset - stream.tell())
        if not raw.endswith(b"\n"):
            break
        yield raw


def checkpoint_bytes(
    rows: Iterable[bytes], previous: Iterable[dict[str, str]] = (),
    *, completed_attempt: str | None = None,
) -> bytes:
    """Extend the bounded conversation trail without retaining tool payloads."""
    recent = deque(previous, maxlen=ENTRY_LIMIT)
    for raw in rows:
        try:
            entry = conversation_entry(json.loads(raw))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not entry or not entry["text"].strip():
            continue
        entry["text"] = bounded_text(entry["text"])
        recent.append(entry)
    while True:
        document: dict[str, object] = {"version": 1, "entries": list(recent)}
        if completed_attempt is not None:
            document["completed_attempt"] = completed_attempt
        data = (json.dumps(document, ensure_ascii=False) + "\n").encode()
        if len(data) <= CHECKPOINT_MAX_BYTES:
            return data
        recent.popleft()


def save_checkpoint(
    session_id: str, transcript: Path, *, end_offset: int | None = None,
) -> None:
    """Save conversation up to the supplied log position, or current EOF."""
    topic_dir = topic_dir_for(session_id)
    if topic_dir is None or not transcript.is_file():
        return
    with transcript.open("rb") as stream:
        size = stream.seek(0, 2) if end_offset is None else end_offset
        start = stream.seek(max(0, size - SCAN_MAX_BYTES))
        if start:
            stream.readline(size - start)
        rows = stream if end_offset is None else rows_before(stream, size)
        data = checkpoint_bytes(rows)
    write_atomically(topic_dir / CHECKPOINT_FILENAME, data)


def append_checkpoint(
    session_id: str, stream: BinaryIO, start: int, end: int, attempt: str,
) -> None:
    """Merge only conversation written between the save and completion."""
    topic_dir = topic_dir_for(session_id)
    if topic_dir is None:
        return
    checkpoint = topic_dir / CHECKPOINT_FILENAME
    try:
        previous = json.loads(checkpoint.read_bytes())
        entries = list(previous["entries"])
        completed_attempt = previous.get("completed_attempt")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # The recovery prompt tells agents to delete the checkpoint, so it may be
        # missing or half-written. Rebuild it from the conversation seen since the
        # save rather than fail every later tool call.
        entries, completed_attempt = [], None
    if completed_attempt == attempt:
        return
    stream.seek(start)
    data = checkpoint_bytes(
        rows_before(stream, end), entries, completed_attempt=attempt,
    )
    write_atomically(checkpoint, data)


def main() -> None:
    """Checkpoint the transcript when an active plan binding exists."""
    event = json.load(sys.stdin)
    if event.get("agent_id"):
        return
    session_id = event.get("session_id", "")
    transcript_value = event.get("transcript_path")
    if not session_id or not transcript_value:
        return
    save_checkpoint(session_id, Path(transcript_value))


if __name__ == "__main__":
    main()
