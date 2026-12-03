"""Read machine-local caps and guard observable agent tool calls."""

from __future__ import annotations

import fcntl
import json
import os
import pwd
import re
import shlex
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

USER_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
CAPS = USER_HOME / ".config/agent-caps.json"
SLOTS = USER_HOME / ".local/state/pt-agent-slots.json"
SHELL_TOKEN = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<separator>[;&|()<>\n]+)""",
)
TIMEOUT_DURATION = re.compile(r"[0-9]+(?:\.[0-9]+)?[smhd]?")
TIMEOUT_VALUE_OPTIONS = {"-k", "--kill-after", "-s", "--signal"}
WRAPPERS = {"command", "exec", "env", "nohup", "time"}
HEADLESS_ARGUMENTS = {
    "codex": {"exec", "e"},
    "claude": {"-p", "--print"},
    "opencode": {"run"},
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


def slot_refusal(backend: str, slots: dict) -> str | None:
    """Refuse a new slot when the configured backend is full."""
    cap = backend_cap(backend)
    busy = sum(slot["kind"] == backend for slot in slots.values())
    if busy >= cap:
        return f"{backend} {busy}/{cap} busy; wait for a turn to finish"
    return None


def shell_segments(command: str) -> Iterator[tuple[str, str]]:
    """Split literal command boundaries outside quotes."""
    start = 0
    for token in SHELL_TOKEN.finditer(command):
        if token["separator"]:
            yield command[start:token.start()], token["separator"]
            start = token.end()
    yield command[start:], ""


def after_timeout(words: list[str], index: int) -> int:
    """Skip GNU timeout options and the required duration."""
    while index < len(words) and words[index].startswith("-"):
        option = words[index]
        index += 2 if option in TIMEOUT_VALUE_OPTIONS else 1
        if option == "--":
            break
    if index < len(words) and TIMEOUT_DURATION.fullmatch(words[index]):
        return index + 1
    return len(words)


def headless_launch(words: list[str]) -> bool:
    """Recognize a headless backend after common literal command wrappers."""
    index = 0
    while index < len(words):
        word = words[index]
        backend = Path(word).name
        index += 1
        if backend in HEADLESS_ARGUMENTS:
            return bool(HEADLESS_ARGUMENTS[backend].intersection(words[index:]))
        if backend in {"timeout", "gtimeout"}:
            index = after_timeout(words, index)
        elif backend not in WRAPPERS and not re.match(r"[A-Za-z_]\w*=", word):
            return False
    return False


def readonly_caps_command(command: str, words: list[str]) -> bool:
    """Allow literal cap reads through cat and jq."""
    return (
        bool(words) and words[0] in {"cat", "jq"}
        and not re.search(r"[`$]", command)
    )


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
        previous_separator = ""
        for segment, separator in shell_segments(command):
            try:
                words = shlex.split(segment, comments=True)
            except ValueError:
                words = []
            if headless_launch(words):
                return "Start headless agent turns through agent-worker."
            if CAPS.name in segment or any(
                protected_path(word, cwd) for word in words if word != "." and len(word) < 1024
            ):
                is_input = previous_separator == "<" and len(words) == 1
                if ">" in previous_separator or (
                    not is_input and not readonly_caps_command(segment, words)
                ):
                    return f"Only the user may edit {CAPS}."
            previous_separator = separator
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "functions.apply_patch"}:
        patch = args.get("input") or args.get("patch") or args.get("patch_text") or args.get("command") or ""
        paths = PATCH_TARGET.findall(patch)
        paths.extend(args[key] for key in ("file_path", "path", "notebook_path") if args.get(key))
        if any(protected_path(path, cwd) for path in paths):
            return f"Only the user may edit {CAPS}."
    return None
