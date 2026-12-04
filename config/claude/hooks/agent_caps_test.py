"""Replay cap hook registrations and failures with disposable input."""

import contextlib
import io
import json
import runpy
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import agent_caps
import plan_state

HOOK = Path(__file__).with_name("agent-cap-hook.py")
CONFIG = HOOK.parents[2]


class HereDocumentTest(unittest.TestCase):
    """Keep shell data and shell commands separate in the admission check."""

    def test_quoted_data_can_mention_the_ledger(self) -> None:
        with mock.patch.object(agent_caps, "SLOTS", Path("/fixture-slots.json")):
            for header, delimiter in (
                ("<<'END'", "END"),
                ('<<"END"', "END"),
                (r"<<\END", "END"),
                ("<<-'END'", "\tEND"),
            ):
                with self.subTest(header=header):
                    event = {
                        "tool_name": "Bash",
                        "tool_input": {
                            "command": f"cat {header}\nrm /fixture-slots.json\n{delimiter}",
                        },
                    }
                    self.assertIsNone(agent_caps.tool_refusal(event))

    def test_write_after_heredoc_is_still_refused(self) -> None:
        with mock.patch.object(agent_caps, "SLOTS", Path("/fixture-slots.json")):
            event = {
                "tool_name": "Bash",
                "tool_input": {"command": "cat <<'END'\nEND\nrm /fixture-slots.json"},
            }
            self.assertEqual(
                agent_caps.tool_refusal(event),
                "Only the user may edit agent admission files.",
            )

    def test_empty_heredoc_ends_at_first_delimiter(self) -> None:
        command = "cat <<'END'\nEND\nprintf sample\nEND\n"
        shell_text = "\n".join(part for part, _ in agent_caps.shell_segments(command))
        self.assertIn("printf sample", shell_text)

    def test_unsupported_syntax_does_not_hide_lines(self) -> None:
        for command in (
            "cat <<END\nprintf sample\nEND\n",
            "printf '%s' \"<<'END'\"\nprintf sample\nEND\n",
            "cat <<'END'\n END\nprintf sample\n",
            "cat <<'END'\nEND \nprintf sample\n",
            "cat <<'FIRST' <<'SECOND'\nFIRST\nSECOND\nprintf sample\n",
        ):
            with self.subTest(command=command):
                self.assertEqual(agent_caps.without_literal_heredoc(command), command)


class NativeAdmissionTest(unittest.TestCase):
    """Exercise the command and failure policy registered by each runtime."""

    def registration(self, backend: str) -> dict:
        filename = "hooks.json" if backend == "codex" else "settings.json"
        config = CONFIG / backend / filename
        matchers = json.loads(config.read_text())["hooks"]["PreToolUse"]
        registrations = [hook for entry in matchers for hook in entry["hooks"]
                         if HOOK.name in hook.get("command", "")]
        self.assertEqual(len(registrations), 1)
        return registrations[0]

    def pre_tool(self, backend: str, tool: str, **fields: object) -> dict:
        registration = self.registration(backend)
        argv = shlex.split(registration["command"])
        event = {"session_id": "fixture", "agent_id": "nested", "tool_name": tool,
                 "hook_event_name": "PreToolUse", "tool_input": {}, **fields}
        result = subprocess.run(
            [sys.executable, "-B", str(HOOK), argv[2]], input=json.dumps(event),
            capture_output=True, text=True, timeout=registration["timeout"], check=True,
        )
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout).get("hookSpecificOutput", {})

    def test_native_launch_without_terminal_identity_is_refused(self) -> None:
        for backend, tool in (("codex", "functions.spawn_agent"), ("claude", "Agent"),
                              ("claude", "Task")):
            with self.subTest(backend=backend, tool=tool):
                decision = self.pre_tool(backend, tool)
                self.assertEqual(decision["permissionDecision"], "deny")
                self.assertIn("cannot confirm terminal state", decision["permissionDecisionReason"])
        self.assertEqual(self.pre_tool("codex", "wait_agent"), {})

    def test_native_denial_survives_plan_gate_io_error(self) -> None:
        plan_hook = HOOK.with_name("pre-tool-use.py")
        event = {"session_id": "fixture", "tool_name": "spawn_agent", "tool_input": {}}
        output = io.StringIO()
        with (
            mock.patch.object(plan_state, "load_gate", side_effect=PermissionError),
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))),
            contextlib.redirect_stdout(output),
            self.assertRaises(SystemExit) as failure,
        ):
            runpy.run_path(str(plan_hook), run_name="__main__")
        self.assertEqual(failure.exception.code, 0)
        self.assertEqual(output.getvalue(), "")
        decision = self.pre_tool("codex", "spawn_agent", agent_id=None)
        self.assertEqual(decision["permissionDecision"], "deny")

    def test_claude_registration_blocks_on_hook_failure(self) -> None:
        self.assertEqual(self.registration("claude").get("onFailure"), "block")
        self.assertTrue(self.registration("codex")["command"].endswith("|| exit 2"))

    def test_watchdog_denies_hung_check_before_host_timeout(self) -> None:
        module = runpy.run_path(str(HOOK))
        timeout = module["CHECK_TIMEOUT_S"]
        self.assertLess(agent_caps.LOCK_TIMEOUT_S, timeout)
        copilot = json.loads((CONFIG / "copilot/hooks/claude-parity.json").read_text())
        registration = copilot["hooks"]["preToolUse"][0]
        self.assertIn(HOOK.name, registration["bash"])
        for backend, host_timeout in (
            ("claude", self.registration("claude")["timeout"]),
            ("codex", self.registration("codex")["timeout"]),
            ("copilot", registration["timeoutSec"]),
        ):
            with self.subTest(backend=backend):
                self.assertLess(timeout, host_timeout)
                supervise = module["supervise"]
                with mock.patch.dict(supervise.__globals__, CHECK_TIMEOUT_S=0.1):
                    output = supervise(backend, ["-c", "import signal; signal.pause()"])
                decision = output if backend == "copilot" else output["hookSpecificOutput"]
                self.assertEqual(decision["permissionDecision"], "deny")
                self.assertIn("timed out", decision["permissionDecisionReason"])

    def test_malformed_check_output_is_a_denial(self) -> None:
        module = runpy.run_path(str(HOOK))
        decision = module["supervise"]("copilot", ["-c", "print('not JSON')"])
        self.assertEqual(decision["permissionDecision"], "deny")

    def test_valid_json_without_completed_check_is_a_denial(self) -> None:
        module = runpy.run_path(str(HOOK))
        decision = module["supervise"]("copilot", ["-c", "print('{}')"])
        self.assertEqual(decision.get("permissionDecision"), "deny")

    def test_native_hooks_deny_slot_maintenance_and_allow_status(self) -> None:
        for backend in ("claude", "codex"):
            for command in (
                "agent-slots init --confirm-drained",
                "agent-slots recover old --confirm-stopped",
                "env python3.15 ~/.config/claude/bin/agent-slots recover old --confirm-stopped",
            ):
                with self.subTest(backend=backend, command=command):
                    decision = self.pre_tool(backend, "Bash", tool_input={"command": command})
                    self.assertEqual(decision.get("permissionDecision"), "deny")
            self.assertEqual(self.pre_tool(backend, "Bash", tool_input={
                "command": "agent-slots status",
            }), {})
