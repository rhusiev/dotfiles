"""Backup job state for the tray: status files from run.sh plus systemd units."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

STATUS_DIR = Path("/hdd/backup-staging/status")
LOG_TAIL_CHARS = 100_000
SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60
HOURS_PER_DAY = 24
RUNNING_STATES = {"activating", "active", "reloading", "deactivating"}

# Key, label. The key names the status files and the systemd units
JOBS = (
    ("conspectus", "Conspectus"),
    ("dotfiles", "Dotfiles"),
    ("stage", "Archives and bundles"),
)
LABELS = dict(JOBS)


class State(Enum):
    """Job state, ordered from least to most urgent."""

    OK = "OK"
    NEVER = "Never run"
    RUNNING = "Running…"
    FAILED = "Failed"


URGENCY = [State.OK, State.NEVER, State.RUNNING, State.FAILED]


@dataclass(frozen=True)
class Job:
    """One backup job as the tray shows it."""

    key: str
    label: str
    state: State
    last_run: datetime | None
    next_run: datetime | None

    @property
    def log_path(self) -> Path:
        return STATUS_DIR / f"{self.key}.log"


def _unit(key: str, kind: str) -> str:
    return f"backup-{key}.{kind}"


def _systemd_properties() -> dict[str, dict[str, str]]:
    """Return ActiveState and NextElapseUSecRealtime per unit id."""
    units = [_unit(key, kind) for key, _ in JOBS for kind in ("service", "timer")]
    result = subprocess.run(
        ["systemctl", "--user", "show", *units,
         "-p", "Id", "-p", "ActiveState", "-p", "NextElapseUSecRealtime"],
        capture_output=True, text=True, check=False,
    )
    properties: dict[str, dict[str, str]] = {}
    for block in result.stdout.split("\n\n"):
        values = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if "Id" in values:
            properties[values["Id"]] = values
    return properties


def _parse_systemd_time(value: str) -> datetime | None:
    """Parse "Thu 2026-12-03 12:00:00 EET" as local time."""
    parts = value.split()
    if len(parts) < 3:
        return None
    try:
        return datetime.strptime(f"{parts[1]} {parts[2]}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _read_status(key: str) -> tuple[State, datetime | None]:
    try:
        data = json.loads((STATUS_DIR / f"{key}.json").read_text())
        last_run = datetime.fromisoformat(data["last_run"]).replace(tzinfo=None)
    except (OSError, ValueError, KeyError):
        return State.NEVER, None
    return (State.OK if data.get("status") == "ok" else State.FAILED), last_run


def load_jobs() -> list[Job]:
    """Read every job's state. A running unit overrides its last result."""
    properties = _systemd_properties()
    jobs = []
    for key, label in JOBS:
        state, last_run = _read_status(key)
        service = properties.get(_unit(key, "service"), {})
        if service.get("ActiveState") in RUNNING_STATES:
            state = State.RUNNING
        timer = properties.get(_unit(key, "timer"), {})
        next_run = _parse_systemd_time(timer.get("NextElapseUSecRealtime", ""))
        jobs.append(Job(key, label, state, last_run, next_run))
    return jobs


def start_job(key: str) -> None:
    """Start a job through its systemd unit, so its running state is visible."""
    subprocess.Popen(["systemctl", "--user", "start", "--no-block", _unit(key, "service")])


def worst(jobs: list[Job]) -> State:
    return max((job.state for job in jobs), key=URGENCY.index)


def read_log(job: Job) -> str:
    try:
        return job.log_path.read_text(errors="replace")[-LOG_TAIL_CHARS:]
    except OSError:
        return ""


def ago(moment: datetime | None) -> str:
    """Return "5 min ago", "2 h ago" or "3 d ago"."""
    if moment is None:
        return "never"
    minutes = int((datetime.now() - moment).total_seconds()) // SECONDS_PER_MINUTE
    if minutes < 1:
        return "just now"
    if minutes < MINUTES_PER_HOUR:
        return f"{minutes} min ago"
    hours = minutes // MINUTES_PER_HOUR
    if hours < HOURS_PER_DAY:
        return f"{hours} h ago"
    return f"{hours // HOURS_PER_DAY} d ago"


def exact(moment: datetime | None) -> str:
    return moment.strftime("%b %-d, %H:%M") if moment else "No run recorded"


def summary(jobs: list[Job]) -> str:
    """Tooltip text naming what needs attention."""
    state = worst(jobs)
    named = [job for job in jobs if job.state is state]
    labels = ", ".join(job.label for job in named)
    if state is State.FAILED:
        return f"{labels} failed {ago(min(job.last_run or datetime.now() for job in named))}"
    if state is State.RUNNING:
        return f"{labels} running…"
    if state is State.NEVER:
        return "No backup has run yet" if len(named) == len(jobs) else f"{labels} never ran"
    return f"Backups OK, last run {ago(min(job.last_run for job in jobs))}"
