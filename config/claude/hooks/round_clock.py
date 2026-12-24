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
from statistics import median
import subprocess
import sys
import time

from plan_state import write_atomically

KINDS = ("fix", "feature", "qualification")
EXPECTATIONS = {*KINDS, "focused", "review"}
PHASES = ("queue", "edits", "builds", "rebuild", "tests", "review", "reruns")
METRICS = ("focused", *PHASES)
TOP_CASES = 3
STAGES = {"tests", "browser", "image", "provision"}
ROUND = re.compile(r"[a-zA-Z0-9_-]{1,80}")
STORE = Path.home() / ".local/state/ai-rounds"
MIN_HISTORY_S = 5
UNREPORTED_LONG_S = 8 * 60 * 60
DEFAULT_DRIFT_PCT = 50
BAD_RECORD = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)


class PhaseError(ValueError):
    """A bad operator update does not imply damaged clock state."""


def _history(
    directory: Path, root: Path, kind: str, scope: str, now: int, reanchor: str,
) -> dict:
    """Compare like scopes. Sample only closed work, never the current candidate."""
    samples = {key: [] for key in (kind, *METRICS)}
    known = set()
    ignored = 0
    for path in directory.glob("*/closed.json"):
        try:
            if not path.is_file():
                continue
            closed = json.loads(path.read_text())
            if (closed["root"] != str(root) or closed["kind"] != kind
                    or closed["scope"] != scope or closed["id"] != path.parent.name):
                continue
            known.update(closed.get("history", {}).get("anchors", {}).keys())
            elapsed = closed["elapsed"]
            outcome = closed.get("outcome", "")
            reported = closed.get("reported", {})
            last = closed["last"]
            if (closed.get("gap") or type(last) is not int or type(elapsed) is not int
                    or not MIN_HISTORY_S <= elapsed <= last <= now
                    or outcome not in ("", "completed")
                    or kind == "qualification" and outcome != "completed"
                    or not outcome and elapsed >= UNREPORTED_LONG_S
                    and not any(reported.values())):
                ignored += 1
                continue
            _validate_report(reported, elapsed)
            phases = {k: reported[k] for k in PHASES if k in reported}
            for key, values in samples.items():
                value = elapsed if key == kind else reported.get(key, 0)
                if value:
                    values.append((last, closed["id"], value, phases))
        except BAD_RECORD:
            ignored += 1
    history = {"ignored": ignored} if ignored else {}
    candidates = {}
    for key, values in samples.items():
        if len(values) < 3:
            continue
        values.sort()
        recent = [v[2] for v in values[-7:]]
        history[key] = {
            "median_s": median(recent), "samples": len(recent), "previous": recent[-3:],
        }
        cohort = values[-3:] if reanchor else values[:3]
        _, source, value, phases = sorted(cohort, key=lambda v: v[2])[1]
        candidates[key] = {
            "value": value, "source": source, "phases": phases if key == kind else {},
            "date": time.strftime("%Y-%m-%d", time.gmtime(now)),
            "reason": reanchor or "first three comparable observations",
        }
    path = directory / f"anchor-{kind}-{scope}.json"
    _pin_anchors(path, history, candidates, known, reanchor)
    return history


def _pin_anchors(
    path: Path, history: dict, candidates: dict, known: set[str], reason: str,
) -> None:
    """Persist independent reference observations. Never replace one on drift."""
    try:
        anchors = json.loads(path.read_text()) if path.exists() else {}
        if not known <= anchors.keys():
            raise ValueError("Missing anchor")
        for item in anchors.values():
            if item is None:  # Explicit recovery is waiting for this metric's samples.
                continue
            if (type(item["value"]) is not int or item["value"] <= 0
                    or not isinstance(item["date"], str)
                    or not isinstance(item["source"], str)
                    or not all(type(v) is int for v in item["phases"].values())):
                raise ValueError("Invalid anchor")
    except BAD_RECORD:
        if not reason:
            history["note"] = "anchor unavailable: restore or use --reanchor REASON"
            return
        # Old closed rounds still mention lost metrics. Keep their keys so the
        # next ordinary dispatch does not mistake a partial recovery for damage.
        anchors = dict.fromkeys(known)
    changes = {k: v for k, v in candidates.items() if reason or not anchors.get(k)}
    if changes or reason:
        anchors.update(changes)
        _save(path, anchors)
        history["note"] = ("anchor set for " + ", ".join(changes) if changes else
                           "waiting for three comparable observations")
        if reason:
            history["reanchor"] = reason
            history["note"] += f": {reason}"
        pending = sorted(k for k, item in anchors.items() if item is None)
        if pending:
            history["note"] += "; pending samples: " + ", ".join(pending)
    history["anchors"] = anchors


