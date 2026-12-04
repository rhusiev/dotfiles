"""Incrementally inspect complete Desktop child records under the admission lock."""

import hashlib
import json
import os
from pathlib import Path
from typing import Callable

READ_BYTES = 1024 * 1024
SCAN_BYTES = 16 * READ_BYTES


def scan(
    path: Path, slot: dict, runtime: str, message: str,
    delivered: Callable[[dict], bool], timestamp: Callable[[dict], float | None],
) -> tuple[dict, str]:
    """Return proof only after reading an intact, stable file through its final LF."""
    cache = slot.get("desktop_proof", {})
    key = hashlib.sha256(message.encode()).hexdigest()
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            identity = [runtime, key, info.st_dev, info.st_ino]
            stamp = [info.st_size, info.st_mtime_ns, info.st_ctime_ns]
            if (identity == cache.get("identity") and stamp == cache.get("stamp")
                    and info.st_size and cache.get("offset") == info.st_size):
                return cache, ""
            digest = hashlib.sha256()
            offset = cache.get("offset", 0)
            if identity == cache.get("identity") and offset <= info.st_size:
                # Never reuse proof from a truncated or rewritten prefix.
                while stream.tell() < offset:
                    chunk = stream.read(min(READ_BYTES, offset - stream.tell()))
                    if not chunk:
                        return {}, "child transcript changed during scan"
                    digest.update(chunk)
            if identity != cache.get("identity") or digest.hexdigest() != cache.get("hash"):
                stream.seek(0)
                digest = hashlib.sha256()
                cache = {"identity": identity, "offset": 0, "matches": 0, "first": True}
            start = stream.tell()
            while stream.tell() < info.st_size and stream.tell() - start < SCAN_BYTES:
                line = stream.readline(info.st_size - stream.tell())
                if not line.endswith(b"\n"):
                    break
                record = json.loads(line)
                if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
                    return {}, "malformed child record"
                if not record.get("agentId"):
                    if not cache["offset"] and (
                        record.get("type") != "session.start" or record["data"].get("sessionId") != runtime
                    ):
                        return {}, "missing child identity"
                    observe(cache, record, slot["task"], delivered, timestamp)
                elif not cache["offset"]:
                    return {}, "missing root session header"
                digest.update(line)
                cache["offset"] = stream.tell()
            final = path.stat()
            if not os.path.samestat(info, final) or (info.st_size, info.st_mtime_ns) != (
                final.st_size, final.st_mtime_ns,
            ):
                slot.pop("desktop_proof", None)
                return {}, "child transcript changed during scan"
            cache["hash"] = digest.hexdigest()
            cache["stamp"] = stamp
            slot["desktop_proof"] = cache
            if not info.st_size or cache["offset"] != info.st_size:
                return {}, f"incomplete child scan ({cache['offset']}/{info.st_size} bytes)"
            return cache, ""
    except (FileNotFoundError, ValueError, UnicodeError):
        slot.pop("desktop_proof", None)
        return {}, "missing or invalid child transcript"


def observe(state: dict, record: dict, task: str, delivered: Callable[[dict], bool],
            timestamp: Callable[[dict], float | None]) -> None:
    """Keep only matching IDs, not message content or tool output."""
    kind, data = record.get("type"), record["data"]
    if kind in {"user.message", "assistant.turn_start", "session.task_complete"}:
        at = timestamp(record)
        if at is None:
            state["invalid"] = True
        else:
            state["latest"] = max(at, state.get("latest", at))
    if kind == "user.message":
        if state.get("origin"):
            if data.get("source") != "autopilot":
                state["no_resume"] = True
            state["resume"] = None if state.get("no_resume") else data.get("interactionId")
        if (state["first"] or task != "create_session") and delivered(data):
            state["matches"] += 1
            state["origin"], state["interaction"] = data.get("messageId"), data.get("interactionId")
        state["first"] = False
    elif state.get("origin") and (team := data.get("interactionId")) and team in (
        state.get("interaction"), state.get("resume"),
    ):
        if kind == "assistant.message" and data.get("originatingMessageId") == state["origin"]:
            requests = data.get("toolRequests", [])
            if not isinstance(requests, list):
                state["invalid"] = True
                return
            for req in requests:
                if isinstance(req, dict) and req.get("name") == "task_complete" and isinstance(req.get("toolCallId"), str):
                    state.setdefault("requests", []).append([team, req["toolCallId"]])
        elif kind == "tool.execution_complete" and data.get("success") is True and [
            team, data.get("toolCallId"),
        ] in state.get("requests", []):
            if state.get("call") or not isinstance(record.get("id"), str):
                state["invalid"] = True
            state["call"] = record.get("id")
    if kind == "session.task_complete" and state.get("call") and (
        record.get("parentId") == state["call"] and data.get("success") is True
    ):
        state["done"] = True
