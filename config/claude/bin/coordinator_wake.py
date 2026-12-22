#!/usr/bin/env python3
"""Probe and record a differential hourly wake without reading plan text aloud."""

from __future__ import annotations

import argparse
from collections.abc import Callable
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
from plan_state import plan_for, write_atomically

MAX_STATE_BYTES = 12_000
SCHEMA_VERSION = 2
SHA256 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def plan_stamp(path: Path) -> dict[str, int | str]:
    """Fingerprint current bytes, refusing a detectable concurrent write."""
    def identity(stat: os.stat_result) -> tuple[int, ...]:
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(64 * 1024), b""):
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    if identity(before) != identity(after) or identity(after) != identity(path.stat()):
        raise ValueError(f"{path} changed while hashing; probe again")
    return {
        "sha256": digest.hexdigest(), "mtime_ns": after.st_mtime_ns, "bytes": after.st_size,
    }


def count(value: object) -> bool:
    """Accept nonnegative counts, excluding JSON booleans."""
    return type(value) is int and value >= 0


def label(value: object) -> bool:
    """Accept only nonblank, single-line labels."""
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def labels(value: object) -> bool:
    """Accept a list of labels, not arbitrary JSON values."""
    return isinstance(value, list) and all(label(item) for item in value)


def fields(value: object, validators: dict[str, Callable[[object], bool]]) -> bool:
    """Accept only the named keys with values that pass their checks."""
    return isinstance(value, dict) and value.keys() == validators.keys() and all(
        check(value[key]) for key, check in validators.items()
    )


def entries(value: object, validators: dict[str, Callable[[object], bool]]) -> bool:
    """Check that each stable ID maps to an exact, typed row."""
    return isinstance(value, dict) and all(
        label(key) and fields(row, validators)
        for key, row in value.items()
    )


def validate_observations(data: object) -> None:
    """Reject unknown fields and malformed audit evidence at any depth."""
    if not isinstance(data, dict) or set(data) != {
        "workers", "assignments", "shells", "stop_audit", "progress", "gaps",
    }:
        raise ValueError("expected workers, assignments, shells, stop_audit, progress, gaps")
    if not entries(data["workers"], {
        "state": label,
        "turn": lambda value: value is None or label(value),
        "head": lambda value: value is None
        or (isinstance(value, str) and COMMIT.fullmatch(value) is not None),
        "unread": lambda value: value is None or type(value) is bool,
        "receipt": lambda value: value is None or label(value),
    }):
        raise ValueError("workers need only typed state, turn, head, unread and receipt")
    if not entries(data["assignments"], {"owner": label, "next": label, "wake": label}):
        raise ValueError("open assignments need only owner, next and wake labels per ID")
    if not fields(data["shells"], {
        "before": count, "after": count, "cleared": labels, "retained": labels, "gaps": labels,
    }):
        raise ValueError("shell audit needs only before/after counts and cleared/retained/gap lists")
    if not fields(data["stop_audit"], {
        "result": lambda value: value in ("clear", "missed", "pending"),
        "evidence": label,
    }):
        raise ValueError("stop audit needs a clear, missed or pending result with evidence")
    progress = data["progress"]
    if not entries(progress, {"done": count, "total": count}) or not all(
        row["done"] <= row["total"] for row in progress.values()
    ):
        raise ValueError("each progress area needs 0 <= done <= total")
    if not labels(data["gaps"]):
        raise ValueError("gaps must be a list of labels")


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate keys instead of silently losing input fields."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("wake JSON contains duplicate keys")
    return result


def read_state(path: Path, owner: str) -> tuple[str, dict | None, str | None]:
    """Return a revision, usable prior observation or reason to reconcile afresh."""
    if path.is_symlink():
        raise ValueError(f"{path} must not be a symlink")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_STATE_BYTES + 1)
    except FileNotFoundError:
        return "absent", None, "no baseline"
    if len(data) > MAX_STATE_BYTES:
        raise ValueError(f"{path} exceeds {MAX_STATE_BYTES} bytes; inspect it with its owner")
    revision = hashlib.sha256(data).hexdigest()
    try:
        state = json.loads(data, object_pairs_hook=unique_fields)
        if not fields(state, {
            "version": count,
            "owner": label,
            "observed_at_ns": count,
            "full_audit_at_ns": lambda value: value is None or count(value),
            "plan": lambda stamp: fields(stamp, {
                "sha256": lambda value: isinstance(value, str)
                and SHA256.fullmatch(value) is not None,
                "mtime_ns": count,
                "bytes": count,
            }),
            "disk_free_bytes": count,
            "observations": lambda value: isinstance(value, dict),
        }):
            raise ValueError("invalid state fields")
        if state["version"] != SCHEMA_VERSION or state["owner"] != owner:
            return revision, None, "schema or coordinator changed"
        audit_at = state["full_audit_at_ns"]
        if audit_at is not None and audit_at > state["observed_at_ns"]:
            raise ValueError("full audit recorded after its observation")
        validate_observations(state["observations"])
    except (ValueError, RecursionError):
        return revision, None, "invalid baseline"
    return revision, state, None