def digest(text: str) -> str:
    """Identify a canonical root, command or input, not an authority token."""
    return hashlib.sha256(text.encode()).hexdigest()


def project(cwd: Path) -> Path:
    """Use the nearest registered root. Never inherit across Git worktrees."""
    cwd = cwd.resolve()
    for root in (cwd, *cwd.parents):
        if ((root / ".git").exists() or (root / ".agent-rounds.json").is_file()
                or (STORE / digest(str(root))).exists()):
            return root
    return cwd


def _policy(path: Path) -> tuple[dict[str, int], dict, int]:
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
    drift = values.pop("drift_pct", DEFAULT_DRIFT_PCT)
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
    if drift is False:
        drift = 0
    if type(drift) is not int or drift < 0:
        raise ValueError("Use a positive drift_pct or 0 to disable drift alerts")
    return values, {"commands": rules, "wrappers": wrappers}, drift


def _active(directory: Path, scope: str) -> Path:
    if not scope:
        return directory / "active.json"
    if not ROUND.fullmatch(scope):
        raise ValueError("Invalid round scope")
    return directory / f"active-{scope}.json"


def enabled(root: Path, scope: str = "") -> bool:
    """No inferred ownership. A coordinator can also pin an explicit policy."""
    directory = STORE / digest(str(root))
    if (directory / "off.json").is_file():
        return False
    if (root / ".agent-rounds.json").is_file():
        return True
    try:
        return json.loads(_active(directory, scope).read_text()).get("opted_in") is True
    except BAD_RECORD:
        return False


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


def turn_off(root: Path, reason: str, command: str = "") -> str:
    """Record a local checkout override or a single callback. Never log raw argv."""
    if not reason.strip():
        raise ValueError("Give a reason for turning off round checks")
    with locked(root) as directory:
        stamp = time.time_ns()
        record = {"reason": reason, "at_ns": stamp, "root": str(root)}
        path = directory / "off.json"
        if command:
            record["command"] = digest(command)
            path = directory / f"once-{stamp}.json"
        elif path.exists():
            raise ValueError("Already off. Use on to restore project policy")
        _save(path, record)
    return f"Round checks off for {'one command' if command else root}. Record: {path}"


def turn_on(root: Path) -> str:
    """Restore the project's choice without opting an upstream checkout in."""
    with locked(root) as directory:
        path = directory / "off.json"
        if not path.exists():
            raise ValueError("No local override")
        path.rename(directory / f"restored-{time.time_ns()}.json")
    return f"Restored project policy: {root}"


