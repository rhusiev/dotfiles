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

from plan_state import write_atomically

USER_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
CAPS = USER_HOME / ".config/agent-caps.json"
SLOTS = USER_HOME / ".local/state/pt-agent-slots.json"
WORKERS = USER_HOME / ".local/share/ai-sessions/.workers"
WORKER_BACKENDS = {"claude", "codex", "opencode"}
BACKENDS = WORKER_BACKENDS | {"copilot"}
LOCK_TIMEOUT_S = 5
LOCK_POLL_S = 0.05
PS_TIMEOUT_S = 1
SHELL_TOKEN = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<separator>[;&|()<>\n]+)""",
)
TIMEOUT_DURATION = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[smhd]?")
TIMEOUT_VALUE_OPTIONS = {"-k", "--kill-after", "-s", "--signal"}
WRAPPERS = {"command", "exec", "env", "nohup", "time"}
PATCH_TARGET = re.compile(
    r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE,
)
NATIVE_TOOLS = {
    "codex": {"Agent", "spawn_agent", "resume_agent", "send_input", "steer_agent"},
    "claude": {"Agent", "Task", "SendMessage", "TeamCreate"},
}
CALLBACK_SCRIPTS = {"claude-parity.py", "agent-cap-hook.py"}
SCRIPT_RUNNER = re.compile(r"(?:python(?:\d+(?:\.\d+)*)?|uv|bash|sh|zsh)")


def load_caps() -> dict[str, int]:
    """Load caps from the file edited by the user."""
    try:
        caps = json.loads(CAPS.read_text())
        if not isinstance(caps, dict) or any(
            type(value) is not int or value < 0
            for key, value in caps.items() if key in BACKENDS
        ):
            raise ValueError("expected nonnegative integer caps")
    except (OSError, ValueError) as error:
        raise ValueError(f"{CAPS}: ask the user to configure agent caps ({error})") from error
    return {key: value for key, value in caps.items() if key in BACKENDS}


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
        slots = json.loads(SLOTS.read_text())
    except FileNotFoundError as error:
        message = f"{SLOTS}: missing agent slot ledger. Ask the user to recover it."
        raise ValueError(message) from error
    if not isinstance(slots, dict) or any(
        not isinstance(slot, dict) or slot.get("kind") not in BACKENDS
        for slot in slots.values()
    ):
        raise ValueError(f"{SLOTS}: invalid agent slot ledger")
    return slots


def init_slots(caps: dict[str, int]) -> None:
    """Create an absent ledger after the user drains work and pauses admission."""
    if not caps or any(caps.values()) or any(
        worker_count(WORKERS, backend) for backend in WORKER_BACKENDS
    ):
        raise ValueError("Set all configured caps to zero and stop all workers first.")
    try:
        SLOTS.lstat()
    except FileNotFoundError:
        save_slots({})
    else:
        raise ValueError(f"{SLOTS}: an agent slot ledger already exists.")


def recover_slot(key: str, caps: dict[str, int]) -> None:
    """Release one user-confirmed terminal reservation under the ledger lock."""
    slots = load_slots()
    if key not in slots:
        raise ValueError(f"No reservation with ID {key!r}.")
    if caps.get(slots[key]["kind"]) != 0:
        raise ValueError(f"Set the {slots[key]['kind']} cap to zero before recovery.")
    if key.startswith("worker:"):
        worker = key.removeprefix("worker:").rpartition(":")[0]
        if not worker or Path(worker).name != worker or worker in {".", ".."}:
            raise ValueError(f"Invalid worker reservation ID: {key!r}.")
        if turn_pid(WORKERS / worker):
            raise ValueError(f"{worker}: a registered turn is still running.")
    del slots[key]
    save_slots(slots)


def save_slots(slots: dict) -> None:
    """Atomically replace the ledger while its file lock is held."""
    write_atomically(SLOTS, json.dumps(slots, indent=1).encode())


def new_slot(backend: str, tool: str) -> dict:
    """Record the time of admission for display."""
    return {
        "kind": backend, "task": tool, "t": time.strftime("%d %b %H:%M"),
        "reserved_at": time.time(),
    }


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
    except (FileNotFoundError, NotADirectoryError):
        return None
    if pid <= 0:
        raise ValueError(f"{worker / 'turn.pid'}: expected a positive PID")
    if not _pid_exists(pid):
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
            if turn_pid(worker):
                raise ValueError(f"{worker}: live PID without a backend")
            continue
        if config["backend"] not in WORKER_BACKENDS:
            raise ValueError(f"{worker}: unknown worker backend")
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


def native_refusal(backend: str, event: dict) -> str | None:
    """Refuse native tools without verified terminal evidence."""
    tool = event.get("tool_name", "").removeprefix("functions.")
    if tool in NATIVE_TOOLS.get(backend, ()):
        return f"{backend} {tool} cannot confirm terminal state. Use agent-worker."
    return None


SIMPLE_QUOTED_HEREDOC = re.compile(
    r"\A[ \t]*[A-Za-z0-9_./~+-]+(?:[ \t]+[A-Za-z0-9_./~+-]+)*[ \t]+"
    r"""<<(-?)[ \t]*(?:'([A-Za-z0-9_]+)'|"([A-Za-z0-9_]+)"|\\([A-Za-z0-9_]+))"""
    r"[ \t]*\n",
)


def without_literal_heredoc(command: str) -> str:
    """Skip data only for a simple leading command with one quoted heredoc."""
    header = SIMPLE_QUOTED_HEREDOC.match(command)
    if header is None:
        return command
    strip_tabs, single_quoted, double_quoted, escaped = header.groups()
    delimiter = single_quoted or double_quoted or escaped
    lines = command[header.end():].split("\n")
    for index, line in enumerate(lines):
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            return command[:header.end()] + "\n".join(lines[index + 1:])
    return command


def shell_segments(command: str) -> Iterator[tuple[str, str]]:
    """Split literal command boundaries outside quotes."""
    command = without_literal_heredoc(command)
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
    if command in {"mv", "ln", "rm", "rmdir", "unlink", "chmod", "chown", "chgrp",
                   "chflags", "touch", "tee", "truncate", "sponge", "mkdir"}:
        targets = operands
    elif command in {"cp", "install"}:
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
            sources = operands[:-1]
            return (sources if command in {"mv", "ln"} else []) + [
                str(destination / Path(source).name) for source in sources
            ]
    return targets


def expand_home(path: str) -> str:
    """Resolve the common literal spellings of the current user's home."""
    return re.sub(r"^(?:~|\$HOME|\$\{HOME\})(?=/|$)", str(USER_HOME), path)


