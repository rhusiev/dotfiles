"""Regression tests for recording commands started by agent-lock."""

from __future__ import annotations

import argparse
import atexit
import contextlib
import fcntl
import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

tempfile.tempdir = str(Path(__file__).resolve().parent)
TEST_STATE = tempfile.TemporaryDirectory()
atexit.register(TEST_STATE.cleanup)
os.environ.setdefault("AGENT_LOCK_DIR", TEST_STATE.name)


class ExpiredRunnerScanTest(unittest.TestCase):
    """Check opportunistic cleanup without delaying unrelated callers."""

    def setUp(self) -> None:
        self.lock = load_lock_module()
        self.directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.directory.cleanup)
        self.res = self.lock.Resource("other", Path(self.directory.name))
        self.res.runs.mkdir()
        self.path = self.res.runs / "123.json"
        self.run = self.lock.RunRecord(
            123, "old runner", "owner", "owner", "command", 456,
            "old command", time.time() - 10,
        )
        self.lock.write_json(self.path, self.lock.asdict(self.run))

    def test_empty_and_unexpired_scan_has_no_process_cost(self) -> None:
        self.lock.write_json(
            self.path, {**self.lock.asdict(self.run), "deadline": time.time() + 60}
        )
        with mock.patch.object(self.lock, "subprocess") as subprocess_mock:
            self.lock.scan_expired_runs(self.res.directory)
            self.path.unlink()
            self.lock.scan_expired_runs(self.res.directory)
        subprocess_mock.run.assert_not_called()

    def test_import_rejects_live_state_directory(self) -> None:
        result = subprocess.run(
            [sys.executable, "-c", "import agent_lock_test"],
            cwd=Path(__file__).resolve().parent,
            env={**os.environ, "AGENT_LOCK_DIR":
                 str(Path.home() / ".local/state/agent-locks")},
            capture_output=True, text=True, timeout=3,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refuse the live home state directory", result.stderr)

    def test_busy_resource_is_skipped(self) -> None:
        fd = self.lock.try_lock(self.res.lock)
        try:
            with mock.patch.object(self.lock, "is_same_process_live") as same:
                self.lock.scan_expired_runs(self.res.directory)
            same.assert_not_called()
            self.assertTrue(self.path.exists())
        finally:
            os.close(fd)

    def test_expired_empty_run_is_cleaned_without_a_worker(self) -> None:
        with (
            mock.patch.object(self.lock, "is_same_process_live", return_value=False),
            mock.patch.object(self.lock, "is_our_group", return_value=False),
            mock.patch.object(self.lock, "token_processes", return_value={}),
            mock.patch.object(self.lock.os, "fork") as fork,
        ):
            self.lock.scan_expired_runs(self.res.directory)
        fork.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_live_runner_and_extended_deadline_are_not_cleaned(self) -> None:
        with (
            mock.patch.object(self.lock, "is_same_process_live", return_value=True),
            mock.patch.object(self.lock.os, "fork") as fork,
        ):
            self.lock.scan_expired_runs(self.res.directory)
        fork.assert_not_called()
        with (
            mock.patch.object(self.lock, "current_deadline",
                              return_value=time.time() + 60),
            mock.patch.object(self.lock, "terminate_group") as terminate,
        ):
            self.lock.clean_expired_runs(self.res)
        terminate.assert_not_called()
        self.assertTrue(self.path.exists())

    def test_failed_cleanup_keeps_record_and_reports_error(self) -> None:
        with (
            mock.patch.object(self.lock, "is_same_process_live", return_value=False),
            mock.patch.object(self.lock, "terminate_group", return_value=False),
            mock.patch.object(self.lock, "say") as say,
        ):
            self.lock.clean_expired_runs(self.res)
        self.assertTrue(self.path.exists())
        say.assert_called()
        with (
            mock.patch.object(self.lock, "is_same_process_live", return_value=False),
            mock.patch.object(self.lock, "terminate_group",
                              side_effect=OSError("failed")),
            mock.patch.object(self.lock, "say") as say,
        ):
            self.lock.clean_expired_runs(self.res)
        self.assertTrue(self.path.exists())
        say.assert_called()

    def test_unrelated_status_cleans_expired_dead_runner(self) -> None:
        lock = self.lock
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                 start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(lambda: child.kill() if child.poll() is None else None)
        lock.write_json(self.path, {
            **lock.asdict(self.run), "cmd_pid": child.pid,
            "cmd_started": lock.start_time_live(child.pid),
        })
        with (
            mock.patch.object(lock, "state_dir", return_value=self.res.directory),
            mock.patch.object(sys, "argv", ["agent-lock", "status", "unrelated"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(lock.main(), 0)
        deadline = time.monotonic() + 15
        while self.path.exists() and time.monotonic() < deadline:
            child.poll()
            time.sleep(0.02)
        self.assertFalse(self.path.exists())
        self.assertIsNotNone(child.poll())

    def test_reused_command_pid_is_not_signaled(self) -> None:
        with (
            mock.patch.object(self.lock, "is_same_process_live", return_value=False),
            mock.patch.object(self.lock, "ps_rows",
                              return_value=[(456, 456, "new command", "other")]),
            mock.patch.object(self.lock.os, "killpg") as kill,
        ):
            self.lock.clean_expired_runs(self.res)
        kill.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_captured_status_does_not_wait_for_cleanup(self) -> None:
        ready = self.res.directory / "ready"
        child = subprocess.Popen([
            sys.executable, "-c",
            "import signal, pathlib, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"pathlib.Path({str(ready)!r}).touch(); time.sleep(60)",
        ], start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(lambda: child.kill() if child.poll() is None else None)
        deadline = time.monotonic() + 3
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(ready.exists())
        self.lock.write_json(self.path, {
            **self.lock.asdict(self.run), "cmd_pid": child.pid,
            "cmd_started": self.lock.start_time_live(child.pid),
        })
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("agent-lock")),
             "status", "unrelated"],
            env={**os.environ, "AGENT_LOCK_DIR": self.directory.name},
            capture_output=True, text=True, timeout=3,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(child.poll(), "cleanup should still be in its TERM grace")
        child.kill()
        child.wait()
        deadline = time.monotonic() + 3
        while self.path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.path.exists())

    def test_worker_with_target_token_completes_cleanup(self) -> None:
        ready = self.res.directory / "ready"
        command = (
            "import signal,pathlib,time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"pathlib.Path({str(ready)!r}).touch(); time.sleep(60)"
        )
        gate = (
            "import os,sys; token=os.read(0,64).decode(); "
            "os.execve(sys.executable,[sys.executable,'-c',sys.argv[1]],"
            "{**os.environ,'AGENT_LOCK_RUN':token})"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", gate, command], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.addCleanup(child.wait)
        self.addCleanup(lambda: child.kill() if child.poll() is None else None)
        run = self.lock.RunRecord(
            123, "dead", "owner", "owner", "command", child.pid,
            self.lock.start_time_live(child.pid), time.time() - 1,
        )
        token = self.lock.run_token(run)
        child.stdin.write(token.encode())
        child.stdin.close()
        deadline = time.monotonic() + 3
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(ready.exists())
        self.lock.write_json(self.path, self.lock.asdict(run))
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("agent-lock")),
             "status", "unrelated"],
            env={**os.environ, "AGENT_LOCK_DIR": self.directory.name,
                 "AGENT_LOCK_RUN": token},
            capture_output=True, text=True, timeout=3,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        deadline = time.monotonic() + 10
        while self.path.exists() and time.monotonic() < deadline:
            child.poll()
            time.sleep(0.01)
        log = self.res.directory / "cleanup.log"
        self.assertFalse(self.path.exists(),
                         log.read_text() if log.exists() else "no cleanup log")
        self.assertIsNotNone(child.poll())

    def test_cleanup_helpers_do_not_inherit_run_token(self) -> None:
        with (
            mock.patch.dict(os.environ, {"AGENT_LOCK_RUN": "target"}),
            mock.patch.object(self.lock.subprocess, "run", return_value=
                              subprocess.CompletedProcess([], 0, "")) as run,
        ):
            self.lock.ps_rows("-A")
            self.lock.process_info_live(os.getpid())
            self.lock.token_processes(self.run)
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list:
            self.assertFalse("AGENT_LOCK_RUN" in call.kwargs["env"],
                             "identity helper inherited the run token")

    def test_vanished_environment_candidate_is_not_a_cleanup_failure(self) -> None:
        if sys.platform.startswith("linux"):
            live = mock.patch.object(
                self.lock, "process_info_live", return_value=("started", "S"))
            with live:
                with mock.patch("builtins.open",
                                side_effect=PermissionError("denied")):
                    with self.assertRaises(self.lock.IdentityError):
                        self.lock.process_environment(123)
                with mock.patch("builtins.open",
                                side_effect=FileNotFoundError("gone")):
                    self.assertEqual(self.lock.process_environment(123), [])
            return
        libc = mock.Mock()
        libc.sysctl.return_value = -1
        with (
            mock.patch.object(self.lock.ctypes, "CDLL", return_value=libc),
            mock.patch.object(self.lock.ctypes, "get_errno", return_value=22),
        ):
            for identity in ((None, ""), ("started", "Z")):
                with self.subTest(identity=identity), mock.patch.object(
                    self.lock, "process_info_live", return_value=identity,
                ):
                    self.assertEqual(self.lock.process_environment(123), [])
            with mock.patch.object(self.lock, "process_info_live",
                                   return_value=("started", "S")):
                with self.assertRaises(self.lock.IdentityError):
                    self.lock.process_environment(123)

    def test_cleanup_never_signals_own_pid_or_group(self) -> None:
        run = self.lock.RunRecord(
            os.getpid(), "self", "owner", "owner", "command", os.getpgrp(), "", None,
        )
        with (
            mock.patch.object(self.lock, "is_our_group", return_value=True),
            mock.patch.object(self.lock.os, "killpg") as killpg,
            mock.patch.object(self.lock, "token_processes",
                              return_value={os.getpid(): "self",
                                            os.getppid(): "same group"}),
            mock.patch.object(self.lock.os, "getpgid", return_value=os.getpgrp()),
            mock.patch.object(self.lock, "is_same_process_live", return_value=True),
            mock.patch.object(self.lock.os, "kill") as kill,
        ):
            self.assertFalse(self.lock.signal_recorded_group(run, signal.SIGTERM))
            self.assertFalse(self.lock.signal_group(os.getpgrp(), signal.SIGKILL))
            self.assertFalse(self.lock.signal_token_processes(run, signal.SIGTERM))
            self.lock.write_json(self.path, self.lock.asdict(run))
            self.lock.reap_orphans(self.res)
        killpg.assert_not_called()
        kill.assert_not_called()


class DetachedRunTest(unittest.TestCase):
    """Check descendants that leave the recorded process group."""

    def setUp(self) -> None:
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            self.addCleanup(signal.signal, signum, signal.getsignal(signum))

    def escaped_run(self, double_fork: bool = False, timeout: float = 0,
                    orphan: bool = False) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("escaped", Path(directory))
            pid_path = Path(directory) / "escaped.pid"
            code = (
                "import os, pathlib, signal, time\n"
                "if os.fork() == 0:\n"
                " os.setsid()\n"
                + (" if os.fork(): os._exit(0)\n" if double_fork else "")
                + " fd = os.open(os.devnull, os.O_RDWR)\n"
                " for stream in (0, 1, 2): os.dup2(fd, stream)\n"
                " signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f" pathlib.Path({str(pid_path)!r}).write_text(str(os.getpid()))\n"
                " time.sleep(60)\n"
                " os._exit(0)\n"
                f"while not pathlib.Path({str(pid_path)!r}).exists(): time.sleep(.01)\n"
                + ("time.sleep(60)\n" if timeout or orphan else "")
            )
            owner = lock.Owner(os.getpid(), lock.start_time_live(os.getpid()), "test")
            proc = None
            try:
                with (
                    mock.patch.object(lock, "KILL_GRACE_S", 1),
                    mock.patch.object(lock, "WAIT_POLL_S", 0.01),
                    mock.patch.object(lock, "RUN_TICK_S", 0.02),
                ):
                    if orphan:
                        proc = subprocess.Popen(
                            [sys.executable, str(Path(__file__).with_name("agent-lock")),
                             "run", res.name, "--", sys.executable, "-c", code],
                            env={**os.environ, "AGENT_LOCK_DIR": directory},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        )
                        deadline = time.monotonic() + 3
                        while not pid_path.exists() and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertTrue(pid_path.exists())
                        path, run = lock.run_records(res)[0]
                        proc.kill()
                        proc.wait(timeout=3)
                        self.assertTrue(lock.terminate_group(run.cmd_pid))
                        self.assertFalse(lock.signal_recorded_group(run, 0))
                        lock.write_json(path, {
                            **lock.read_json(path),
                            "deadline": time.time() - 1,
                        })
                        lock.scan_expired_runs(res.directory)
                        deadline = time.monotonic() + 8
                        while path.exists() and time.monotonic() < deadline:
                            time.sleep(0.01)
                        log = res.directory / "cleanup.log"
                        self.assertFalse(path.exists(),
                                         log.read_text() if log.exists() else "no log")
                    else:
                        result = lock.run_command(
                            res, owner, [sys.executable, "-c", code], timeout, False,
                        )
                        self.assertEqual(result, lock.EXIT_TIMED_OUT if timeout else 0)
                    self.assertTrue(pid_path.exists(),
                                    "detached descendant did not start")
                    pid = int(pid_path.read_text())
                    started, state = lock.process_info_live(pid)
                    self.assertTrue(started is None or state.startswith("Z"),
                                    "detached descendant survived cleanup")
                    self.assertEqual(lock.run_records(res), [])
            finally:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait()
                for _, run in lock.run_records(res):
                    lock.terminate_group(run.cmd_pid, run)
                if pid_path.exists():
                    pid = int(pid_path.read_text())
                    started, state = lock.process_info_live(pid)
                    if started and not state.startswith("Z"):
                        if lock.is_same_process_live(pid, started):
                            with contextlib.suppress(ProcessLookupError):
                                os.kill(pid, signal.SIGKILL)

    def test_setsid_descendant_stopped_at_run_end(self) -> None:
        self.escaped_run()

    def test_setsid_descendant_stopped_at_deadline(self) -> None:
        self.escaped_run(timeout=1)

    def test_double_fork_descendant_stopped_at_run_end(self) -> None:
        self.escaped_run(double_fork=True)

    def test_orphan_scan_stops_token_holder_after_group_exit(self) -> None:
        self.escaped_run(orphan=True)

    def test_reused_token_pid_is_not_signaled(self) -> None:
        lock = load_lock_module()
        run = lock.RunRecord(1, "runner", "owner", "owner", "cmd", 2, "start", None)
        with (
            mock.patch.object(lock, "token_processes",
                              side_effect=[{123: "old"}, {123: "new"}]),
            mock.patch.object(lock.os, "kill") as kill,
        ):
            self.assertFalse(lock.signal_token_processes(run, signal.SIGKILL))
        kill.assert_not_called()

    def test_token_is_rechecked_before_each_signal(self) -> None:
        lock = load_lock_module()
        run = lock.RunRecord(1, "runner", "owner", "owner", "cmd", 2, "start", None)
        with (
            mock.patch.object(lock, "token_processes", side_effect=[{123: "old"}, {}]),
            mock.patch.object(lock.os, "kill") as kill,
        ):
            self.assertFalse(lock.signal_token_processes(run, signal.SIGTERM))
        kill.assert_not_called()

    def test_only_exact_environment_entry_authorizes_signal(self) -> None:
        lock = load_lock_module()
        run = lock.RunRecord(os.getpid(), "runner", "owner", "owner", "cmd",
                             2, "start", None)
        entry = f"AGENT_LOCK_RUN={lock.run_token(run)}"
        with tempfile.TemporaryDirectory() as directory:
            children = []
            try:
                for kind in ("argv", "other", "exact"):
                    ready = Path(directory) / kind
                    code = (
                        "import pathlib,time; "
                        f"pathlib.Path({str(ready)!r}).touch(); time.sleep(60)"
                    )
                    env = {key: value for key, value in os.environ.items()
                           if key != "AGENT_LOCK_RUN"}
                    if kind == "other":
                        env["OTHER"] = f"prefix {entry} suffix"
                    if kind == "exact":
                        env["AGENT_LOCK_RUN"] = lock.run_token(run)
                    argv = [sys.executable, "-c", code]
                    if kind == "argv":
                        argv.extend(["", entry])
                    children.append(subprocess.Popen(argv, env=env,
                                                     start_new_session=True))
                    deadline = time.monotonic() + 3
                    while not ready.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(ready.exists())
                self.assertTrue(lock.signal_token_processes(run, signal.SIGTERM))
                children[2].wait(timeout=3)
                self.assertEqual([child.poll() for child in children[:2]], [None, None],
                                 "argv or OTHER value authorized a signal")
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.wait()

    def test_token_environment_parser_ignores_substrings_and_zombies(self) -> None:
        lock = load_lock_module()
        run = lock.RunRecord(1, "runner", "owner", "owner", "cmd", 2, "start", None)
        token = lock.run_token(run)
        started = "Mon Nov 23 12:00:00 2026"
        output = (
            f" 10 {started} S /path with spaces ARG=a=b "
            f"AGENT_LOCK_RUN={token} X=two words\n"
            f" 11 {started} Z python AGENT_LOCK_RUN={token}\n"
            f" 12 {started} S python NOT_AGENT_LOCK_RUN={token}\n"
            f" 13 {started} S python AGENT_LOCK_RUN={token}suffix\n"
            f" continuation {started} S python AGENT_LOCK_RUN={token}\n"
        )
        with (
            mock.patch.object(lock.subprocess, "run",
                              return_value=subprocess.CompletedProcess([], 0, output)),
            mock.patch.object(lock, "process_environment",
                              return_value=[f"AGENT_LOCK_RUN={token}".encode()]),
        ):
            self.assertEqual(lock.token_processes(run), {10: started})

    def test_old_format_record_without_token_environment_is_reaped(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("old", Path(directory))
            res.runs.mkdir()
            proc = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                start_new_session=True,
            )
            try:
                run = lock.RunRecord(1, "dead", "owner", "owner", "cmd", proc.pid,
                                     lock.start_time_live(proc.pid), time.time() - 1)
                path = res.runs / "1.json"
                lock.write_json(path, lock.asdict(run))
                self.assertNotIn("token", lock.read_json(path))
                with mock.patch.object(
                    lock, "token_processes", wraps=lock.token_processes,
                ) as tokens:
                    lock.clean_expired_runs(res)
                tokens.assert_called()
                proc.wait(timeout=3)
                self.assertFalse(path.exists())
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()


class AgentLockTest(unittest.TestCase):
    """Check that record failures leave no command running."""

    CHILD_SLEEP_S = 20
    CHILD_START_WAIT_S = 2
    CHILD_START_POLL_S = 0.01

    def _load_lock(self: AgentLockTest) -> ModuleType:
        return load_lock_module()

    def test_directory_failure_does_not_start_command(self: AgentLockTest) -> None:
        """A bad record directory stops the command before launch."""
        lock = self._load_lock()
        with tempfile.TemporaryDirectory() as directory:
            resource = lock.Resource("test", Path(directory))
            resource.runs.write_text("not a directory")
            owner = lock.Owner(os.getpid(), "test", "test")
            with mock.patch.object(lock.subprocess, "Popen") as popen:
                with self.assertRaises(FileExistsError):
                    lock.start_run(resource, owner, ["/usr/bin/true"], 0)
            popen.assert_not_called()

    def test_record_failure_stops_started_command(self: AgentLockTest) -> None:
        """A command that starts but cannot be recorded is stopped."""
        lock = self._load_lock()
        with tempfile.TemporaryDirectory() as directory:
            resource = lock.Resource("test", Path(directory))
            owner = lock.Owner(os.getpid(), "test", "test")
            pid_path = Path(directory) / "child.pid"
            marker = Path(directory) / "executed"
            child_code = (
                "import os, pathlib, time; "
                f"pathlib.Path({str(marker)!r}).write_text('x'); "
                f"time.sleep({self.CHILD_SLEEP_S})"
            )
            popen = lock.subprocess.Popen

            def capture_child(*args, **kwargs):
                proc = popen(*args, **kwargs)
                pid_path.write_text(str(proc.pid))
                return proc

            def fail_write(_path: Path, _data: dict[str, object]) -> None:
                deadline = time.monotonic() + self.CHILD_START_WAIT_S
                while not pid_path.exists() and time.monotonic() < deadline:
                    time.sleep(self.CHILD_START_POLL_S)
                self.assertTrue(pid_path.exists(), "child did not start")
                raise OSError("forced record failure")

            try:
                with (
                    mock.patch.object(
                        lock.subprocess, "Popen", side_effect=capture_child
                    ),
                    mock.patch.object(lock, "write_json", side_effect=fail_write),
                ):
                    with self.assertRaisesRegex(OSError, "forced record failure"):
                        lock.start_run(
                            resource, owner, [sys.executable, "-c", child_code], 0
                        )
                child_pid = int(pid_path.read_text())
                with self.assertRaises(ProcessLookupError):
                    os.kill(child_pid, 0)
                self.assertFalse(marker.exists(), "unrecorded command executed")
            finally:
                if pid_path.exists():
                    child_pid = int(pid_path.read_text())
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(child_pid, signal.SIGKILL)

    def test_record_failure_closes_the_gate_before_waiting(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            owner = lock.Owner(os.getpid(), "test", "test")
            marker = Path(directory) / "executed"
            children = []
            original = lock.subprocess.Popen

            def capture(*args, **kwargs):
                proc = original(*args, **kwargs)
                children.append(proc)
                wait = proc.wait
                proc.wait = lambda timeout=None: wait(
                    timeout=1 if timeout is None else timeout
                )
                return proc

            try:
                with (
                    mock.patch.object(lock.subprocess, "Popen", side_effect=capture),
                    mock.patch.object(
                        lock, "write_json", side_effect=OSError("record failed")
                    ),
                    mock.patch.object(lock, "terminate_group", return_value=False),
                ):
                    with self.assertRaisesRegex(OSError, "record failed"):
                        lock.start_run(
                            res, owner,
                            [sys.executable, "-c",
                             f"import pathlib; pathlib.Path({str(marker)!r}).touch()"],
                            0,
                        )
                self.assertFalse(marker.exists())
            finally:
                for proc in children:
                    proc.wait(timeout=3)


def load_lock_module() -> ModuleType:
    """Load the script as a module so its helpers can be tested directly."""
    name = "agent_lock_under_test"
    path = Path(__file__).with_name("agent-lock")
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    loader.exec_module(module)
    if module.state_dir() == (Path.home() / ".local/state/agent-locks").resolve():
        raise RuntimeError("agent-lock tests refuse the live home state directory")
    return module


load_lock_module()


class AgentLockConfigTest(unittest.TestCase):
    """Check limit parsing and slot paths without touching the live state."""

    def test_missing_limit_defaults_to_one(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(lock.read_limit(Path(directory), "res"), 1)

    def test_valid_limit_is_read(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "res.limit").write_text(" 3 \n")
            self.assertEqual(lock.read_limit(Path(directory), "res"), 3)

    def test_invalid_limits_are_rejected(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        for text in ("0", "two", "-1", "١", str(lock.MAX_SLOTS + 1)):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                (Path(directory) / "res.limit").write_text(text)
                with self.assertRaises(lock.ConfigError):
                    lock.read_limit(Path(directory), "res")

    def test_status_shows_a_live_stray_slot(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / "res.0.lock"
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                holder = lock.Holder(
                    pid=os.getpid(),
                    started=lock.start_time_live(os.getpid()) or "",
                    mode=lock.LEASE,
                    owner_key="key",
                    owner_pid=os.getpid(),
                    owner_label="test owner",
                    purpose="test",
                    since=time.time(),
                )
                lock.write_json(state / "res.0.json", lock.asdict(holder))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    lock.cmd_status(state, "res")
                self.assertIn("res[0]: held by test owner", output.getvalue())
            finally:
                os.close(fd)

    def test_group_is_ours_when_start_was_not_recorded(
        self: AgentLockConfigTest,
    ) -> None:
        lock = load_lock_module()
        pid = os.getpid()
        run = lock.RunRecord(
            runner_pid=pid,
            runner_started="",
            owner_key="key",
            owner_label="test",
            command="cmd",
            cmd_pid=pid,
            cmd_started="",
            deadline=None,
        )
        with mock.patch.object(
            lock, "ps_rows", return_value=[(pid, pid, "started", "cmd")]
        ):
            self.assertTrue(lock.is_our_group(run))

    def test_slots_have_independent_paths(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 2)
            first, second = group.slots
            self.assertEqual(first.lock.name, "res.0.lock")
            self.assertEqual(second.record.name, "res.1.json")
            self.assertNotEqual(first.runs_lock, second.runs_lock)
            self.assertEqual(group.slots[0].path("json"), group.slots[0].record)

    def test_mutex_keeps_legacy_paths(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            slot = group.slots[0]
            self.assertEqual(slot.lock.name, "res.lock")
            self.assertEqual(slot.runs.name, "res.runs")
            self.assertEqual(group.label(slot), "res")

    def test_stray_slot_files_are_detected(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.0.lock").write_text("")
            (state / "res.2.lock").write_text("")
            (state / "res.runs.lock").write_text("")
            mutex = lock.ResourceGroup("res", state, 1)
            self.assertEqual(lock.stray_slots(mutex), [0, 2])
            sema = lock.ResourceGroup("res", state, 2)
            self.assertEqual(lock.stray_slots(sema), [2])

    def test_non_head_cannot_take_a_free_slot(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            group.queue.mkdir()
            started = lock.start_time(os.getpid()) or ""
            head = lock.Waiter(1, 0, os.getpid(), started, "head")
            other = lock.Waiter(2, 0, os.getpid(), started, "other")
            for waiter in (head, other):
                lock.write_json(lock.waiter_path(group, waiter), lock.asdict(waiter))
            self.assertIsNone(lock.take_head_slot(group, other))
            self.assertFalse(lock.is_locked(group.slots[0]))
            taken = lock.take_head_slot(group, head)
            self.assertIsNotNone(taken)
            if taken is not None:
                os.close(taken[1])

    def test_waiters_sort_by_priority_then_arrival(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            group.queue.mkdir()
            started = lock.start_time(os.getpid()) or ""
            waiters = [
                lock.Waiter(1, 0, os.getpid(), started, "low"),
                lock.Waiter(2, 10, os.getpid(), started, "high"),
                lock.Waiter(3, 0, os.getpid(), started, "late"),
            ]
            for waiter in waiters:
                lock.write_json(lock.waiter_path(group, waiter), lock.asdict(waiter))
            ordered = lock.live_waiters(group)
            self.assertEqual([w.owner_label for w in ordered], ["high", "low", "late"])

    def test_dead_waiters_are_pruned(self: AgentLockConfigTest) -> None:
        lock = load_lock_module()
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            group.queue.mkdir()
            path = group.queue / "stale.json"
            lock.write_json(
                path,
                lock.asdict(lock.Waiter(1, 0, child.pid, "long gone", "dead")),
            )
            self.assertEqual(lock.live_waiters(group), [])
            self.assertFalse(path.exists())


class AgentLockRecoveryTest(unittest.TestCase):
    """Check cleanup and error paths that keep the resource safe."""

    def test_live_group_member_reports_only_runnable_groups(self) -> None:
        lock = load_lock_module()
        self.assertTrue(lock.live_group_member(os.getpgrp()))
        self.assertFalse(lock.live_group_member(1 << 30))

    def _run_record(
        self: AgentLockRecoveryTest, lock: ModuleType, res: Any, started: str
    ) -> Path:
        owner = lock.Owner(os.getpid(), "started", "test")
        run = lock.RunRecord(
            runner_pid=os.getpid(),
            runner_started=started,
            owner_key=owner.key,
            owner_label="test",
            command="cmd",
            cmd_pid=os.getpid(),
            cmd_started=started,
            deadline=time.time() + 60,
        )
        path = res.runs / f"{os.getpid()}.json"
        lock.write_json(path, lock.asdict(run))
        return path

    def test_reap_keeps_record_while_command_is_still_alive(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            path = self._run_record(lock, res, "")
            with mock.patch.object(lock, "is_our_group", return_value=True):
                with mock.patch.object(lock, "terminate_group", return_value=False):
                    lock.reap_orphans(res)
            self.assertTrue(path.exists(), "an alive command needs a kept record")
            with mock.patch.object(lock, "is_our_group", return_value=True):
                with mock.patch.object(lock, "terminate_group", return_value=True):
                    lock.reap_orphans(res)
            self.assertFalse(path.exists())

    def test_reap_dead_runners_leaves_live_runs_alone(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            started = lock.start_time(os.getpid()) or ""
            live = self._run_record(lock, res, started)
            with mock.patch.object(lock, "is_our_group", return_value=True):
                with mock.patch.object(lock, "terminate_group") as terminate:
                    lock.reap_dead_runners(res)
            terminate.assert_not_called()
            self.assertTrue(live.exists())
            live.unlink()
            dead = self._run_record(lock, res, "")
            with mock.patch.object(lock, "is_our_group", return_value=True):
                with mock.patch.object(lock, "terminate_group") as terminate:
                    lock.reap_dead_runners(res)
            terminate.assert_called_once()
            self.assertFalse(dead.exists())

    def test_failed_cleanup_blocks_claim_even_without_a_runner_lock(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            path = self._run_record(lock, res, "")
            with (
                mock.patch.object(lock, "is_our_group", return_value=True),
                mock.patch.object(lock, "terminate_group", return_value=False),
                mock.patch.object(lock, "CLAIM_TIMEOUT_S", 0),
            ):
                with self.assertRaises(lock.BusyError):
                    lock.claim(res)
            self.assertTrue(path.exists())

    def test_dead_runner_cleanup_failure_keeps_record(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            path = self._run_record(lock, res, "")
            with (
                mock.patch.object(lock, "is_our_group", return_value=True),
                mock.patch.object(lock, "terminate_group", return_value=False),
            ):
                lock.reap_dead_runners(res)
            self.assertTrue(path.exists())

    def test_failed_cleanup_in_another_slot_blocks_group_admission(self) -> None:
        for index in (None, 4):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as directory:
                lock = load_lock_module()
                state = Path(directory)
                (state / "res.limit").write_text("2")
                group = lock.load_group(state, "res")
                orphan = lock.Resource("res", state, index)
                orphan.lock.touch()
                orphan.runs.mkdir()
                path = self._run_record(lock, orphan, "")
                owner = lock.Owner(
                    os.getpid(), lock.start_time_live(os.getpid()), "test"
                )
                waiter, ticket = lock.register_waiter(group, owner, 0)
                taken = None
                try:
                    with (
                        mock.patch.object(lock, "is_our_group", return_value=True),
                        mock.patch.object(
                            lock, "terminate_group", return_value=False
                        ),
                    ):
                        taken = lock.take_head_slot(group, waiter)
                    self.assertIsNone(taken)
                    self.assertTrue(path.exists())
                finally:
                    if taken is not None:
                        os.close(taken[1])

    def test_unrecorded_old_lease_runner_blocks_group_admission(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("2")
            group = lock.load_group(state, "res")
            owner = lock.Owner(
                os.getpid(), lock.start_time_live(os.getpid()), "test"
            )
            waiter, ticket = lock.register_waiter(group, owner, 0)
            barrier = os.open(
                lock.Resource("res", state).runs_lock,
                os.O_RDWR | os.O_CREAT, 0o644,
            )
            taken = None
            try:
                fcntl.flock(barrier, fcntl.LOCK_SH)
                taken = lock.take_head_slot(group, waiter)
                self.assertIsNone(taken)
                os.close(barrier)
                barrier = None
                taken = lock.take_head_slot(group, waiter)
                self.assertIsNotNone(taken)
            finally:
                if barrier is not None:
                    os.close(barrier)
                if taken is not None:
                    os.close(taken[1])

    def test_failed_cleanup_prevents_a_new_lease_command(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            owner = lock.Owner(os.getpid(), "test", "test")
            args = argparse.Namespace(command=["true"], timeout=0)
            with (
                mock.patch.object(lock, "lease_of", return_value=object()),
                mock.patch.object(lock, "reap_dead_runners", return_value=False),
                mock.patch.object(lock, "run_command") as run,
            ):
                with self.assertRaises(lock.BusyError):
                    lock.run_under_lease(res, owner, args)
                run.assert_not_called()

    def test_reaping_rechecks_runner_identity_before_sigkill(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            self._run_record(lock, res, "old")
            with (
                mock.patch.object(lock, "process_info", return_value=("old", "S")),
                mock.patch.object(lock, "start_time_live", return_value="new"),
                mock.patch.object(lock, "is_our_group", return_value=False),
                mock.patch.object(lock.os, "kill") as kill,
            ):
                lock.reap_orphans(res)
                kill.assert_not_called()

    def test_reaping_rechecks_group_identity_before_escalation(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            run = lock.RunRecord(
                123, "old", "owner", "old owner", "old command", 456,
                "Mon Nov 23 12:00:00 2026", None,
            )
            lock.write_json(res.runs / "123.json", lock.asdict(run))
            old_rows = [(456, 456, run.cmd_started, "old")]
            new_rows = [(456, 456, "Mon Nov 23 12:01:00 2026", "new")]
            with (
                mock.patch.object(
                    lock, "ps_rows", side_effect=[old_rows, old_rows, new_rows]
                ),
                mock.patch.object(lock.os, "killpg") as killpg,
                mock.patch.object(lock, "is_same_process_live", return_value=False),
                mock.patch.object(
                    lock.time, "monotonic", side_effect=[0, 10, 10, 20]
                ),
            ):
                lock.reap_orphans(res)
                self.assertNotIn(mock.call(456, signal.SIGKILL), killpg.call_args_list)

    def test_runner_never_probes_or_signals_a_reused_group(self) -> None:
        for mode in ("probe", "deadline", "forward", "cleanup"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                lock = load_lock_module()
                res = lock.Resource("res", Path(directory))
                res.runs.mkdir()
                run = lock.RunRecord(
                    123, "runner", "owner", "test", "command", 456,
                    "Mon Nov 23 12:00:00 2026", time.time() - 1,
                )
                path = res.runs / "123.json"
                lock.write_json(path, lock.asdict(run))
                proc = mock.Mock(pid=456)
                reused = mode != "deadline"
                handlers = {}
                foreign_signals = []

                def rows(*args, **kwargs):
                    started = (
                        "Mon Nov 23 12:01:00 2026" if reused else run.cmd_started
                    )
                    return [(456, 456, started, "command")]

                def send(pgid, signum):
                    if reused:
                        foreign_signals.append(signum)

                def sleep(seconds):
                    nonlocal reused
                    reused = True

                def wait(timeout=None):
                    proc.returncode = 0
                    if mode == "forward":
                        handlers[signal.SIGTERM](signal.SIGTERM, None)
                    if mode in ("forward", "cleanup"):
                        raise RuntimeError("injected stop")
                    return 0

                proc.wait.side_effect = wait
                with (
                    mock.patch.object(lock, "start_run", return_value=(proc, path)),
                    mock.patch.object(lock, "ps_rows", side_effect=rows),
                    mock.patch.object(lock.os, "killpg", side_effect=send),
                    mock.patch.object(
                        lock.signal, "signal",
                        side_effect=lambda signum, handler: handlers.update(
                            {signum: handler}
                        ),
                    ),
                    mock.patch.object(lock.time, "sleep", side_effect=sleep),
                    mock.patch.object(lock, "KILL_GRACE_S", 0),
                    mock.patch.object(lock, "live_group_member",
                                      return_value=True),
                ):
                    if mode in ("forward", "cleanup"):
                        with self.assertRaisesRegex(RuntimeError, "injected stop"):
                            lock.run_command(
                                res, lock.Owner(123, "runner", "test"), ["true"], 1,
                                False,
                            )
                    else:
                        code = lock.run_command(
                            res, lock.Owner(123, "runner", "test"), ["true"], 1,
                            False,
                        )
                        self.assertEqual(code, 0 if mode == "probe" else 124)
                self.assertEqual(foreign_signals, [])

    def test_reused_waiter_pid_does_not_block_the_queue(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            group.queue.mkdir()
            stale = lock.Waiter(1, 10, 123, "old", "stale")
            current = lock.Waiter(2, 0, os.getpid(), "current", "current")
            for waiter in (stale, current):
                lock.write_json(lock.waiter_path(group, waiter), lock.asdict(waiter))
            with (
                mock.patch.object(
                    lock, "process_info",
                    side_effect=lambda pid: ("old" if pid == 123 else "current", "S"),
                ),
                mock.patch.object(
                    lock, "process_info_live",
                    side_effect=lambda pid: ("new" if pid == 123 else "current", "S"),
                ),
                mock.patch.object(
                    lock, "start_time_live",
                    side_effect=lambda pid: "new" if pid == 123 else "current",
                ),
            ):
                taken = lock.take_head_slot(group, current)
            try:
                self.assertIsNotNone(taken)
                self.assertFalse(lock.waiter_path(group, stale).exists())
            finally:
                if taken is not None:
                    os.close(taken[1])

    def test_cached_zombie_does_not_prune_a_reused_live_waiter(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            group.queue.mkdir()
            waiter = lock.Waiter(1, 0, os.getpid(), "current", "current")
            path = lock.waiter_path(group, waiter)
            lock.write_json(path, lock.asdict(waiter))
            with (
                mock.patch.object(lock, "process_info", return_value=("old", "Z")),
                mock.patch.object(
                    lock, "process_info_live", return_value=("current", "S")
                ),
            ):
                self.assertEqual(lock.live_waiters(group), [waiter])
            self.assertTrue(path.exists())

    def test_acquire_slot_notices_a_lease_created_while_waiting(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            group = lock.ResourceGroup("res", state, 1)
            owner = lock.Owner(os.getpid(), "started", "test")
            waiter = lock.Waiter(1, 0, os.getpid(), "started", "test")
            with mock.patch.object(
                lock, "register_waiter", return_value=(waiter, state / "waiter.json")
            ):
                with mock.patch.object(
                    lock, "find_lease", side_effect=[None, group.slots[0]]
                ):
                    with mock.patch.object(lock, "take_head_slot", return_value=None):
                        result = lock.acquire_slot(group, owner, 5, 0)
            self.assertIsNone(result)

    def test_zombie_waiter_is_pruned(self: AgentLockRecoveryTest) -> None:
        lock = load_lock_module()
        child = subprocess.Popen(
            [sys.executable, "-c", "pass"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:

            def is_zombie() -> bool:
                result = subprocess.run(
                    ["ps", "-o", "stat=", "-p", str(child.pid)],
                    capture_output=True,
                    text=True,
                )
                return result.stdout.strip().startswith("Z")

            deadline = time.monotonic() + 5
            while not is_zombie() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(is_zombie(), "the child should become a zombie")
            lock._process_info_bucket.cache_clear()
            with tempfile.TemporaryDirectory() as directory:
                group = lock.ResourceGroup("res", Path(directory), 1)
                group.queue.mkdir()
                waiter = lock.Waiter(
                    1, 0, child.pid, lock.start_time_live(child.pid) or "", "zombie"
                )
                lock.write_json(lock.waiter_path(group, waiter), lock.asdict(waiter))
                self.assertFalse(lock.process_alive(child.pid))
                self.assertEqual(lock.live_waiters(group), [])
        finally:
            child.wait()

    def test_parse_start_from_c_locale_string(self: AgentLockRecoveryTest) -> None:
        lock = load_lock_module()
        self.assertGreater(lock.parse_start("Fri Nov 20 21:50:18 2026"), 0)

    def test_state_dir_is_absolute(self: AgentLockRecoveryTest) -> None:
        lock = load_lock_module()
        with mock.patch.dict(os.environ, {lock.STATE_DIR_ENV: "relative/path"}):
            self.assertTrue(lock.state_dir().is_absolute())

    def test_acquire_publishes_no_lease_during_claim(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            owner = lock.Owner(os.getpid(), "started", "test")
            res = group.slots[0]
            fd = os.open(res.lock, os.O_RDWR | os.O_CREAT, 0o644)
            args = argparse.Namespace(purpose="test", idle=0, wait=1, priority=0)

            def during_claim(_res: Any) -> None:
                self.assertFalse(res.record.exists())

            with mock.patch.object(lock, "acquire_slot", return_value=(res, fd)):
                with mock.patch.object(lock, "claim", side_effect=during_claim):
                    with mock.patch.object(lock, "start_holder", return_value=True):
                        self.assertEqual(
                            lock.acquire_under_owner_lock(group, owner, args), 0
                        )

    def test_owner_lock_is_keyed_by_owner_and_resource(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        first = lock.Owner(11, "started", "first")
        second = lock.Owner(22, "started", "second")
        self.assertNotEqual(
            lock.owner_lock(Path("/tmp"), "res", first),
            lock.owner_lock(Path("/tmp"), "res", second),
        )
        self.assertNotEqual(
            lock.owner_lock(Path("/tmp"), "res", first),
            lock.owner_lock(Path("/tmp"), "other", first),
        )

    def test_session_variable_matches_the_detected_agent(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        values = {
            "CLAUDE_CODE_SESSION_ID": "claude-session",
            "OPENCODE_SESSION_ID": "opencode-session",
        }
        with mock.patch.dict(os.environ, values):
            self.assertEqual(lock.env_session("claude"), "claude-session")
            self.assertEqual(lock.env_session("opencode"), "opencode-session")

    def test_unmapped_agent_has_no_session(self: AgentLockRecoveryTest) -> None:
        lock = load_lock_module()
        values = {
            "CLAUDE_CODE_SESSION_ID": "claude-session",
            "OPENCODE_SESSION_ID": "opencode-session",
        }
        with mock.patch.dict(os.environ, values):
            self.assertEqual(lock.env_session("codex"), "")

    def test_oversized_limit_is_a_config_error(self: AgentLockRecoveryTest) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "res.limit").write_text("9" * 5000)
            with self.assertRaises(lock.ConfigError):
                lock.read_limit(Path(directory), "res")

    def test_oversized_duration_is_an_argument_error(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with self.assertRaises(argparse.ArgumentTypeError):
            lock.duration("9" * 400)

    def test_claim_times_out_and_reports_the_blocker(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            fd = os.open(res.runs_lock, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                stderr = io.StringIO()
                with mock.patch.object(lock, "CLAIM_TIMEOUT_S", 0.2):
                    with mock.patch.object(lock, "CLAIM_NOTICE_S", 0.05):
                        with mock.patch.object(lock, "WAIT_POLL_S", 0.01):
                            with contextlib.redirect_stderr(stderr):
                                with self.assertRaises(lock.BusyError):
                                    lock.claim(res)
                self.assertIn("still waiting to claim res", stderr.getvalue())
            finally:
                os.close(fd)

    def test_extend_accumulates_under_a_slot_lock(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            started = lock.start_time(os.getpid()) or ""
            path = self._run_record(lock, res, started)
            original = lock.read_json(path)["deadline"]
            owner = lock.Owner(os.getpid(), "started", "test")
            self.assertEqual(lock.extend_slot(res, owner, 5), 1)
            self.assertEqual(lock.extend_slot(res, owner, 5), 1)
            self.assertAlmostEqual(
                lock.read_json(path)["deadline"], original + 10, delta=1
            )
            self.assertTrue(res.extend_lock.exists())

    def test_start_holder_failure_returns_false(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        owner = lock.Owner(os.getpid(), "started", "test")
        with mock.patch.object(lock.os, "pipe", return_value=(11, 12)):
            with mock.patch.object(lock.os, "fork", return_value=1):
                with mock.patch.object(
                    lock.select, "select", return_value=([], [], [])
                ):
                    with mock.patch.object(lock.os, "close"):
                        with mock.patch.object(lock.os, "kill"):
                            self.assertFalse(
                                lock.start_holder(
                                    lock.Resource("res", Path("/tmp")), 9, owner, "", 0
                                )
                            )

    def test_dead_holder_is_not_reported_as_unrecorded(
        self: AgentLockRecoveryTest,
    ) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            fd = os.open(res.lock, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                holder = lock.Holder(
                    pid=os.getpid(),
                    started="long gone",
                    mode=lock.LEASE,
                    owner_key="key",
                    owner_pid=os.getpid(),
                    owner_label="old owner",
                    purpose="",
                    since=time.time(),
                )
                lock.write_json(res.record, lock.asdict(holder))
                self.assertIn("dead holder", lock.describe_lock(res))
            finally:
                os.close(fd)


class AgentLockCompatibilityTest(unittest.TestCase):
    """Exercise records written with the pre-upgrade field layout."""

    def test_old_running_lease_and_run_records_remain_authoritative(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            res = lock.Resource("res", state)
            pid = os.getpid()
            started = lock.start_time_live(pid)
            owner = lock.Owner(pid, started, "old owner")
            fd = lock.try_lock(res.lock)
            try:
                res.record.write_text(json.dumps({
                    "pid": pid, "started": started, "mode": "lease",
                    "owner_key": owner.key, "owner_pid": pid,
                    "owner_label": "old owner", "purpose": "fixture", "since": 1,
                }))
                res.runs.mkdir()
                path = res.runs / f"{pid}.json"
                path.write_text(json.dumps({
                    "runner_pid": pid, "runner_started": started,
                    "owner_key": owner.key, "owner_label": "old owner",
                    "command": "old command", "cmd_pid": pid,
                    "cmd_started": started, "deadline": time.time() + 30,
                }))
                self.assertEqual(
                    lock.find_lease(lock.ResourceGroup("res", state, 1), owner), res
                )
                self.assertEqual(len(lock.live_runs(res, owner)), 1)
                with mock.patch.object(lock, "terminate_group") as terminate:
                    self.assertTrue(lock.reap_dead_runners(res))
                    terminate.assert_not_called()
                self.assertTrue(path.exists())
                self.assertEqual(lock.extend_slot(res, owner, 5), 1)
                self.assertEqual(len(lock.live_runs(res, owner)), 1)
            finally:
                os.close(fd)

    def test_old_waiter_fixture_keeps_priority_and_blocks_a_new_caller(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            group = lock.ResourceGroup("res", Path(directory), 1)
            group.queue.mkdir()
            pid = os.getpid()
            started = lock.start_time_live(pid)
            fixture = {
                "sequence": 1, "priority": 10, "pid": pid,
                "started": started, "owner_label": "old waiter",
            }
            (group.queue / f"{1:020d}-{pid}.json").write_text(json.dumps(fixture))
            current = lock.Waiter(2, 0, pid, started, "new waiter")
            lock.write_json(lock.waiter_path(group, current), lock.asdict(current))
            self.assertIsNone(lock.take_head_slot(group, current))
            self.assertEqual(lock.live_waiters(group)[0].owner_label, "old waiter")

    def test_reused_group_leader_is_not_signaled(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            res = lock.Resource("res", Path(directory))
            res.runs.mkdir()
            run = lock.RunRecord(
                123, "old", "owner", "old owner", "old command", 456,
                "Mon Nov 23 12:00:00 2026", None,
            )
            path = res.runs / "123.json"
            lock.write_json(path, lock.asdict(run))
            with (
                mock.patch.object(
                    lock, "ps_rows",
                    return_value=[(456, 456, "Mon Nov 23 12:01:00 2026", "new")],
                ),
                mock.patch.object(lock, "is_same_process_live", return_value=False),
                mock.patch.object(lock, "terminate_group") as terminate,
            ):
                lock.reap_orphans(res)
                terminate.assert_not_called()
            self.assertFalse(path.exists())


class AgentLockSemaphoreTest(unittest.TestCase):
    """Exercise the lock through its command line with a private state dir."""

    LOCK_PATH = Path(__file__).with_name("agent-lock")
    POLL_S = 0.05
    # Upper bound only: a loaded Mac with on-access scanning took 4-7.5 s to start a run
    START_TIMEOUT_S = 20
    QUIET_S = 1
    CHILD_SLEEP_S = 8

    def test_direct_child_exit_keeps_descendants_recorded_and_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            descendant = state / "descendant"
            release = state / "exit"
            second_marker = state / "second"
            child_code = (
                "import pathlib,time; "
                f"marker = pathlib.Path({str(descendant)!r}); marker.touch(); "
                f"release = pathlib.Path({str(release)!r})\n"
                "while not release.exists(): time.sleep(.01)\n"
            )
            code = (
                "import subprocess,sys; "
                f"subprocess.Popen([sys.executable, '-c', {child_code!r}])"
            )
            first = self._start_code(state, "res", code)
            second = None
            try:
                self.assertTrue(
                    self._wait_for(descendant.exists, self.START_TIMEOUT_S)
                )
                record = state / "res.runs" / f"{first.pid}.json"
                lock = load_lock_module()
                run = lock.run_records(lock.Resource("res", state))[0][1]
                self.assertTrue(
                    self._wait_for(
                        lambda: not lock.start_time_live(run.cmd_pid),
                        self.START_TIMEOUT_S,
                    ),
                    "the direct child must exit before checking exclusion",
                )
                self.assertIsNone(first.poll())
                self.assertTrue(record.exists())
                second = self._start(state, "res", second_marker, sleep_s=.1)
                self.assertFalse(
                    self._wait_for(second_marker.exists, self.QUIET_S)
                )
                release.touch()
                self.assertEqual(first.wait(timeout=self.START_TIMEOUT_S), 0)
                self.assertTrue(
                    self._wait_for(second_marker.exists, self.START_TIMEOUT_S)
                )
                self.assertFalse(record.exists())
            finally:
                release.touch()
                self._stop([p for p in (first, second) if p is not None])

    def test_limit_increase_counts_the_legacy_mutex_holder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            first_marker = state / "first"
            second_marker = state / "second"
            first = self._start(state, "res", first_marker)
            second = None
            try:
                self.assertTrue(
                    self._wait_for(first_marker.exists, self.START_TIMEOUT_S)
                )
                (state / "res.limit").write_text("2")
                second = self._start(state, "res", second_marker)
                self.assertTrue(
                    self._wait_for(second_marker.exists, self.START_TIMEOUT_S)
                )
                blocked = self._cli(
                    state, "run", "res", "--wait", "0s", "--",
                    sys.executable, "-c", "pass",
                )
                self.assertEqual(blocked.returncode, 75)
            finally:
                self._stop([p for p in (first, second) if p is not None])

    def test_limit_change_reaps_orphans_in_legacy_and_out_of_range_slots(self) -> None:
        for index in (None, 4):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as directory:
                lock = load_lock_module()
                state = Path(directory)
                fds = []
                first = second = None
                run = None
                first_marker = state / "first"
                second_marker = state / "second"
                first_log = state / "first.log"
                second_log = state / "second.log"
                try:
                    if index is not None:
                        (state / "res.limit").write_text("5")
                        fds = [
                            lock.try_lock(lock.Resource("res", state, i).lock)
                            for i in range(index)
                        ]
                    first = self._start_code(
                        state, "res", self._child_code(first_marker, 30), output=first_log,
                    )
                    self._require_marker(first_marker, first, first_log)
                    orphan = lock.Resource("res", state, index)
                    run = lock.run_records(orphan)[0][1]
                    first.kill()
                    first.wait()
                    for fd in fds:
                        os.close(fd)
                    fds.clear()
                    self.assertTrue(lock.signal_recorded_group(run, 0))
                    (state / "res.limit").write_text(
                        "2" if index is None else "1"
                    )
                    code = (
                        "import pathlib, sys; "
                        f"sys.path.insert(0, {str(self.LOCK_PATH.parent)!r}); "
                        "import agent_lock_test; "
                        "lock = agent_lock_test.load_lock_module(); "
                        f"run = lock.RunRecord(**{lock.asdict(run)!r}); "
                        f"pathlib.Path({str(second_marker)!r}).write_text("
                        "'overlap' if lock.signal_recorded_group(run, 0) else 'safe')"
                    )
                    second = self._start_code(state, "res", code, output=second_log)
                    self._require_marker(second_marker, second, second_log)
                    self.assertEqual(second_marker.read_text(), "safe")
                    self.assertEqual(lock.run_records(orphan), [])
                finally:
                    self._stop([p for p in (first, second) if p is not None])
                    if run is not None:
                        lock.terminate_group(run.cmd_pid, run)
                    for fd in fds:
                        os.close(fd)

    def test_marker_failure_reports_child_exit_and_stderr(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            output = state / "child.log"
            child = self._start_code(
                state, "res", "raise SystemExit('fixture diagnostic')", output=output,
            )
            try:
                with self.assertRaisesRegex(AssertionError, r"(?s)exit=1.*fixture diagnostic"):
                    self._require_marker(state / "missing", child, output)
            finally:
                self._stop([child])

    def test_limit_increase_preserves_the_legacy_mutex_lease(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.assertEqual(self._cli(state, "acquire", "res").returncode, 0)
            res = lock.Resource("res", state)
            original = lock.read_holder(res)
            try:
                (state / "res.limit").write_text("2")
                group = lock.load_group(state, "res")
                owner = lock.Owner(
                    original.owner_pid,
                    original.owner_key.split("@", 1)[1],
                    original.owner_label,
                )
                self.assertEqual(lock.find_lease(group, owner), res)
                result = self._cli(
                    state, "run", "res", "--wait", "0s", "--",
                    sys.executable, "-c", "pass",
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(lock.read_holder(res), original)
                self.assertEqual(self._cli(state, "release", "res").returncode, 0)
                self.assertFalse(lock.is_locked(res))
            finally:
                lock.stop_holder(original)

    def test_queued_caller_rereads_a_lowered_limit(self) -> None:
        lock = load_lock_module()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("3")
            fds = [lock.try_lock(lock.Resource("res", state, i).lock)
                   for i in range(3)]
            runner = None
            marker = state / "entered"
            try:
                runner = self._start(state, "res", marker, sleep_s=.1)
                self.assertTrue(self._wait_for(
                    lambda: bool(list((state / "res.queue").glob("*.json"))),
                    self.START_TIMEOUT_S,
                ))
                (state / "res.limit").write_text("2")
                os.close(fds.pop())
                self.assertFalse(self._wait_for(marker.exists, self.QUIET_S))
                os.close(fds.pop())
                self.assertTrue(self._wait_for(marker.exists, self.START_TIMEOUT_S))
            finally:
                if runner is not None:
                    self._stop([runner])
                for fd in fds:
                    os.close(fd)

    def test_runner_death_before_publication_never_executes_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            child = state / "child"
            marker = state / "executed"
            code = (
                "import agent_lock_test, os, pathlib, time; "
                "lock = agent_lock_test.load_lock_module(); "
                f"state = pathlib.Path({str(state)!r}); "
                "\n"
                "def blocked(path, data):\n"
                "    (state / 'child').write_text(str(data['cmd_pid']))\n"
                "    time.sleep(30)\n"
                "lock.write_json = blocked\n"
                "lock.start_run(lock.Resource('res', state), "
                "lock.Owner(os.getpid(), 'test', 'test'), "
                f"[{sys.executable!r}, '-c', "
                f"\"import pathlib; pathlib.Path({str(marker)!r}).touch()\"], 0)\n"
            )
            runner = subprocess.Popen(
                [sys.executable, "-c", code], cwd=self.LOCK_PATH.parent
            )
            child_pid = None
            try:
                self.assertTrue(
                    self._wait_for(child.exists, self.START_TIMEOUT_S)
                )
                child_pid = int(child.read_text())
                runner.kill()
                runner.wait()
                lock = load_lock_module()

                def child_gone():
                    rows = subprocess.run(
                        ["ps", "-p", str(child_pid), "-o", "stat="],
                        capture_output=True, text=True,
                    ).stdout.strip()
                    return not rows or rows.startswith("Z")

                self.assertTrue(
                    self._wait_for(child_gone, self.START_TIMEOUT_S)
                )
                self.assertFalse(marker.exists())
                self.assertEqual(lock.run_records(lock.Resource("res", state)), [])
            finally:
                self._stop([runner])
                if child_pid is not None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(child_pid, signal.SIGKILL)

    def _wait_for(self: AgentLockSemaphoreTest, predicate, timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(self.POLL_S)
        return predicate()

    def _child_code(self: AgentLockSemaphoreTest, marker: Path, sleep_s: float) -> str:
        return (
            "import pathlib, time; "
            f"pathlib.Path({str(marker)!r}).write_text('x'); "
            f"time.sleep({sleep_s})"
        )

    def _require_marker(
        self, marker: Path, child: subprocess.Popen[bytes], output: Path,
    ) -> None:
        self._wait_for(
            lambda: marker.exists() or child.poll() is not None, self.START_TIMEOUT_S,
        )
        if not marker.exists():
            diagnostic = output.read_text(errors="replace")
            self.fail(f"{marker.name} absent, exit={child.poll()}, output={diagnostic}")

    def _start_code(
        self: AgentLockSemaphoreTest,
        state: Path,
        name: str,
        code: str,
        priority: int | None = None,
        *,
        output: Path | None = None,
    ) -> subprocess.Popen[bytes]:
        command = [
            sys.executable,
            str(self.LOCK_PATH),
            "run",
            name,
            "--wait",
            "10s",
            "--timeout",
            "30s",
        ]
        if priority is not None:
            command += ["--priority", str(priority)]
        command += ["--", sys.executable, "-c", code]
        env = {**os.environ, "AGENT_LOCK_DIR": str(state)}
        log = output.open("wb") if output else contextlib.nullcontext(subprocess.DEVNULL)
        with log as stream:
            return subprocess.Popen(
                command, env=env, stdout=stream, stderr=subprocess.STDOUT,
            )

    def _start(
        self: AgentLockSemaphoreTest,
        state: Path,
        name: str,
        marker: Path,
        priority: int | None = None,
        sleep_s: float | None = None,
    ) -> subprocess.Popen[bytes]:
        hold_s = self.CHILD_SLEEP_S if sleep_s is None else sleep_s
        return self._start_code(
            state, name, self._child_code(marker, hold_s), priority
        )

    def _cli(
        self: AgentLockSemaphoreTest, state: Path, *arguments: str
    ) -> subprocess.CompletedProcess[bytes]:
        env = {**os.environ, "AGENT_LOCK_DIR": str(state)}
        return subprocess.run(
            [sys.executable, str(self.LOCK_PATH), *arguments],
            env=env,
            capture_output=True,
            timeout=15,
        )

    def _stop(
        self: AgentLockSemaphoreTest, procs: list[subprocess.Popen[bytes]]
    ) -> None:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def test_limit_allows_two_holders_and_blocks_the_third(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "sema.limit").write_text("2\n")
            markers = [state / "first", state / "second", state / "third"]
            procs = [self._start(state, "sema", marker) for marker in markers]
            try:
                self.assertTrue(
                    self._wait_for(
                        lambda: sum(m.exists() for m in markers) == 2,
                        self.START_TIMEOUT_S,
                    ),
                    "exactly two holders should run at once",
                )
                time.sleep(self.QUIET_S)
                self.assertEqual(
                    sum(m.exists() for m in markers), 2, "no third holder may run"
                )
                winners = [
                    proc
                    for proc, marker in zip(procs, markers)
                    if marker.exists()
                ]
                waiter = next(
                    proc for proc, marker in zip(procs, markers) if not marker.exists()
                )
                self._stop(winners)
                self.assertTrue(
                    self._wait_for(
                        lambda: all(m.exists() for m in markers), self.START_TIMEOUT_S
                    ),
                    "the waiting holder should take a freed slot",
                )
            finally:
                self._stop(procs)

    def test_priority_waits_before_a_lower_priority_waiter(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            low_marker = state / "low"
            medium_marker = state / "medium"
            high_marker = state / "high"
            low = self._start(state, "prio", low_marker)
            medium = None
            high = None
            try:
                self.assertTrue(
                    self._wait_for(lambda: low_marker.exists(), self.START_TIMEOUT_S),
                    "the first holder should run before the waiters start",
                )
                medium = self._start(
                    state, "prio", medium_marker, priority=0, sleep_s=1
                )
                high = self._start(
                    state, "prio", high_marker, priority=10, sleep_s=1
                )
                time.sleep(self.QUIET_S)
                queue = state / "prio.queue"
                self.assertTrue(
                    self._wait_for(
                        lambda: len(list(queue.glob("*.json"))) == 2,
                        self.START_TIMEOUT_S,
                    ),
                    "both waiters should be registered",
                )
                self._stop([low])
                self.assertTrue(
                    self._wait_for(
                        lambda: high_marker.exists(), self.START_TIMEOUT_S
                    ),
                    "the higher priority waiter should go first",
                )
                self.assertFalse(
                    medium_marker.exists(),
                    "the lower priority waiter must wait for the slot",
                )
                self.assertTrue(
                    self._wait_for(
                        lambda: medium_marker.exists(), self.START_TIMEOUT_S
                    ),
                    "the lower priority waiter should run afterwards",
                )
            finally:
                self._stop([p for p in [low, medium, high] if p is not None])


    def test_exit_codes_for_bad_config_and_busy(self: AgentLockSemaphoreTest) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("nope")
            invalid = self._cli(
                state, "run", "res", "--wait", "0s", "--", sys.executable, "-c", "pass"
            )
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(self._cli(state, "status").returncode, 2)
            (state / "res.limit").write_text("1")
            marker = state / "held"
            holder = self._start(state, "res", marker, sleep_s=8)
            try:
                self.assertTrue(
                    self._wait_for(lambda: marker.exists(), self.START_TIMEOUT_S)
                )
                busy = self._cli(
                    state,
                    "run",
                    "res",
                    "--wait",
                    "0s",
                    "--",
                    sys.executable,
                    "-c",
                    "pass",
                )
                self.assertEqual(busy.returncode, 75)
            finally:
                self._stop([holder])

    def test_killed_waiter_does_not_block_a_later_waiter(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("1")
            holder_marker = state / "holder"
            second_marker = state / "second"
            holder = self._start(state, "res", holder_marker, sleep_s=8)
            killed = None
            try:
                self.assertTrue(
                    self._wait_for(
                        lambda: holder_marker.exists(), self.START_TIMEOUT_S
                    ),
                    "the holder should run before the waiter starts",
                )
                killed = self._start(state, "res", state / "killed", sleep_s=1)
                queue = state / "res.queue"
                self.assertTrue(
                    self._wait_for(
                        lambda: len(list(queue.glob("*.json"))) == 1,
                        self.START_TIMEOUT_S,
                    )
                )
                killed.kill()
                killed.wait()
                second = self._start(state, "res", second_marker, sleep_s=1)
                try:
                    self._stop([holder])
                    self.assertTrue(
                        self._wait_for(
                            lambda: second_marker.exists(), self.START_TIMEOUT_S
                        ),
                        "a stale waiter must not block the queue",
                    )
                finally:
                    self._stop([second])
            finally:
                self._stop([p for p in [holder, killed] if p is not None])

    def test_lease_runs_on_a_limited_resource(self: AgentLockSemaphoreTest) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("2")
            self.assertEqual(
                self._cli(state, "acquire", "res", "--purpose", "test").returncode, 0
            )
            try:
                status = self._cli(state, "status").stdout.decode()
                self.assertIn("2 slots", status)
                self.assertIn("res[", status)
                self.assertIn("held by", status)
                run = self._cli(
                    state,
                    "run",
                    "res",
                    "--wait",
                    "0s",
                    "--",
                    sys.executable,
                    "-c",
                    "pass",
                )
                self.assertEqual(run.returncode, 0)
            finally:
                self.assertEqual(self._cli(state, "release", "res").returncode, 0)


    def test_lease_run_reaps_a_command_with_a_dead_runner(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.assertEqual(self._cli(state, "acquire", "res").returncode, 0)
            pid_path = state / "child.pid"
            first_marker = state / "first"
            second_marker = state / "second"
            code = (
                "import os, pathlib, time; "
                f"pathlib.Path({str(pid_path)!r}).write_text(str(os.getpid())); "
                f"pathlib.Path({str(first_marker)!r}).write_text('x'); "
                "time.sleep(8)"
            )
            first = self._start_code(state, "res", code)
            second = None
            try:
                self.assertTrue(
                    self._wait_for(
                        lambda: first_marker.exists(), self.START_TIMEOUT_S
                    )
                )
                self.assertTrue(
                    self._wait_for(
                        lambda: (state / "res.runs" / f"{first.pid}.json").exists(),
                        self.START_TIMEOUT_S,
                    ),
                    "the run record must precede the command",
                )
                child_pid = int(pid_path.read_text())
                first.kill()
                first.wait()
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    self.fail("the child should outlive a SIGKILLed runner")
                second = self._start(state, "res", second_marker, sleep_s=1)
                self.assertTrue(
                    self._wait_for(
                        lambda: second_marker.exists(), self.START_TIMEOUT_S
                    ),
                    "a new run should start under the lease",
                )

                def child_gone() -> bool:
                    try:
                        os.kill(child_pid, 0)
                    except ProcessLookupError:
                        return True
                    return False

                self.assertTrue(
                    self._wait_for(child_gone, self.START_TIMEOUT_S),
                    "the orphaned command should be reaped",
                )
            finally:
                self._stop([p for p in [first, second] if p is not None])
                self._cli(state, "release", "res")


    def test_break_does_not_kill_processes_that_only_hold_the_fd(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("2\n")
            lock_path = state / "res.1.lock"
            marker = state / "held"
            holder_code = (
                "import fcntl, os, pathlib, time; "
                f"fd = os.open({str(lock_path)!r}, os.O_RDWR | os.O_CREAT, 0o644); "
                "fcntl.flock(fd, fcntl.LOCK_EX); "
                f"pathlib.Path({str(marker)!r}).write_text('x'); "
                "time.sleep(30)"
            )
            bystander_code = (
                "import os, pathlib, time; "
                f"fd = os.open({str(lock_path)!r}, os.O_RDWR | os.O_CREAT, 0o644); "
                f"pathlib.Path({str(state / 'bystander')!r}).write_text('x'); "
                "time.sleep(30)"
            )
            processes = [
                subprocess.Popen(
                    [sys.executable, "-c", code],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                for code in (holder_code, bystander_code)
            ]
            try:
                self.assertTrue(
                    self._wait_for(
                        lambda: marker.exists() and (state / "bystander").exists(),
                        self.START_TIMEOUT_S,
                    )
                )
                (state / "res.limit").write_text("1\n")
                blocked = self._cli(
                    state,
                    "run",
                    "res",
                    "--wait",
                    "0s",
                    "--",
                    sys.executable,
                    "-c",
                    "pass",
                )
                self.assertEqual(blocked.returncode, 2)
                self.assertEqual(
                    self._cli(state, "break", "res", "--slot", "5").returncode, 2
                )
                broken = self._cli(state, "break", "res", "--slot", "1")
                self.assertEqual(broken.returncode, 1)
                self.assertIn(b"no holder record", broken.stderr)
                for process in processes:
                    self.assertIsNone(process.poll(), "a bystander must survive break")
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                        process.wait()

    def test_priority_holds_with_two_slots(self: AgentLockSemaphoreTest) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("2\n")
            first = state / "first"
            second = state / "second"
            high = state / "high"
            low = state / "low"
            holders = [self._start(state, "res", m, sleep_s=8) for m in (first, second)]
            waiters = []
            try:
                self.assertTrue(
                    self._wait_for(
                        lambda: first.exists() and second.exists(),
                        self.START_TIMEOUT_S,
                    )
                )
                waiters.append(self._start(state, "res", low, priority=0, sleep_s=1))
                waiters.append(self._start(state, "res", high, priority=10, sleep_s=1))
                time.sleep(self.QUIET_S)
                queue = state / "res.queue"
                self.assertTrue(
                    self._wait_for(
                        lambda: len(list(queue.glob("*.json"))) == 2,
                        self.START_TIMEOUT_S,
                    )
                )
                self._stop([holders[0]])
                self.assertTrue(
                    self._wait_for(lambda: high.exists(), self.START_TIMEOUT_S)
                )
                self.assertFalse(low.exists())
            finally:
                self._stop(holders + waiters)


    def test_concurrent_acquire_by_one_owner_creates_one_lease(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("4\n")
            processes = []
            for index in range(6):
                env = {**os.environ, "AGENT_LOCK_DIR": str(state)}
                processes.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            str(self.LOCK_PATH),
                            "acquire",
                            "res",
                            "--purpose",
                            f"p{index}",
                        ],
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )
            try:
                deadline = time.monotonic() + self.START_TIMEOUT_S
                while time.monotonic() < deadline:
                    if all(proc.poll() is not None for proc in processes):
                        break
                    time.sleep(self.POLL_S)
                self.assertTrue(
                    all(proc.poll() is not None for proc in processes),
                    "all acquires should finish",
                )
                records = list(state.glob("res.[0-9].json"))
                self.assertEqual(
                    len(records), 1, "one owner must not hold several leases"
                )
            finally:
                self._stop(processes)
                self._cli(state, "release", "res")


    def test_run_waits_while_a_lease_is_being_established(
        self: AgentLockSemaphoreTest,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "res.limit").write_text("1\n")
            stale_marker = state / "stale"
            code = (
                "import pathlib, signal, time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                f"pathlib.Path({str(stale_marker)!r}).write_text('x'); "
                "time.sleep(30)"
            )
            stale = subprocess.Popen(
                [sys.executable, "-c", code],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            acquire = None
            runner = None
            try:
                self.assertTrue(
                    self._wait_for(lambda: stale_marker.exists(), self.START_TIMEOUT_S)
                )
                started = subprocess.run(
                    ["ps", "-o", "lstart=", "-p", str(stale.pid)],
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                (state / "res.runs").mkdir()
                record = {
                    "runner_pid": os.getpid(),
                    "runner_started": "",
                    "owner_key": "other",
                    "owner_label": "other",
                    "command": "stale",
                    "cmd_pid": stale.pid,
                    "cmd_started": started,
                    "deadline": None,
                }
                (state / "res.runs" / f"{os.getpid()}.json").write_text(
                    json.dumps(record)
                )
                env = {**os.environ, "AGENT_LOCK_DIR": str(state)}
                acquire = subprocess.Popen(
                    [sys.executable, str(self.LOCK_PATH), "acquire", "res"],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                time.sleep(self.QUIET_S)
                marker = state / "runner"
                runner = self._start(state, "res", marker, sleep_s=1)
                self.assertFalse(
                    marker.exists(), "a run must not start under a lease being claimed"
                )
                self.assertTrue(
                    self._wait_for(lambda: marker.exists(), self.START_TIMEOUT_S),
                    "the run should start once the lease is ready",
                )
            finally:
                self._stop([p for p in [acquire, runner] if p is not None])
                if stale.poll() is None:
                    stale.kill()
                    stale.wait()
                self._cli(state, "release", "res")


    def test_break_slot_is_rejected_for_a_mutex(self: AgentLockSemaphoreTest) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            result = self._cli(state, "break", "res", "--slot", "0")
            self.assertEqual(result.returncode, 2)
            self.assertFalse((state / "res.0.lock").exists())


class HoldLogTest(unittest.TestCase):
    """Every run leaves one hold record that the report summarizes."""

    LOCK_PATH = Path(__file__).with_name("agent-lock")

    def _cli(self, state: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.LOCK_PATH), *arguments],
            env={**os.environ, "AGENT_LOCK_DIR": state},
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_run_records_hold_and_report_summarizes_it(self) -> None:
        with tempfile.TemporaryDirectory() as state:
            self._cli(state, "run", "gate", "--purpose", "unit tests", "--",
                      sys.executable, "-c", "raise SystemExit(3)")

            holds = [
                json.loads(line)
                for line in (Path(state) / "holds.jsonl").read_text().splitlines()
            ]
            report = self._cli(state, "report", "gate").stdout

        self.assertEqual(len(holds), 1)
        hold = holds[0]
        self.assertEqual((hold["resource"], hold["label"], hold["exit"]),
                         ("gate", "unit tests", 3))
        self.assertLessEqual(hold["enqueued"], hold["acquired"])
        self.assertLessEqual(hold["acquired"], hold["released"])
        self.assertIn("gate", report)
        self.assertIn("1 runs (0 gave up waiting)", report)
        self.assertIn("'unit tests'", report)

    def test_summary_counts_a_run_that_never_started(self) -> None:
        lock = load_lock_module()
        holds = [
            {"resource": "gate", "holder": "a", "label": "x", "enqueued": 0.0,
             "acquired": None, "released": 40.0},
            {"resource": "gate", "holder": "a", "label": "long", "enqueued": 0.0,
             "acquired": 10.0, "released": 70.0},
        ]

        [row] = lock.summarize_holds(holds)

        self.assertEqual((row["runs"], row["busy"]), (2, 1))
        self.assertEqual((row["wait_s"], row["held_s"]), (50.0, 60.0))
        self.assertEqual(row["longest"], "long")


if __name__ == "__main__":
    unittest.main()