def start(
    root: Path, kind: str, name: str, *, candidate: str = "", owner: str = "",
    commands: tuple[str, ...] = (), inputs: str = "", previous: str = "",
    policy: Path | None = None, scope: str = "", reanchor: str | None = None,
) -> str:
    """Start a new assignment, never overwrite an earlier clock or its claims."""
    if kind not in KINDS or not ROUND.fullmatch(name):
        raise ValueError("Invalid kind or round ID")
    if reanchor is not None and not reanchor.strip():
        raise ValueError("State a reason for changing the anchor")
    source = (policy or root / ".agent-rounds.json").resolve()
    if (STORE / digest(str(root)) / "off.json").is_file():
        raise ValueError("Local override active: use on before starting a round")
    if not policy and not source.is_file():
        raise ValueError("No opt-in: follow project conventions or supply --policy PATH")
    expectations, rules, drift = _policy(source)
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
            raise ValueError("Candidate already frozen. Inspect the original claims; "
                             "freeze a new reviewed commit to requalify")
        folder = directory / name
        if folder.exists():
            raise ValueError("Round already started. Resume with status, not start")
        folder.mkdir(mode=0o700)
        record = {
            "root": str(root), "kind": kind, "id": name, "start": now,
            "expectations_s": expectations, "source": str(source),
            "rules": rules, "scope": scope, "drift_pct": drift, "opted_in": True,
            "boot": boot, "ticks": ticks,
        }
        try:
            record["history"] = _history(
                directory, root, kind, scope, now, reanchor or "",
            )
        except (OSError, ArithmeticError, ValueError):
            record["history"] = {"note": "timing history unavailable"}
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
    summary = _summary(state)
    if note := record["history"].get("note"):
        summary += "; " + note
    return summary


def _drift(state: dict, key: str, value: int) -> str:
    """Distinguish accumulated growth from a single jump or a declining series."""
    history = state.get("history", {})
    anchor = history.get("anchors", {}).get(key)
    if not anchor or value <= anchor["value"]:
        return ""
    previous = history.get(key, {}).get("previous", [])
    threshold = state.get("drift_pct", DEFAULT_DRIFT_PCT)
    if not threshold or len(previous) < 3:
        return ""
    change = 100 * (value - anchor["value"])
    if change < threshold * anchor["value"]:
        return ""
    growing = previous[0] < previous[1] < previous[2] < value
    percent = change / anchor["value"]
    text = f'{key} {percent:.3g}% above the anchor set on {anchor["date"]}'
    if growing:
        text += ", growing"
    text += f' ({anchor["value"]} -> {value}s)'
    if key == state["kind"]:
        reported = state.get("reported", {})
        before = anchor["phases"]
        increases = [f"{k} +{reported[k] - before[k]}s" for k in PHASES
                     if k in before and k in reported and reported[k] > before[k]]
        increases.extend(f"{k} {reported[k]}s (unrecorded in anchor)"
                         for k in PHASES if k not in before and reported.get(k, 0))
        compared = before.keys() & reported.keys()
        delta = "no measured phase increase" if compared else "phase deltas unknown"
        text += f'; vs {anchor["source"]}: ' + (", ".join(increases) or delta)
    return text


def _summary(state: dict, alerts: dict[str, int] | None = None) -> str:
    """Compare with the project's pinned expectations, never a global cutoff."""
    elapsed = state["elapsed"]
    kind = state["kind"]
    expected = state.get("expectations_s", state.get("limits", {}))
    reported = state.get("reported", {})
    lines = [f'{kind} {state["id"]}: elapsed {elapsed}s wall']
    history = state.get("history", {})
    anomalies = {}
    if not elapsed and not reported and kind not in history:
        lines.append("new gate or suite: estimate total cost, then measure and compare")
    for key in (kind, *METRICS):
        value = elapsed if key == kind else reported.get(key)
        if value is None:
            continue
        label = "" if key == kind else f"{key} {value}s, "
        baseline = expected.get(key)
        sample = history.get(key, {})
        historical = sample.get("median_s")
        if baseline:
            lines.append(f"{label}{value / baseline:.4g}x baseline {baseline}s")
            if value > baseline:
                anomalies[key] = value
        elif historical:
            if key in EXPECTATIONS or value >= 3 * historical:
                lines.append(f"{label}{value / historical:.4g}x history median "
                             f'{historical:g}s (n={sample["samples"]})')
            if value >= 3 * historical:
                anomalies[key] = value
        elif key in EXPECTATIONS:
            lines.append(label + "no baseline yet")
        if drift := _drift(state, key, value):
            lines.append(drift)
            anomalies[key] = value
    if history.get("ignored") and any(
        key not in expected for key in (kind, "focused", "review")
        if key == kind or key in reported
    ):
        lines.append("ineligible history ignored")
    if state.get("gap"):
        lines.append(state["gap"])
    parts = [(key, reported[key]) for key in PHASES if key in reported]
    if parts:
        unknown = elapsed - sum(seconds for _, seconds in parts)
        parts.sort(key=lambda part: part[1], reverse=True)
        if unknown > 0:
            parts.append(("unattributed", unknown))
        lines.append("reported: " + ", ".join(
            f"{key} {seconds / elapsed:.0%} ({seconds}s)" if elapsed else f"{key} 0s"
            for key, seconds in parts
        ))
    else:
        lines.append("phase times unknown")
    facts = state.get("facts", {})
    if cases := facts.get("slowest_ms"):
        lines.append("longest cases (may overlap): " + ", ".join(
            f"{name} {ms}ms" + (f" ({ms / (1000 * elapsed):.1%})" if elapsed else "")
            for name, ms in cases
        ))
    if count := facts.get("repeats"):
        lines.append(f"{count} repeat(s) with identical command and inputs")
    if anomalies:
        if alerts is not None:
            alerts.update(anomalies)
        lines.append("ANOMALY " + ", ".join(anomalies)
                     + ": verify the breakdown and fix the cause (timing only)")
    return "; ".join(lines)


