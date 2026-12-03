"""Read machine-local caps and guard observable agent tool calls."""

from __future__ import annotations

import fcntl
import json
import re
import shlex
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

CAPS = Path.home() / ".config/agent-caps.json"
SLOTS = Path.home() / ".local/state/pt-agent-slots.json"
SHELL_BOUNDARY = r"(?=$|[\s;&|()<>])"
RAW_LAUNCH = re.compile(
    r"(?:^|[;&|()\n])\s*"
    r"(?:(?:command|exec|env|nohup|time|[A-Za-z_]\w*=\S*)\s+)*"
    r"""['"]?(?:[^\s;&|()'"]+/)?"""
    r"(?P<backend>codex|claude|opencode)"
    r"""['"]?""" + SHELL_BOUNDARY
    + r"(?P<arguments>[^;&|()\n]*)"
)
HEADLESS_ARGUMENT = {
    "codex": re.compile(r"(?:^|\s)['\"]?(?:exec|e)['\"]?" + SHELL_BOUNDARY),
    "claude": re.compile(r"(?:^|\s)['\"]?(?:-p|--print)['\"]?" + SHELL_BOUNDARY),
    "opencode": re.compile(r"(?:^|\s)['\"]?run['\"]?" + SHELL_BOUNDARY),
}
PATCH_TARGET = re.compile(
    r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE,
)


def load_caps() -> dict[str, int]:
    """Load caps from the file edited by the user."""
    try:
        caps = json.loads(CAPS.read_text())
        if not isinstance(caps, dict) or any(
            type(value) is not int or value < 0 for value in caps.values()
        ):
            raise ValueError("expected an object with nonnegative integer caps")
    except (OSError, ValueError) as error:
        raise ValueError(f"{CAPS}: ask the user to configure agent caps ({error})") from error
    return caps


def backend_cap(backend: str) -> int:
    """Return one cap or refuse a backend without a configured limit."""
    caps = load_caps()
    if backend not in caps:
        raise ValueError(f"{CAPS}: ask the user to configure the {backend} cap")
    return caps[backend]


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Serialize cooperating users of a stable lock file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load_slots() -> dict:
    """Read the ledger while its file lock is held."""
    try:
        slots = json.loads(SLOTS.read_text() or "{}")
    except FileNotFoundError:
        return {}
    if not isinstance(slots, dict) or any(
        not isinstance(slot, dict) or not isinstance(slot.get("kind"), str)
        for slot in slots.values()
    ):
        raise ValueError(f"{SLOTS}: invalid agent slot ledger")
    return slots


def slot_refusal(backend: str, agent_id: str | None, slots: dict) -> str | None:
    """Refuse a new slot when the configured backend is full."""
    cap = backend_cap(backend)
    if agent_id is not None and slots.get(agent_id, {}).get("kind") == backend:
        return None
    busy = sum(slot["kind"] == backend for slot in slots.values())
    if busy >= cap:
        return f"{backend} {busy}/{cap} busy; free a slot first"
    return None


def protected_path(path: str, cwd: Path) -> bool:
    """Recognize the cap file, including relative paths and existing aliases."""
    candidate = cwd / Path(path).expanduser()
    try:
        return candidate.resolve() == CAPS.resolve()
    except (OSError, RuntimeError, ValueError):
        return False


def tool_refusal(event: dict) -> str | None:
    """Refuse direct cap writes and raw worker launches in observed tools."""
    name = event.get("tool_name")
    args = event.get("tool_input") or {}
    cwd = Path(args.get("workdir") or event.get("cwd") or ".")
    if name in {"Bash", "bash", "exec_command", "functions.exec_command"}:
        command = args.get("command") or args.get("cmd") or ""
        if any(HEADLESS_ARGUMENT[match["backend"]].search(match["arguments"])
               for match in RAW_LAUNCH.finditer(command)):
            return "Start headless agent turns through agent-worker."
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        if CAPS.name in command or any(
            protected_path(word, cwd) for word in words if word != "." and len(word) < 1024
        ):
            if not (len(words) == 2 and words[0] == "cat"
                    and not re.search(r"[;&|<>\n`$]", command)
                    and protected_path(words[1], cwd)):
                return f"Only the user may edit {CAPS}."
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}:
        patch = args.get("input") or args.get("patch") or args.get("patch_text") or ""
        paths = PATCH_TARGET.findall(patch)
        paths.extend(args[key] for key in ("file_path", "path", "notebook_path") if args.get(key))
        if any(protected_path(path, cwd) for path in paths):
            return f"Only the user may edit {CAPS}."
    return None