def protected_path(path: str, cwd: Path) -> bool:
    """Recognize admission inputs, their ancestors and existing aliases."""
    candidate = cwd / Path(expand_home(path)).expanduser()
    candidates = {Path(os.path.abspath(candidate)), candidate.resolve()}
    trees = (
        WORKERS, USER_HOME / ".copilot/session-state",
        USER_HOME / ".config/claude/bin",
    )
    files = (
        SLOTS, SLOTS.with_suffix(".lock"),
        USER_HOME / ".config/claude/settings.json",
        USER_HOME / ".claude/settings.json",
        USER_HOME / ".config/codex/hooks.json", USER_HOME / ".codex/hooks.json",
        USER_HOME / ".config/codex/config.toml", USER_HOME / ".codex/config.toml",
    )
    for path in (*files, *trees):
        for target in {path, path.resolve()}:
            if any(candidate == target or candidate in target.parents
                   or (path in trees and target in candidate.parents)
                   for candidate in candidates):
                return True
    for path in files:
        try:
            if candidate.samefile(path):
                return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


def tool_refusal(event: dict) -> str | None:
    """Refuse direct admission writes and raw launches in observed tools."""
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
                    return "Only the user may edit protected agent control files."
                if previous_separator in {"<", ">", ">>", ">|"}:
                    words = words[1:]
                words = unwrapped(words)
            if words:
                command_name = Path(words[0]).name
                runs_script = SCRIPT_RUNNER.fullmatch(command_name)
                if command_name in BACKENDS and words[1:] not in (["--help"], ["--version"]):
                    return "Start agent turns through agent-worker."
                if command_name in CALLBACK_SCRIPTS or (
                    runs_script and
                    any(Path(word).name in CALLBACK_SCRIPTS for word in words[1:])
                ):
                    return "Only the host may invoke agent admission hooks."
                if runs_script and any(
                    Path(word).name == "agent-slots" for word in words[1:]
                ):
                    return "Invoke agent-slots status directly. Only the user may change slots."
                targets = write_targets(command_name, words[1:], cwd)
                if any(protected_path(path, cwd) for path in targets):
                    return "Only the user may edit protected agent control files."
                if command_name == "agent-slots" and words[1:] not in ([], ["status"]):
                    return "Agent tools may only read agent slot status."
            previous_separator = separator
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "functions.apply_patch"}:
        patch = args.get("input") or args.get("patch") or args.get("patch_text") or args.get("command") or ""
        paths = PATCH_TARGET.findall(patch)
        paths.extend(args[key] for key in ("file_path", "path", "notebook_path") if args.get(key))
        if any(protected_path(path, cwd) for path in paths):
            return "Only the user may edit protected agent control files."
    return None
