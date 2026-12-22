"""Advisory project timing and single-use qualification claims.

The coordinator starts a round from its worktree root. A stable project lock
serializes dispatch, time accounting and stage claims across sessions. A claim
records admission, never execution or success. Do not store raw shell arguments.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import contextmanager
import ctypes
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
EXPECTATIONS = {*KINDS, "focused", "review"}
PHASES = ("queue", "edits", "builds", "rebuild", "tests", "review", "reruns")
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
        raise ValueError(f"Missing project policy: {path}")
    if path.stat().st_size > 256_000:
        raise ValueError("Use a project policy under 256 KB")
    text = path.read_text()
    if path.suffix.lower() == ".md":
        lines = re.findall(r"^round-(?:expectations|limits):[ \t]*(.+)$", text, re.M)
        if len(lines) != 1:
            raise ValueError("Expected one round-expectations: JSON line")
        text = lines[0]

    def distinct(pairs: list[tuple[str, object]]) -> dict:
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("Duplicate project policy key")
        return values

    values = json.loads(text, object_pairs_hook=distinct)
    if not isinstance(values, dict):
        raise ValueError("Expected a project policy object")
    rules = values.pop("commands", [])
    wrappers = values.pop("wrappers", [])
    # Previously the five expectations were flat keys called limits.
    if "expectations_s" in values:
        if len(values) != 1:
            raise ValueError("Do not mix flat and nested project expectations")
        values = values["expectations_s"]
    if (not isinstance(values, dict) or not set(values) <= EXPECTATIONS
            or any(type(v) is not int or v <= 0 for v in values.values())):
        raise ValueError(f"Use positive integer seconds for {sorted(EXPECTATIONS)}")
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


def _sample() -> tuple[int, int, str]:
    """A missing boot ID degrades timing, not candidate admission."""
    try:
        return _reading()
    except (OSError, UnicodeError, ValueError, AttributeError):
        return int(time.time()), int(time.monotonic()), ""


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
    policy: Path | None = None, scope: str = "",
) -> str:
    """Start a new assignment, never overwrite an earlier clock or its claims."""
    if kind not in KINDS or not ROUND.fullmatch(name):
        raise ValueError("Invalid kind or round ID")
    source = (policy or root / ".agent-rounds.json").resolve()
    expectations, rules = _policy(source) if policy or source.exists() else ({}, {})
    now, ticks, boot = _sample()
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
            "expectations_s": expectations, "source": str(source),
            "rules": rules, "scope": scope,
            "boot": boot, "ticks": ticks,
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
    """Compare with the project's pinned expectations, never a global cutoff."""
    elapsed = state["elapsed"]
    kind = state["kind"]
    expected = state.get("expectations_s", state.get("limits", {}))
    reported = state.get("reported", {})
    lines = [f'{kind} {state["id"]}: elapsed {elapsed}s']
    anomalies = []
    for key, seconds in ((kind, elapsed), ("focused", reported.get("focused")),
                         ("review", reported.get("review"))):
        if seconds is None:
            continue
        label = "" if key == kind else f"{key} {seconds}s, "
        baseline = expected.get(key)
        if baseline:
            lines.append(f"{label}{seconds / baseline:.4g}x baseline {baseline}s")
            if seconds > baseline:
                anomalies.append(key)
        else:
            lines.append(label + "baseline unknown")
    if state.get("gap"):
        lines.append(state["gap"])
    parts = [(key, reported[key]) for key in PHASES if key in reported]
    if parts:
        unknown = elapsed - sum(seconds for _, seconds in parts)
        if unknown > 0:
            parts.append(("unattributed", unknown))
        lines.append("reported: " + ", ".join(
            f"{key} {seconds / elapsed:.0%} ({seconds}s)" if elapsed else f"{key} 0s"
            for key, seconds in parts
        ))
    else:
        lines.append("phase times unknown")
    if anomalies:
        lines.append("ANOMALY " + ", ".join(anomalies)
                     + ": verify the breakdown and fix the cause (timing only)")
    return "; ".join(lines)


def _advance(folder: Path, dispatch: dict, *, repair: bool = False) -> dict:
    """Read a consistent timing snapshot without changing a claim or dispatch."""
    state = json.loads((folder / "checkpoint.json").read_text())
    if not repair and state != json.loads((folder / "clock.json").read_text()):
        raise ValueError("Clock differs from checkpoint")
    if (any(state[k] != v for k, v in dispatch.items())
            or type(state["elapsed"]) is not int or state["elapsed"] < 0):
        raise ValueError("Invalid dispatch or checkpoint")
    now, ticks, boot = _sample()
    wall = now - state["last"]
    delta = ticks - state["last_ticks"] if boot and boot == state["last_boot"] else wall
    if not boot:
        state["gap"] = "boot unknown; using wall time"
    elif delta < 0 or delta - wall > 120:
        state["gap"] = "clock rollback; elapsed uncertain"
    elapsed = max(state["elapsed"] + max(0, delta), now - state["start"])
    state.update(last=now, last_ticks=ticks, last_boot=boot, elapsed=elapsed)
    return state


