"""Read machine-local caps and guard observable agent tool calls."""

from __future__ import annotations

import calendar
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
BOOT = SLOTS.with_suffix(".bootstrapped")
WORKERS = USER_HOME / ".local/share/ai-sessions/.workers"
WORKER_BACKENDS = {"claude", "codex", "opencode", "copilot"}
BACKENDS = WORKER_BACKENDS
LOCK_TIMEOUT_S = 5
LOCK_POLL_S = 0.05
PS_TIMEOUT_S = 1
SHELL_TOKEN = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<separator>[;&|()<>\n]+)""",
)
TIMEOUT_DURATION = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[smhd]?")
TIMEOUT_VALUE_OPTIONS = {"-k", "--kill-after", "-s", "--signal"}
WRAPPERS = {"command", "exec", "env", "nohup", "time"}
WRAPPER_VALUES = {
    "command": set(),
    "nice": {"-n", "--adjustment"},
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "sudo": {
        "-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt",
        "-C", "--close-from", "-D", "--chdir", "-R", "--chroot", "-T",
        "--command-timeout", "-r", "--role", "-t", "--type",
    },
}
PATCH_TARGET = re.compile(
    r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE,
)
NATIVE_COUNTED = {
    "claude": {"Agent", "Task"},
    "codex": {"Agent", "spawn_agent"},
    "opencode": {"task"},
}
NATIVE_FREE = {
    "codex": {"resume_agent", "send_input", "steer_agent"},
}
NATIVE_DENIED = {
    "claude": {"TeamCreate", "SendMessage"},
}
TERMINAL_STATUSES = {"completed", "failed", "killed", "stopped"}
NOTIFICATION_FIELD = re.compile(r"<(tool-use-id|status)>([^<]*)</\1>")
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


def unidentified_call(slot: dict) -> bool:
    """A generated reservation key cannot identify a missing host call."""
    return slot.get("kind") == "copilot" and "call" in slot and not slot["call"]


def recover_slot(key: str, caps: dict[str, int]) -> None:
    """Release one confirmed terminal reservation under the ledger lock."""
    slots = load_slots()
    if key not in slots:
        raise ValueError(f"No reservation with ID {key!r}.")
    if unidentified_call(slots[key]) and caps.get("copilot") != 0:
        raise ValueError("Pause Copilot admission before recovering an unidentified call.")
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


def ensure_slots() -> dict:
    """Create the ledger on first boot, never after losing it.

    A machine that never bootstrapped holds no native reservations, so an
    empty ledger is exact and live worker turns count via worker_count.
    Recreating a lost ledger would forget outstanding reservations and
    over-admit, so a missing ledger on a booted machine fails closed.
    """
    try:
        return load_slots()
    except ValueError:
        pass
    with slot_lock():
        if SLOTS.exists():
            return load_slots()
        if BOOT.exists():
            return load_slots()
        save_slots({})
        BOOT.touch()
        return {}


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
        with (worker / "turn.pid").open() as record:
            pid = int(record.read())
            registered = os.fstat(record.fileno()).st_ctime
    except (FileNotFoundError, NotADirectoryError):
        return None
    if pid <= 0:
        raise ValueError(f"{worker / 'turn.pid'}: expected a positive PID")
    if not _pid_exists(pid):
        return None
    try:
        result = subprocess.run(
            ["ps", "-o", "stat=", "-o", "lstart=", "-p", str(pid)],
            capture_output=True, text=True, timeout=PS_TIMEOUT_S,
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return pid if _pid_exists(pid) else None
    fields = result.stdout.split(maxsplit=1)
    if not _pid_exists(pid) or (fields and fields[0].startswith("Z")):
        return None
    if result.returncode == 0 and len(fields) == 2:
        try:
            started = calendar.timegm(time.strptime(fields[1].strip(), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            return pid
        # The launcher registers the PID after spawn. Allow for ps rounding to seconds.
        if started > int(registered) + 1:
            return None
    return pid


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
    if busy < cap:
        return None
    count = f"{backend} {busy}/{cap} busy"
    if cap == 0:
        return f"{count}; admission paused by the configured zero cap"
    return (
        f"{count}; run agent-slots status and inspect the counted turns and pending launches. "
        "If a finished turn is still counted, verify its exact completion and fix "
        "reconciliation. Recover an exact proven-stopped reservation with "
        "`agent-slots recover ID --confirm-stopped`. "
        "Retry only when capacity is confirmed."
    )


def native_call_id(event: dict) -> str:
    """The invocation ID the host supplies, under any supported field name."""
    for field in ("tool_use_id", "toolCallId", "tool_call_id", "call_id", "id"):
        value = event.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def native_owner(event: dict) -> str:
    """The parent session a native subagent turn belongs to."""
    for field in ("session_id", "sessionId"):
        value = event.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def claude_transcript_path(
    session_id: str, cwd: str, transcript: str = "",
) -> Path | None:
    """Locate the parent transcript holding this session's tool results.

    The hook event names it. Without that, derive it from the config directory,
    which `CLAUDE_CONFIG_DIR` can move away from `~/.claude`.
    """
    if not re.fullmatch(r"[\w-]+", session_id):
        return None
    given = Path(transcript)
    if given.name == f"{session_id}.jsonl" and given.is_file():
        return given
    slug = "-" + cwd.lstrip("/").replace("/", "-")
    if not cwd.startswith("/") or not re.fullmatch(r"[A-Za-z0-9_-]+", slug):
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config) if config else Path.home() / ".claude"
    candidate = base / "projects" / slug / f"{session_id}.jsonl"
    return candidate if candidate.is_file() else None


def task_notification(record: dict) -> str:
    """Return a task notification that the harness itself wrote, or "".

    Only the harness sets these markers, so pasted notification text does not
    count.
    """
    origin, attachment = record.get("origin"), record.get("attachment")
    message = record.get("message")
    text = None
    if isinstance(origin, dict) and origin.get("kind") == "task-notification":
        text = message.get("content") if isinstance(message, dict) else None
    elif (isinstance(attachment, dict)
          and attachment.get("commandMode") == "task-notification"):
        text = attachment.get("prompt")
    if not isinstance(text, str) or not text.startswith("<task-notification>"):
        return ""
    return text


def finished_calls(record: dict) -> set[str]:
    """Return the tool calls whose agent turn this record proves ended.

    A background agent returns a tool result at launch, so a result alone does
    not prove the turn ended.
    """
    notification = task_notification(record)
    if notification:
        # The summary and result that follow are agent-written text.
        fields = dict(NOTIFICATION_FIELD.findall(notification.split("<summary>")[0]))
        if fields.get("status") in TERMINAL_STATUSES:
            return {fields.get("tool-use-id", "")}
        return set()
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if record.get("type") != "user" or not isinstance(content, list):
        return set()
    entries = [entry for entry in content
               if isinstance(entry, dict) and entry.get("type") == "tool_result"]
    result = record.get("toolUseResult")
    # The record holds one status, so it cannot speak for several results.
    completed = (len(entries) == 1 and isinstance(result, dict)
                 and result.get("status") == "completed")
    return {
        entry.get("tool_use_id", "") for entry in entries
        if completed or entry.get("is_error") is True
    }


def proven_terminal_calls(path: Path, calls: set[str]) -> set[str]:
    """Outstanding native calls that the transcript proves ended."""
    needles = [call.encode() for call in calls]
    proven: set[str] = set()
    try:
        with path.open("rb") as stream:
            for line in stream:
                if not any(needle in line for needle in needles):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    proven.update(finished_calls(record) & calls)
    except OSError:
        return set()
    return proven


def reconcile_native(
    slots: dict, backend: str, owner: str, cwd: str, transcript: str = "",
) -> dict:
    """Drop native reservations whose turn provably ended in the transcript."""
    if backend != "claude":
        return slots
    pending = {slot["call"] for slot in slots.values()
               if slot.get("kind") == backend and slot.get("owner") == owner
               and slot.get("call")}
    if not pending:
        return slots
    path = claude_transcript_path(owner, cwd, transcript)
    if path is None:
        return slots
    done = proven_terminal_calls(path, pending)
    if not done:
        return slots
    return {key: slot for key, slot in slots.items()
            if not (slot.get("kind") == backend and slot.get("owner") == owner
                    and slot.get("call") in done)}


def reserve_native(backend: str, event: dict) -> str | None:
    """Admit one native subagent turn, counting it against the backend cap."""
    tool = event.get("tool_name", "").removeprefix("functions.")
    if tool in NATIVE_DENIED.get(backend, ()):
        return f"{backend} {tool} is disabled: swarms stay off; use Task subagents."
    if tool in NATIVE_FREE.get(backend, ()):
        return None
    if tool not in NATIVE_COUNTED.get(backend, ()):
        return None
    owner = native_owner(event)
    if not owner:
        return f"{backend} {tool} needs a parent session ID to reserve an agent slot."
    call = native_call_id(event)
    if not call:
        return f"{backend} {tool} needs a tool call ID to reserve an agent slot."
    key = f"{owner}:{call}"
    args = event.get("tool_input") or {}
    agent = args.get("subagent_type") or args.get("agent") or args.get("agent_id") or ""
    ensure_slots()
    with slot_lock():
        caps = load_caps()
        slots = load_slots()
        previous = json.dumps(slots)
        if key in slots:
            return "This request already holds an agent slot."
        slots = reconcile_native(
            slots, backend, owner, str(args.get("cwd") or event.get("cwd") or ""),
            str(event.get("transcript_path") or ""),
        )
        refusal = slot_refusal(backend, caps, slots, workers=WORKERS)
        if refusal:
            details = [f"{slot['owner']} {slot.get('task')} {slot.get('call') or '(no call ID)'}"
                       for slot in slots.values() if slot.get("kind") == backend]
            if details:
                refusal += ". Held: " + "; ".join(details)
            if json.dumps(slots) != previous:
                save_slots(slots)
            return refusal
        slots[key] = {
            **new_slot(backend, tool), "owner": owner, "call": call,
            "agent": agent if isinstance(agent, str) else "",
        }
        save_slots(slots)
    return None


def release_native(owner: str, kinds: tuple[str, ...] = ("claude", "codex"),
                   call: str | None = None) -> str:
    """Free a native reservation: the exact call, else the oldest of the owner.

    Returns the freed reservation ID, or an empty string when nothing matched.
    """
    if not owner:
        return ""
    with slot_lock():
        slots = load_slots()
        if call:
            key = f"{owner}:{call}"
            slot = slots.get(key)
            if slot is not None and slot.get("kind") in kinds and "call" in slot:
                del slots[key]
                save_slots(slots)
                return key
            return ""
        ordered = sorted(slots, key=lambda key: slots[key].get("reserved_at", 0))
        for key in ordered:
            slot = slots[key]
            if slot.get("kind") in kinds and slot.get("owner") == owner and "call" in slot:
                del slots[key]
                save_slots(slots)
                return key
    return ""


HEREDOC_TOKEN = re.compile(
    r"\$\(\([^()\n]*\)\)|"
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?P<comment>(?<![^\s;&|()])\#[^\n]*)"""
    r"|(?P<newline>\n)"
    r"""|(?<!<)<<(?P<tabs>-?)[ \t]*(?:'(?P<single>[\w.-]+)'"""
    r'''|"(?P<double>[\w.-]+)"|\\?(?P<plain>[\w.-]+))(?=$|[\s;&|()<>])''',
    re.DOTALL,
)
SHELL_INPUT = re.compile(
    r"(?:^|[;&|(\n])\s*(?:(?:env|command|[A-Za-z_]\w*=\S+)\s+)*"
    r"(?:[^\s;&|]+/)?(?:ba|z|da|k)?sh(?:\s|$)[^;&|\n]*$",
)


