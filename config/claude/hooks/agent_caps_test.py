"""Replay native launch hooks against a disposable cap file and ledger."""

import contextlib
import io
import json
import os
import runpy
import shlex
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_caps

HOOK = Path(__file__).with_name("pre-tool-use.py")
CONFIG = HOOK.parents[2]


class NativeAdmissionTest(unittest.TestCase):
    """Exercise the runtime argument from each checked-in hook registration."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.caps = root / "caps.json"
        self.slots = root / "slots.json"
        self.workers = root / "workers"
        self.caps.write_text(json.dumps({
            "codex": 1, "claude": 1, "reservation_max_age_s": 30,
        }))
        patch = mock.patch.multiple(
            agent_caps, CAPS=self.caps, SLOTS=self.slots, WORKERS=self.workers,
        )
        patch.start()
        self.addCleanup(patch.stop)

    def pre_tool(self, backend: str, tool: str) -> str:
        filename = "hooks.json" if backend == "codex" else "settings.json"
        config = CONFIG / backend / filename
        matchers = json.loads(config.read_text())["hooks"]["PreToolUse"]
        registrations = [hook for entry in matchers for hook in entry["hooks"]
                         if "pre-tool-use.py" in hook.get("command", "")]
        self.assertEqual(len(registrations), 1)
        registration = registrations[0]
        self.assertGreater(registration["timeout"], agent_caps.LOCK_TIMEOUT_S)
        argv = shlex.split(registration["command"])
        event = {"session_id": "fixture", "agent_id": "nested", "tool_name": tool,
                 "hook_event_name": "PreToolUse", "tool_input": {}}
        output = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))),
            mock.patch.object(sys, "argv", [str(HOOK), *argv[2:]]),
            contextlib.redirect_stdout(output),
        ):
            runpy.run_path(str(HOOK), run_name="__main__")
        if not output.getvalue():
            return ""
        decision = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        return decision["permissionDecisionReason"]

    def test_native_launches_share_caps_by_backend_until_expiry(self) -> None:
        self.assertEqual(self.pre_tool("codex", "spawn_agent"), "")
        self.assertIn("codex 1/1 busy", self.pre_tool("codex", "Agent"))
        self.assertEqual(self.pre_tool("claude", "Task"), "")
        self.assertIn("claude 1/1 busy", self.pre_tool("claude", "Agent"))
        self.assertEqual(self.pre_tool("codex", "wait_agent"), "")
        slots = json.loads(self.slots.read_text())
        self.assertCountEqual([slot["kind"] for slot in slots.values()], ["codex", "claude"])
        for slot in slots.values():
            if slot["kind"] == "codex":
                slot["reserved_at"] = time.time() - 31
        self.slots.write_text(json.dumps(slots))
        self.assertEqual(self.pre_tool("codex", "spawn_agent"), "")
        self.assertIn("claude 1/1 busy", self.pre_tool("claude", "Agent"))

    def test_native_launch_counts_registered_headless_turn(self) -> None:
        worker = self.workers / "headless"
        worker.mkdir(parents=True)
        (worker / "config.json").write_text(json.dumps({"backend": "codex"}))
        (worker / "turn.pid").write_text(str(os.getpid()))
        self.assertIn("codex 1/1 busy", self.pre_tool("codex", "spawn_agent"))
        self.assertFalse(self.slots.exists())

    def test_native_lock_timeout_denies_launch(self) -> None:
        with mock.patch.object(agent_caps, "LOCK_TIMEOUT_S", 0):
            with agent_caps.slot_lock():
                self.assertIn("lock timed out", self.pre_tool("claude", "Agent"))
        self.assertFalse(self.slots.exists())