def _timing(path: Path, dispatch: dict) -> dict:
    state = json.loads(path.read_text())
    if (any(state[k] != v for k, v in dispatch.items())
            or not all(type(state[k]) is int and state[k] >= 0
                       for k in ("elapsed", "last", "last_ticks"))
            or not isinstance(state["last_boot"], str)
            or not isinstance(state.get("gap", ""), str)):
        raise ValueError("Invalid timing state")
    _validate_report(state.get("reported", {}), state["elapsed"])
    return state


def _validate_report(reported: dict, elapsed: int) -> None:
    if not isinstance(reported, dict) or any(
        k not in (*PHASES, "focused") or type(v) is not int
        or not 0 <= v <= elapsed for k, v in reported.items()
    ):
        raise ValueError("Invalid phase seconds")
    if sum(reported.get(k, 0) for k in PHASES) > elapsed:
        raise ValueError("Invalid phase totals")


def _advance(folder: Path, dispatch: dict, *, repair: bool = False) -> dict:
    """Project each valid observation to now. A repair must never refund time."""
    checkpoint, mirror = folder / "checkpoint.json", folder / "clock.json"
    gaps = []
    if not repair:
        state = _timing(checkpoint, dispatch)
        if state != _timing(mirror, dispatch):
            raise ValueError("Clock differs from checkpoint")
        sources = [state]
    else:
        valid = {}
        for path in (checkpoint, mirror):
            try:
                valid[path] = _timing(path, dispatch)
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                continue
        origin = dict(dispatch, elapsed=0, last=dispatch["start"],
                      last_ticks=dispatch["ticks"], last_boot=dispatch["boot"])
        sources = [*valid.values(), origin]
        if valid:
            # Keep one coherent phase record, never add overlapping copies.
            state = max(valid.values(), key=lambda item: (
                item["elapsed"], sum(item.get("reported", {}).values()),
            ))
            if state is valid.get(mirror):
                gaps.append("repaired from clock mirror")
            elif valid.get(mirror) != state:
                gaps.append("repaired from checkpoint")
        else:
            state = origin
            gaps.append("rebuilt from dispatch; phases lost")
    now, ticks, boot = _sample()
    elapsed = max(0, now - dispatch["start"])
    for source in sources:
        if source.get("gap"):
            gaps.append(source["gap"])
        wall = now - source["last"]
        delta = (
            ticks - source["last_ticks"]
            if boot and boot == source["last_boot"] else wall
        )
        if not boot:
            gaps.append("boot unknown; using wall time")
        if delta < 0 or delta - wall > 120:
            gaps.append("clock rollback; elapsed uncertain")
        elapsed = max(elapsed, source["elapsed"] + max(0, delta))
    if gaps:
        parts = (part for gap in gaps for part in gap.split("; "))
        state["gap"] = "; ".join(dict.fromkeys(parts))
    state.update(last=now, last_ticks=ticks, last_boot=boot, elapsed=elapsed)
    return state