def probe(plan: Path, owner: str) -> dict:
    """Describe the wake delta without interpreting receipts or reading plan text."""
    current = plan_stamp(plan)
    revision, prior, problem = read_state(plan.with_name("wake-state.json"), owner)
    elapsed_s = (time.time_ns() - prior["observed_at_ns"]) // 10**9 if prior else None
    if elapsed_s is not None and elapsed_s < 0:
        problem = "clock moved backwards"
    return {
        "state_revision": revision,
        "plan": current,
        "requires_full_plan": prior is None or problem is not None
        or current["sha256"] != prior["plan"]["sha256"],
        "plan_mtime_changed": current["mtime_ns"] != prior["plan"]["mtime_ns"] if prior else None,
        "elapsed_s": elapsed_s,
        "baseline_problem": problem,
        "disk_free_bytes": shutil.disk_usage(plan.parent).free,
        "previous": prior,
    }


def record(
    plan: Path, owner: str, expected_plan: str, expected_revision: str, observations: dict,
    *, full_audit: bool = False,
) -> None:
    """Save a reconciled wake without overwriting a newer state or blessing new plan bytes."""
    validate_observations(observations)
    state_path = plan.with_name("wake-state.json")
    lock_path = state_path.with_suffix(".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        revision, prior, _ = read_state(state_path, owner)
        if revision != expected_revision:
            raise ValueError("wake state changed; probe and reconcile before recording")
        stamp = plan_stamp(plan)
        if stamp["sha256"] != expected_plan:
            raise ValueError("plan changed; reconcile the new version before recording")
        observed_at = time.time_ns()
        audit_at = prior["full_audit_at_ns"] if prior else None
        if full_audit:
            audit_at = observed_at
        elif prior and prior["observed_at_ns"] > observed_at:
            audit_at = None
        state = {
            "version": SCHEMA_VERSION,
            "owner": owner,
            "observed_at_ns": observed_at,
            "full_audit_at_ns": audit_at,
            "plan": stamp,
            "disk_free_bytes": shutil.disk_usage(plan.parent).free,
            "observations": observations,
        }
        data = (json.dumps(state, allow_nan=False, separators=(",", ":")) + "\n").encode()
        if len(data) > MAX_STATE_BYTES:
            raise ValueError(f"wake state exceeds {MAX_STATE_BYTES} bytes; save details separately")
        write_atomically(state_path, data)


def main() -> int:
    """Run the read-only probe or record from explicitly reconciled JSON on stdin."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True, help="bound plan.md path")
    parser.add_argument("--owner", required=True, help="full coordinator session ID")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("probe")
    inspect.add_argument("--round-root", type=Path)
    inspect.add_argument("--round-scope", default="")
    store = commands.add_parser("record")
    store.add_argument("--plan-sha256", required=True)
    store.add_argument("--state-revision", required=True)
    store.add_argument("--full-audit", action="store_true", help="full audit completed this wake")
    args = parser.parse_args()
    try:
        if (
            args.plan.name != "plan.md" or args.plan.is_symlink()
            or not re.fullmatch(r"[A-Za-z0-9_-]+", args.owner)
        ):
            raise ValueError("use the bound regular plan.md and full coordinator ID")
        plan = args.plan.resolve(strict=True)
        if not plan.is_file() or plan != plan_for(args.owner):
            raise ValueError(f"{plan} is not the plan bound to {args.owner}")
        if args.command == "probe":
            result = probe(plan, args.owner)
            if args.round_root is not None:
                from round_clock import snapshot

                result["round_summary"] = snapshot(args.round_root, args.round_scope)
            print(json.dumps(result, separators=(",", ":")))
        else:
            data = sys.stdin.buffer.read(MAX_STATE_BYTES + 1)
            if len(data) > MAX_STATE_BYTES:
                raise ValueError(f"observations exceed {MAX_STATE_BYTES} bytes")
            record(
                plan, args.owner, args.plan_sha256, args.state_revision,
                json.loads(data, object_pairs_hook=unique_fields), full_audit=args.full_audit,
            )
    except (OSError, ValueError, RecursionError) as error:
        print(f"coordinator wake: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