def without_literal_heredoc(command: str, *, quoted_only: bool = True) -> str:
    """Keep shell scripts visible. Cap checks also inspect expandable heredocs."""
    if "<<" not in command:
        return command
    result, pending = [], []
    start = cursor = 0
    while token := HEREDOC_TOKEN.search(command, cursor):
        cursor = token.end()
        delimiter = token["single"] or token["double"] or token["plain"]
        if delimiter:
            if quoted_only and pending:
                # Never hide a later writer behind an ambiguous cap redirect.
                return command
            line = command[cursor:].partition("\n")[0]
            if (SHELL_INPUT.search(command[:token.start()])
                    or re.search(r"\|\s*(?:\S+/)?(?:ba|z|da|k)?sh\b", line)):
                result.append(command[start:token.start()] + " ")
                start = cursor
                continue
            if quoted_only and token["plain"] and "\\" not in token[0]:
                return command
        if quoted_only and token["comment"]:
            continue
        if delimiter or token["comment"]:
            result.append(command[start:token.start()] + " ")
            start = cursor
            if delimiter:
                tabs = r"\t*" if token["tabs"] else ""
                pending.append(re.compile(
                    "^" + tabs + re.escape(delimiter) + r"\r?(?:\n|$)", re.MULTILINE,
                ))
        elif token["newline"] and pending:
            result.append(command[start:cursor])
            for terminator in pending:
                end = terminator.search(command, cursor)
                if not end:
                    # A stray redirect cannot swallow later launch checks.
                    if quoted_only:
                        return command
                    return "".join(result) + command[cursor:]
                cursor = end.end()
            start = cursor
            pending.clear()
    return "".join(result) + command[start:]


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
        elif command in WRAPPER_VALUES:
            index += 1
            while index < len(words) and words[index].startswith("-"):
                option = words[index]
                if command == "command" and option in {"-v", "-V"}:
                    return []
                index += 2 if option in WRAPPER_VALUES[command] else 1
                if option == "--":
                    break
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