def _record(state: dict, values: list[str]) -> None:
    """Merge cumulative disjoint seconds. The longest focused check may overlap."""
    reported = state.setdefault("reported", {})
    seen = set()
    for item in values:
        key, _, raw = item.partition("=")
        if (key not in (*PHASES, "focused") or key in seen or not raw.isdecimal()
                or not reported.get(key, 0) <= int(raw) <= state["elapsed"]):
            raise ValueError(f"Invalid or decreasing phase seconds: {key}")
        seen.add(key)
        reported[key] = int(raw)
    if sum(reported.get(k, 0) for k in PHASES) > state["elapsed"]:
        raise ValueError("Phase totals exceed elapsed time; remove overlap")


def _dispatch(root: Path, directory: Path, scope: str) -> tuple[Path, dict]:
    """Verify authority records separately from advisory timing."""
    dispatch = json.loads(_active(directory, scope).read_text())
    if (dispatch["root"] != str(root) or dispatch["scope"] != scope
            or not ROUND.fullmatch(dispatch["id"])):
        raise ValueError("Invalid active round")
    folder = directory / dispatch["id"]
    if dispatch != json.loads((folder / "dispatch.json").read_text()):
        raise ValueError("Active record differs from original dispatch")
    return folder, dispatch


def snapshot(root: Path, scope: str = "") -> str:
    """Read-only wake snapshot. Report a race or missing record as a gap."""
    root = root.resolve()
    directory = STORE / digest(str(root))
    try:
        folder, dispatch = _dispatch(root, directory, scope)
        summary = _summary(_advance(folder, dispatch))
        if _dispatch(root, directory, scope)[1] != dispatch:
            return "Round changed during probe; reconcile"
        return summary
    except Exception:  # A broken timing source must not block a wake or focused check.
        return "Round timing unavailable; check root, scope and status"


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
    close: str = "", scope: str = "", record: str = "",
    seconds: list[str] | None = None,
) -> str:
    """Return clock status or atomically reserve one qualification stage."""
    directory = STORE / digest(str(root))
    if not _active(directory, scope).exists():
        raise ValueError(
            "No clock or active assignment. Coordinator: at the project root run "
            "python3 ~/.config/claude/hooks/round_clock.py start KIND ID"
        )
    with locked(root) as directory:
        try:
            folder, dispatch = _dispatch(root, directory, scope)
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise ValueError(
                f"{directory}: restore the original dispatch and claims from backup"
            ) from error
        if any(name and name != dispatch["id"] for name in (repair, record, close)):
            raise ValueError("Wrong active round ID")
        try:
            state = _advance(folder, dispatch, repair=bool(repair))
            if record:
                _record(state, seconds or [])
            summary = _summary(state)
            _save(folder / "checkpoint.json", state)
            _save(folder / "clock.json", state)
        except Exception as error:
            # Only telemetry failed. Admission still needs the verified dispatch,
            # frozen marker, owner, clean candidate and unspent claim below.
            if not (stage or retry or transfer or close):
                raise ValueError(f"Check timing and repair ID: {error}") from error
            state = dict(dispatch, elapsed=None, gap="timing unavailable")
            summary = f'{dispatch["id"]}: timing unavailable'
            if not close:
                summary += "; verify and repair ID"
        if close:
            _save(folder / "closed.json", state)
            _active(directory, scope).unlink()
            return f"Closed {summary}. No qualification result implied"
        if stage or retry or transfer:
            if dispatch["kind"] != "qualification":
                raise ValueError(f"{summary}. Iteration permits focused checks only")
            try:
                if transfer:
                    if dispatch["id"] != transfer or not owner:
                        raise ValueError("Wrong assignment or missing new owner")
                    prior = _frozen(folder, dispatch)["owner"]
                    _save(folder / "owner.json", {
                        "frozen": dispatch["frozen"], "from": prior, "owner": owner,
                    })
                elif retry:
                    _retry(folder, dispatch, retry)
                else:
                    _claim(folder, dispatch, stage, command, owner)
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
    begin.add_argument("--policy", "--limits", type=Path)
    for field in ("candidate", "owner", "inputs", "after"):
        begin.add_argument("--" + field, default="")
    begin.add_argument("--allow", action="append", default=[])
    action.add_parser("status")
    report = action.add_parser("record")
    report.add_argument("name")
    report.add_argument("seconds", nargs="+", metavar="PHASE=SECONDS")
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
                previous=args.after, policy=args.policy, scope=args.scope,
            ))
        elif args.action == "record":
            print(inspect_round(
                root, scope=args.scope, record=args.name, seconds=args.seconds,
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
