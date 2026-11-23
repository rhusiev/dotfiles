"""Exercise blocking-wait refusals through the real shared hook."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HOOKS = Path(os.environ.get("HOOK_TEST_SHARED_HOOKS", Path(__file__).parent))


class BlockingWaitTest(unittest.TestCase):
    """Keep synchronous polling out of the main agent's shell turn."""

    def setUp(self) -> None:
        """Isolate hook state in a private home inside the checkout."""
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.environment = {**os.environ, "HOME": temporary.name}

    def hook(self, command: str, **fields: object) -> dict:
        """Invoke the hook without executing the command under inspection."""
        event = {
            "session_id": "blocking-wait-fixture", "tool_name": "Bash",
            "tool_input": {"command": command}, **fields,
        }
        completed = subprocess.run(
            [sys.executable, str(HOOKS / "pre-tool-use.py")],
            input=json.dumps(event), text=True, capture_output=True,
            env=self.environment, check=True,
        )
        self.assertEqual(completed.stderr, "")
        return json.loads(completed.stdout or "{}").get("hookSpecificOutput", {})

    def assert_denied(self, command: str) -> None:
        """Require both a refusal and actionable shared-rule guidance."""
        output = self.hook(command)
        self.assertEqual(output.get("permissionDecision"), "deny")
        reason = output["permissionDecisionReason"]
        for text in (
            "run_in_background: true", "end the turn", "completion notification",
            "Wait on its PID in a background waiter",
            "Prefer completion events to polling",
        ):
            self.assertIn(text, reason)

    def test_long_sleep_and_background_exemption(self) -> None:
        self.assert_denied("sleep 600; cat x")
        self.assertEqual(self.hook(
            "sleep 600; cat x",
            tool_input={"command": "sleep 600; cat x", "run_in_background": True},
        ), {})

    def test_threshold_and_units(self) -> None:
        self.assertEqual(self.hook("sleep 30"), {})
        for command in ("sleep 31", "sleep 2m", "sleep 5m", "sleep 1h", "sleep 120s"):
            with self.subTest(command=command):
                self.assert_denied(command)

    def test_polling_loops_and_background_exemption(self) -> None:
        for command in (
            "while true; do x; sleep 5; done",
            "until ready; do\nsleep 0.1\ndone",
            "while true; do sleep \"$interval\"; done",
        ):
            with self.subTest(command=command):
                self.assert_denied(command)
                self.assertEqual(self.hook(
                    command, tool_input={"command": command, "run_in_background": True},
                ), {})

    def test_unrelated_and_out_of_scope_commands(self) -> None:
        for command in ("cat x", "timeout 600 cat x", "wait", "sleep 5; cat x"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), {})
        self.assertEqual(self.hook("sleep 600", tool_name="Read"), {})

    def test_nested_agent_exemption(self) -> None:
        self.assert_denied("sleep 600")
        self.assertEqual(self.hook("sleep 600", agent_id="worker"), {})


if __name__ == "__main__":
    unittest.main()
