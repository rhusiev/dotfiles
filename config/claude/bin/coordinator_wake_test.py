"""Exercise the two-wake protocol and preserve unresolved audit gaps."""

from __future__ import annotations

from copy import deepcopy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HELPER = Path(__file__).with_name("coordinator_wake.py")


class CoordinatorWakeTest(unittest.TestCase):
    """Run the copied command against a disposable topic."""

    def setUp(self) -> None:
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.home = Path(fixture.name).resolve()
        topics = self.home / ".local/share/ai-sessions"
        bindings = topics / ".by-session"
        bindings.mkdir(parents=True)
        for owner in ("coordinator-a", "coordinator-b"):
            (bindings / owner).write_text("project\n")
        self.plan = topics / "project/plan.md"
        self.plan.parent.mkdir()
        self.plan.write_text("first plan\n")
        self.snapshot = self.plan.with_name("wake-state.json")
        self.observations = {
            "workers": {
                "owned": {
                    "state": "running", "turn": "session/7", "head": "a" * 40,
                    "unread": False, "receipt": "artifacts/result.md",
                },
            },
            "assignments": {
                "A": {"owner": "owned", "next": "verify receipt", "wake": "turn terminal"},
            },
            "shells": {"before": 2, "after": 1, "cleared": ["42"], "retained": ["43"], "gaps": []},
            "stop_audit": {"result": "pending", "evidence": "previous transcript unavailable"},
            "progress": {"project": {"done": 3, "total": 8}},
            "gaps": ["owner status not available"],
        }

    def command(
        self, *args: str, owner: str = "coordinator-a", data: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(HELPER), "--plan", str(self.plan),
             "--owner", owner, *args],
            env={**os.environ, "HOME": str(self.home)},
            input=data, capture_output=True, text=True, timeout=5,
        )

    def probe(self, owner: str = "coordinator-a") -> dict:
        result = self.command("probe", owner=owner)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("first plan", result.stdout)
        return json.loads(result.stdout)

    def record(self, probe: dict, *flags: str) -> subprocess.CompletedProcess[str]:
        return self.command(
            "record", "--plan-sha256", probe["plan"]["sha256"],
            "--state-revision", probe["state_revision"], *flags,
            data=json.dumps(self.observations),
        )

    def test_round_probe_reports_attributed_anomaly_without_writing_state(self) -> None:
        hooks = HELPER.resolve().parents[1] / "hooks"
        with patch.object(sys, "path", [str(hooks), *sys.path]):
            import round_clock

        project = self.home / "project"
        project.mkdir()
        (project / ".agent-rounds.json").write_text('{"expectations_s":{"fix":100}}')
        store = self.home / ".local/state/ai-rounds"
        now, ticks, boot = round_clock._reading()
        with patch.object(round_clock, "STORE", store):
            with patch.object(round_clock, "_reading",
                              return_value=(now - 300, ticks - 300, boot)):
                round_clock.start(project, "fix", "r1", scope="demo")
            round_clock.inspect_round(
                project, scope="demo", record="r1",
                seconds=["queue=120", "rebuild=105"],
            )
        path = store / round_clock.digest(str(project)) / "r1/clock.json"
        original = path.read_bytes()
        result = self.command("probe", "--round-root", str(project),
                              "--round-scope", "demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)["round_summary"]
        self.assertIn("ANOMALY fix", summary)
        self.assertIn("queue", summary)
        self.assertIn("rebuild", summary)
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(path.read_bytes(), original)
        self.assertNotIn("round_summary", self.probe())

    def test_following_wake_reads_only_status_when_plan_bytes_match(self) -> None:
        first = self.probe()
        self.assertTrue(first["requires_full_plan"])
        self.assertFalse(self.snapshot.exists())
        saved = self.record(first)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        stat = self.plan.stat()
        os.utime(self.plan, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
        next_wake = self.probe()
        self.assertFalse(next_wake["requires_full_plan"])
        self.assertTrue(next_wake["plan_mtime_changed"])
        self.assertGreaterEqual(next_wake["elapsed_s"], 0)
        self.assertGreater(next_wake["disk_free_bytes"], 0)
        self.assertEqual(next_wake["previous"]["observations"], self.observations)

    def test_same_size_and_mtime_changed_plan_cannot_be_recorded_as_read(self) -> None:
        first = self.probe()
        self.assertEqual(self.record(first).returncode, 0)
        previous = self.probe()
        stat = self.plan.stat()
        self.plan.write_text("other plan\n")
        os.utime(self.plan, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        next_wake = self.probe()
        self.assertTrue(next_wake["requires_full_plan"])
        self.assertFalse(next_wake["plan_mtime_changed"])
        rejected = self.record(previous)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("plan changed", rejected.stderr)
        self.assertEqual(self.probe()["state_revision"], previous["state_revision"])

    def test_stale_wake_cannot_overwrite_newer_audit(self) -> None:
        first = self.probe()
        self.assertEqual(self.record(first).returncode, 0)
        old = self.probe()
        self.observations["stop_audit"] = {"result": "missed", "evidence": "A was ready"}
        self.assertEqual(self.record(old).returncode, 0)
        self.observations["stop_audit"] = {"result": "clear", "evidence": "old observation"}
        self.assertIn("wake state changed", self.record(old).stderr)
        self.assertEqual(self.probe()["previous"]["observations"]["stop_audit"]["result"], "missed")

    def test_invalid_baseline_and_new_owner_require_full_reconciliation(self) -> None:
        self.snapshot.write_text('{"version":1,broken')
        corrupt = self.probe()
        self.assertTrue(corrupt["requires_full_plan"])
        self.assertIsNone(corrupt["previous"])
        self.assertEqual(self.record(corrupt).returncode, 0)
        handoff = self.probe("coordinator-b")
        self.assertTrue(handoff["requires_full_plan"])
        self.assertIsNone(handoff["previous"])

    def test_incomplete_audit_cannot_advance_baseline(self) -> None:
        first = self.probe()
        del self.observations["shells"]["after"]
        rejected = self.record(first)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("shell audit", rejected.stderr)
        self.assertFalse(self.snapshot.exists())

    def test_bad_rows_cannot_advance_or_replay_a_baseline(self) -> None:
        initial = self.probe()
        self.assertEqual(self.record(initial).returncode, 0)
        saved = self.snapshot.read_bytes()
        baseline = self.probe()
        valid = self.observations
        marker = "synthetic-sensitive-text"
        cases = (
            (("workers", "owned", "extra"), marker),
            (("workers", "owned", "receipt"), {"output": marker}),
            (("workers", "owned", "unread"), 1),
            (("workers", "owned", "head"), marker),
            (("assignments", "A", "extra"), marker),
            (("assignments", "A", "owner"), False),
            (("shells", "extra"), marker),
            (("shells", "cleared"), [{"stdout": marker}]),
            (("stop_audit", "extra"), marker),
            (("stop_audit", "evidence"), f"line 1\n{marker}"),
            (("progress", "project", "extra"), marker),
            (("progress", "project", "done"), True),
            (("gaps",), [{"note": marker}]),
        )
        for key_path, value in cases:
            with self.subTest(path=key_path, value=value):
                self.observations = deepcopy(valid)
                row = self.observations
                for key in key_path[:-1]:
                    row = row[key]
                row[key_path[-1]] = value
                refused = self.record(baseline)
                self.assertNotEqual(refused.returncode, 0)
                self.assertNotIn(marker, refused.stderr)
                self.assertEqual(self.snapshot.read_bytes(), saved)

                corrupt = json.loads(saved)
                corrupt["observations"] = self.observations
                self.snapshot.write_text(json.dumps(corrupt))
                self.assert_unusable_baseline(marker)
                self.snapshot.write_bytes(saved)

    def assert_unusable_baseline(self, marker: str) -> None:
        result = self.command("probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(marker, result.stdout)
        observed = json.loads(result.stdout)
        self.assertTrue(observed["requires_full_plan"])
        self.assertIsNone(observed["previous"])

    def test_invalid_envelope_and_duplicate_keys_do_not_replay(self) -> None:
        self.assertEqual(self.record(self.probe()).returncode, 0)
        saved = self.snapshot.read_text()
        marker = "synthetic-sensitive-text"
        for key, value in (
            ("extra", marker), ("disk_free_bytes", True), ("full_audit_at_ns", -1),
            ("full_audit_at_ns", json.loads(saved)["observed_at_ns"] + 1),
            ("plan", {**json.loads(saved)["plan"], "extra": marker}),
        ):
            with self.subTest(key=key, value=value):
                corrupt = {**json.loads(saved), key: value}
                self.snapshot.write_text(json.dumps(corrupt))
                self.assert_unusable_baseline(marker)
        self.snapshot.write_text(saved.replace('"owner":', f'"owner":"{marker}","owner":'))
        self.assert_unusable_baseline(marker)

    def test_full_audit_time_is_retained_until_a_later_full_audit(self) -> None:
        self.assertEqual(self.record(self.probe()).returncode, 0)
        before = self.probe()
        self.assertIsNone(before["previous"]["full_audit_at_ns"])
        self.assertEqual(self.record(before, "--full-audit").returncode, 0)
        complete = self.probe()
        first_audit = complete["previous"]["full_audit_at_ns"]
        self.assertEqual(first_audit, complete["previous"]["observed_at_ns"])
        self.assertEqual(self.record(complete).returncode, 0)
        differential = self.probe()
        self.assertEqual(differential["previous"]["full_audit_at_ns"], first_audit)
        self.assertEqual(self.record(differential, "--full-audit").returncode, 0)
        after = self.probe()["previous"]
        self.assertEqual(after["full_audit_at_ns"], after["observed_at_ns"])

    def test_refuses_a_topic_not_bound_to_the_claimed_coordinator(self) -> None:
        rejected = self.command("probe", owner="not-bound")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("not the plan bound", rejected.stderr)
        self.assertFalse(self.snapshot.exists())
