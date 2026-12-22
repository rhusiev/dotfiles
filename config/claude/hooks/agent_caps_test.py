"""Replay cap hook registrations and failures with disposable input."""

import contextlib
import io
import importlib.util
import json
import os
import runpy
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent_caps
import plan_state

HOOK = Path(__file__).with_name("agent-cap-hook.py")
CONFIG = HOOK.parents[2]


class HereDocumentTest(unittest.TestCase):
    """Keep shell data and shell commands separate in the admission check."""

    def test_round_records_are_readable_but_not_directly_editable(self) -> None:
        target = agent_caps.USER_HOME / ".local/state/ai-rounds/project/q/frozen.json"
        for name, args in (
            ("Edit", {"file_path": str(target)}),
            ("apply_patch", f"*** Update File: {target}\n"),
            ("Bash", {"command": f"env -u X sudo -u user command -p rm {target}"}),
            ("Bash", {"command": f"echo forged > {target}"}),
        ):
            with self.subTest(name=name, args=args):
                event = {"tool_name": name, "tool_input": args}
                refusal = agent_caps.tool_refusal(event)
                self.assertIn("protected", refusal)
        self.assertIsNone(agent_caps.tool_refusal({
            "tool_name": "Bash", "tool_input": {"command": f"cat {target}"},
        }))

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

    def test_redirected_prose_does_not_launch_an_agent(self) -> None:
        event = {"tool_name": "Bash", "tool_input": {
            "command": "cat <<'EOF' > notes.md\nclaude -p hello\nEOF",
        }}
        self.assertIsNone(agent_caps.tool_refusal(event))
        for command in (
            "bash <<'EOF'\nclaude -p hello\nEOF",
            "cat <<'EOF' > notes.md\nsafe\nEOF\nclaude -p hello",
        ):
            event["tool_input"]["command"] = command
            self.assertIsNotNone(agent_caps.tool_refusal(event))

    def test_write_after_heredoc_is_still_refused(self) -> None:
        with mock.patch.object(agent_caps, "SLOTS", Path("/fixture-slots.json")):
            event = {
                "tool_name": "Bash",
                "tool_input": {"command": "cat <<'END'\nEND\nrm /fixture-slots.json"},
            }
            self.assertEqual(
                agent_caps.tool_refusal(event),
                "Only the user may edit protected agent control files.",
            )

    def test_agent_worker_and_test_are_editable_but_siblings_stay_protected(self) -> None:
        home = Path("/fixture-home")
        with (
            mock.patch.object(agent_caps, "USER_HOME", home),
            mock.patch.object(agent_caps, "WORKERS", home / ".workers"),
        ):
            for path in (
                home / ".config/claude/bin/agent-worker",
                home / ".config/claude/bin/agent_worker_test.py",
            ):
                with self.subTest(path=path):
                    event = {
                        "tool_name": "apply_patch",
                        "tool_input": {"patch": f"*** Update File: {path}\n"},
                    }
                    self.assertIsNone(agent_caps.tool_refusal(event))
            event = {
                "tool_name": "apply_patch",
                "tool_input": {
                    "patch": (
                        "*** Update File: "
                        "/fixture-home/.config/claude/bin/agent-slots\n"
                    ),
                },
            }
            self.assertEqual(
                agent_caps.tool_refusal(event),
                "Only the user may edit protected agent control files.",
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

    def test_native_launch_without_a_call_id_is_refused(self) -> None:
        for backend, tool in (("codex", "functions.spawn_agent"), ("claude", "Agent"),
                              ("claude", "Task")):
            with self.subTest(backend=backend, tool=tool):
                event = {"session_id": "fixture", "tool_name": tool,
                         "tool_input": {}, "hook_event_name": "PreToolUse"}
                refusal = agent_caps.reserve_native(backend, event)
                self.assertIn("tool call ID", refusal)
        self.assertEqual(self.pre_tool("codex", "wait_agent"), {})

    def admitted(self, backend: str, tool: str, owner: str = "owner-1",
                 call: str = "call-1"):
        """Reserve one native turn against a disposable ledger of one slot."""
        directory = Path(self.tmp)
        (directory / "slots.json").write_text("{}")
        event = {"session_id": owner, "tool_name": tool, "tool_use_id": call,
                 "tool_input": {"cwd": "/nonexistent"},
                 "hook_event_name": "PreToolUse"}
        with (mock.patch.object(agent_caps, "CAPS", directory / "caps.json"),
              mock.patch.object(agent_caps, "SLOTS", directory / "slots.json"),
              mock.patch.object(agent_caps, "WORKERS", directory / "workers")):
            refusal = agent_caps.reserve_native(backend, event)
            held = json.loads((directory / "slots.json").read_text())
        return refusal, held

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="agent-caps-test-")
        directory = Path(self.tmp)
        (directory / "workers").mkdir()
        (directory / "caps.json").write_text(json.dumps(
            {"claude": 1, "codex": 1, "opencode": 1, "copilot": 1}))
        (directory / "slots.json").write_text("{}")

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_native_launch_is_reserved_and_counted(self) -> None:
        for backend, tool in (("claude", "Agent"), ("claude", "Task"),
                              ("codex", "spawn_agent")):
            with self.subTest(backend=backend, tool=tool):
                self.assertEqual(
                    self.admitted(backend, tool, owner=f"owner-{tool}"),
                    (None, {f"owner-{tool}:call-1": mock.ANY}))

    def test_second_native_launch_waits_for_the_first(self) -> None:
        refusal, held = self.admitted("claude", "Task")
        self.assertIsNone(refusal)
        directory = Path(self.tmp)
        event = {"session_id": "owner-1", "tool_name": "Task",
                 "tool_use_id": "call-2", "tool_input": {"cwd": "/nonexistent"},
                 "hook_event_name": "PreToolUse"}
        with (mock.patch.object(agent_caps, "CAPS", directory / "caps.json"),
              mock.patch.object(agent_caps, "SLOTS", directory / "slots.json"),
              mock.patch.object(agent_caps, "WORKERS", directory / "workers")):
            refusal = agent_caps.reserve_native("claude", event)
            self.assertIn("claude 1/1 busy", refusal)
            self.assertIn("Held: owner-1 Task call-1", refusal)
            self.assertEqual(agent_caps.release_native("owner-1"),
                             "owner-1:call-1")
            self.assertIsNone(agent_caps.reserve_native("claude", event))

    def test_exact_stopped_reservation_recovers_without_changing_caps(self) -> None:
        directory = Path(self.tmp)
        key = "owner:stopped-call"
        with (
            mock.patch.object(agent_caps, "SLOTS", directory / "slots.json"),
            mock.patch.object(agent_caps, "WORKERS", directory / "workers"),
        ):
            agent_caps.save_slots({key: agent_caps.new_slot("copilot", "Agent")})
            agent_caps.recover_slot(key, {"copilot": 2})
            self.assertEqual(agent_caps.load_slots(), {})

    def test_native_messaging_tools_take_no_slot(self) -> None:
        for backend, tool in (("codex", "send_input"),
                              ("codex", "resume_agent"), ("codex", "steer_agent")):
            with self.subTest(backend=backend, tool=tool):
                self.assertEqual(self.admitted(backend, tool), (None, {}))

    def test_native_swarm_tools_stay_denied(self) -> None:
        for tool in ("TeamCreate", "SendMessage"):
            with self.subTest(tool=tool):
                self.assertIn(
                    "swarms stay off",
                    agent_caps.reserve_native("claude", {
                        "session_id": "owner-1", "tool_name": tool,
                        "tool_use_id": "call-1", "tool_input": {},
                        "hook_event_name": "PreToolUse"}),
                )

    @contextlib.contextmanager
    def ledger(self, directory: Path):
        """Point admission at a disposable ledger that allows two turns."""
        (directory / "caps.json").write_text('{"claude": 2}')
        with (mock.patch.object(agent_caps, "CAPS", directory / "caps.json"),
              mock.patch.object(agent_caps, "SLOTS", directory / "slots.json"),
              mock.patch.object(agent_caps, "BOOT", directory / "boot"),
              mock.patch.object(agent_caps, "WORKERS", directory / "workers")):
            yield

    def reserve_in_session(self, records: list[dict]) -> set[str]:
        """Reserve call-1, write the transcript, reserve call-2 and list held."""
        directory = Path(tempfile.mkdtemp(dir=self.tmp))
        transcript = directory / "owner-1.jsonl"
        transcript.touch()
        with self.ledger(directory):
            event = {"session_id": "owner-1", "tool_name": "Task",
                     "tool_use_id": "call-1", "tool_input": {},
                     "transcript_path": str(transcript),
                     "hook_event_name": "PreToolUse"}
            self.assertIsNone(agent_caps.reserve_native("claude", event))
            transcript.write_text("".join(json.dumps(record) + "\n" for record in records))
            other = {**event, "tool_use_id": "call-2"}
            self.assertIsNone(agent_caps.reserve_native("claude", other))
            return set(json.loads((directory / "slots.json").read_text()))

    @staticmethod
    def tool_result(result: object, **entry: object) -> dict:
        return {"type": "user", "toolUseResult": result, "message": {
            "role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call-1", **entry}]}}

    @staticmethod
    def notification(status: str, summary: str = "done") -> str:
        return ("<task-notification>\n<task-id>a1</task-id>\n"
                "<tool-use-id>call-1</tool-use-id>\n"
                f"<status>{status}</status>\n<summary>{summary}</summary>\n"
                "</task-notification>")

    def test_native_terminal_proof_frees_the_slot(self) -> None:
        text = self.notification("completed")
        for records in (
            [self.tool_result({"status": "completed"})],
            [self.tool_result("Error: refused", is_error=True)],
            [self.tool_result({"status": "async_launched"}),
             {"type": "user", "origin": {"kind": "task-notification"},
              "message": {"role": "user", "content": text}}],
            [{"type": "attachment", "attachment": {
                "type": "queued_command", "commandMode": "task-notification",
                "prompt": self.notification("failed")}}],
        ):
            with self.subTest(records=records):
                self.assertEqual(self.reserve_in_session(records), {"owner-1:call-2"})

    def test_native_turn_without_terminal_proof_stays_held(self) -> None:
        for records in (
            [self.tool_result({"status": "async_launched"})],
            [{"type": "user", "message": {
                "role": "user", "content": self.notification("completed")}}],
            [{"type": "user", "toolUseResult": {"status": "completed"}, "message": {
                "role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "call-0"},
                    {"type": "tool_result", "tool_use_id": "call-1"}]}}],
            [{"type": "user", "origin": {"kind": "task-notification"}, "message": {
                "role": "user", "content": self.notification(
                    "running", "<status>completed</status>")}}],
        ):
            with self.subTest(records=records):
                self.assertEqual(self.reserve_in_session(records),
                                 {"owner-1:call-1", "owner-1:call-2"})

    def test_transcript_follows_the_configured_directory(self) -> None:
        transcript = Path(self.tmp) / "projects" / "-work" / "owner-1.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.touch()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp}):
            self.assertEqual(
                agent_caps.claude_transcript_path("owner-1", "/work"), transcript)

    def test_subagent_stop_frees_only_the_call_that_stopped(self) -> None:
        directory = Path(self.tmp)
        spec = importlib.util.spec_from_file_location(
            "reader_stop", HOOK.with_name("reader-stop.py"))
        reader_stop = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reader_stop)
        (directory / "agent-a2.meta.json").write_text('{"toolUseId": "call-2"}')
        with self.ledger(directory):
            for call in ("call-1", "call-2"):
                self.assertIsNone(agent_caps.reserve_native("claude", {
                    "session_id": "owner-1", "tool_name": "Task",
                    "tool_use_id": call, "tool_input": {},
                    "hook_event_name": "PreToolUse"}))
            for transcript in ("agent-a2.jsonl", "agent-a2.jsonl", "unknown.jsonl"):
                event = {"session_id": "owner-1",
                         "agent_transcript_path": str(directory / transcript)}
                with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))):
                    reader_stop.main()
            self.assertEqual(set(agent_caps.load_slots()), {"owner-1:call-1"})

    def test_stop_without_a_named_call_frees_only_a_codex_slot(self) -> None:
        directory = Path(self.tmp)
        spec = importlib.util.spec_from_file_location(
            "reader_stop", HOOK.with_name("reader-stop.py"))
        reader_stop = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reader_stop)
        with self.ledger(directory):
            agent_caps.save_slots({
                f"owner-1:{call}": {**agent_caps.new_slot(kind, "Task"),
                                    "owner": "owner-1", "call": call}
                for call, kind in (("call-1", "claude"), ("call-2", "codex"))
            })
            event = {"session_id": "owner-1"}
            with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))):
                reader_stop.main()
            self.assertEqual(set(agent_caps.load_slots()), {"owner-1:call-1"})

    def test_broken_check_fails_open_for_ordinary_tools(self) -> None:
        registration = self.registration("claude")
        argv = shlex.split(registration["command"])
        for tool, shape in (("Bash", {}), ("Task", {"permissionDecision": "deny"})):
            with self.subTest(tool=tool):
                event = {"session_id": "fixture", "tool_name": tool,
                         "tool_input": "oops", "hook_event_name": "PreToolUse"}
                result = subprocess.run(
                    [sys.executable, "-B", str(HOOK), argv[2]],
                    input=json.dumps(event),
                    capture_output=True, text=True,
                    timeout=registration["timeout"], check=True,
                )
                decision = json.loads(result.stdout).get("hookSpecificOutput", {})
                for key, value in shape.items():
                    self.assertEqual(decision.get(key), value)

    def test_plan_gate_io_error_fails_open(self) -> None:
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
        self.assertEqual(self.pre_tool("codex", "wait_agent"), {})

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

    def test_native_hooks_allow_exact_recovery_and_deny_broad_maintenance(self) -> None:
        for backend in ("claude", "codex"):
            for command in (
                "agent-slots init --confirm-drained",
                "agent-slots recover old",
                "agent-slots status 2 > out",
                "agent-slots status 2>&1 3",
                "agent-slots status 2>/dev/null 3",
                "agent-slots status 2>&1 extra",
                "agent-slots recover old --confirm-stopped 2>/dev/null extra",
                "agent-slots recover old --confirm-stopped 2>/dev/null 3",
                "agent-slots status >/dev/null 2>&1 3",
                "agent-slots status ２>&1",
                "agent-slots recover old --confirm-stopped ٢>&1",
                "agent-slots status 2\\ 3>out",
                "agent-slots recover old --confirm-stopped 3\\ 4>out",
                "agent-slots status 2 # 2>out",
                "agent-slots recover old --confirm-stopped 3 # 2>out",
                "agent-slots recover old --confirm-stopped 3 > out",
                "agent-slots release copilot owner",
            ):
                with self.subTest(backend=backend, command=command):
                    decision = self.pre_tool(backend, "Bash", tool_input={"command": command})
                    self.assertEqual(decision.get("permissionDecision"), "deny")
            for command in (
                "agent-slots status",
                "agent-slots status 2>&1",
                'agent-slots "status" 2>&1',
                "agent-slots 'status' 2>/dev/null",
                'agent-slots recover old "--confirm-stopped" 2>&1',
                "agent-slots status 2>/dev/null",
                "agent-slots recover old --confirm-stopped 2>&1",
                "echo >&2 warning; agent-slots status",
                "agent-slots >/dev/null status",
                "agent-slots >/dev/null recover old --confirm-stopped",
                "agent-slots status && printf >&2 done",
                "agent-slots status >/dev/null 2>&1",
                (
                    "env python3.15 ~/.config/claude/bin/agent-slots "
                    "recover old --confirm-stopped"
                ),
            ):
                with self.subTest(backend=backend, command=command):
                    self.assertEqual(
                        self.pre_tool(backend, "Bash", tool_input={"command": command}),
                        {},
                    )
