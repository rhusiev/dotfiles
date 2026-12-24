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
        (Path(temporary.name) / ".agent-rounds.json").write_text("{}")

    def hook(self, command: str, **fields: object) -> dict:
        """Invoke the hook without executing the command under inspection."""
        event = {
            "session_id": "blocking-wait-fixture", "tool_name": "Bash",
            "cwd": self.environment["HOME"],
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

    def test_nested_sleep_keeps_the_same_limit(self) -> None:
        self.assert_denied("sleep 600")
        self.assertEqual(self.hook("sleep 600", agent_id="worker").get(
            "permissionDecision"), "deny")
        self.assertEqual(self.hook("sleep 30", agent_id="worker"), {})

    def test_iteration_regressions(self) -> None:
        """A quick label does not narrow a full lane."""
        for command in (
            "cargo nextest run -p application",
            "podman build -t dev .",
            "pytest",
        ):
            with self.subTest(command=command):
                out = self.hook(command, agent_id="worker")
                self.assertEqual(out.get("permissionDecision"), "deny")
                self.assertIn("ROUND", out["permissionDecisionReason"])
        self.assertEqual(self.hook("sleep 480; tail build.log", agent_id="worker").get(
            "permissionDecision"), "deny")
        self.assertEqual(self.hook("cargo test -p app restart -- --exact"), {})

    def test_nested_polling_and_codex_command_shapes(self) -> None:
        for cmd in ("while ready; do sleep 2; done", "until ready; do sleep 1; done",
                    "sleep 480; tail log", "false; git push"):
            with self.subTest(cmd=cmd):
                for name in ("exec_command", "functions.exec_command"):
                    self.assertEqual(self.decision(
                        tool_name=name, tool_input={"cmd": cmd}, agent_id="worker",
                    ), "deny")
        self.assertEqual(self.decision(
            _copilot_native_bash=True, agent_id="worker",
            tool_input={"command": "build", "initial_wait": 301},
        ), "deny")

    def test_heredoc_body_is_not_a_shell_launch(self) -> None:
        for header in ("cat <<EOF", "cat >note <<EOF", "python3 - <<EOF"):
            command = f"{header}\nIt's ready to go. Don't make a node.\npytest\nEOF"
            self.assertEqual(self.hook(command), {})
            result = self.hook(command + "\npytest")
            self.assertEqual(result["permissionDecision"], "deny")
        self.assertEqual(self.hook("echo don't make node go"), {})

    def test_heredoc_redirections_and_commands_on_the_header(self) -> None:
        for header in (
            "cat <<EOF > README.md", "cat <<'EOF' > README.md",
            "cat <<EOF > note", "cat <<'EOF' > note", r"cat <<\EOF >note",
            'cat <<"EOF" | tee note', "cat <<-EOF >>note # comment",
        ):
            with self.subTest(header=header):
                self.assertEqual(self.hook(f"{header}\nRun:\npytest\nEOF"), {})
        for command in (
            "cat <<'EOF' > note && pytest\nhi\nEOF",
            "cat <<'EOF' > README.md && pytest\nhi\nEOF",
            "cat <<EOF | pytest\nhi\nEOF",
            "cat <<EOF > note\nhi\nEOF\npytest",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.decision(tool_input={"command": command}), "deny")

    def test_fake_heredoc_does_not_hide_guards(self) -> None:
        for command in (
            "# <<EOF\ncargo test", "# <<EOF\nsleep 600",
            "# <<EOF\nfalse; git push origin main", "# <<EOF\nfalse; git push",
            "echo ok # <<EOF\ncargo test\nEOF", "cat <<EOF\ncargo test",
            "echo 'text <<EOF'\nsleep 600\nEOF",
            'echo "text <<EOF"\npytest\nEOF', "echo <<<EOF\npytest\nEOF",
            "printf 'text <<EOF\n' && pytest\nEOF",
            'printf "line\n<<EOF\n" && cargo test\nEOF',
            "x=$((1 << 4))\npytest\n4", "x=$((1<<x))\nsleep 600\nx",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.decision(tool_input={"command": command}), "deny")

    def test_shell_heredocs_are_scripts_not_prose(self) -> None:
        for command in (
            "bash <<EOF\ncargo test\nEOF", "sh <<'EOF'\npytest\nEOF",
            "/bin/bash -s <<'SCRIPT'\npytest\nSCRIPT",
            "env CI=1 bash <<EOF\ncargo test\nEOF",
            "cat <<EOF | sh\npytest\nEOF", "sh <<END\nsleep 480\nEND",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.decision(tool_input={"command": command}), "deny")
        for command in (
            "sh <<'EOF'\npytest test_case.py\nEOF",
            "cat <<'EOF' > notes.md\npytest\nEOF",
            "git commit -F - <<'EOF'\ncargo test\nEOF",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), {})

    def decision(self, **fields: object) -> str | None:
        """The hook's permission decision for one event."""
        return self.hook("", **fields).get("permissionDecision")

    def test_long_read_bash_delay(self) -> None:
        for delay, expected in ((600, "deny"), (61, "deny"), (60, None), (10, None)):
            with self.subTest(delay=delay):
                self.assertEqual(self.decision(
                    tool_name="read_bash",
                    tool_input={"shellId": "1", "delay": delay},
                ), expected)

    def test_long_synchronous_initial_wait(self) -> None:
        def native(**args: object) -> str | None:
            return self.decision(
                _copilot_native_bash=True,
                tool_input={"command": "cargo build", **args},
            )

        self.assertEqual(native(initial_wait=600), "deny")
        self.assertEqual(native(initial_wait=600, mode="sync"), "deny")
        self.assertIsNone(native(initial_wait=300))
        self.assertIsNone(native(initial_wait=600, mode="async"))
        self.assertIsNone(self.decision(
            tool_input={"command": "cargo build", "initial_wait": 600},
        ))

    def test_wait_guard_applies_to_nested_agents(self) -> None:
        self.assertEqual(self.decision(
            tool_name="read_bash", tool_input={"delay": 600}, agent_id="worker",
        ), "deny")

    def test_push_after_unchecked_separator(self) -> None:
        for command in (
            "cargo test; git push origin x",
            "make check || true && git push",
            "cargo test\ngit -C repo push",
            "cargo test; git -c core.x=1 push",
        ):
            with self.subTest(command=command):
                output = self.hook(command)
                self.assertEqual(output.get("permissionDecision"), "deny")
                self.assertIn("own call", output["permissionDecisionReason"])
        self.assertEqual(self.hook("cargo test; git push", agent_id="w").get(
            "permissionDecision"), "deny")

    def test_checked_or_standalone_push(self) -> None:
        for command in (
            "git push origin x",
            "cd repo && cargo test -p app restart && git push",
            "git commit -m 'a; b' && git push",
            'git commit -m "x\\ny" && git push',
            "cargo test -p app restart; git status",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), {})


if __name__ == "__main__":
    unittest.main()
