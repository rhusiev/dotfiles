"""Project clocks and single-use admission for reviewed qualification commands.

The coordinator starts a round from its worktree root. A stable project lock
serializes dispatch, time accounting and stage claims across sessions. A claim
records admission, never execution or success. Do not store raw shell arguments.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import ctypes
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from plan_state import write_atomically

KINDS = ("fix", "feature", "qualification")
LIMIT_KEYS = {*KINDS, "focused", "review"}
STAGES = {"tests", "browser", "image", "provision"}
ROUND = re.compile(r"[a-zA-Z0-9_-]{1,80}")
STORE = Path.home() / ".local/state/ai-rounds"


def digest(text: str) -> str:
    """Identify a canonical root, command or input, not an authority token."""
    return hashlib.sha256(text.encode()).hexdigest()


def project(cwd: Path) -> Path:
    """Use the nearest registered root. Never inherit across Git worktrees."""
    cwd = cwd.resolve()
    for root in (cwd, *cwd.parents):
        if (root / ".git").exists() or (STORE / digest(str(root))).exists():
            return root
    return cwd


def _policy(path: Path) -> tuple[dict[str, int], dict]:
    """Read explicit project seconds and optional literal command rules."""
    if not path.is_file():
        raise ValueError(
            f"Missing {path}. Agree project limits and supply --limits PATH"
        )
    if path.stat().st_size > 256_000:
        raise ValueError("Use a project limit file under 256 KB")
    text = path.read_text()
    if path.suffix.lower() == ".md":
        lines = re.findall(r"^round-limits:[ \t]*(.+)$", text, re.MULTILINE)
        if len(lines) != 1:
            raise ValueError("Expected one round-limits: JSON line in project policy")
        text = lines[0]

    def distinct(pairs: list[tuple[str, object]]) -> dict:
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("Duplicate project limit")
        return values

    values = json.loads(text, object_pairs_hook=distinct)
    if not isinstance(values, dict):
        raise ValueError("Expected a project policy object")
    rules = values.pop("commands", [])
    wrappers = values.pop("wrappers", [])
    if set(values) != LIMIT_KEYS or any(
        type(v) is not int or v <= 0 for v in values.values()
    ):
        raise ValueError(f"Supply positive integer seconds for {sorted(LIMIT_KEYS)}")
    if not isinstance(rules, list) or not isinstance(wrappers, list) or not all(
        isinstance(w, str) and w for w in wrappers
    ):
        raise ValueError("Expected lists of commands and wrapper names")
    for rule in rules:
        if (not isinstance(rule, dict) or rule.get("stage") not in STAGES
                or not rule.get("prefix") or not isinstance(rule.get("focus"), str)
                or not isinstance(rule.get("selector", ""), str)
                or rule.get("selector_format", "single") not in ("single", "pair")
                or "selector_format" in rule and not rule.get("selector")
                or not set(rule) <= {
                    "prefix", "any", "stage", "focus", "selector", "selector_format",
                }
                or not all(isinstance(items, list) and all(
                    isinstance(item, str) and item for item in items
                ) for items in (rule["prefix"], rule.get("any", [])))):
            raise ValueError("Invalid project command rule")
    return values, {"commands": rules, "wrappers": wrappers}


def _active(directory: Path, scope: str) -> Path:
    if not scope:
        return directory / "active.json"
    if not ROUND.fullmatch(scope):
        raise ValueError("Invalid round scope")
    return directory / f"active-{scope}.json"


def command_rules(root: Path, scope: str) -> dict:
    """An active dispatch pins rules. Before dispatch, use the project file."""
    active = _active(STORE / digest(str(root)), scope)
    if active.is_file():
        return json.loads(active.read_text())["rules"]
    policy = root / ".agent-rounds.json"
    return _policy(policy)[1] if policy.is_file() else {}


def _reading() -> tuple[int, int, str]:
    if sys.platform == "darwin":
        buf = ctypes.create_string_buffer(128)
        size = ctypes.c_size_t(len(buf))
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.sysctlbyname(
            b"kern.bootsessionuuid", buf, ctypes.byref(size), None, 0,
        ):
            raise OSError(ctypes.get_errno(), "Cannot read the boot identifier")
        boot = buf.value.decode("ascii")
    else:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text()
    if not boot.strip():
        raise ValueError("Missing boot ID")
    return int(time.time()), int(time.monotonic()), boot.strip()


def _clean_head(root: Path) -> str:
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
            cwd=root, text=True, stderr=subprocess.DEVNULL, timeout=2,
        ).strip()

    if Path(git("rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Qualification requires the worktree root")
    head = git("rev-parse", "--verify", "HEAD")
    if git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Dirty candidate: freeze and review a clean worktree")
    return head


def _save(path: Path, record: dict) -> None:
    write_atomically(path, json.dumps(record, sort_keys=True).encode())


@contextmanager
def locked(root: Path) -> Iterator[Path]:
    """Never wait inside a hook for an occupied project lock."""
    directory = STORE / digest(str(root))
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory / "project.lock", os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Round busy: check status before retry") from error
        yield directory


def start(
    root: Path, kind: str, name: str, *, candidate: str = "", owner: str = "",
    commands: tuple[str, ...] = (), inputs: str = "", previous: str = "",
    limits: Path | None = None, scope: str = "",
) -> str:
    """Start a new assignment, never overwrite an earlier clock or its claims."""
    if kind not in KINDS or not ROUND.fullmatch(name):
        raise ValueError("Invalid kind or round ID")
    source = (limits or root / ".agent-rounds.json").resolve()
    budgets, rules = _policy(source)
    now, ticks, boot = _reading()
    if kind == "qualification":
        if not owner or not commands or not all(c.strip() for c in commands):
            raise ValueError("Supply --owner and --allow for each reviewed command")
        if not candidate or candidate != _clean_head(root):
            raise ValueError("Supply --candidate with the reviewed full HEAD")
        if inputs and not re.fullmatch(r"[a-f0-9]{64}", inputs):
            raise ValueError("Supply a SHA-256 provisioning input key")
    elif candidate or owner or commands or inputs:
        raise ValueError("Only qualification can freeze commands")
    with locked(root) as directory:
        active = _active(directory, scope)
        current = json.loads(active.read_text())["id"] if active.exists() else ""
        if current != previous:
            raise ValueError(f"Reconcile active round {current!r}, then use --after ID")
        if candidate and (directory / f"frozen-{candidate}").exists():
            raise ValueError("Candidate already frozen. Use status, not a new clock")
        folder = directory / name
        if folder.exists():
            raise ValueError("Round already started. Resume with status, not start")
        folder.mkdir(mode=0o700)
        record = {
            "root": str(root), "kind": kind, "id": name, "start": now,
            "limits": budgets, "source": str(source),
            "rules": rules, "scope": scope,
            "deadline": now + budgets[kind], "boot": boot, "ticks": ticks,
        }
        if kind == "qualification":
            frozen = {
                **record, "owner": owner, "candidate": candidate, "inputs": inputs,
                "commands": [digest(cmd) for cmd in commands],
            }
            _save(folder / "frozen.json", frozen)
            record["frozen"] = digest((folder / "frozen.json").read_text())
        _save(folder / "dispatch.json", record)
        state = dict(record, elapsed=0, last=now, last_ticks=ticks, last_boot=boot)
        _save(folder / "checkpoint.json", state)
        _save(folder / "clock.json", state)
        _save(active, record)
        if candidate:
            _save(directory / f"frozen-{candidate}", {"id": name})
    return _summary(state)


def _summary(state: dict) -> str:
    remaining = max(0, state["limits"][state["kind"]] - state["elapsed"])
    deadline = datetime.fromtimestamp(state["deadline"], timezone.utc).isoformat()
    return (
        f'{state["kind"]} {state["id"]}: elapsed {state["elapsed"]}s, '
        f'remaining {remaining}s, deadline {deadline}'
    )


def _advance(folder: Path, dispatch: dict, *, repair: bool) -> dict:
    """Checkpoint before publishing. A crash holds launches until reconciliation."""
    state = json.loads((folder / "checkpoint.json").read_text())
    if not repair and state != json.loads((folder / "clock.json").read_text()):
        raise ValueError("Clock differs from checkpoint")
    if (any(state[k] != v for k, v in dispatch.items())
            or type(state["elapsed"]) is not int or state["elapsed"] < 0
            or state["deadline"] != state["start"] + state["limits"][state["kind"]]):
        raise ValueError("Invalid dispatch or checkpoint")
    now, ticks, boot = _reading()
    wall = now - state["last"]
    delta = ticks - state["last_ticks"] if boot == state["last_boot"] else max(0, wall)
    if delta < 0 or delta - wall > 120 or now < state["last"] - 120:
        raise ValueError("Clock rollback: correct the host time first")
    elapsed = max(state["elapsed"] + delta, now - state["start"])
    state.update(last=now, last_ticks=ticks, last_boot=boot, elapsed=elapsed)
    _save(folder / "checkpoint.json", state)
    _save(folder / "clock.json", state)
    return state


def _frozen(folder: Path, state: dict) -> dict:
    marker = (folder / "frozen.json").read_text()
    if digest(marker) != state["frozen"]:
        raise ValueError("Frozen marker differs from dispatch")
    frozen = json.loads(marker)
    index = folder.parent / f'frozen-{frozen["candidate"]}'
    if json.loads(index.read_text()) != {"id": state["id"]}:
        raise ValueError("Wrong frozen assignment")
    transfer = folder / "owner.json"
    if transfer.exists():
        replacement = json.loads(transfer.read_text())
        if replacement["frozen"] != state["frozen"] or not replacement["owner"]:
            raise ValueError("Wrong ownership transfer")
        frozen["owner"] = replacement["owner"]
    return frozen


def _claim(
    folder: Path, state: dict, stage: str, command: str, owner: str,
) -> None:
    frozen = _frozen(folder, state)
    if owner != frozen["owner"] or digest(command) not in frozen["commands"]:
        raise ValueError("Not the frozen owner and exact command")
    candidate = frozen["candidate"]
    if candidate != _clean_head(Path(state["root"])):
        raise ValueError("HEAD changed: review and freeze the new candidate")
    # Git may have used the last seconds of the assignment.
    fresh = _advance(
        folder, json.loads((folder / "dispatch.json").read_text()), repair=False,
    )
    if fresh["elapsed"] >= fresh["limits"]["qualification"]:
        raise ValueError(f"Expired during candidate check: {_summary(fresh)}")
    key = candidate
    if stage == "provision":
        key = frozen["inputs"]
        if not key:
            raise ValueError("Reuse cached tools or freeze changed --inputs")
    command_id = digest(command)
    claim = folder.parent / f"spent-{stage}-{command_id}-{key}.json"
    record = {"round": state["id"], "command": command_id, "owner": owner}
    if claim.exists():
        retry = folder / f"retry-{stage}-{command_id}.json"
        failed = json.loads(retry.read_text())["claim"] if retry.exists() else {}
        if any(failed.get(k) != record[k] for k in ("round", "command")):
            raise ValueError(
                f"{stage} already admitted. Verify a failed receipt before retry"
            )
        if failed != json.loads(claim.read_text()):
            raise ValueError("Retry no longer matches the original claim")
        retry.rename(folder / f"used-{stage}-{command_id}.json")
        return
    _save(claim, record)


def _retry(folder: Path, state: dict, receipt: Path) -> None:
    """Require evidence for one retry of the same failed command, not a new gate."""
    frozen = _frozen(folder, state)
    text = receipt.read_text()
    failure = json.loads(text)
    stage = failure["stage"]
    if (stage not in STAGES or failure["outcome"] != "failed"
            or not all(isinstance(failure[k], str) and failure[k].strip()
                       for k in ("cause", "correction"))):
        raise ValueError("Expected a failed stage, cause and correction")
    key = frozen["inputs"] if stage == "provision" else frozen["candidate"]
    command_id = failure["command"]
    if command_id not in frozen["commands"]:
        raise ValueError("Not a frozen command")
    path = folder.parent / f"spent-{stage}-{command_id}-{key}.json"
    claim = json.loads(path.read_text())
    if (claim["round"] != state["id"] or failure["candidate"] != frozen["candidate"]
            or any(claim[k] != failure[k] for k in ("round", "command", "owner"))):
        raise ValueError("Failure does not match this claim")
    retry = folder / f"retry-{stage}-{command_id}.json"
    if retry.exists() or (folder / f"used-{stage}-{command_id}.json").exists():
        raise ValueError("Already issued a retry")
    _save(retry, {"claim": claim, "receipt": digest(text)})


def inspect_round(
    root: Path, stage: str = "", command: str = "", owner: str = "",
    *, repair: str = "", retry: Path | None = None, transfer: str = "",
    close: str = "", scope: str = "",
) -> str:
    """Return clock status or atomically reserve one qualification stage."""
    directory = STORE / digest(str(root))
    if not _active(directory, scope).exists():
        raise ValueError(
            "No clock. Coordinator: at the project root run "
            "python3 ~/.config/claude/hooks/round_clock.py start KIND ID"
        )
    with locked(root) as directory:
        try:
            active = _active(directory, scope)
            dispatch = json.loads(active.read_text())
            if (dispatch["root"] != str(root) or dispatch["scope"] != scope
                    or not ROUND.fullmatch(dispatch["id"])):
                raise ValueError("Invalid active round")
            folder = directory / dispatch["id"]
            if dispatch != json.loads((folder / "dispatch.json").read_text()):
                raise ValueError("Active record differs from original dispatch")
            if repair and dispatch["id"] != repair:
                raise ValueError("Wrong repair ID")
            state = _advance(folder, dispatch, repair=bool(repair))
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise ValueError(
                f"{directory}: {error}. Coordinator: verify dispatch, checkpoint "
                "and claims, then run round_clock.py repair ID. Restore damaged "
                "evidence from backup, never reset the clock"
            ) from error
        summary = _summary(state)
        if close:
            if close != dispatch["id"]:
                raise ValueError("Wrong round to close")
            _save(folder / "closed.json", state)
            active.unlink()
            return f"Closed {summary}. No qualification result implied"
        if stage or retry or transfer:
            if state["kind"] != "qualification":
                raise ValueError(f"{summary}. Iteration permits focused checks only")
            if state["elapsed"] >= state["limits"]["qualification"]:
                raise ValueError(f"{summary}. Expired: report missing coverage")
            try:
                if transfer:
                    if dispatch["id"] != transfer or not owner:
                        raise ValueError("Wrong assignment or missing new owner")
                    prior = _frozen(folder, state)["owner"]
                    _save(folder / "owner.json", {
                        "frozen": state["frozen"], "from": prior, "owner": owner,
                    })
                elif retry:
                    _retry(folder, state, retry)
                else:
                    _claim(folder, state, stage, command, owner)
            except (ValueError, OSError, KeyError, TypeError) as error:
                raise ValueError(f"{summary}. {error}") from error
        return summary


def main() -> None:
    """Coordinator CLI. Run from the physical project root."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", default="")
    action = parser.add_subparsers(dest="action", required=True)
    begin = action.add_parser("start")
    begin.add_argument("kind", choices=KINDS)
    begin.add_argument("name")
    begin.add_argument("--limits", type=Path)
    for field in ("candidate", "owner", "inputs", "after"):
        begin.add_argument("--" + field, default="")
    begin.add_argument("--allow", action="append", default=[])
    action.add_parser("status")
    action.add_parser("repair").add_argument("name")
    action.add_parser("close").add_argument("name")
    action.add_parser("retry").add_argument("receipt", type=Path)
    transfer = action.add_parser("reassign")
    transfer.add_argument("name")
    transfer.add_argument("--owner", required=True)
    args = parser.parse_args()
    try:
        root = project(Path.cwd())
        if args.action == "start":
            if root != Path.cwd():
                raise ValueError(f"Start at {root}")
            print(start(
                root, args.kind, args.name, candidate=args.candidate,
                owner=args.owner, commands=tuple(args.allow), inputs=args.inputs,
                previous=args.after, limits=args.limits, scope=args.scope,
            ))
        elif args.action == "reassign":
            print(inspect_round(
                root, transfer=args.name, owner=args.owner, scope=args.scope,
            ))
        else:
            repair = args.name if args.action == "repair" else ""
            retry = args.receipt if args.action == "retry" else None
            close = args.name if args.action == "close" else ""
            print(inspect_round(
                root, repair=repair, retry=retry, close=close, scope=args.scope,
            ))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
