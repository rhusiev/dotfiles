"""Exercise synchronous sleep refusals through the real Copilot adapter."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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

    def test_nested_agent_waits_do_not_block_steering(self) -> None:
        args = {"command": "sleep 600", "mode": "sync"}
        self.assertEqual(self.hook(
            toolName="functions.bash", toolArgs=args,
        ).get("permissionDecision"), "deny")
        for command in (
            "sleep 480; tail -5 build.log", "sleep 300; tail -4 build.log",
            "while running; do sleep 1; done", "until ready; do sleep 1; done",
        ):
            self.assertEqual(self.hook(
                toolName="functions.bash", toolArgs={"command": command}, agentId="worker",
            ).get("permissionDecision"), "deny")
        self.assertEqual(self.hook(
            toolName="functions.read_bash", toolArgs={"shellId": "1", "delay": 600},
            agentId="worker",
        ).get("permissionDecision"), "deny")
        self.assertEqual(self.hook(
            toolName="bash", toolArgs={"command": "build", "initial_wait": 301},
            agentId="worker",
        ).get("permissionDecision"), "deny")
        self.assertEqual(self.hook(
            toolName="functions.bash", toolArgs={"command": "tail -5 build.log"},
            agentId="worker",
        ), {})
        self.assertEqual(self.hook(
            toolName="functions.bash", toolArgs={"command": "build", "mode": "async"},
            agentId="worker",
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

    def test_timing_notice_does_not_refuse_main_or_nested_work(self) -> None:
        with patch.object(sys, "path", [str(SHARED_HOOKS), *sys.path]):
            import round_clock

        (self.home / ".agent-rounds.json").write_text('{"expectations_s":{"fix":10}}')
        now, ticks, boot = round_clock._reading()
        with (
            patch.object(round_clock, "STORE", self.home / ".local/state/ai-rounds"),
            patch.object(round_clock, "_reading",
                         return_value=(now - 100, ticks - 100, boot)),
        ):
            round_clock.start(self.home, "fix", "work")
        for fields in ({}, {"agentId": "worker"}):
            output = self.hook(
                toolName="bash", toolArgs={"command": "cargo build"}, **fields,
            )
            self.assertNotIn("permissionDecision", output)
            self.assertEqual("ANOMALY fix" in output.get("additionalContext", ""),
                             not fields)
            again = self.hook(
                toolName="bash", toolArgs={"command": "cargo build -p app"}, **fields,
            )
            self.assertNotIn("additionalContext", again)
            denial = self.hook(
                toolName="bash", toolArgs={"command": "docker build ."}, **fields,
            )
            self.assertEqual(denial["permissionDecision"], "deny")
            self.assertEqual("ANOMALY fix" in denial["permissionDecisionReason"],
                             not fields)
            repeated = self.hook(
                toolName="bash", toolArgs={"command": "docker build ."}, **fields,
            )
            self.assertEqual(repeated["permissionDecision"], "deny")
            self.assertNotIn("ANOMALY", repeated["permissionDecisionReason"])

    def test_round_checks_cover_native_and_nested_shell(self) -> None:
        """Async changes waiting, not the cost of an unfiltered launch."""
        skill = self.home / ".config/claude/skills/verification/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Fixture verification\n")
        args = {"toolName": "view", "toolCallId": "verification",
                "toolArgs": {"path": str(skill), "view_range": [1, -1]}}
        self.assertEqual(self.hook(**args), {})
        self.hook("postToolUse", **args, toolResult={
            "resultType": "success", "textResultForLlm": skill.read_text(),
        })
        for fields in ({}, {"agentId": "worker"}):
            self.assertEqual(self.hook(
                toolName="bash", toolArgs={"command": "pytest"}, **fields,
            ), {})
        (self.home / ".agent-rounds.json").write_text("{}")
        for command in (
            "cargo nextest run -p application",
            "podman build -t dev .",
            "pytest",
        ):
            with self.subTest(command=command):
                output = self.hook(
                    toolName="functions.bash", agentId="worker",
                    toolArgs=json.dumps({"command": command, "mode": "async"}),
                )
                self.assertEqual(output.get("permissionDecision"), "deny")
                self.assertIn("ROUND", output["permissionDecisionReason"])
        for fields in ({}, {"agentId": "worker"}):
            output = self.hook(
                toolName="bash", toolArgs={"command": "docker build ."}, **fields,
            )
            self.assertEqual(output.get("permissionDecision"), "deny")
            self.assertIn("ROUND", output["permissionDecisionReason"])
        self.assertEqual(self.hook(
            toolName="functions.bash", agentId="worker",
            toolArgs={"command": "pytest tests/test_route.py::test_restart"},
        ), {})
        output = self.hook(
            toolName="functions.exec_command", agentId="worker",
            toolArgs={"cmd": "npm test", "workdir": str(self.home)},
        )
        self.assertIn("ROUND", output["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
