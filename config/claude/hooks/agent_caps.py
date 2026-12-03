"""Read machine-local caps and guard observable agent tool calls."""

from __future__ import annotations

import fcntl
import json
import os
import pwd
import re
import shlex
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from plan_state import write_atomically

USER_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
CAPS = USER_HOME / ".config/agent-caps.json"
SLOTS = USER_HOME / ".local/state/pt-agent-slots.json"
WORKERS = USER_HOME / ".local/share/ai-sessions/.workers"
MAX_AGE_KEY = "reservation_max_age_s"
DEFAULT_MAX_AGE_S = 3 * 60 * 60
LOCK_TIMEOUT_S = 5
LOCK_POLL_S = 0.05
PS_TIMEOUT_S = 1
SHELL_TOKEN = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<separator>[;&|()<>\n]+)""",
)
TIMEOUT_DURATION = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[smhd]?")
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
NATIVE_TOOLS = {"codex": {"spawn_agent", "Agent"}, "claude": {"Agent", "Task"}}


def load_caps() -> dict[str, int]:
    """Load caps from the file edited by the user."""
    try:
        caps = json.loads(CAPS.read_text())
        if not isinstance(caps, dict) or any(
            type(value) is not int or value < (1 if key == MAX_AGE_KEY else 0)
            for key, value in caps.items()
        ):
            raise ValueError(f"expected nonnegative integer caps and positive {MAX_AGE_KEY}")
    except (OSError, ValueError) as error:
        raise ValueError(f"{CAPS}: ask the user to configure agent caps ({error})") from error
    return caps


@contextmanager
def slot_lock() -> Iterator[None]:
    """Share one bounded lock across hooks, workers and ledger maintenance."""
    path = SLOTS.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as error:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        "Agent admission lock timed out. Retry the launch.",
                    ) from error
                time.sleep(min(LOCK_POLL_S, remaining))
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


def save_slots(slots: dict) -> None:
    """Atomically replace the ledger while its file lock is held."""
    write_atomically(SLOTS, json.dumps(slots, indent=1).encode())


def new_slot(backend: str, tool: str) -> dict:
    """Record the time of admission for display and expiry."""
    return {
        "kind": backend, "task": tool, "t": time.strftime("%d %b %H:%M"),
        "reserved_at": time.time(),
    }


def admission_slots(caps: dict[str, int]) -> dict:
    """Expire reservations and give pre-upgrade entries a finite lifetime."""
    slots = load_slots()
    if not slots:
        return slots
    now = time.time()
    legacy_time = min(now, SLOTS.stat().st_mtime)
    max_age = caps.get(MAX_AGE_KEY, DEFAULT_MAX_AGE_S)
    current = {}
    changed = False
    for key, slot in slots.items():
        if type(slot.get("reserved_at")) not in (int, float) or not (
            0 < slot["reserved_at"] <= now
        ):
            slot["reserved_at"] = legacy_time
            changed = True
        if now - slot["reserved_at"] < max_age:
            current[key] = slot
    if changed or len(current) != len(slots):
        save_slots(current)
    return current


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def turn_pid(worker: Path) -> int | None:
    """Identify a live worker turn. An unreadable record refuses admission."""
    try:
        pid = int((worker / "turn.pid").read_text())
    except (FileNotFoundError, ValueError):
        return None
    if pid <= 0 or not _pid_exists(pid):
        return None
    try:
        result = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True,
            timeout=PS_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired):
        return pid if _pid_exists(pid) else None
    return None if result.stdout.strip().startswith("Z") or not _pid_exists(pid) else pid


def worker_count(root: Path, backend: str) -> int:
    """Count registered live turns for a backend."""
    try:
        workers = list(root.iterdir())
    except FileNotFoundError:
        return 0
    busy = 0
    for worker in workers:
        try:
            config = json.loads((worker / "config.json").read_text())
        except (FileNotFoundError, NotADirectoryError):
            continue
        if config["backend"] == backend and turn_pid(worker):
            busy += 1
    return busy


def slot_refusal(backend: str, caps: dict[str, int], slots: dict,
                 *, workers: Path | None = None) -> str | None:
    """Count native reservations and registered worker processes together."""
    if backend not in caps:
        return f"{CAPS}: ask the user to configure the {backend} cap"
    cap = caps[backend]
    busy = sum(slot["kind"] == backend for slot in slots.values())
    if workers is not None:
        busy += worker_count(workers, backend)
    if busy >= cap:
        return f"{backend} {busy}/{cap} busy; wait for a turn to finish"
    return None


def reserve_native(backend: str, event: dict) -> str | None:
    """Charge a native spawn until its time-bounded reservation expires."""
    tool = event.get("tool_name", "").removeprefix("functions.")
    if tool not in NATIVE_TOOLS.get(backend, ()):
        return None
    try:
        with slot_lock():
            caps = load_caps()
            slots = admission_slots(caps)
            refusal = slot_refusal(backend, caps, slots, workers=WORKERS)
            if refusal:
                return refusal
            key = f"{backend}:{event.get('session_id', '')}:{uuid4().hex}"
            slots[key] = new_slot(backend, tool)
            save_slots(slots)
    except (OSError, ValueError, TypeError, KeyError) as error:
        return f"Agent admission refused: {error}"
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


def unwrapped(words: list[str]) -> list[str]:
    """Skip common literal command wrappers and assignments."""
    index = 0
    while index < len(words):
        word = words[index]
        command = Path(word).name
        if command in {"timeout", "gtimeout"}:
            index = after_timeout(words, index + 1)
        elif command in WRAPPERS or word == "--" or re.match(r"[A-Za-z_]\w*=", word):
            index += 1
        else:
            break
    return words[index:]


def write_targets(command: str, args: list[str], cwd: Path) -> list[str]:
    """Recognize file operands of literal shell writers."""
    operands = [word for word in args if word and not word.startswith("-")]
    if command in {"mv", "rm", "unlink", "chmod", "chown", "chgrp",
                   "touch", "tee", "truncate", "sponge"}:
        targets = operands
    elif command in {"cp", "install", "ln"}:
        targets = operands[-1:]
    elif command in {"sed", "perl"} and any(
        word.startswith("--in-place") or re.match(r"-[a-zA-Z]*i", word) for word in args
    ):
        targets = operands
    elif command == "dd":
        return [word[3:] for word in args if word.startswith("of=")]
    else:
        return []
    if command in {"cp", "mv", "install", "ln"} and len(operands) >= 2:
        destination = cwd / Path(expand_home(operands[-1]))
        if destination.is_dir():
            return targets + [str(destination / Path(source).name) for source in operands[:-1]]
    return targets


def expand_home(path: str) -> str:
    """Resolve the common literal spellings of the current user's home."""
    return re.sub(r"^(?:~|\$HOME|\$\{HOME\})(?=/|$)", str(USER_HOME), path)


def protected_path(path: str, cwd: Path) -> bool:
    """Recognize the cap file, including relative paths and existing aliases."""
    try:
        candidate = cwd / Path(expand_home(path)).expanduser()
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
            if words:
                if ">" in previous_separator and protected_path(words[0], cwd):
                    return f"Only the user may edit {CAPS}."
                if previous_separator in {"<", ">", ">>", ">|"}:
                    words = words[1:]
                words = unwrapped(words)
            if words:
                command_name = Path(words[0]).name
                if HEADLESS_ARGUMENTS.get(command_name, set()).intersection(words[1:]):
                    return "Start headless agent turns through agent-worker."
                targets = write_targets(command_name, words[1:], cwd)
                if any(protected_path(path, cwd) for path in targets):
                    return f"Only the user may edit {CAPS}."
            previous_separator = separator
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "functions.apply_patch"}:
        patch = args.get("input") or args.get("patch") or args.get("patch_text") or args.get("command") or ""
        paths = PATCH_TARGET.findall(patch)
        paths.extend(args[key] for key in ("file_path", "path", "notebook_path") if args.get(key))
        if any(protected_path(path, cwd) for path in paths):
            return f"Only the user may edit {CAPS}."
    return None
