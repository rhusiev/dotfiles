"""Test the OpenCode backend of agent-worker against a fake CLI."""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pwd
import runpy
from pathlib import Path
import sys
import tempfile
import time
from types import ModuleType
import unittest
from unittest import mock

FAKE_OPENCODE = '''#!/usr/bin/env python3
"""Fake `opencode run`: JSON lines on stdout, argv log for resume checks."""
import json
import os
import pwd
import runpy
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_OPENCODE_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
session = "ses_fixture_1"
if "--session" in args:
    session = args[args.index("--session") + 1]
message = args[-1]


def emit(kind, **extra):
    print(json.dumps({"type": kind, "sessionID": session, **extra}), flush=True)


emit("step_start", part={"type": "step-start"})
if "FAIL" in message:
    emit("error", error="fixture failure")
else:
    reply = "READY" if "--session" not in args else "READY from " + session
    emit("text", part={"type": "text", "text": reply})
emit("step_finish", part={"type": "step-finish", "cost": 0})
'''


class AgentWorkerTest(unittest.TestCase):
    """Drive the script's CLI against a disposable fake opencode binary."""

    def setUp(self) -> None:
        """Isolate the worker state, the binary and the argv log."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.fake = self.base / "opencode"
        self.fake.write_text(FAKE_OPENCODE)
        self.fake.chmod(0o755)
        self.log = self.base / "opencode-args.jsonl"
        self.workers = self.base / "workers"
        self.cwd = self.base / "work"
        self.cwd.mkdir()
        self.module = load_worker_module()
        self.module.ROOT = self.module.DEFAULT_ROOT = self.workers
        self.caps = self.base / "agent-caps.json"
        self.caps.write_text(json.dumps({"opencode": 1}))
        patch = mock.patch.multiple("agent_caps", CAPS=self.caps, SLOTS=self.base / "slots.json")
        patch.start()
        self.addCleanup(patch.stop)
        (self.base / "slots.json").write_text("{}")
        self.module.POLL_S = 0.05
        self.module.SESSION_WAIT_S = 20
        self.environment = mock.patch.dict(os.environ, {
            "AGENT_WORKER_OPENCODE": str(self.fake),
            "FAKE_OPENCODE_LOG": str(self.log),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        """Run the real parser and return its code, stdout and stderr."""
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with (
            mock.patch.object(sys, "argv", ["agent-worker", *argv]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            try:
                code = self.module.main()
            except SystemExit as exit:
                if isinstance(exit.code, int):
                    code = exit.code
                else:
                    print(exit.code, file=err)
                    code = 1
        return code, out.getvalue(), err.getvalue()

    def init(self, model: str = "opencode/free-model-free",
             *extra: str) -> tuple[int, str, str]:
        """Initialize the worker under test with the given model."""
        return self.run_cli("init", "oc", "--backend", "opencode", "--cwd", str(self.cwd),
                            "--model", model, *extra)

    def wait(self) -> tuple[int, str, str]:
        """Wait for the current turn and return its final text."""
        return self.run_cli("wait", "oc", "--timeout", "10")

    def calls(self) -> list[list[str]]:
        """Return the argv of every fake opencode invocation."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_missing_caps_refuse_send_and_run(self) -> None:
        self.assertEqual(self.init()[0], 0)
        self.caps.unlink()
        for verb in ("send", "run"):
            with self.subTest(verb=verb):
                code, _, error = self.run_cli(verb, "oc", "hello", "--force")
                self.assertEqual(code, 1)
                self.assertIn("ask the user to configure agent caps", error)
        self.assertEqual(self.calls(), [])

    def test_live_turn_counts_and_dead_turn_does_not(self) -> None:
        self.assertEqual(self.init()[0], 0)
        other = self.workers / "other"
        other.mkdir()
        (other / "config.json").write_text(json.dumps({"backend": "opencode"}))
        pid = other / "turn.pid"
        pid.write_text(str(os.getpid()))
        code, _, error = self.run_cli("run", "oc", "hello", "--force")
        self.assertEqual(code, 1)
        self.assertIn("opencode 1/1 busy", error)
        self.assertEqual(self.calls(), [])
        pid.write_text("99999999")
        self.assertEqual(self.run_cli("run", "oc", "hello")[0], 0)

    def test_denied_ps_counts_live_turn_without_blocking_below_cap(self) -> None:
        self.assertEqual(self.init()[0], 0)
        other = self.workers / "other"
        other.mkdir()
        (other / "config.json").write_text(json.dumps({"backend": "opencode"}))
        (other / "turn.pid").write_text(str(os.getpid()))
        with mock.patch.object(self.module.subprocess, "run", side_effect=PermissionError):
            code, _, error = self.run_cli("run", "oc", "first")
            self.assertEqual(code, 1)
            self.assertIn("opencode 1/1 busy", error)
            self.caps.write_text(json.dumps({"opencode": 2}))
            code, _, error = self.run_cli("run", "oc", "second")
            self.assertEqual(code, 0, error)
        self.assertEqual(self.wait()[0], 0)

    def test_later_process_does_not_hold_capacity_or_receive_stop(self) -> None:
        import agent_caps

        self.assertEqual(self.init()[0], 0)
        worker = self.workers / "oc"
        (worker / "turn.pid").write_text(str(os.getpid()))
        later = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(time.time() + 60))
        newer = self.module.subprocess.CompletedProcess(
            [], 0, stdout=f"Ss   {later}\n",
        )
        with (
            mock.patch.object(self.module.subprocess, "run", return_value=newer),
            mock.patch.object(os, "killpg") as signal_group,
        ):
            self.assertEqual(self.run_cli("stop", "oc")[0], 0)
            signal_group.assert_not_called()
            self.assertEqual(agent_caps.worker_count(self.workers, "opencode"), 0)

    def test_unreadable_pid_record_refuses_without_crashing(self) -> None:
        self.assertEqual(self.init()[0], 0)
        other = self.workers / "other"
        other.mkdir()
        (other / "config.json").write_text(json.dumps({"backend": "opencode"}))
        pid_file = other / "turn.pid"
        open_file = Path.open

        def guarded_read(path: Path, *args, **kwargs):
            if path == pid_file:
                raise PermissionError(f"unreadable PID record: {path}")
            return open_file(path, *args, **kwargs)

        with mock.patch.object(Path, "open", guarded_read):
            code, _, error = self.run_cli("send", "oc", "first")
        self.assertEqual(code, 1)
        self.assertIn("unreadable PID record", error)
        self.assertEqual(self.calls(), [])

    def test_worker_counts_legacy_native_reservations_without_expiry(self) -> None:
        import agent_caps

        self.caps.write_text(json.dumps({"codex": 1}))
        self.assertEqual(self.run_cli("init", "cx", "--backend", "codex",
                                      "--cwd", str(self.cwd))[0], 0)
        agent_caps.save_slots({
            "legacy": {**agent_caps.new_slot("codex", "spawn_agent"), "reserved_at": 1},
        })
        code, _, error = self.run_cli("send", "cx", "work")
        self.assertEqual(code, 1)
        self.assertIn("codex 1/1 busy", error)

    def test_launch_interruption_before_pid_registration_holds_capacity(self) -> None:
        import agent_caps

        self.assertEqual(self.init()[0], 0)
        with (
            mock.patch.object(self.module.subprocess, "Popen", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_cli("send", "oc", "first")
        self.assertEqual([slot["kind"] for slot in agent_caps.load_slots().values()],
                         ["opencode"])
        code, _, error = self.run_cli("send", "oc", "second", "--force")
        self.assertEqual(code, 1)
        self.assertIn("opencode 1/1 busy", error)
        self.assertEqual(self.calls(), [])

    def test_failed_spawn_releases_only_its_reservation(self) -> None:
        import agent_caps

        for backend in ("claude", "codex"):
            with self.subTest(backend=backend):
                env = f"AGENT_WORKER_{backend.upper()}"
                self.caps.write_text(json.dumps({backend: 1}))
                self.assertEqual(self.run_cli("init", backend, "--backend", backend,
                                              "--cwd", str(self.cwd))[0], 0)
                other = {"other": agent_caps.new_slot("copilot", "Agent")}
                agent_caps.save_slots(other)
                with mock.patch.dict(os.environ, {env: str(self.base / "missing")}):
                    code, _, error = self.run_cli("send", backend, "work")
                self.assertEqual(code, 1)
                self.assertIn("No such file", error)
                self.assertEqual(agent_caps.load_slots(), other)

    def test_invalid_opencode_prompt_releases_only_its_reservation(self) -> None:
        import agent_caps

        self.assertEqual(self.init()[0], 0)
        other = {"other": agent_caps.new_slot("copilot", "Agent")}
        agent_caps.save_slots(other)
        prompt = self.base / "invalid-prompt.txt"
        prompt.write_bytes(b"hello\x00world")

        code, _, error = self.run_cli("send", "oc", f"@{prompt}")

        self.assertEqual(code, 1)
        self.assertIn("embedded null byte", error)
        self.assertEqual(self.calls(), [])
        self.assertEqual(agent_caps.load_slots(), other)
        code, _, error = self.run_cli("run", "oc", "valid", "--force")
        self.assertEqual(code, 0, error)
        self.assertEqual([args[-1] for args in self.calls()], ["valid"])

    def test_codex_worker_disables_native_delegation_on_start_and_resume(self) -> None:
        name = "cx"
        self.assertEqual(self.run_cli("init", name, "--backend", "codex",
                                      "--cwd", str(self.cwd))[0], 0)
        directory, config = self.module.worker(name)
        with mock.patch.dict(os.environ, {"AGENT_WORKER_CODEX": "fixture"}):
            self.assertIn("agents.enabled=false", self.module.turn_command(
                config, directory, 1, "work",
            ))
            (directory / "session_id").write_text("fixture-session")
            self.assertIn("agents.enabled=false", self.module.turn_command(
                config, directory, 2, "work",
            ))

    def test_empty_ledger_denies_admission(self) -> None:
        self.assertEqual(self.init()[0], 0)
        (self.base / "slots.json").write_text("")
        code, _, error = self.run_cli("send", "oc", "first")
        self.assertEqual(code, 1)
        self.assertIn("Refused:", error)
        self.assertEqual(self.calls(), [])

    def test_alternate_home_cannot_move_policy_or_worker_admission(self) -> None:
        hook = Path(self.module.__file__).resolve().parents[1] / "hooks/agent_caps.py"
        with mock.patch.dict(os.environ, {"HOME": str(self.base)}):
            policy = runpy.run_path(str(hook))
            worker = load_worker_module()
        real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        self.assertEqual(policy["CAPS"], real_home / ".config/agent-caps.json")
        self.assertEqual(policy["SLOTS"], real_home / ".local/state/pt-agent-slots.json")
        self.assertEqual(worker.DEFAULT_ROOT, real_home / ".local/share/ai-sessions/.workers")
        self.module.ROOT = self.base / "legacy"
        error = self.run_cli("send", "oc", "test")[2]
        self.assertIn("AGENT_WORKER_HOME selects legacy state only", error)

    def test_paid_model_is_refused_without_allow_paid(self) -> None:
        """A paid model id stops init before any state is written."""
        code, _, error = self.init("opencode/paid-model")
        self.assertNotEqual(code, 0)
        self.assertIn("not a free OpenCode model", error)
        self.assertFalse((self.workers / "oc" / "config.json").exists())

    def test_allow_paid_permits_the_same_model(self) -> None:
        """The explicit flag records the exception in the config."""
        code, _, error = self.init("opencode/paid-model", "--allow-paid")
        self.assertEqual(code, 0, error)
        cfg = json.loads((self.workers / "oc" / "config.json").read_text())
        self.assertTrue(cfg["allow_paid"])

    def test_paid_model_in_an_edited_config_is_refused_before_launch(self) -> None:
        """A hand-edited config cannot bypass the free-model rule."""
        self.assertEqual(self.init()[0], 0)
        path = self.workers / "oc" / "config.json"
        cfg = json.loads(path.read_text())
        cfg.update(model="opencode/paid-model", allow_paid=False)
        path.write_text(json.dumps(cfg))
        code, _, error = self.run_cli("send", "oc", "hello")
        self.assertNotEqual(code, 0)
        self.assertIn("not a free OpenCode model", error)
        self.assertEqual(self.calls(), [])

    def test_two_turns_resume_the_session_and_keep_the_final_text(self) -> None:
        """The second turn passes --session and the state keeps the reply."""
        self.assertEqual(self.init()[0], 0)
        self.assertEqual(self.run_cli("send", "oc", "Reply READY. No tools.")[0], 0)
        code, text, error = self.wait()
        self.assertEqual(code, 0, error)
        self.assertIn("READY", text)
        d = self.workers / "oc"
        self.assertEqual((d / "session_id").read_text().strip(), "ses_fixture_1")
        self.assertEqual((d / "last-1.txt").read_text(), "READY")
        self.assertEqual((d / "prompt-1.txt").read_text(), "Reply READY. No tools.")
        status = json.loads(self.run_cli("status", "oc")[1])
        self.assertFalse(status["running"])
        self.assertEqual(status["session"], "ses_fixture_1")
        self.assertEqual(status["cost"], 0)
        self.assertEqual(self.run_cli("send", "oc", "Which word did you reply?")[0], 0)
        code, text, error = self.wait()
        self.assertEqual(code, 0, error)
        self.assertIn("READY from ses_fixture_1", text)
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertNotIn("--session", calls[0])
        self.assertEqual(calls[0][calls[0].index("--model") + 1],
                         "opencode/free-model-free")
        self.assertEqual(calls[1][calls[1].index("--session") + 1], "ses_fixture_1")
        self.assertEqual(calls[1][-1], "Which word did you reply?")

    def test_error_line_is_reported(self) -> None:
        """An error event surfaces through last with the stderr tail."""
        self.assertEqual(self.init()[0], 0)
        self.assertEqual(self.run_cli("send", "oc", "FAIL")[0], 0)
        code, text, error = self.wait()
        self.assertEqual(code, 0, error)
        self.assertIn("ERROR", text)
        self.assertIn("fixture failure", text)

    def test_help_names_opencode_and_the_paid_flag(self) -> None:
        """The documented interface shows the third backend and its exception."""
        code, text, error = self.run_cli("--help")
        self.assertEqual(code, 0, error)
        self.assertIn("opencode", text)
        self.assertIn("--allow-paid", text)


def load_worker_module() -> ModuleType:
    """Load the extensionless script as a module so its CLI can be tested."""
    name = "agent_worker_under_test"
    path = Path(__file__).with_name("agent-worker")
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    loader.exec_module(module)
    return module


if __name__ == "__main__":
    unittest.main()
