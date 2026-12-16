"""Exercise synchronous sleep refusals through the real Copilot adapter."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ADAPTER = Path(__file__).with_name("claude-parity.py")
SHARED_HOOKS = Path(os.environ.get(
    "HOOK_TEST_SHARED_HOOKS", Path(__file__).resolve().parents[2] / "claude/hooks",
))


class CopilotBlockingWaitTest(unittest.TestCase):
    """Use native event fixtures with private shared-hook state."""

    def setUp(self) -> None:
        """Build a private home using only the worktree's shared hooks."""
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.environment = {**os.environ, "HOME": str(self.home)}
        config = self.home / ".config/claude"
        config.mkdir(parents=True)
        (config / "hooks").symlink_to(SHARED_HOOKS, target_is_directory=True)
        for filename in ("CLAUDE.md", "work.md", "ste.md"):
            (config / filename).write_text(f"Fixture {filename}\n")
        copilot = self.home / ".copilot"
        copilot.mkdir()
        (copilot / "copilot-instructions.md").write_text("Fixture instructions\n")
        self.hook("sessionStart")
        for path in (*config.glob("*.md"), copilot / "copilot-instructions.md"):
            args = {"toolName": "view", "toolCallId": path.name, "toolArgs": {"path": str(path)}}
            self.assertEqual(self.hook(**args), {})
            self.hook("postToolUse", **args, toolResult={
                "resultType": "success", "textResultForLlm": path.read_text(),
            })

    def hook(self, action: str = "preToolUse", **fields: object) -> dict:
        """Invoke the adapter and reject hidden adapter errors."""
        completed = subprocess.run(
            [sys.executable, str(ADAPTER), action],
            input=json.dumps({
                "sessionId": "blocking-wait-fixture", "cwd": str(self.home), **fields,
            }),
            text=True, capture_output=True, env=self.environment, check=True,
        )
        self.assertEqual(completed.stderr, "")
        return json.loads(completed.stdout)

    def test_sync_denied_and_async_allowed(self) -> None:
        for mode in (None, "sync"):
            with self.subTest(mode=mode):
                args = {"command": "sleep 600"}
                if mode is not None:
                    args["mode"] = mode
                output = self.hook(toolName="bash", toolArgs=json.dumps(args))
                self.assertEqual(output.get("permissionDecision"), "deny")
                reason = output["permissionDecisionReason"]
                for text in (
                    'mode: "async"', "end the turn", "completion notification",
                    "Wait on its PID in a background waiter",
                    "Prefer completion events to polling",
                ):
                    self.assertIn(text, reason)
        for command in ("sleep 600", "while true; do x; sleep 5; done"):
            self.assertEqual(self.hook(
                toolName="bash", toolArgs={"command": command, "mode": "async"},
            ), {})

    def test_nested_agent_exemption(self) -> None:
        args = {"command": "sleep 600", "mode": "sync"}
        self.assertEqual(self.hook(
            toolName="functions.bash", toolArgs=args,
        ).get("permissionDecision"), "deny")
        self.assertEqual(self.hook(
            toolName="functions.bash", toolArgs=args, agentId="worker",
        ), {})

    def test_long_initial_wait_and_read_delay(self) -> None:
        def decision(name: str, **args: object) -> str | None:
            return self.hook(toolName=name, toolArgs=args).get("permissionDecision")

        self.assertEqual(decision("bash", command="cat x", initial_wait=600), "deny")
        self.assertIsNone(decision("bash", command="cat x", initial_wait=300))
        self.assertIsNone(
            decision("bash", command="cat x", mode="async", initial_wait=600),
        )
        self.assertEqual(decision("read_bash", shellId="1", delay=600), "deny")
        self.assertIsNone(decision("read_bash", shellId="1", delay=30))


if __name__ == "__main__":
    unittest.main()