def _record(state: dict, values: list[str]) -> None:
    """Merge cumulative disjoint seconds. The longest focused check may overlap."""
    reported = state.setdefault("reported", {})
    seen = set()
    for item in values:
        key, _, raw = item.partition("=")
        if (key not in (*PHASES, "focused") or key in seen or not raw.isdecimal()
                or len(raw) > 20
                or not reported.get(key, 0) <= int(raw) <= state["elapsed"]):
            raise PhaseError(f"Invalid or decreasing phase seconds: {key}")
        seen.add(key)
        reported[key] = int(raw)
    if sum(reported.get(k, 0) for k in PHASES) > state["elapsed"]:
        raise PhaseError("Phase totals exceed elapsed time; remove overlap")


def _facts(path: Path, name: str) -> dict:
    """Summarize a cumulative launcher snapshot. Never count approvals as runs."""
    try:
        raw = json.loads(path.read_text())
        cases = raw.get("cases_ms", {})
        runs = raw.get("runs", {})
        if not isinstance(cases, dict) or not isinstance(runs, dict):
            raise ValueError("Expected case and attempt maps")
        if raw.pop("round", None) != name:
            raise ValueError(f"Expected facts for round {name}")
        if not raw or raw.keys() - {"cases_ms", "runs"}:
            raise ValueError("Expected cases_ms or runs")
        if any(not name.strip() or type(ms) is not int or ms < 0
               for name, ms in cases.items()):
            raise ValueError("Use named cases with nonnegative integer milliseconds")
        signatures = set()
        for attempt, run in runs.items():
            pair = (run["command"], run["inputs"])
            if not attempt.strip() or not all(
                re.fullmatch("[0-9a-f]{64}", value) for value in pair
            ):
                raise ValueError("Use distinct attempt IDs and command/input SHA-256")
            signatures.add(pair)
        return {
            "slowest_ms": sorted(cases.items(), key=lambda p: -p[1])[:TOP_CASES],
            "repeats": len(runs) - len(signatures),
        }
    except BAD_RECORD as error:
        raise PhaseError(f"Check launcher facts {path}: {error}") from error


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
    if not enabled(root, scope):
        return ""
    directory = STORE / digest(str(root))
    try:
        folder, dispatch = _dispatch(root, directory, scope)
        summary = _summary(_advance(folder, dispatch))
        if _dispatch(root, directory, scope)[1] != dispatch:
            return "Round changed during probe; reconcile"
        return summary
    except Exception:  # A broken timing source must not block a wake or focused check.
        return "Round timing unavailable; check root, scope and status"


