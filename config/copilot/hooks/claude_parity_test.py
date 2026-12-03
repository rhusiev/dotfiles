"""Exercise Copilot hook behavior without touching real session state."""

from __future__ import annotations

import fcntl
import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ADAPTER = Path(__file__).with_name("claude-parity.py")
SHARED_HOOKS = Path(os.environ.get(
    "HOOK_TEST_SHARED_HOOKS", Path(__file__).resolve().parents[2] / "claude/hooks",
))
SESSION = "00000000-0000-4000-8000-000000000001"
KEY = f"copilot-{SESSION}"
# Override the password database in fixture processes, not the production hook.
FIXTURE_RUNNER = """
import os, pwd, runpy, sys
from types import SimpleNamespace
pwd.getpwuid = lambda uid: SimpleNamespace(pw_dir=os.environ["HOOK_FIXTURE_HOME"])
sys.argv = sys.argv[1:]
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class ClaudeParityTest(unittest.TestCase):
    """Test lifecycle, gates, translations, and explicit failure diagnostics."""

    def setUp(self) -> None:
        """Build a private home with the real shared hook implementations."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name).resolve()
        self.environment = {
            **os.environ, "HOME": str(self.home), "HOOK_FIXTURE_HOME": str(self.home),
        }
        config = self.home / ".config" / "claude"
        config.mkdir(parents=True)
        (config / "hooks").symlink_to(SHARED_HOOKS, target_is_directory=True)
        for filename in ("CLAUDE.md", "work.md", "ste.md"):
            (config / filename).write_text(f"Fixture {filename}\n")
        (config / "reference").mkdir()
        (config / "reference" / "code-style.md").write_text("Fixture code style\n")
        copilot = self.home / ".copilot"
        copilot.mkdir()
        (copilot / "copilot-instructions.md").write_text("Fixture Copilot instructions\n")
        self.root = self.home / ".local" / "share" / "ai-sessions"
        self.root.mkdir(parents=True)
        self.hook("sessionStart", source="startup")

    def hook(self, action: str, **fields: object) -> dict:
        """Invoke one hook and reject unexpected diagnostics."""
        event = {"sessionId": SESSION, "cwd": str(self.home), **fields}
        completed = subprocess.run(
            [sys.executable, "-c", FIXTURE_RUNNER, str(ADAPTER), action],
            input=json.dumps(event), text=True, capture_output=True,
            env=self.environment, check=True, timeout=15,
        )
        self.assertEqual(completed.stderr, "")
        return json.loads(completed.stdout)

    def bind(self) -> Path:
        """Bind a topic in this test's private session store."""
        topic = self.root / "test-topic"
        topic.mkdir()
        plan = topic / "plan.md"
        plan.write_text("# Private test plan\nDo not inject this body\n")
        bindings = self.root / ".by-session"
        bindings.mkdir(exist_ok=True)
        (bindings / KEY).write_text(topic.name)
        return plan

    def test_caps_file_mutations_and_raw_launches_are_denied(self) -> None:
        for tool, args in (
            ("edit", {"path": ".config/agent-caps.json"}),
            ("create", {"path": "~/.config/agent-caps.json"}),
            ("apply_patch", "*** Move to: .config/agent-caps.json"),
            ("bash", {"command": 'printf "{}" > "$HOME/.config/agent-caps.json"'}),
            ("bash", {"command": "/usr/local/bin/codex --quiet exec hello"}),
            ("bash", {"command": "true && command claude '-p' hello"}),
            ("bash", {"command": "opencode run hello"}),
            ("bash", {"command": "timeout --signal TERM 5s codex exec hello"}),
            ("bash", {"command": "timeout .5s codex exec hello"}),
            ("bash", {"command": "env A=1 /usr/bin/timeout 1 claude --print hello"}),
            ("bash", {"command": "gtimeout -k 2 5 opencode run hello"}),
            ("bash", {"command": "cat .config/agent-caps.json > .config/agent-caps.json"}),
            ("bash", {"command": "jq . > .config/agent-caps.json"}),
            ("bash", {"command": "tee -- .config/agent-caps.json"}),
            ("bash", {"command": 'mv "$HOME/.config/agent-caps.json" old.json'}),
            ("bash", {"command": 'mv next.json "${HOME}/.config/agent-caps.json"'}),
            ("bash", {"command": "rm -f -- ~/.config/agent-caps.json"}),
            ("bash", {"command": "chmod 0444 ~/.config/agent-caps.json"}),
            ("bash", {"command": "cp /tmp/agent-caps.json ~/.config"}),
            ("bash", {"command": "sed -Ei 's/2/3/' ~/.config/agent-caps.json"}),
        ):
            with self.subTest(tool=tool, args=args):
                result = self.hook("preToolUse", toolName=tool, toolArgs=args,
                                   agentId="nested")
                self.assertEqual(result.get("permissionDecision"), "deny")
        for command in (
            'agent-worker run oc "Example:\ncodex exec hi\nclaude -p hi"',
            "agent-worker run oc @prompt.md",
            "cat ~/.config/agent-caps.json",
            "cat -- ~/.config/agent-caps.json",
            'cat "$HOME/.config/agent-caps.json"',
            "rg copilot ~/.config/agent-caps.json",
            "ls -l ~/.config/agent-caps.json",
            "cp ~/.config/agent-caps.json backup.json",
            "wc -c < .config/agent-caps.json",
            "printf '%s\n' ~/.config/agent-caps.json > backup.txt",
            "jq '.copilot' ~/.config/agent-caps.json",
        ):
            result = self.hook("preToolUse", toolName="bash", agentId="nested",
                               toolArgs={"command": command})
            self.assertEqual(result, {})

    def set_cap(self, cap: int, **settings: int) -> None:
        (self.home / ".config/agent-caps.json").write_text(json.dumps({
            "copilot": cap, **settings,
        }))

    @property
    def ledger(self) -> Path:
        return self.home / ".local/state/pt-agent-slots.json"

    def transcript(self, *records: dict, session: str = SESSION) -> Path:
        path = self.home / ".copilot/session-state" / session / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as stream:
            for record in records:
                stream.write(json.dumps(record) + "\n")
        return path

    def pre_work(self, tool: str, call: str, **args: object) -> dict:
        return self.hook("preToolUse", toolName=f"functions.{tool}", toolCallId=call,
                         toolArgs=json.dumps(args), agentId="parent")

    def test_last_slot_is_reserved_across_hook_processes(self) -> None:
        self.set_cap(2)
        self.assertEqual(self.pre_work("task", "first", name="first"), {})
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = list(pool.map(lambda key: self.pre_work("task", key, name="same"),
                                  ("parallel-a", "parallel-b")))
        self.assertEqual(sum(call == {} for call in calls), 1)
        self.assertEqual(sum("copilot 2/2 busy" in call.get("permissionDecisionReason", "")
                             for call in calls), 1)
        ledger = Path(SHARED_HOOKS).parent / "bin/agent-slots"
        result = subprocess.run(
            [sys.executable, "-c", FIXTURE_RUNNER, str(ledger), "status"],
            env=self.environment, capture_output=True, text=True, check=True,
        )
        self.assertIn("copilot: 2/2", result.stdout)
        subprocess.run(
            [sys.executable, "-c", FIXTURE_RUNNER, str(ledger), "free", f"{KEY}:first"],
            env=self.environment, capture_output=True, text=True, check=True,
        )
        self.assertEqual(self.pre_work("task", "after-free"), {})

    def test_subagent_stop_uses_runtime_id_and_keeps_reader_retry(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", name="worker", mode="background"), {})
        transcript = self.home / "events.jsonl"
        transcript.write_text(json.dumps({
            "type": "subagent.started", "agentId": "runtime-id",
            "data": {"agentName": "bulk-reader", "toolCallId": "launch"},
        }) + "\n")
        fields = {"agentId": "runtime-id", "agentName": "bulk-reader",
                  "transcriptPath": str(transcript)}
        self.assertEqual(self.hook("subagentStop", **fields, response="No block")["decision"],
                         "block")
        self.assertEqual(self.pre_work("task", "blocked")["permissionDecision"], "deny")
        self.assertEqual(self.hook("subagentStop", **fields, response="ESCALATE: none"), {})
        self.assertEqual(self.pre_work("task", "next"), {})
        self.hook("subagentStop", **fields, response="ESCALATE: none")
        self.assertEqual(self.pre_work("task", "still-blocked")["permissionDecision"], "deny")

    def test_active_write_reuses_task_slot_and_idle_write_reserves(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", name="worker", mode="background"), {})
        transcript = self.home / ".copilot/session-state" / SESSION / "events.jsonl"
        transcript.parent.mkdir(parents=True)
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"agentName": "task", "toolCallId": "launch"}}
        transcript.write_text(json.dumps(started) + "\n")
        self.assertEqual(self.pre_work("write_agent", "follow-up", agent_id="runtime-id",
                                       message="continue"), {})
        self.hook("postToolUseFailure", toolName="write_agent", toolCallId="follow-up",
                  toolArgs={"agent_id": "runtime-id", "message": "continue"}, error="fixture")
        self.assertEqual(self.pre_work("task", "still-full")["permissionDecision"], "deny")
        self.hook("subagentStop", agentId="runtime-id", agentName="task")
        with transcript.open("a") as stream:
            stream.write(json.dumps({**started, "type": "subagent.completed"}) + "\n")
        self.assertEqual(self.pre_work("write_agent", "idle", agent_id="runtime-id",
                                       message="new work"), {})
        self.assertEqual(self.pre_work("write_agent", "parallel", agent_id="runtime-id",
                                       message="more work"), {})
        self.assertEqual(self.pre_work("task", "still-full")["permissionDecision"], "deny")
        self.hook("subagentStop", agentId="runtime-id", agentName="task")
        self.assertEqual(self.pre_work("task", "old-stop")["permissionDecision"], "deny")
        self.transcript({**started, "type": "subagent.completed"})
        self.assertEqual(self.pre_work("task", "old-completion")["permissionDecision"], "deny")
        resumed = {**started, "data": {"toolCallId": "resumed"}}
        self.transcript(resumed, {**resumed, "type": "subagent.completed"})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_stop_during_active_write_releases_even_before_success(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", mode="background"), {})
        transcript = self.home / ".copilot/session-state" / SESSION / "events.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps({
            "type": "subagent.started", "agentId": "runtime-id",
            "data": {"agentName": "task", "toolCallId": "launch"},
        }) + "\n")
        args = {"agent_id": "runtime-id", "message": "continue"}
        self.assertEqual(self.pre_work("write_agent", "write", **args), {})
        self.hook("subagentStop", agentId="runtime-id", agentName="task")
        self.assertEqual(self.pre_work("task", "next"), {})
        self.hook("postToolUse", toolName="write_agent", toolCallId="write",
                  toolArgs=args, toolResult={"resultType": "success"})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:next"})

    def test_legacy_task_stop_correlates_through_transcript_arguments(self) -> None:
        self.set_cap(1)
        args = {"name": "worker", "mode": "background", "prompt": "work"}
        self.assertEqual(self.hook("preToolUse", toolName="task", toolArgs=args,
                                   agentId="parent"), {})
        transcript = self.home / "events.jsonl"
        transcript.write_text("\n".join(map(json.dumps, (
            {"type": "tool.execution_start",
             "data": {"toolName": "task", "toolCallId": "launch", "arguments": args}},
            {"type": "subagent.started", "agentId": "runtime-id",
             "data": {"agentName": "task", "toolCallId": "launch"}},
        ))) + "\n")
        self.hook("subagentStop", agentId="runtime-id", agentName="task",
                  transcriptPath=str(transcript))
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_failures_release_only_the_matching_request(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", mode="background"), {})
        self.hook("postToolUseFailure", toolName="task", toolCallId="different",
                  toolArgs={"mode": "background"}, error="fixture")
        self.assertEqual(self.pre_work("task", "blocked")["permissionDecision"], "deny")
        self.hook("postToolUse", toolName="task", toolCallId="launch",
                  toolArgs={"mode": "background"}, toolResult={"resultType": "failure"})
        self.assertEqual(self.pre_work("task", "next"), {})
        self.hook("postToolUseFailure", toolName="task", toolCallId="next", error="fixture")
        self.assertEqual(self.pre_work("task", "final"), {})

    def test_session_messages_pass_independently_of_capacity_and_stop_order(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("send_session_message", "below", session_id="target",
                                       message="work"), {})
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.pre_work("task", "first"), {})
        args = {"session_ids": ["target", "other"], "message": "work"}
        self.assertEqual(self.pre_work("send_session_message", "send", **args), {})
        self.assertEqual(self.pre_work("create_session", "empty", name="empty"), {})
        self.assertEqual(self.pre_work("create_session", "launch", kickoff="work")
                         ["permissionDecision"], "deny")
        self.hook("agentStop", sessionId="target")
        self.hook("postToolUse", toolName="send_session_message", toolCallId="send",
                  toolArgs=args, toolResult={"resultType": "success"})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:first"})
        self.hook("postToolUseFailure", toolName="task", toolCallId="first", error="fixture")
        self.assertEqual(self.pre_work("create_session", "new", name="worker", kickoff="work"), {})
        self.hook("postToolUseFailure", toolName="create_session", toolCallId="new", error="fixture")
        self.assertEqual(self.pre_work("task", "final"), {})

    def test_reports_never_claim_a_slot_even_when_full(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        for purpose in ("progress", "handoff", "needs_input", "error"):
            for tool in ("send_session_message", "write_agent"):
                with self.subTest(purpose=purpose, tool=tool):
                    self.assertEqual(self.pre_work(
                        tool, purpose, purpose=purpose, agent_id="other", message="report",
                    ), {})
        self.assertEqual(self.pre_work("write_agent", "blank", agent_id="other", message=" "), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:first"})

    def test_failure_without_call_id_matches_latest_unmatched_digest(self) -> None:
        self.set_cap(3)
        args = {"mode": "background", "name": "same"}
        for call in ("old", "new", "accepted"):
            self.assertEqual(self.pre_work("task", call, **args), {})
        self.hook("postToolUse", toolName="task", toolCallId="accepted",
                  toolResult={"resultType": "success"})
        self.hook("postToolUseFailure", toolName="task", toolArgs=args, error="fixture")
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:old", f"{KEY}:accepted"})
        self.hook("postToolUseFailure", toolName="task", toolArgs=args, error="fixture")
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:accepted"})

    def test_admission_reconciles_task_terminal_events_without_stop_callback(self) -> None:
        self.set_cap(1)
        for index, kind in enumerate(("subagent.completed", "subagent.failed", "subagent.idle")):
            with self.subTest(kind=kind):
                call = f"launch-{index}"
                self.assertEqual(self.pre_work("task", call, mode="background"), {})
                self.transcript({"type": "subagent.started", "agentId": call,
                                 "data": {"toolCallId": call}})
                data = {} if kind == "subagent.idle" else {"toolCallId": call}
                self.transcript({"type": kind, "agentId": call, "data": data})
        self.assertEqual(self.pre_work("task", "final"), {})

    def test_kickoff_reconciles_idle_target_before_late_success(self) -> None:
        self.set_cap(1)
        target = "00000000-0000-4000-8000-000000000002"
        args = {"name": "worker", "kickoff": "work"}
        self.assertEqual(self.pre_work("create_session", "launch", **args), {})
        self.transcript({
            "type": "tool.execution_complete",
            "data": {"toolCallId": "launch", "success": True,
                     "result": {"content": f"Created session 'worker' (id: {target})"}},
        })
        self.transcript(
            {"type": "assistant.turn_start", "data": {"turnId": "one"}},
            {"type": "assistant.turn_end", "data": {"turnId": "one"}},
            session=target,
        )
        self.assertEqual(self.pre_work("task", "busy")["permissionDecision"], "deny")
        self.transcript({"type": "session.idle"}, session=target)
        self.assertEqual(self.pre_work("task", "next"), {})
        self.hook("postToolUse", toolName="create_session", toolCallId="launch",
                  toolArgs=args, toolResult={"resultType": "success", "sessionId": target})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:next"})

    def test_stale_reservation_expires_without_a_transcript(self) -> None:
        self.set_cap(1, reservation_max_age_s=20)
        self.assertEqual(self.pre_work("task", "stale"), {})
        slots = json.loads(self.ledger.read_text())
        slots[f"{KEY}:stale"]["reserved_at"] = time.time() - 21
        self.ledger.write_text(json.dumps(slots))
        self.assertEqual(self.pre_work("task", "next"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:next"})

    def test_busy_lock_denies_work_and_admits_reports(self) -> None:
        self.set_cap(1)
        self.ledger.parent.mkdir(parents=True)
        with self.ledger.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.pre_work("write_agent", "report", purpose="progress",
                                           agent_id="other", message="report"), {})
            result = self.pre_work("task", "blocked")
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("lock timed out", result["permissionDecisionReason"])
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_create_kickoff_resolves_elided_receipt_from_transcript(self) -> None:
        self.set_cap(1)
        target = "00000000-0000-4000-8000-000000000002"
        args = {"name": "worker", "kickoff": "work"}
        self.assertEqual(self.pre_work("create_session", "launch", **args), {})
        self.hook("postToolUse", toolName="create_session", toolCallId="launch",
                  toolArgs=args, toolResult={"resultType": "success",
                                             "textResultForLlm": "[copilot:elided]"})
        self.hook("agentStop", sessionId="unrelated")
        self.assertEqual(self.pre_work("task", "blocked")["permissionDecision"], "deny")
        transcript = self.home / ".copilot/session-state" / SESSION / "events.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps({
            "type": "tool.execution_complete",
            "data": {"toolCallId": "launch", "success": True,
                     "result": {"content": f"Created session 'worker' (id: {target})"}},
        }) + "\n")
        self.hook("agentStop", sessionId=target)
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_synchronous_task_post_tool_success_releases(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", mode="sync"), {})
        self.hook("postToolUse", toolName="task", toolCallId="launch",
                  toolArgs={"mode": "sync"}, toolResult={"resultType": "success"})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_missing_caps_and_other_denials_do_not_reserve(self) -> None:
        result = self.pre_work("task", "missing")
        self.assertIn("ask the user to configure agent caps", result["permissionDecisionReason"])
        self.set_cap(1)
        self.bind()
        self.hook("sessionStart")
        denied = self.hook("preToolUse", toolName="task", toolCallId="plan", toolArgs={})
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertEqual(self.pre_work("task", "nested"), {})

    def test_live_view_eof_hook_payload_acknowledges(self) -> None:
        """The observed native view payload omits one LF even at source EOF."""
        path = self.home / ".config/claude/work.md"
        path.write_text("changed source\nsecond line\n")
        arguments = {"path": str(path), "view_range": [1, 2]}
        self.hook("preToolUse", toolName="view", toolCallId="captured-view",
                  toolArgs=arguments)
        self.hook(
            "postToolUse", toolName="view", toolCallId="captured-view",
            toolArgs=arguments, toolResult={
                "resultType": "success",
                "textResultForLlm": "changed source\nsecond line",
                "skipLargeOutputProcessing": True,
            },
        )
        observed = json.loads(
            (self.root / ".instructions" / f"copilot-{KEY}.json").read_text(),
        )
        self.assertEqual(
            observed["loaded"][str(path)], hashlib.sha256(path.read_bytes()).hexdigest(),
        )

    def test_live_bash_hook_completion_footer_acknowledges(self) -> None:
        """The observed native Bash result appends a completed shell footer."""
        path = self.home / ".config/claude/work.md"
        for content in ("changed source\n", "no final newline"):
            with self.subTest(content=content):
                path.write_text(content)
                arguments = {"command": f"cat {path}", "description": "Read source"}
                self.hook("preToolUse", toolName="bash", toolCallId="captured-bash",
                          toolArgs=arguments)
                self.hook(
                    "postToolUse", toolName="bash", toolCallId="captured-bash",
                    toolArgs=arguments, toolResult={
                        "resultType": "success",
                        "textResultForLlm": content + (
                            "" if content.endswith("\n") else "\n"
                        ) + "<shellId: 7015 completed with exit code 0>",
                    },
                )
                observed = json.loads(
                    (self.root / ".instructions" / f"copilot-{KEY}.json").read_text(),
                )
                self.assertEqual(
                    observed["loaded"][str(path)],
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )

    def test_native_bash_footer_never_hides_failure_or_missing_bytes(self) -> None:
        """Only complete source text and a successful completion can acknowledge."""
        path = self.home / ".config/claude/work.md"
        path.write_text("changed source\n")
        arguments = {"command": f"cat {path}"}
        for text, flags in (
            ("changed source\n<shellId: 7 completed with exit code 1>", {}),
            ("changed sour\n<shellId: 7 completed with exit code 0>", {}),
            ("changed source\n<shellId: 7 completed with exit code 0>",
             {"truncated": True}),
        ):
            with self.subTest(text=text, flags=flags):
                self.hook("preToolUse", toolName="bash", toolCallId="rejected-bash",
                          toolArgs=arguments)
                self.hook(
                    "postToolUse", toolName="bash", toolCallId="rejected-bash",
                    toolArgs=arguments, toolResult={
                        "resultType": "success", "textResultForLlm": text, **flags,
                    },
                )
                observed = json.loads(
                    (self.root / ".instructions" / f"copilot-{KEY}.json").read_text(),
                )
                self.assertNotEqual(
                    observed["loaded"][str(path)],
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                )

    def read_code_style(self) -> None:
        """Acknowledge the topic that the task-read gate requires for source edits."""
        arguments = {"path": str(self.home / ".config/claude/reference/code-style.md")}
        self.hook("preToolUse", toolName="view", toolCallId="topic", toolArgs=arguments)
        self.hook(
            "postToolUse", toolName="view", toolCallId="topic", toolArgs=arguments,
            toolResult={"resultType": "success", "textResultForLlm": "Fixture code style"},
        )

    def escalation(self, path: Path) -> None:
        """Store a reader escalation through the real stop hook."""
        self.hook(
            "subagentStop", agentId="reader-1", agentName="careful-reader",
            response=f"ESCALATE:\n- {path}:10-20 - ordering needs judgement",
        )

    def test_unbound_start_preserves_other_bindings(self) -> None:
        """Startup must not prune another session's dangling binding."""
        bindings = self.root / ".by-session"
        bindings.mkdir()
        other = bindings / "another-agent"
        other.write_text("missing-topic")
        output = self.hook("sessionStart", source="startup")["additionalContext"]
        self.assertIn("PLAN BINDING LOST", output)
        self.assertIn(str(bindings / KEY), output)
        self.assertTrue(other.exists())

    def test_plan_gate_and_native_read(self) -> None:
        """Only a verified native view of the whole plan clears its read gate."""
        plan = self.bind()
        header = self.hook("sessionStart", source="startup")["additionalContext"]
        self.assertIn(f"ACTIVE PLAN FILE: {plan}", header)
        self.assertNotIn("Do not inject this body", header)
        denied = self.hook("preToolUse", toolName="bash", toolArgs={"command": "pwd"})
        self.assertEqual(denied["permissionDecision"], "deny")
        for first, text in ((1, "# Private test plan"), (2, "Do not inject this body")):
            arguments = {"path": str(plan), "view_range": [first, first]}
            self.assertEqual(self.hook(
                "preToolUse", toolName="view", toolCallId=f"plan-{first}",
                toolArgs=arguments,
            ), {})
            self.hook(
                "postToolUse", toolName="view", toolCallId=f"plan-{first}",
                toolArgs=arguments,
                toolResult={"resultType": "success", "textResultForLlm": text},
            )
            if first == 1:
                denied = self.hook(
                    "preToolUse", toolName="bash", toolArgs={"command": "pwd"},
                )
                self.assertIn("Unread lines: 2-2", denied["permissionDecisionReason"])
        self.assertEqual(
            self.hook("preToolUse", toolName="bash", toolArgs={"command": "pwd"}), {},
        )

    def test_oversized_plan_startup_and_recovery_tools(self) -> None:
        plan = self.bind()
        plan.write_text("x\n" * 30_000)
        header = self.hook("sessionStart", source="startup")["additionalContext"]
        self.assertIn("60,000 bytes, over the 56,000-byte limit", header)
        self.assertNotIn(f"cat {plan}", header)
        full = self.hook("preToolUse", toolName="view", toolArgs={"path": str(plan)})
        self.assertIn(f"Compact {plan} first", full["permissionDecisionReason"])
        self.assertEqual(self.hook(
            "preToolUse", toolName="view",
            toolArgs={"path": str(plan), "view_range": [1, 1]},
        ), {})
        script = self.home / ".config" / "claude" / "hooks" / "plan_gate.py"
        text = "Keep the user's current decision and the literal $(pwd)\n"
        helper = shlex.join(["python3", str(script), KEY])
        command = f"{helper} <<'END_COMPACTED_PLAN'\n{text}END_COMPACTED_PLAN"
        self.assertIn(helper, header)
        self.assertEqual(self.hook(
            "preToolUse", toolName="bash", toolArgs={"command": command},
        ), {})
        subprocess.run(["sh", "-c", command], env=self.environment, check=True)
        self.assertEqual(plan.read_text(), text)

    def test_gate_denial_limit_and_expiration(self) -> None:
        """Four refusals and the one-hour limit retain Claude's fail-open behavior."""
        self.bind()
        self.hook("sessionStart", source="startup")
        gate_path = self.root / ".gates" / f"{KEY}.json"
        for _ in range(4):
            gate = json.loads(gate_path.read_text())
            gate["batch_started_at"] = 0
            gate_path.write_text(json.dumps(gate))
            output = self.hook("preToolUse", toolName="bash")
            self.assertEqual(output["permissionDecision"], "deny")
        gate = json.loads(gate_path.read_text())
        gate["batch_started_at"] = 0
        gate_path.write_text(json.dumps(gate))
        event = {"sessionId": SESSION, "toolName": "bash"}
        completed = subprocess.run(
            [sys.executable, str(ADAPTER), "preToolUse"],
            input=json.dumps(event), text=True, capture_output=True,
            env=self.environment, check=True,
        )
        self.assertEqual(json.loads(completed.stdout), {})
        self.assertIn("gave up after 4 refused batches", completed.stderr)
        self.hook("sessionStart", source="resume")
        gate_path = self.root / ".gates" / f"{KEY}.json"
        gate = json.loads(gate_path.read_text())
        gate["armed_at"] = 0
        gate_path.write_text(json.dumps(gate))
        self.assertEqual(self.hook("preToolUse", toolName="bash"), {})

    def test_large_read_exact_threshold_and_exemptions(self) -> None:
        """350 lines pass, 351 require a reader, targeted and child reads pass."""
        path = self.home / "large.py"
        path.write_text("line\n" * 350)
        self.assertEqual(
            self.hook("preToolUse", toolName="view", toolArgs={"path": str(path)}), {},
        )
        path.write_text("line\n" * 351)
        denied = self.hook("preToolUse", toolName="view", toolArgs={"path": str(path)})
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("351-line", denied["permissionDecisionReason"])
        self.assertIn("custom-agent tool", denied["permissionDecisionReason"])
        self.assertEqual(self.hook(
            "preToolUse", toolName="view",
            toolArgs={"path": str(path), "view_range": [20, 30]},
        ), {})
        self.assertEqual(self.hook(
            "preToolUse", toolName="view", agentId="child",
            toolArgs={"path": str(path)},
        ), {})
        guide = self.home / ".local" / "share" / "ai-guides" / "sample" / "README.md"
        guide.parent.mkdir(parents=True)
        guide.write_text("line\n" * 500)
        self.assertEqual(self.hook(
            "preToolUse", toolName="view", toolArgs={"path": str(guide)},
        ), {})
        codex_instructions = self.home / ".codex" / "AGENTS.md"
        codex_instructions.parent.mkdir()
        codex_instructions.write_text("line\n" * 500)
        self.assertEqual(self.hook(
            "preToolUse", toolName="view",
            toolArgs={"path": str(codex_instructions)},
        ), {})

    def test_compaction_tail_gate_and_header(self) -> None:
        """Compaction checkpoints bounded complete records and re-arms recovery."""
        plan = self.bind()
        transcript = self.home / "events.jsonl"
        transcript.write_text(
            '{"type":"user.message","data":{"content":"fixture"}}\n' * 2000,
        )
        self.hook("preCompact", transcriptPath=str(transcript), trigger="auto")
        checkpoint = plan.parent / "pre-compact-checkpoint.json"
        self.assertLessEqual(checkpoint.stat().st_size, 8 * 1024)
        document = json.loads(checkpoint.read_text())
        self.assertEqual(document["version"], 1)
        self.assertTrue(document["entries"])
        for entry in document["entries"]:
            self.assertEqual(entry, {"role": "user", "text": "fixture"})
        output = self.hook("preToolUse", toolName="bash")
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn("AFTER COMPACTION", output["permissionDecisionReason"])
        self.hook("preToolUse", toolName="view", toolArgs={"path": str(plan)})
        output = self.hook("postToolUse", toolName="view", toolArgs={"path": str(plan)})
        self.assertNotIn("AFTER COMPACTION", output.get("additionalContext", ""))
        self.assertFalse((self.root / ".copilot-recovery" / f"{KEY}.json").exists())

    def test_compaction_recovery_without_tool_call(self) -> None:
        """Stop forces exactly one recovery turn if no tool ran."""
        self.bind()
        self.hook("preCompact")
        output = self.hook("agentStop")
        self.assertEqual(output["decision"], "block")
        self.assertIn("AFTER COMPACTION", output["reason"])
        self.assertEqual(self.hook("agentStop"), {})

    def test_escalation_announcement_and_range_coverage(self) -> None:
        """Only reads covering the entire escalated range release an edit."""
        path = self.home / "code.py"
        self.read_code_style()
        self.escalation(path)
        output = self.hook("postToolUse", toolName="bash")
        self.assertIn("READER ESCALATIONS", output["additionalContext"])
        self.hook(
            "postToolUse", toolName="view",
            toolArgs={"path": str(path), "view_range": [10, 19]},
        )
        denied = self.hook("preToolUse", toolName="edit", toolArgs={"path": str(path)})
        self.assertEqual(denied["permissionDecision"], "deny")
        self.hook(
            "postToolUse", toolName="view",
            toolArgs={"path": str(path), "view_range": [10, 20]},
        )
        self.assertEqual(self.hook(
            "preToolUse", toolName="edit", toolArgs={"path": str(path)},
        ), {})

    def test_patch_targets_and_freeform_input(self) -> None:
        """A later patch target and a move destination cannot bypass the gate."""
        target = self.home / "target.py"
        self.read_code_style()
        self.escalation(target)
        patch = (
            f"*** Begin Patch\n*** Update File: {self.home / 'other.py'}\n"
            f"@@\n-old\n+new\n*** Move to: {target}\n*** End Patch\n"
        )
        for args in ({"input": patch}, patch):
            output = self.hook("preToolUse", toolName="apply_patch", toolArgs=args)
            self.assertEqual(output["permissionDecision"], "deny")
            self.assertIn(str(target), output["permissionDecisionReason"])

    def test_missing_escalation_block_retries_once(self) -> None:
        """A reader gets one explicit correction turn, not an endless loop."""
        for expected in ("block", None):
            output = self.hook(
                "subagentStop", agentName="bulk-reader", agentId="reader-2",
                response="No escalation block",
            )
            self.assertEqual(output.get("decision"), expected)
        self.assertEqual(self.hook(
            "subagentStop", agentName="bulk-reader", agentId="reader-2",
            response="ESCALATE: none",
        ), {})

    def test_guides_and_instruction_change_detection(self) -> None:
        """Startup reports applicable guides and changes to any shared file."""
        self.bind()
        guide = self.home / ".local" / "share" / "ai-guides" / "sample" / "README.md"
        guide.parent.mkdir(parents=True)
        guide.write_text(
            f"---\ndescription: Test guide\npaths:\n  - {self.home}\n---\nGuide body\n",
        )
        header = self.hook("sessionStart", source="startup")["additionalContext"]
        self.assertIn(str(guide), header)
        self.assertNotIn("Guide body", header)
        (self.home / ".config" / "claude" / "ste.md").write_text("Changed rules\n")
        header = self.hook("sessionStart", source="resume")["additionalContext"]
        self.assertIn("CHANGED - follow the separate freshness read requirements", header)
        self.assertIn("read complete diff", header)

    def test_invalid_input_is_visible_and_does_not_deadlock(self) -> None:
        """An adapter error produces an explicit warning and no tool denial."""
        completed = subprocess.run(
            [sys.executable, str(ADAPTER), "preToolUse"],
            input='{"sessionId":"../unsafe"}', text=True, capture_output=True,
            env=self.environment, check=True,
        )
        self.assertEqual(json.loads(completed.stdout), {})
        self.assertIn("COPILOT PLAN HOOK FAILED", completed.stderr)


if __name__ == "__main__":
    unittest.main()
