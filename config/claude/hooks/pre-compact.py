#!/usr/bin/env python3
"""Checkpoint a bounded tail of the active transcript before compaction."""

from collections import deque
import json
import sys
from pathlib import Path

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


def build_checkpoint(transcript: Path) -> bytes:
    """Save recent user-visible turns without tool payloads or long transcripts."""
    recent = deque(maxlen=ENTRY_LIMIT)
    with transcript.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size - SCAN_MAX_BYTES))
        if stream.tell():
            stream.readline()
        for raw in stream:
            try:
                entry = conversation_entry(json.loads(raw))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not entry or not entry["text"].strip():
                continue
            entry["text"] = bounded_text(entry["text"])
            recent.append(entry)

    selected = list(recent)
    document = {"version": 1, "entries": selected}
    while len(json.dumps(document, ensure_ascii=False).encode()) > CHECKPOINT_MAX_BYTES:
        selected.pop(0)
        document["entries"] = selected
    return (json.dumps(document, ensure_ascii=False) + "\n").encode()


def main() -> None:
    """Checkpoint the transcript when an active plan binding exists."""
    event = json.load(sys.stdin)
    if event.get("agent_id"):
        return
    session_id = event.get("session_id", "")
    transcript_value = event.get("transcript_path")
    if not session_id or not transcript_value:
        return
    topic_dir = topic_dir_for(session_id)
    transcript = Path(transcript_value)
    if topic_dir is None or not transcript.is_file():
        return
    write_atomically(topic_dir / CHECKPOINT_FILENAME, build_checkpoint(transcript))


if __name__ == "__main__":
    main()