def _first_notice(folder: Path, stage: str, alerts: dict[str, int]) -> bool:
    """Compare unrounded seconds: each metric's denominator is pinned at dispatch."""
    path = folder / "noticed-stage"
    try:
        fd = os.open(folder / "notice.lock", os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(fd, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen = json.loads(path.read_text()) if path.exists() else {}
            prior = seen.setdefault(stage, {})
            increased = {
                key: value for key, value in alerts.items()
                if key not in prior or value >= 2 * prior[key]
            }
            if not increased:
                return False
            prior.update(increased)
            _save(path, seen)
            return True
    except Exception:  # A broken notice store must not block a qualification claim.
        return False


def anomaly_notice(root: Path, scope: str, stage: str) -> str:
    """Only a runner callback consumes a stage notice, never a status or wake."""
    try:
        directory = STORE / digest(str(root))
        folder, dispatch = _dispatch(root, directory, scope)
        alerts = {}
        summary = _summary(_advance(folder, dispatch), alerts)
        if (alerts and _dispatch(root, directory, scope)[1] == dispatch
                and _first_notice(folder, stage, alerts)):
            return summary
    except Exception:  # Timing cannot change tool admission.
        return ""
    return ""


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
    seconds: list[str] | None = None, denied_stage: str = "", outcome: str = "",
    facts: Path | None = None,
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
        if outcome and (not close or outcome not in {"completed", "abandoned"}):
            raise ValueError("Use completed or abandoned only on close")
        alerts = {}
        try:
            state = _advance(folder, dispatch, repair=bool(repair))
            if record:
                _record(state, seconds or [])
                if facts:
                    state["facts"] = _facts(facts, record)
            summary = _summary(state, alerts)
            _save(folder / "checkpoint.json", state)
            _save(folder / "clock.json", state)
        except PhaseError:
            raise
        except Exception as error:
            # Only telemetry failed. Admission still needs the verified dispatch,
            # frozen marker, owner, clean candidate and unspent claim below.
            if not (stage or retry or transfer or close):
                raise ValueError(f"Check timing and repair ID: {error}") from error
            state = dict(dispatch, elapsed=None, gap="timing unavailable")
            alerts.clear()
            summary = f'{dispatch["id"]}: timing unavailable'
            if not close:
                summary += "; verify and repair ID"
        if close:
            if outcome:
                state["outcome"] = outcome
            _save(folder / "closed.json", state)
            _active(directory, scope).unlink()
            return f"Closed {summary}. No qualification result implied"
        notice_stage = stage or denied_stage
        repeated = bool(notice_stage and alerts
                        and not _first_notice(folder, notice_stage, alerts))
        if repeated:
            summary = f'{state["kind"]} {state["id"]}: elapsed {state["elapsed"]}s wall'
        if stage or retry or transfer:
            if dispatch["kind"] != "qualification":
                raise ValueError(f"{summary}. Iteration permits focused checks only; "
                                 "freeze a reviewed candidate for qualification")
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
        return "" if repeated and stage else summary


def main() -> None:
    """Coordinator CLI. Run from the physical project root."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", default="")
    action = parser.add_subparsers(dest="action", required=True)
    begin = action.add_parser("start")
    begin.add_argument("kind", choices=KINDS)
    begin.add_argument("name")
    begin.add_argument("--policy", "--limits", type=Path)
    begin.add_argument("--reanchor", metavar="REASON")
    for field in ("candidate", "owner", "inputs", "after"):
        begin.add_argument("--" + field, default="")
    begin.add_argument("--allow", action="append", default=[])
    action.add_parser("status")
    action.add_parser("off").add_argument("--reason", required=True)
    action.add_parser("on")
    report = action.add_parser("record")
    report.add_argument("name")
    report.add_argument("seconds", nargs="*", metavar="PHASE=SECONDS")
    report.add_argument("--facts", type=Path)
    action.add_parser("repair").add_argument("name")
    finish = action.add_parser("close")
    finish.add_argument("name")
    finish.add_argument("--outcome", choices=("completed", "abandoned"), default="")
    action.add_parser("retry").add_argument("receipt", type=Path)
    transfer = action.add_parser("reassign")
    transfer.add_argument("name")
    transfer.add_argument("--owner", required=True)
    args = parser.parse_args()
    try:
        root = project(Path.cwd())
        if args.action == "off":
            print(turn_off(root, args.reason))
        elif args.action == "on":
            print(turn_on(root))
        elif args.action == "start":
            if root != Path.cwd():
                raise ValueError(f"Start at {root}")
            print(start(
                root, args.kind, args.name, candidate=args.candidate,
                owner=args.owner, commands=tuple(args.allow), inputs=args.inputs,
                previous=args.after, policy=args.policy, scope=args.scope,
                reanchor=args.reanchor,
            ))
        elif args.action == "record":
            if not args.seconds and not args.facts:
                parser.error("Supply PHASE=SECONDS or --facts PATH")
            print(inspect_round(
                root, scope=args.scope, record=args.name, seconds=args.seconds,
                facts=args.facts,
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
                outcome=args.outcome if close else "",
            ))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