def editable_control_path(path: str, cwd: Path) -> bool:
    """Allow the reviewed worker launcher and its test, but no sibling tools."""
    candidate = cwd / Path(expand_home(path)).expanduser()
    if candidate.name not in {"agent-worker", "agent_worker_test.py"}:
        return False
    directory = USER_HOME / ".config/claude/bin"
    return (candidate.parent.name == "bin" and candidate.parent.resolve() == directory.resolve()
            and not candidate.is_symlink())


def protected_path(path: str, cwd: Path) -> bool:
    """Recognize admission inputs, their ancestors and existing aliases."""
    candidate = cwd / Path(expand_home(path)).expanduser()
    candidates = {Path(os.path.abspath(candidate)), candidate.resolve()}
    trees = (
        WORKERS, USER_HOME / ".copilot/session-state",
        USER_HOME / ".local/state/ai-rounds",
        USER_HOME / ".config/claude/bin",
    )
    files = (
        SLOTS, SLOTS.with_suffix(".lock"), BOOT,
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
    if name in {"apply_patch", "functions.apply_patch"} and isinstance(args, str):
        args = {"input": args}
    cwd = Path(args.get("workdir") or event.get("cwd") or ".")
    if name in {"Bash", "bash", "exec_command", "functions.exec_command"}:
        command = args.get("command") or args.get("cmd") or ""
        previous_separator = ""
        slot_redirect = False
        slot_chain = False
        for segment, separator in shell_segments(command):
            is_slot_command = False
            dropped_fd = False
            try:
                words = shlex.split(segment, comments=True)
            except ValueError:
                words = []
            if (
                words
                and re.fullmatch(r"[0-9]+", words[-1])
                and "#" not in segment
                and re.search(r"(?<!\\)\s[0-9]+$", segment)
                and re.match(r"[<>]", separator)
            ):
                words = words[:-1]
                dropped_fd = True
            if words and slot_redirect and re.match(r"[<>]", previous_separator) and len(words) > 1:
                return "Agent tools may inspect slots only without extra arguments after a redirection."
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
                slot_index = next(
                    (
                        index
                        for index, word in enumerate(words)
                        if Path(word).name == "agent-slots"
                    ),
                    None,
                )
                slot_args = words[slot_index + 1:] if slot_index is not None else None
                is_slot_command = command_name == "agent-slots" or (
                    runs_script and slot_index is not None
                )
                allowed_slot = slot_args in ([], ["status"]) or (
                    slot_args is not None
                    and len(slot_args) == 3
                    and slot_args[0] == "recover"
                    and bool(slot_args[1])
                    and slot_args[2] == "--confirm-stopped"
                )
                if is_slot_command and not allowed_slot:
                    return (
                        "Agent tools may inspect slots and recover only an exact "
                        "proven-stopped reservation with "
                        "`agent-slots recover ID --confirm-stopped`."
                    )
                if is_slot_command and slot_args and slot_args[0] == "recover":
                    with slot_lock():
                        if unidentified_call(load_slots().get(slot_args[1], {})):
                            return "Only the user may recover an unidentified Copilot call."
                targets = write_targets(command_name, words[1:], cwd)
                if any(protected_path(path, cwd) for path in targets):
                    return "Only the user may edit protected agent control files."
            previous_separator = separator
            redirected = bool(re.match(r"[<>]", separator))
            slot_redirect = redirected and (
                (dropped_fd and (is_slot_command or slot_chain)) or slot_redirect
            )
            slot_chain = redirected and (is_slot_command or slot_chain)
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "functions.apply_patch"}:
        patch = args.get("input") or args.get("patch") or args.get("patch_text") or args.get("command") or ""
        paths = PATCH_TARGET.findall(patch)
        paths.extend(args[key] for key in ("file_path", "path", "notebook_path") if args.get(key))
        # Only structured edits expose the launcher path to the skill gate.
        for path in paths:
            if not event.get("agent_id") and editable_control_path(path, cwd):
                continue
            if protected_path(path, cwd):
                return "Only the user may edit protected agent control files."
    return None
