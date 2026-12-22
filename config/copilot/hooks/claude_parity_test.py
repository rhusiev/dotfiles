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
from unittest import mock

ADAPTER = Path(__file__).with_name("claude-parity.py")
SHARED_HOOKS = Path(os.environ.get(
    "HOOK_TEST_SHARED_HOOKS", Path(__file__).resolve().parents[2] / "claude/hooks",
))
SESSION = "00000000-0000-4000-8000-000000000001"
KEY = f"copilot-{SESSION}"
CHILD = "00000000-0000-4000-8000-000000000002"
RUNTIME = "00000000-0000-4000-8000-000000000003"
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
        for name in ("code-style", "verification", "agent-controls", "orchestration", "delegation", "session"):
            path = config / "skills" / name / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(f"Fixture {name}\n")
        copilot = self.home / ".copilot"
        copilot.mkdir()
        (copilot / "copilot-instructions.md").write_text("Fixture Copilot instructions\n")
        self.root = self.home / ".local" / "share" / "ai-sessions"
        self.root.mkdir(parents=True)
        self.ledger.parent.mkdir(parents=True)
        self.ledger.write_text("{}")
        self.ledger.with_suffix(".bootstrapped").touch()
        self.hook("sessionStart", source="startup")
        self.read_globals()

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

    def test_ledger_mutations_and_raw_launches_are_denied(self) -> None:
        for tool, args in (
            ("edit", {"path": ".local/state/pt-agent-slots.json"}),
            ("create", {"path": "~/.local/state/pt-agent-slots.json"}),
            ("apply_patch", "*** Move to: .local/state/pt-agent-slots.json"),
            ("bash", {"command": 'printf "{}" > "$HOME/.local/state/pt-agent-slots.json"'}),
            ("bash", {"command": "/usr/local/bin/codex --quiet exec hello"}),
            ("bash", {"command": "true && command claude '-p' hello"}),
            ("bash", {"command": "opencode run hello"}),
            ("bash", {"command": "timeout --signal TERM 5s codex exec hello"}),
            ("bash", {"command": "timeout .5s codex exec hello"}),
            ("bash", {"command": "env A=1 /usr/bin/timeout 1 claude --print hello"}),
            ("bash", {"command": "gtimeout -k 2 5 opencode run hello"}),
            ("bash", {"command": "cat .local/state/pt-agent-slots.json > .local/state/pt-agent-slots.json"}),
            ("bash", {"command": "jq . > .local/state/pt-agent-slots.json"}),
            ("bash", {"command": "tee -- .local/state/pt-agent-slots.json"}),
            ("bash", {"command": 'mv "$HOME/.local/state/pt-agent-slots.json" old.json'}),
            ("bash", {"command": 'mv next.json "${HOME}/.local/state/pt-agent-slots.json"'}),
            ("bash", {"command": "rm -f -- ~/.local/state/pt-agent-slots.json"}),
            ("bash", {"command": "chmod 0444 ~/.local/state/pt-agent-slots.json"}),
            ("bash", {"command": "cp /tmp/pt-agent-slots.json ~/.local/state"}),
            ("bash", {"command": "sed -Ei 's/2/3/' ~/.local/state/pt-agent-slots.json"}),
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
            "sed -Ei 's/2/3/' ~/.config/agent-caps.json",
            'printf "{}" > "$HOME/.config/agent-caps.json"',
        ):
            result = self.hook("preToolUse", toolName="bash", agentId="nested",
                               toolArgs={"command": command})
            self.assertEqual(result, {})

    def set_cap(self, cap: int, **settings: int) -> None:
        (self.home / ".config/agent-caps.json").write_text(json.dumps({
            "copilot": cap, **settings,
        }))

    def test_copilot_native_slot_counts_headless_worker(self) -> None:
        self.set_cap(1)
        worker = self.root / ".workers" / "qwen4"
        worker.mkdir(parents=True)
        (worker / "config.json").write_text(json.dumps({"backend": "copilot"}))
        pid = worker / "turn.pid"
        pid.write_text(str(os.getpid()))
        denied = self.pre_work("task", "busy")
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("copilot 1/1 busy", denied["permissionDecisionReason"])
        pid.unlink()
        self.assertEqual(self.pre_work("task", "after-worker"), {})

    def test_native_review_tool_requires_its_supplemental_page(self) -> None:
        config = self.home / ".config/claude"
        reviews = config / "skills/reviews/SKILL.md"
        reviews.parent.mkdir()
        reviews.write_text("Fixture reviews\n")
        page = config / "reference/reviews-comments.md"
        page.parent.mkdir()
        page.write_text("Fixture comment format\n")
        self.read_skills("reviews")
        event = {"toolName": "functions.add_pr_review_comment", "toolArgs": {}}
        self.assertIn(str(page), self.hook("preToolUse", **event)["permissionDecisionReason"])
        self.view_file(page, SESSION)
        self.assertEqual(self.hook("preToolUse", **event), {})

    def test_main_agent_may_edit_installed_hooks_after_code_style_read(self) -> None:
        target = self.home / ".copilot/hooks/agent_admission.py"
        target.parent.mkdir()
        target.write_text("before\n")
        update = f"*** Update File: {target}\n@@\n-before\n+after\n"

        def patch_result(body: str, **fields: str) -> dict:
            return self.hook(
                "preToolUse", toolName="apply_patch",
                toolArgs=f"*** Begin Patch\n{body}*** End Patch\n", **fields,
            )

        self.assertIn("TASK INSTRUCTIONS UNREAD", patch_result(update)["permissionDecisionReason"])
        worker = self.home / ".config/claude/bin/agent-worker"
        edit = {"toolName": "edit", "toolArgs": {"path": str(worker)}}
        reason = self.hook("preToolUse", **edit)["permissionDecisionReason"]
        for skill in ("code-style", "verification", "agent-controls"):
            self.assertIn(f"/{skill}/SKILL.md", reason)
        self.read_skills("code-style", "verification", "agent-controls")
        self.assertEqual(patch_result(update), {})
        self.assertEqual(target.read_text(), "before\n")
        for path in (
            target.with_name("claude-parity.py"),
            self.home / ".config/claude/hooks/fixture-hook.py",
        ):
            with self.subTest(path=path):
                body = f"*** Update File: {path}\n@@\n-before\n+after\n"
                self.assertEqual(patch_result(body), {})
        self.assertEqual(
            patch_result(update + f"*** Delete File: {self.ledger}\n")[
                "permissionDecision"
            ],
            "deny",
        )
        self.assertEqual(patch_result(update, agentId="child"), {})
        self.assertEqual(self.hook("preToolUse", **edit), {})
        self.assertEqual(self.hook("preToolUse", agentId="child", **edit)["permissionDecision"], "deny")
        self.assertEqual(self.hook(
            "preToolUse", toolName="edit",
            toolArgs={"path": str(worker.with_name("agent-slots"))},
        )["permissionDecision"], "deny")
        self.assertEqual(self.hook(
            "preToolUse", toolName="bash",
            toolArgs={
                "command": f"cp change.py '{self.home / '.config/claude/bin/agent-worker'}'",
            },
        )["permissionDecision"], "deny")
        self.assertEqual(self.hook(
            "preToolUse", toolName="bash",
            toolArgs={"command": f"cp change.py '{target}'"},
        ), {})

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

    def desktop_send(self, call: str) -> Path:
        """Record a Desktop send whose receipt names a distinct runtime ID."""
        args = {"session_id": CHILD, "message": "Do the work"}
        path = self.transcript({"type": "tool.execution_start", "data": {
            "toolName": "send_session_message", "toolCallId": call, "arguments": args,
        }})
        self.assertEqual(self.pre_work("send_session_message", call, **args), {})
        self.transcript({"type": "tool.execution_complete", "data": {
            "toolCallId": call, "success": True, "result": {"content": (
                "Message accepted for priority delivery to session Child.\n"
                f"Session ID: {RUNTIME}."
            )},
        }})
        return path

    def desktop_create(self, call: str) -> None:
        args = {"kickoff": {"prompt": "Do the work"}, "notify_on_idle": "always"}
        self.transcript({"type": "tool.execution_start", "data": {
            "toolName": "create_session", "toolCallId": call, "arguments": args,
        }})
        self.assertEqual(self.pre_work("create_session", call, **args), {})
        self.transcript({"type": "tool.execution_complete", "data": {
            "toolCallId": call, "success": True, "result": {"content": (
                f'Created session "Child" (id: {RUNTIME}) in project "Folder". '
                "Its kickoff is pending; the session is available now. "
                f"Link to it with ghapp://sessions/{RUNTIME}."
            )},
        }})

    def desktop_turn(
        self, call: str, *, owner: str = SESSION, completion: bool = True, kickoff: bool = False,
        resume_source: str | None = None,
    ) -> Path:
        """Link the delivery envelope and the child's task-complete event."""
        def event(kind: str, data: dict, **fields: str) -> dict:
            return {"type": kind, "timestamp": "2026-12-04T09:50:00.001Z",
                    "data": data, **fields}

        resume = [event("user.message", {
            "source": resume_source, "messageId": "resume-input", "interactionId": "resume",
        })] if resume_source else []
        latest = "resume" if resume_source else "interaction"
        return self.transcript(
            event("session.start", {"sessionId": RUNTIME}),
            event("user.message", {
                "source": f"agent-{owner}", "messageId": "input",
                "interactionId": "interaction", "content": "Do the work",
                "hasSubmittedTask": True,
                "transformedContent": "Do the work" if kickoff else (
                    "<cross_session_message>\n"
                    f"from_session_id: {owner}\nsource_tool_call_id: {call}\n"
                    "</cross_session_message>\n\nDo the work"
                ),
            }),
            *resume,
            event("assistant.message", {
                "originatingMessageId": "input", "interactionId": latest,
                "toolRequests": [{"name": "task_complete", "toolCallId": "finish"}],
            }),
            event("tool.execution_complete", {
                "toolCallId": "finish", "interactionId": latest, "success": True,
            }, id="completed"),
            event("session.task_complete" if completion else "assistant.turn_end",
                  {"success": True}, parentId="completed"),
            session=RUNTIME,
        )

    def desktop_status(
        self, call: str, stamp: str, state: str, listed: bool = True,
        reader: str = SESSION, coordinator: str = SESSION,
    ) -> None:
        row = {
            "id": RUNTIME if listed else CHILD, "activity": {"status": state},
            "coordinating_creator_session_id": coordinator, "is_running": False,
            "awaiting_user_input": False, "awaiting_plan_approval": False,
        }
        self.transcript(
            {"type": "tool.execution_start", "timestamp": stamp, "data": {
                "toolName": "get_sessions_status", "toolCallId": call,
            }},
            {"type": "tool.execution_complete", "data": {
                "toolCallId": call, "success": True,
                "result": {"content": json.dumps({"sessions": [row]})},
            }},
            session=reader,
        )

    def test_peer_status_needs_exact_completed_input_and_explicit_owned_idle_row(self) -> None:
        self.set_cap(1)
        self.desktop_send("original")
        self.desktop_status("owner", "2026-12-04T09:49:00.000Z", "busy")
        child = self.desktop_turn("original", completion=False)
        peer = "00000000-0000-4000-8000-000000000004"
        self.hook("sessionStart", source="startup", sessionId=peer)
        self.read_globals(peer)
        self.read_skills("delegation", session=peer)

        def attempt(call: str) -> dict:
            return self.hook("preToolUse", sessionId=peer, toolName="functions.task",
                             toolCallId=call, toolArgs={})

        def status(call: str, stamp: str = "2026-12-04T09:52:00.000Z", **kw) -> None:
            self.desktop_status(call, stamp, kw.pop("state", "idle"), reader=peer, **kw)

        status("unfinished")
        self.assertIn("1/1 busy", str(attempt("no-completion")))
        child.unlink()
        self.desktop_turn("original")
        status("stale", "2026-12-04T09:49:59.000Z")
        self.assertIn("1/1 busy", str(attempt("no-fresh-read")))
        status("omitted", listed=False)
        self.assertIn("1/1 busy", str(attempt("no-archive-inference")))
        status("wrong-owner", coordinator=peer)
        self.assertIn("1/1 busy", str(attempt("wrong-relationship")))
        status("busy", state="busy")
        self.assertIn("1/1 busy", str(attempt("not-idle")))
        status("idle")
        self.assertEqual(attempt("next-turn"), {})
        self.assertNotIn(f"{KEY}:original", json.loads(self.ledger.read_text()))

    def test_desktop_reclaims_only_after_task_complete_and_idle(self) -> None:
        self.set_cap(1)
        self.desktop_send("send")
        self.desktop_status("queued", "2026-12-04T09:49:00.000Z", "idle")
        denied = self.pre_work("task", "still-queued")
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("missing or invalid child transcript", str(denied))
        self.assertNotIn("Do the work", str(denied))
        path = self.desktop_turn("send", completion=False)
        self.desktop_status("intermediate", "2026-12-04T09:51:00.000Z", "idle")
        self.assertEqual(self.pre_work("task", "still-working")["permissionDecision"], "deny")
        path.unlink()
        self.desktop_turn("send")
        self.desktop_status("stale", "2026-12-04T09:49:00.000Z", "idle")
        self.assertEqual(self.pre_work("task", "stale-status")["permissionDecision"], "deny")
        self.desktop_status("busy", "2026-12-04T09:51:00.000Z", "busy")
        self.assertEqual(self.pre_work("task", "still-busy")["permissionDecision"], "deny")
        self.desktop_status("idle", "2026-12-04T09:52:00.000Z", "idle")
        with ThreadPoolExecutor(max_workers=2) as executor:
            calls = list(executor.map(lambda call: self.pre_work("task", call), ("one", "two")))
        self.assertEqual(sum(call == {} for call in calls), 1)
        self.assertNotIn(f"{KEY}:send", json.loads(self.ledger.read_text()))

    def test_desktop_counts_consumed_handoff_and_kickoff_as_one_runtime(self) -> None:
        self.set_cap(2)
        self.desktop_create("kickoff")
        self.desktop_send("handoff")
        self.assertEqual(self.pre_work("task", "second-runtime"), {})
        delivery = self.desktop_turn("different", completion=False)
        self.assertIn("queued-turn reservation", str(self.pre_work(
            "send_session_message", "unmatched", session_id=CHILD, message="Next",
        )))
        delivery.unlink()
        delivery = self.desktop_turn("handoff", completion=False)
        header, _, tail = delivery.read_bytes().partition(b"\n")
        previous = json.dumps({"type": "fixture.output", "data": {"text": "x" * (8 * 1024 * 1024)}})
        delivery.write_bytes(header + b"\n" + previous.encode() + b"\n" + tail)
        self.assertEqual(self.pre_work("task", "third-runtime")["permissionDecision"], "deny")
        self.assertEqual(set(json.loads(self.ledger.read_text())), {
            f"{KEY}:kickoff", f"{KEY}:handoff", f"{KEY}:second-runtime",
        })

    def test_completed_dispatch_replaced_by_an_independent_interaction(self) -> None:
        self.set_cap(1)
        self.desktop_send("original")
        self.desktop_turn("original", completion=False)

        def append(kind: str, data: dict, **fields: str) -> None:
            self.transcript({"type": kind, "timestamp": "2026-12-04T10:00:00.000Z",
                             "data": data, **fields}, session=RUNTIME)

        reply = {"originatingMessageId": "input", "interactionId": "interaction",
                 "phase": "final_answer", "toolRequests": [], "turnId": "5"}
        append("assistant.message", reply, id="final")
        self.desktop_status("premature", "2026-12-04T10:01:00.000Z", "idle")
        self.assertIn("1/1 busy", str(self.pre_work("task", "no-end")))
        append("assistant.turn_end", {"turnId": "5"}, parentId="final")
        append("user.message", {"messageId": "auto", "interactionId": "resume",
                                "source": "autopilot"})
        append("assistant.turn_start", {"interactionId": "resume"})
        self.assertIn("1/1 busy", str(self.pre_work("task", "still-resuming")))
        append("assistant.message", {**reply, "interactionId": "resume"}, id="resumed-final")
        append("assistant.turn_end", {"turnId": "5"}, parentId="resumed-final")
        append("assistant.turn_start", {"interactionId": "notification-from-another-task"})
        self.assertIn("1/1 busy", str(self.pre_work("task", "notification-alone")))
        append("user.message", {"messageId": "other", "interactionId": "new"})
        self.assertIn("1/1 busy", str(self.pre_work("task", "not-started")))
        append("assistant.turn_start", {"interactionId": "new"})
        self.assertEqual(self.pre_work("task", "admitted"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:admitted"})

    def test_consumed_send_allows_one_followup_at_capacity(self) -> None:
        self.set_cap(2)
        self.desktop_send("original")
        args = {"session_id": CHILD, "message": "Follow-up"}
        self.assertIn("queued-turn reservation", str(self.pre_work("send_session_message", "pending", **args)))
        unrelated = self.desktop_turn("unrelated", completion=False)
        self.assertIn("queued-turn reservation", str(self.pre_work("send_session_message", "mismatch", **args)))
        unrelated.unlink()
        self.desktop_turn("original", completion=False)
        self.set_cap(1)
        self.assertIn("1/1 busy", str(self.pre_work("task", "different-worker")))

        def send_from_peer(call: str) -> dict:
            return self.hook("preToolUse", sessionId="peer", toolName="functions.send_session_message",
                             toolCallId=call, toolArgs=json.dumps(args), agentId="parent")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(send_from_peer, ("follow-a", "follow-b")))
        self.assertEqual(results.count({}), 1)
        self.assertIn("queued-turn reservation", str(results))
        self.assertIn(f"{KEY}:original", json.loads(self.ledger.read_text()))

    def test_consumed_sends_to_same_runtime_without_kickoff_count_once(self) -> None:
        self.set_cap(2)
        self.desktop_send("first")
        child = self.desktop_turn("first", completion=False)
        self.desktop_send("second")
        self.assertEqual(self.pre_work("task", "spare-slot"), {})
        original = next(json.loads(line) for line in child.read_text().splitlines()
                        if json.loads(line)["type"] == "user.message")
        data = original["data"]
        data["transformedContent"] = data["transformedContent"].replace(
            "source_tool_call_id: first", "source_tool_call_id: second",
        )
        data.update(messageId="second-input", interactionId="second-interaction")
        self.transcript(original, session=RUNTIME)
        self.assertIn("2/2 busy", str(self.pre_work("task", "no-more")))

    def test_child_report_costs_no_worker_but_keeps_delivery_guard(self) -> None:
        self.set_cap(1)
        self.desktop_create("kickoff")
        args = {"session_id": SESSION, "message": "Diagnostic result"}
        self.hook("sessionStart", source="startup", sessionId=RUNTIME)
        self.read_globals(RUNTIME)
        self.read_skills("delegation", "orchestration", session=RUNTIME)

        def report(call: str) -> dict:
            return self.hook("preToolUse", sessionId=RUNTIME,
                             toolName="functions.send_session_message", toolCallId=call,
                             toolArgs=json.dumps(args))

        self.assertEqual(report("to-parent"), {})
        self.assertIn("queued-turn reservation", str(report("duplicate-report")))
        self.assertIn("1/1 busy", str(self.pre_work("task", "extra")))
        self.set_cap(2)
        self.assertEqual(self.pre_work("task", "second-worker"), {})
        self.assertIn("2/2 busy", str(self.pre_work("task", "third")))
        (self.home / ".copilot/hooks").symlink_to(ADAPTER.parent, target_is_directory=True)
        result = subprocess.run(
            [sys.executable, "-c", FIXTURE_RUNNER, str(Path(SHARED_HOOKS).parent / "bin/agent-slots"), "status"],
            env=self.environment, capture_output=True, text=True, check=True,
        )
        self.assertIn("copilot: 2/2 workers (3 dispatch records)", result.stdout)

    def test_only_fresh_self_lookup_allows_an_owner_report_at_capacity(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        self.hook("sessionStart", source="startup", sessionId=RUNTIME)
        self.read_globals(RUNTIME)
        self.read_skills("delegation", "orchestration", session=RUNTIME)

        def report(call: str, target: str = SESSION) -> dict:
            return self.hook(
                "preToolUse", sessionId=RUNTIME, toolName="functions.send_session_message",
                toolCallId=call, toolArgs={"session_id": target, "message": "Report"},
            )

        def lookup(call: str, *, age: int = 0, request: str = RUNTIME,
                   child: str = RUNTIME, owner: str | None = SESSION,
                   success: bool = True, creator: str = SESSION) -> None:
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age))
            content = json.dumps({
                "id": child, "creator_session_id": creator,
                "coordinating_creator_session_id": owner,
            })
            self.transcript(
                {"type": "tool.execution_start", "timestamp": stamp, "data": {
                    "toolCallId": call, "toolName": "get_session",
                    "arguments": {"project_session_id": request},
                }},
                {"type": "tool.execution_complete", "timestamp": stamp, "data": {
                    "toolCallId": call, "success": success, "result": {"content": content},
                }},
                session=RUNTIME,
            )

        lookup("superseded")
        for label, fields in (
            ("stale", {"age": 120}), ("future", {"age": -120}),
            ("wrong-request", {"request": CHILD}), ("wrong-child", {"child": CHILD}),
            ("creator-only", {"owner": None}), ("different-owner", {"owner": CHILD}),
            ("different-creator", {"creator": CHILD}), ("failure", {"success": False}),
        ):
            with self.subTest(label=label):
                lookup(label, **fields)
                self.assertIn("1/1 busy", str(report(f"deny-{label}")))
        lookup("valid")
        self.assertIn("1/1 busy", str(report("peer", CHILD)))
        self.set_cap(0)
        self.assertIn("zero cap", str(report("paused")))
        self.set_cap(1)
        self.assertEqual(report("owner"), {})
        self.assertIn("queued-turn reservation", str(report("duplicate")))
        self.assertIn("1/1 busy", str(self.pre_work("task", "extra")))

    def test_report_from_existing_child_uses_host_relationship(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        self.desktop_status("host", "2026-12-08T10:00:00.000Z", "busy")
        self.hook("sessionStart", source="startup", sessionId=RUNTIME)
        self.read_globals(RUNTIME)
        self.read_skills("delegation", "orchestration", session=RUNTIME)
        self.assertEqual(self.hook(
            "preToolUse", sessionId=RUNTIME, toolName="functions.send_session_message",
            toolCallId="to-parent", toolArgs={"session_id": SESSION, "message": "Report"},
        ), {})

    def test_desktop_counts_a_handoff_once_after_the_runtime_transcript_grows(self) -> None:
        self.set_cap(2)
        self.desktop_create("kickoff")
        self.desktop_send("handoff")
        delivery = self.desktop_turn("handoff", completion=False)
        output = {"type": "fixture.output", "data": {"text": "x" * (9 * 1024 * 1024)}}
        delivery.write_bytes(delivery.read_bytes() + json.dumps(output).encode() + b"\n")
        self.assertEqual(self.pre_work("task", "second-runtime"), {})
        self.assertEqual(self.pre_work("task", "third-runtime")["permissionDecision"], "deny")

    def test_desktop_reclaims_kickoff_only_after_exact_completion_and_idle(self) -> None:
        self.set_cap(1)
        self.desktop_create("kickoff")
        self.desktop_status("idle", "2026-12-04T09:52:00.000Z", "idle")
        self.assertEqual(self.pre_work("task", "queued")["permissionDecision"], "deny")
        for owner, completion, source in (
            (CHILD, True, None), (SESSION, False, None),
            (SESSION, True, "user"), (SESSION, True, "autopilot"),
        ):
            with self.subTest(owner=owner, completion=completion, source=source):
                turn = self.desktop_turn(
                    "kickoff", owner=owner, completion=completion, kickoff=True, resume_source=source,
                )
                result = self.pre_work("task", "new-runtime")
                if source == "autopilot":
                    self.assertEqual(result, {})
                else:
                    self.assertEqual(result["permissionDecision"], "deny")
                    turn.unlink()
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:new-runtime"})

    def test_desktop_reclaims_a_long_running_child_past_the_tail_bound(self) -> None:
        self.set_cap(1)
        self.desktop_create("kickoff")
        self.desktop_status("idle", "2026-12-04T09:52:00.000Z", "idle")
        turn = self.desktop_turn("kickoff", kickoff=True)
        header, _, tail = turn.read_bytes().partition(b"\n")
        output = {"type": "fixture.output", "data": {"text": "x" * (9 * 1024 * 1024)}}
        turn.write_bytes(header + b"\n" + json.dumps(output).encode() + b"\n" + tail)
        self.assertEqual(self.pre_work("task", "new-runtime"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:new-runtime"})

    def test_desktop_reclaims_an_archived_child_after_task_complete(self) -> None:
        self.set_cap(1)
        self.desktop_send("send")
        self.desktop_turn("send")
        self.desktop_status("archived", "2026-12-04T09:52:00.000Z", "idle", listed=False)
        self.assertEqual(self.pre_work("task", "next"), {})
        self.assertNotIn(f"{KEY}:send", json.loads(self.ledger.read_text()))

    def test_desktop_keeps_an_archived_child_without_task_complete(self) -> None:
        self.set_cap(1)
        self.desktop_send("send")
        self.desktop_turn("send", completion=False)
        self.desktop_status("archived", "2026-12-04T09:52:00.000Z", "idle", listed=False)
        self.assertEqual(self.pre_work("task", "next")["permissionDecision"], "deny")

    def test_desktop_legacy_slot_rejects_unrelated_or_incomplete_delivery(self) -> None:
        self.set_cap(1)
        self.desktop_send("send")
        slots = json.loads(self.ledger.read_text())
        slots[f"{KEY}:send"]["position"] = None
        self.ledger.write_text(json.dumps(slots))
        self.desktop_status("idle", "2026-12-04T09:52:00.000Z", "idle")
        for call, owner in (("other", SESSION), ("send", CHILD)):
            with self.subTest(call=call, owner=owner):
                path = self.desktop_turn(call, owner=owner)
                self.assertEqual(self.pre_work("task", "next")["permissionDecision"], "deny")
                path.unlink()
        path = self.desktop_turn("send")
        original = path.read_bytes()
        path.write_bytes(original + b'{"incomplete":')
        self.assertEqual(self.pre_work("task", "partial")["permissionDecision"], "deny")
        path.write_bytes(original)
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_desktop_keeps_reservation_if_parent_transcript_is_replaced(self) -> None:
        self.set_cap(1)
        path = self.desktop_send("send")
        self.desktop_turn("send")
        self.desktop_status("idle", "2026-12-04T09:52:00.000Z", "idle")
        replacement = path.with_suffix(".old")
        path.rename(replacement)
        path.write_bytes(replacement.read_bytes())
        self.assertEqual(self.pre_work("task", "next")["permissionDecision"], "deny")

    def test_first_boot_creates_an_empty_ledger(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        self.ledger.unlink()
        self.ledger.with_suffix(".bootstrapped").unlink()
        self.assertEqual(self.pre_work("task", "other"), {})
        self.assertEqual(json.loads(self.ledger.read_text()), {
            f"{KEY}:other": mock.ANY})
        self.assertTrue(self.ledger.with_suffix(".bootstrapped").exists())

    def test_lost_ledger_denies_admission(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        self.ledger.unlink()
        result = self.pre_work("task", "other")
        self.assertEqual(result.get("permissionDecision"), "deny")
        self.assertFalse(self.ledger.exists())

    def test_explicit_init_preserves_an_existing_ledger(self) -> None:
        self.set_cap(0)
        self.ledger.unlink()
        ledger = Path(SHARED_HOOKS).parent / "bin/agent-slots"
        command = [sys.executable, "-c", FIXTURE_RUNNER, str(ledger),
                   "init", "--confirm-drained"]
        subprocess.run(command, env=self.environment, capture_output=True, check=True)
        self.assertEqual(json.loads(self.ledger.read_text()), {})
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        before = self.ledger.read_bytes()
        self.set_cap(0)
        result = subprocess.run(command, env=self.environment, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_user_recovers_one_unidentified_slot_with_backend_paused(self) -> None:
        self.set_cap(2)
        self.assertEqual(self.pre_work("task", ""), {})
        self.assertEqual(self.pre_work("task", "other"), {})
        slots = json.loads(self.ledger.read_text())
        key = next(key for key, slot in slots.items() if not slot["call"])
        ledger = Path(SHARED_HOOKS).parent / "bin/agent-slots"
        command = [sys.executable, "-c", FIXTURE_RUNNER, str(ledger), "recover", key]
        for shell in (f"agent-slots recover {key} --confirm-stopped",
                      f"python3 {ledger} recover {key} --confirm-stopped"):
            result = self.hook("preToolUse", toolName="bash", agentId="nested",
                               toolArgs={"command": shell})
            self.assertEqual(result.get("permissionDecision"), "deny")
        result = subprocess.run([*command, "--confirm-stopped"], env=self.environment,
                                capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(self.ledger.read_text()), slots)
        self.set_cap(0)
        result = subprocess.run(command, env=self.environment,
                                capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        subprocess.run([*command, "--confirm-stopped"], env=self.environment,
                       capture_output=True, text=True, check=True)
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:other"})

    def test_late_transcript_releases_only_exact_completed_task(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", mode="background"), {})
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"toolCallId": "launch"}}
        self.transcript(
            {"type": "tool.execution_start",
             "data": {"toolCallId": "wrong", "toolName": "task"}},
            started, {**started, "type": "subagent.completed"},
        )
        self.assertEqual(self.pre_work("task", "next").get("permissionDecision"), "deny")
        self.transcript(
            {"type": "tool.execution_start",
             "data": {"toolCallId": "launch", "toolName": "task"}},
            started, {**started, "type": "subagent.completed"},
        )
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_work_without_call_id_cannot_release_from_earlier_transcript(self) -> None:
        self.set_cap(1)
        args = {"name": "same", "mode": "background"}
        self.transcript(
            {"type": "tool.execution_start",
             "data": {"toolName": "task", "toolCallId": "old", "arguments": args}},
            {"type": "subagent.completed", "agentId": "old",
             "data": {"toolCallId": "old"}},
        )
        self.assertEqual(self.pre_work("task", "", **args), {})
        self.assertEqual(self.pre_work("task", "next").get("permissionDecision"), "deny")

    def test_completion_for_old_call_cannot_release_current_write(self) -> None:
        self.set_cap(1)
        self.transcript()
        self.assertEqual(self.pre_work("write_agent", "new", agent_id="same",
                                       message="work"), {})
        self.transcript(
            {"type": "subagent.started", "agentId": "same",
             "data": {"toolCallId": "new"}},
            {"type": "subagent.completed", "agentId": "same",
             "data": {"toolCallId": "old"}},
        )
        self.assertEqual(self.pre_work("task", "next").get("permissionDecision"), "deny")

    def resumed_write_events(self, **args: str) -> tuple[dict, ...]:
        """Return the host records that link one write to a consumed turn."""
        request = {"name": "write_agent", "toolCallId": "resume", "arguments": args}
        agent = args["agent_id"]
        return (
            {"type": "assistant.message", "data": {
                "messageId": "parent-reply", "toolRequests": [request],
            }},
            {"type": "tool.execution_complete", "data": {
                "toolCallId": "resume", "success": True, "interactionId": "interaction",
            }},
            {"type": "user.message", "agentId": agent, "data": {
                "source": f"agent-{SESSION}", "causalDependencies": ["parent-reply"],
                "messageId": "consumed", "interactionId": "interaction",
            }},
            {"type": "assistant.message", "agentId": agent, "data": {
                "originatingMessageId": "consumed", "messageId": "final",
                "interactionId": "interaction", "phase": "final_answer", "toolRequests": [],
            }},
            {"type": "system.notification", "data": {
                "causalDependencies": ["final"],
                "kind": {"type": "agent_idle", "agentId": agent},
            }},
        )

    def test_consumed_write_is_recovered_even_when_new_admission_is_refused(self) -> None:
        self.set_cap(1)
        args = {"agent_id": "worker", "message": "continue"}
        request, *completion = self.resumed_write_events(**args)
        self.transcript(request)
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(*completion)
        self.transcript({"type": "later", "data": {"padding": "x" * (1024 * 1024)}})
        self.set_cap(0)
        refused = self.pre_work("task", "next")
        self.assertEqual(refused.get("permissionDecision"), "deny")
        self.assertIn("copilot 0/0 busy", refused["permissionDecisionReason"])
        self.assertEqual(json.loads(self.ledger.read_text()), {})
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "retry"), {})

    def test_consumed_write_allows_steering_without_releasing_the_worker(self) -> None:
        self.set_cap(1)
        args = {"agent_id": "worker", "message": "continue"}
        request, accepted, consumed, final, idle = self.resumed_write_events(**args)
        consumed["data"].update(content="continue", delivery="idle", hasSubmittedTask=True)
        self.transcript(request)
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(accepted)
        self.assertIn("unconfirmed", str(self.pre_work("write_agent", "early", **args)))
        self.transcript(consumed)
        self.assertEqual(self.pre_work("write_agent", "steer", **args), {})
        self.assertIn("1/1 busy", str(self.pre_work("task", "other")))
        self.assertEqual(set(json.loads(self.ledger.read_text())),
                         {f"{KEY}:resume", f"{KEY}:steer"})
        self.transcript(final, idle)
        self.assertIn("unconfirmed", str(self.pre_work("write_agent", "early2", **args)))
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:steer"})

    def steering_events(self) -> tuple[dict, ...]:
        """The sender and running worker have different interactions in Copilot."""
        request, accepted, consumed, final, idle = self.resumed_write_events(
            agent_id="worker", message="narrow the test",
        )
        root = {"type": "user.message", "agentId": "worker", "data": {
            "source": f"agent-{SESSION}", "messageId": "initial",
            "interactionId": "worker-turn", "parentAgentTaskId": "task-one",
            "delivery": "idle", "hasSubmittedTask": True,
        }}
        consumed["data"].update(
            content="narrow the test", delivery="steering", hasSubmittedTask=True,
            interactionId="worker-turn", parentAgentTaskId="task-one",
        )
        final["data"].update(originatingMessageId="initial", interactionId="worker-turn")
        return root, request, accepted, consumed, final, idle

    def test_steering_releases_only_on_the_original_turn_reply_and_idle(self) -> None:
        self.set_cap(1)
        root, request, accepted, consumed, final, idle = self.steering_events()
        self.transcript(root, {"type": "other", "data": {"padding": "x" * 100000}}, request)
        args = request["data"]["toolRequests"][0]["arguments"]
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(accepted, consumed, final)
        self.assertIn("1/1 busy", str(self.pre_work("task", "early")))
        self.transcript(idle)
        self.assertEqual(self.pre_work("task", "next"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:next"})

    def test_batch_steer_ignores_host_prompts_and_unrelated_parent_inputs(self) -> None:
        self.set_cap(1)
        root, request, accepted, consumed, final, idle = self.steering_events()
        tools = request["data"]["toolRequests"]
        args = tools[0]["arguments"]
        tools.insert(0, {"name": "read_bash", "toolCallId": "read"})
        tools.append({
            "name": "write_agent", "toolCallId": "peer",
            "arguments": {"agent_id": "other", "message": "different"},
        })
        reminder = {**root, "data": {"hasSubmittedTask": False, "source": "host"}}
        other = {**root, "data": {**root["data"], "parentAgentTaskId": "elsewhere"}}
        self.transcript(root, reminder, other, request)
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(accepted, consumed)
        self.assertEqual(self.pre_work("write_agent", "second", **args), {})
        self.transcript(final, idle, {
            **idle, "data": {**idle["data"], "kind": {
                "type": "agent_idle", "agentId": "peer",
            }},
        })
        self.assertIn("1/1 busy", str(self.pre_work("task", "still-held")))
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:second"})

    def test_superseded_interaction_or_duplicate_call_cannot_clear_queue(self) -> None:
        self.set_cap(1)
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                self.ledger.write_text("{}")
                self.transcript().unlink()
                root, request, accepted, consumed, final, idle = self.steering_events()
                tools = request["data"]["toolRequests"]
                args = tools[0]["arguments"]
                self.transcript(root)
                if duplicate:
                    tools.append(dict(tools[0]))
                else:
                    self.transcript({**root, "data": {
                        **root["data"], "interactionId": "new-turn",
                    }})
                self.transcript(request)
                self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
                self.transcript(accepted, consumed, final, idle)
                result = self.pre_work("write_agent", "second", **args)
                self.assertIn("unconfirmed", str(result))

    def test_native_scan_resumes_across_windows_without_early_release(self) -> None:
        with mock.patch.object(sys, "path", [str(SHARED_HOOKS), *sys.path]):
            import agent_admission as admission

        root, request, accepted, consumed, final, idle = self.steering_events()
        path = self.transcript(root, request)
        slot = {
            "task": "write_agent", "agent": "worker", "call": "resume",
            "owner": KEY, "position": admission.transcript_position(path),
        }
        self.transcript(accepted, consumed)
        padding = {"type": "unrelated", "data": {"body": "x" * 500}}
        self.transcript(*([padding] * 10), final, idle)
        with (
            mock.patch.object(admission, "transcript_path", return_value=path),
            mock.patch.object(admission, "SUBAGENT_SCAN_BYTES", 2048),
        ):
            self.assertFalse(admission.terminal(slot, deadline=0))
            self.assertFalse(admission.terminal(slot))
            self.assertNotIn("narrow the test", json.dumps(slot))
            for _ in range(8):
                if admission.terminal(json_copy := json.loads(json.dumps(slot))):
                    break
                slot = json_copy
            else:
                self.fail("A large sibling log permanently blocked terminal evidence")

    def test_running_steer_needs_unique_correlated_delivery_before_another_send(self) -> None:
        self.set_cap(1)
        root, request, accepted, consumed, _, _ = self.steering_events()
        args = request["data"]["toolRequests"][0]["arguments"]
        self.transcript(root, request)
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(accepted, consumed)
        self.assertEqual(self.pre_work("write_agent", "second", **args), {})
        self.assertIn("1/1 busy", str(self.pre_work("task", "other")))
        self.assertIn("unconfirmed", str(self.pre_work("write_agent", "third", **args)))

    def test_two_consumed_steers_share_the_original_turn_end(self) -> None:
        self.set_cap(1)
        root, request, accepted, consumed, final, idle = self.steering_events()
        self.transcript(root, request)
        args = request["data"]["toolRequests"][0]["arguments"]
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(accepted, consumed)
        _, second, receipt, delivery, _, _ = self.steering_events()
        second["data"]["messageId"] = "second-request"
        second["data"]["toolRequests"][0]["toolCallId"] = "second"
        receipt["data"].update(toolCallId="second", interactionId="second-sender-turn")
        delivery["data"].update(messageId="second-input", causalDependencies=["second-request"])
        self.transcript(second)
        self.assertEqual(self.pre_work("write_agent", "second", **args), {})
        self.transcript(receipt, delivery)
        self.set_cap(0)
        self.assertIn("0 busy", str(self.pre_work("write_agent", "paused", **args)))
        self.set_cap(1)
        self.transcript(final, {**idle, "data": {**idle["data"], "causalDependencies": ["other"]}})
        self.assertIn("1/1 busy", str(self.pre_work("task", "early")))
        self.assertEqual(set(json.loads(self.ledger.read_text())),
                         {f"{KEY}:resume", f"{KEY}:second"})
        self.transcript(idle)
        self.assertEqual(self.pre_work("task", "next"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:next"})

    def test_ambiguous_steer_cannot_release_or_open_the_queue(self) -> None:
        self.set_cap(1)
        for mismatch in ("duplicate", "sender", "agent", "message", "dependency",
                         "task", "interaction", "acceptance", "replaced"):
            with self.subTest(mismatch=mismatch):
                self.ledger.write_text("{}")
                self.transcript().unlink()
                root, request, accepted, consumed, final, idle = self.steering_events()
                args = request["data"]["toolRequests"][0]["arguments"]
                path = self.transcript(root, request)
                self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
                if mismatch == "sender":
                    consumed["data"]["source"] = "agent-other"
                elif mismatch == "agent":
                    consumed["agentId"] = "other"
                elif mismatch == "message":
                    consumed["data"]["content"] = "a different request"
                elif mismatch == "dependency":
                    consumed["data"]["causalDependencies"] = ["other"]
                elif mismatch == "task":
                    consumed["data"]["parentAgentTaskId"] = "unrelated-task"
                elif mismatch == "interaction":
                    consumed["data"]["interactionId"] = "another-interaction"
                elif mismatch == "acceptance":
                    accepted["data"]["success"] = False
                elif mismatch == "replaced":
                    path.rename(path.with_suffix(".old"))
                    self.transcript(root, request)
                self.transcript(accepted, consumed)
                if mismatch == "duplicate":
                    self.transcript(consumed)
                self.transcript(final, idle)
                self.assertIn("unconfirmed", str(self.pre_work("write_agent", "next", **args)))
                self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:resume"})

    def test_write_needs_an_unambiguous_consumed_turn_and_completion(self) -> None:
        self.set_cap(1)
        args = {"agent_id": "worker", "message": "continue"}
        cases = (
            (0, "toolRequests", [{"name": "task"}, {"name": "write_agent",
                                                   "toolCallId": "resume", "arguments": args}]),
            (1, "success", False),
            (2, "causalDependencies", ["other-request"]),
            (3, "originatingMessageId", "other-input"),
            (4, "causalDependencies", ["other-final"]),
            (4, "kind", {"type": "agent_idle", "agentId": "other-agent"}),
        )
        for index, field, wrong in cases:
            with self.subTest(field=field, wrong=wrong):
                path = self.transcript()
                path.unlink()
                self.ledger.write_text("{}")
                records = self.resumed_write_events(**args)
                records[index]["data"][field] = wrong
                self.transcript(records[0])
                self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
                self.transcript(*records[1:])
                self.assertEqual(self.pre_work("task", "blocked").get("permissionDecision"),
                                 "deny")
                self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:resume"})

    def test_unphased_reply_requires_matching_turn_end_before_idle_notice(self) -> None:
        self.set_cap(1)
        args = {"agent_id": "worker", "message": "continue"}
        request, accepted, consumed, final, idle = self.resumed_write_events(**args)
        del final["data"]["phase"]
        final.update(id="reply-record")
        final["data"]["turnId"] = "6"
        self.transcript(request)
        self.assertEqual(self.pre_work("write_agent", "resume", **args), {})
        self.transcript(accepted, consumed, final, idle)
        self.assertIn("1/1 busy", str(self.pre_work("task", "early")))
        end = {"type": "assistant.turn_end", "agentId": "worker",
               "parentId": "other", "data": {"turnId": "6"}}
        self.transcript(end, idle)
        self.assertIn("1/1 busy", str(self.pre_work("task", "wrong-end")))
        self.transcript({**end, "parentId": "reply-record"}, idle)
        self.assertEqual(self.pre_work("task", "ready"), {})

    def test_admission_state_writes_are_denied(self) -> None:
        self.set_cap(1)
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text("{}")
        alias = self.home / "ledger-alias"
        os.link(self.ledger, alias)
        for tool, args in (
            ("apply_patch", "*** Delete File: .local/state/pt-agent-slots.json"),
            ("bash", {"command": "rm -f ~/.local/state/pt-agent-slots.lock"}),
            ("bash", {"command": "rm -rf ~/.local/share/ai-sessions"}),
            ("bash", {"command": "tee .copilot/session-state/fixture/events.jsonl"}),
            ("bash", {"command": "agent-slots free old"}),
            ("bash", {"command": "python3 ~/.copilot/hooks/claude-parity.py postToolUse"}),
            ("bash", {"command": "copilot -p hello"}),
            ("bash", {"command": "chmod 0644 ledger-alias"}),
        ):
            with self.subTest(tool=tool, args=args):
                result = self.hook("preToolUse", toolName=tool, toolArgs=args,
                                   agentId="nested")
                self.assertEqual(result.get("permissionDecision"), "deny")

    def test_failure_without_call_id_holds_all_matching_requests(self) -> None:
        self.set_cap(2)
        args = {"name": "same", "mode": "background"}
        for call in ("old", "new"):
            self.assertEqual(self.pre_work("task", call, **args), {})
        self.hook("postToolUseFailure", toolName="task", toolArgs=args, error="fixture")
        self.assertEqual(self.pre_work("task", "next").get("permissionDecision"), "deny")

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
        result = subprocess.run(
            [sys.executable, "-c", FIXTURE_RUNNER, str(ledger), "free", f"{KEY}:first"],
            env=self.environment, capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"{KEY}:first", json.loads(self.ledger.read_text()))
        self.assertEqual(self.pre_work("task", "after-free")["permissionDecision"], "deny")

    def test_subagent_stop_uses_runtime_id_and_keeps_reader_retry(self) -> None:
        self.set_cap(1)
        self.transcript()
        self.assertEqual(self.pre_work("task", "launch", name="worker", mode="background"), {})
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"agentName": "bulk-reader", "toolCallId": "launch"}}
        self.transcript(started)
        fields = {"agentId": "runtime-id", "agentName": "bulk-reader", "toolCallId": "launch"}
        self.assertEqual(self.hook("subagentStop", **fields, response="No block")["decision"],
                         "block")
        self.assertEqual(self.hook("subagentStop", **fields, response="ESCALATE: none"), {})
        self.assertEqual(self.pre_work("task", "before-terminal")["permissionDecision"], "deny")
        self.transcript({**started, "type": "subagent.completed"})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_active_write_needs_its_own_reservation(self) -> None:
        self.set_cap(1)
        self.transcript()
        self.assertEqual(self.pre_work("task", "launch", name="worker", mode="background"), {})
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"toolCallId": "launch"}}
        self.transcript(started)
        args = {"agent_id": "runtime-id", "message": "continue"}
        self.assertEqual(self.pre_work("write_agent", "follow-up", **args), {})
        self.transcript({**started, "type": "subagent.completed"})
        self.assertEqual(self.pre_work("write_agent", "parallel", **args)
                         ["permissionDecision"], "deny")
        resumed = {**started, "data": {"toolCallId": "follow-up"}}
        self.transcript(resumed, {**resumed, "type": "subagent.completed"})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_stop_during_active_write_does_not_release_the_write(self) -> None:
        self.set_cap(2)
        self.transcript()
        self.assertEqual(self.pre_work("task", "launch", mode="background"), {})
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"toolCallId": "launch"}}
        self.transcript(started)
        args = {"agent_id": "runtime-id", "message": "continue"}
        self.assertEqual(self.pre_work("write_agent", "write", **args), {})
        self.hook("subagentStop", agentId="runtime-id", agentName="task")
        self.transcript({**started, "type": "subagent.completed"})
        self.hook("postToolUse", toolName="write_agent", toolCallId="write",
                  toolArgs=args, toolResult={"resultType": "success"})
        self.assertEqual(self.pre_work("task", "next"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:write", f"{KEY}:next"})

    def test_task_without_call_id_stays_held_after_later_matching_arguments(self) -> None:
        self.set_cap(1)
        self.transcript()
        args = {"name": "worker", "mode": "background", "prompt": "work"}
        self.assertEqual(self.pre_work("task", "", **args), {})
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"toolCallId": "launch"}}
        self.transcript(
            {"type": "tool.execution_start",
             "data": {"toolName": "task", "toolCallId": "launch", "arguments": args}},
            started, {**started, "type": "subagent.completed"},
        )
        self.assertEqual(self.pre_work("task", "next")["permissionDecision"], "deny")

    def test_task_failure_callback_alone_does_not_confirm_terminal_state(self) -> None:
        self.set_cap(1)
        self.transcript()
        self.assertEqual(self.pre_work("task", "launch", mode="background"), {})
        self.hook("postToolUseFailure", toolName="task", toolCallId="different",
                  toolArgs={"mode": "background"}, error="fixture")
        self.assertEqual(self.pre_work("task", "blocked")["permissionDecision"], "deny")
        self.hook("postToolUse", toolName="task", toolCallId="launch",
                  toolArgs={"mode": "background"}, toolResult={"resultType": "failure"})
        self.assertEqual(self.pre_work("task", "still-blocked")["permissionDecision"], "deny")
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"toolCallId": "launch"}}
        self.transcript(started, {**started, "type": "subagent.failed"})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_child_kickoff_reserves_capacity_but_empty_creation_does_not(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("create_session", "empty", notify_on_idle="always"), {})
        kickoff = {"prompt": "work"}
        self.assertEqual(self.pre_work("create_session", "launch", kickoff=kickoff, notify_on_idle="always"), {})
        self.assertEqual(self.pre_work("create_session", "other", kickoff=kickoff, notify_on_idle="always")
                         ["permissionDecision"], "deny")
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:launch"})

    def test_coordinated_sessions_need_recurring_idle_notifications(self) -> None:
        for tool in ("create_session", "open_pr_session", "open_issue_session"):
            for args in ({}, {"notify_on_idle": "once"}):
                with self.subTest(tool=tool, args=args):
                    denied = self.pre_work(tool, "no-future-wake", **args)
                    self.assertIn('notify_on_idle="always"', denied["permissionDecisionReason"])
            self.assertEqual(self.pre_work(tool, "independent", coordinate_with_creator=False), {})
            self.assertEqual(self.pre_work(tool, "notified", notify_on_idle="always"), {})
        self.assertEqual(json.loads(self.ledger.read_text()), {})

    def test_child_invalid_workspace_does_not_reserve_slot(self) -> None:
        self.set_cap(1)
        result = self.pre_work("create_session", "invalid", workspace_type="folder",
                               kickoff={"prompt": "work"}, notify_on_idle="always")
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertEqual(self.pre_work("task", "next"), {})
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:next"})

    def test_desktop_reclaims_only_exact_create_validation_failure(self) -> None:
        self.set_cap(2)
        self.desktop_send("other")
        kickoff = {"prompt": "work"}
        self.assertEqual(self.pre_work("create_session", "launch", kickoff=kickoff, notify_on_idle="always"), {})
        error = {
            "code": "failure",
            "message": "create_session workspace_type must be 'worktree' or 'branch', got 'folder'",
        }
        for workspace, completion in (
            ("folder", {"success": False, "error": {"code": "failure", "message": "timeout"}}),
            ("branch", {"success": False, "error": error}),
            ("folder", {"success": True, "error": error}),
            ("folder", {"success": False, "error": error, "result": {"session_id": CHILD}}),
            ("folder", {"success": False, "error": error}),
        ):
            with self.subTest(workspace=workspace, completion=completion):
                path = self.transcript()
                previous = path.read_bytes()
                self.transcript(
                    {"type": "tool.execution_start", "data": {
                        "toolName": "create_session", "toolCallId": "launch",
                        "arguments": {"workspace_type": workspace, "kickoff": kickoff},
                    }},
                    {"type": "tool.execution_complete", "data": {
                        "toolCallId": "launch", **completion,
                    }},
                )
                result = self.pre_work("task", "next")
                if workspace == "folder" and completion == {"success": False, "error": error}:
                    self.assertEqual(result, {})
                else:
                    self.assertEqual(result["permissionDecision"], "deny")
                path.write_bytes(previous)
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:other", f"{KEY}:next"})

    def test_child_dispatch_needs_a_call_and_exact_target(self) -> None:
        self.set_cap(2)
        for args in ({"session_id": "target"}, {"session_ids": [CHILD]}):
            with self.subTest(args=args):
                result = self.pre_work("send_session_message", "send", **args)
                self.assertEqual(result["permissionDecision"], "deny")
        self.assertEqual(self.pre_work("send_session_message", "", session_id=CHILD)
                         ["permissionDecision"], "deny")
        for options in ({"execution_location": "cloud"}, {"detached": True},
                        {"coordinate_with_creator": False}, {"schedule": {"interval": "daily"}}):
            with self.subTest(options=options):
                result = self.pre_work("create_session", "launch",
                                       kickoff={"prompt": "work"}, notify_on_idle="always", **options)
                self.assertEqual(result["permissionDecision"], "deny")
        self.assertEqual(self.pre_work("create_session", "scheduled",
                                      schedule={"interval": "daily"}, notify_on_idle="always")
                         ["permissionDecision"], "deny")
        self.assertEqual(json.loads(self.ledger.read_text()), {})

    def test_child_receipt_does_not_release_queued_work(self) -> None:
        self.set_cap(2)
        args = {"session_id": CHILD, "message": "work"}
        self.assertEqual(self.pre_work("send_session_message", "send", **args), {})
        self.hook("postToolUse", toolName="send_session_message", toolCallId="send",
                  toolArgs=args, toolResult={"resultType": "success"})
        self.assertEqual(self.pre_work("send_session_message", "duplicate", **args)
                         ["permissionDecision"], "deny")
        self.assertEqual(self.pre_work("task", "second"), {})
        self.assertEqual(self.pre_work("task", "third")["permissionDecision"], "deny")
        slots = json.loads(self.ledger.read_text())
        self.assertEqual(set(slots), {f"{KEY}:send", f"{KEY}:second"})
        self.assertEqual(slots[f"{KEY}:send"]["target"], CHILD)

    def test_message_purpose_does_not_exempt_work_from_capacity(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "first"), {})
        for purpose in ("progress", "handoff", "needs_input", "error"):
            for tool in ("send_session_message", "write_agent"):
                with self.subTest(purpose=purpose, tool=tool):
                    self.assertEqual(self.pre_work(
                        tool, purpose, purpose=purpose, agent_id="other", session_id=CHILD,
                        message="report",
                    )["permissionDecision"], "deny")
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:first"})

    def test_admission_reconciles_exact_terminal_events_without_stop_callback(self) -> None:
        self.set_cap(1)
        self.transcript()
        for index, kind in enumerate(("subagent.completed", "subagent.failed")):
            with self.subTest(kind=kind):
                call = f"launch-{index}"
                self.assertEqual(self.pre_work("task", call, mode="background"), {})
                started = {"type": "subagent.started", "agentId": call,
                           "data": {"toolCallId": call}}
                self.transcript(started, {**started, "type": "subagent.idle"})
                self.assertEqual(self.pre_work("task", "idle")["permissionDecision"], "deny")
                self.transcript({**started, "type": kind})
        self.assertEqual(self.pre_work("task", "final"), {})

    def test_replaced_transcript_cannot_release_a_reservation(self) -> None:
        self.set_cap(1)
        path = self.transcript()
        self.assertEqual(self.pre_work("task", "launch", mode="background"), {})
        path.rename(path.with_suffix(".old"))
        started = {"type": "subagent.started", "agentId": "runtime-id",
                   "data": {"toolCallId": "launch"}}
        self.transcript(started, {**started, "type": "subagent.completed"})
        self.assertEqual(self.pre_work("task", "next")["permissionDecision"], "deny")

    def test_old_reservation_stays_held_without_terminal_evidence(self) -> None:
        self.set_cap(1, reservation_max_age_s=20)
        self.assertEqual(self.pre_work("task", "stale"), {})
        slots = json.loads(self.ledger.read_text())
        slots[f"{KEY}:stale"]["reserved_at"] = time.time() - 21
        self.ledger.write_text(json.dumps(slots))
        self.assertEqual(self.pre_work("task", "next")["permissionDecision"], "deny")
        self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:stale"})

    def test_busy_lock_denies_work_without_blocking_read_tools(self) -> None:
        self.set_cap(1)
        with self.ledger.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.pre_work("view", "read", path="test.txt"), {})
            result = self.pre_work("task", "blocked")
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("lock timed out", result["permissionDecisionReason"])
        self.assertEqual(json.loads(self.ledger.read_text()), {})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_synchronous_task_post_tool_success_releases(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", mode="sync"), {})
        self.hook("postToolUse", toolName="task", toolCallId="launch",
                  toolArgs={"mode": "sync"}, toolResult={"resultType": "success"})
        self.assertEqual(self.pre_work("task", "next"), {})

    def test_synchronous_task_keeps_slot_on_conflicting_callback(self) -> None:
        self.set_cap(1)
        self.assertEqual(self.pre_work("task", "launch", mode="sync"), {})
        for fields in (
            {"toolCallId": "launch", "tool_use_id": "different", "toolArgs": {"mode": "sync"},
             "toolResult": {"resultType": "success"}},
            {"toolCallId": "launch", "success": True, "toolArgs": {"mode": "sync"},
             "toolResult": {"resultType": "timeout"}},
            {"toolCallId": "launch", "toolArgs": {"mode": "background"},
             "toolResult": {"resultType": "success"}},
        ):
            with self.subTest(fields=fields):
                self.hook("postToolUse", toolName="task", **fields)
                self.assertEqual(set(json.loads(self.ledger.read_text())), {f"{KEY}:launch"})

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

    def read_globals(self, session: str = SESSION) -> None:
        self.view_file(self.home / ".copilot/copilot-instructions.md", session)
        for name in ("CLAUDE.md", "work.md", "ste.md"):
            self.view_file(self.home / ".config/claude" / name, session)

    def view_file(self, path: Path, session: str) -> None:
        args = {"sessionId": session, "toolName": "view", "toolCallId": str(path),
                "toolArgs": {"path": str(path)}}
        self.assertEqual(self.hook("preToolUse", **args), {})
        self.hook("postToolUse", **args, toolResult={
            "resultType": "success", "textResultForLlm": path.read_text().removesuffix("\n"),
        })

    def read_skills(self, *names: str, session: str = SESSION) -> None:
        for name in names:
            self.view_file(self.home / ".config/claude/skills" / name / "SKILL.md", session)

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
                    "preToolUse", toolName="glob", toolArgs={"pattern": "*.md"},
                )
                self.assertIn("Unread lines: 2-2", denied["permissionDecisionReason"])
        self.read_globals()
        self.assertEqual(
            self.hook("preToolUse", toolName="bash", toolArgs={"command": "pwd"}), {},
        )

    def test_oversized_plan_startup_and_recovery_tools(self) -> None:
        plan = self.bind()
        original = "x\n" * 30_000
        plan.write_text(original)
        header = self.hook("sessionStart", source="startup")["additionalContext"]
        self.assertIn("60,000 bytes, over the 30,000-byte limit", header)
        self.assertNotIn(f"cat {plan}", header)
        full = self.hook("preToolUse", toolName="view", toolArgs={"path": str(plan)})
        self.assertIn(f"Compact {plan} first", full["permissionDecisionReason"])
        self.read_globals()
        self.assertEqual(self.hook(
            "preToolUse", toolName="view",
            toolArgs={"path": str(plan), "view_range": [1, 1]},
        ), {})
        script = self.home / ".config" / "claude" / "hooks" / "plan_gate.py"
        for tool, arguments in (
            ("bash", {"command": f"git -C {plan.parent} status --short"}),
            ("apply_patch", f"*** Begin Patch\n*** Delete File: {plan}\n*** End Patch\n"),
            ("bash", {"command": f"python3 -c 'print(\"compact\")' | python3 {script} {KEY}"}),
        ):
            with self.subTest(blocked_tool=tool):
                self.assertEqual(
                    self.hook(
                        "preToolUse", toolName=tool, toolArgs=arguments,
                    )["permissionDecision"],
                    "deny",
                )
        text = "Keep the user's current decision and the literal $(pwd)\n"
        helper = shlex.join(["python3", str(script), KEY])
        command = f"{helper} <<'END_COMPACTED_PLAN'\n{text}END_COMPACTED_PLAN\n"
        self.assertIn(helper, header)
        denied = self.hook("preToolUse", toolName="bash", toolArgs={"command": command})
        self.assertIn("skills/session/SKILL.md", denied["permissionDecisionReason"])
        self.read_skills("session")
        self.assertEqual(self.hook(
            "preToolUse", toolName="bash", toolArgs={"command": command},
        ), {})
        subprocess.run(["sh", "-c", command], env=self.environment, check=True)
        self.assertEqual(plan.read_text(), text)
        self.assertEqual(
            self.hook("preToolUse", toolName="bash", toolArgs={"command": "pwd"})[
                "permissionDecision"
            ],
            "deny",
        )
        read = {"path": str(plan)}
        self.assertEqual(self.hook(
            "preToolUse", toolName="view", toolArgs=read,
        ), {})
        self.hook(
            "postToolUse", toolName="view", toolArgs=read,
            toolResult={"resultType": "success", "textResultForLlm": text.rstrip("\n")},
        )
        self.assertEqual(
            self.hook("preToolUse", toolName="bash", toolArgs={"command": "pwd"}), {},
        )
        self.assertNotEqual(plan.read_text(), original)

    def test_plan_recovery_rejects_invalid_oversized_and_wrong_session_input(
        self,
    ) -> None:
        plan = self.bind()
        original = "x" * 69_609
        plan.write_text(original)
        self.hook("sessionStart", source="startup")
        script = self.home / ".config" / "claude" / "hooks" / "plan_gate.py"

        for name, key, text in (
            ("empty", KEY, b""),
            ("invalid", KEY, b"\xff"),
            ("oversized", KEY, b"x" * 30_001),
            ("wrong binding", "copilot-wrong-session", b"valid\n"),
        ):
            with self.subTest(name=name):
                completed = subprocess.run(
                    [sys.executable, str(script), key], input=text,
                    capture_output=True, env=self.environment,
                )
                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(plan.read_bytes(), original.encode())

    def test_gate_denial_limit_and_expiration(self) -> None:
        """Four refusals and the one-hour limit retain Claude's fail-open behavior."""
        self.bind()
        self.hook("sessionStart", source="startup")
        gate_path = self.root / ".gates" / f"{KEY}.json"
        for _ in range(4):
            gate = json.loads(gate_path.read_text())
            gate["batch_started_at"] = 0
            gate_path.write_text(json.dumps(gate))
            output = self.hook("preToolUse", toolName="glob")
            self.assertEqual(output["permissionDecision"], "deny")
        gate = json.loads(gate_path.read_text())
        gate["batch_started_at"] = 0
        gate_path.write_text(json.dumps(gate))
        event = {"sessionId": SESSION, "toolName": "glob"}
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
        self.assertEqual(self.hook("preToolUse", toolName="glob"), {})

    def test_large_read_exact_threshold_and_exemptions(self) -> None:
        """Above 350 lines, offer a targeted view without requiring delegation."""
        path = self.home / "large.py"
        path.write_text("line\n" * 350)
        self.assertEqual(
            self.hook("preToolUse", toolName="view", toolArgs={"path": str(path)}), {},
        )
        path.write_text("line\n" * 351)
        denied = self.hook("preToolUse", toolName="view", toolArgs={"path": str(path)})
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("351-line", denied["permissionDecisionReason"])
        self.assertIn("view_range", denied["permissionDecisionReason"])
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
        transcript = self.transcript()
        transcript.write_text(
            '{"type":"user.message","data":{"content":"fixture"}}\n' * 2000,
        )
        self.compaction_event("start", "current")
        self.hook("preCompact", transcriptPath=str(transcript), trigger="auto")
        checkpoint = plan.parent / "pre-compact-checkpoint.json"
        self.assertLessEqual(checkpoint.stat().st_size, 8 * 1024)
        document = json.loads(checkpoint.read_text())
        self.assertEqual(document["version"], 1)
        self.assertTrue(document["entries"])
        for entry in document["entries"]:
            self.assertEqual(entry, {"role": "user", "text": "fixture"})
        for action in ("preToolUse", "postToolUse", "agentStop"):
            output = self.hook(action, toolName="view", toolArgs={"path": str(plan)})
            self.assertNotIn("AFTER COMPACTION", json.dumps(output))
        self.compaction_event("complete", "different", success=True)
        self.assertEqual(self.hook("agentStop"), {})
        self.assertTrue(checkpoint.is_file())
        self.compaction_event("complete", "current", success=True)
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
        self.compaction_event("start", "old")
        self.compaction_event("complete", "old", success=True)
        self.hook("preCompact", transcriptPath=str(self.transcript()))
        self.assertEqual(self.hook("agentStop"), {})
        self.compaction_event("start", "current")
        self.compaction_event("complete", "current", success=True)
        output = self.hook("agentStop")
        self.assertEqual(output["decision"], "block")
        self.assertIn("AFTER COMPACTION", output["reason"])
        self.assertEqual(self.hook("agentStop"), {})

    def test_completed_compaction_invalidates_skills_before_the_next_edit(self) -> None:
        def edit() -> dict:
            return self.hook("preToolUse", toolName="edit", toolArgs={"path": "app.py"})

        self.read_skills("code-style", "verification")
        self.assertEqual(edit(), {})
        self.compaction_event("start", "current")
        self.hook("preCompact", transcriptPath=str(self.transcript()))
        self.assertEqual(edit(), {})
        self.compaction_event("complete", "current", success=True)
        self.assertEqual(edit()["permissionDecision"], "deny")
        reason = edit()["permissionDecisionReason"]
        self.assertIn("skills/code-style/SKILL.md", reason)
        self.assertIn("skills/verification/SKILL.md", reason)

    def test_compaction_failure_preserves_the_checkpoint(self) -> None:
        plan = self.bind()
        self.compaction_event("start", "failed")
        self.hook("preCompact", transcriptPath=str(self.transcript()))
        checkpoint = plan.parent / "pre-compact-checkpoint.json"
        initial = checkpoint.read_bytes()
        self.transcript({"type": "user.message", "data": {"content": "during"}})
        self.compaction_event("complete", "failed", success=False)
        self.assertEqual(self.hook("agentStop"), {})
        self.assertEqual(checkpoint.read_bytes(), initial)
        self.assertTrue((self.root / ".copilot-recovery" / f"{KEY}.json").is_file())

    def recover_after_damaged_checkpoint(self, damage: str | None) -> None:
        """Damage the checkpoint during compaction, then expect normal recovery.

        None deletes the file, as the recovery prompt tells agents to do.
        """
        plan = self.bind()
        transcript = self.transcript({
            "type": "user.message", "data": {"content": "before save"},
        })
        self.compaction_event("start", "current")
        self.hook("preCompact", transcriptPath=str(transcript))
        checkpoint = plan.parent / "pre-compact-checkpoint.json"
        if damage is None:
            checkpoint.unlink()
        else:
            checkpoint.write_text(damage)
        self.transcript({"type": "user.message", "data": {"content": "during"}})
        self.compaction_event("complete", "current", success=True)
        output = self.hook("preToolUse", toolName="bash")
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn("AFTER COMPACTION", output["permissionDecisionReason"])
        self.assertIn(
            {"role": "user", "text": "during"},
            json.loads(checkpoint.read_text())["entries"],
        )
        self.assertFalse((self.root / ".copilot-recovery" / f"{KEY}.json").exists())

    def test_recovery_survives_a_deleted_checkpoint(self) -> None:
        self.recover_after_damaged_checkpoint(None)

    def test_recovery_survives_an_empty_checkpoint(self) -> None:
        self.recover_after_damaged_checkpoint("")

    def test_recovery_survives_a_corrupt_checkpoint(self) -> None:
        self.recover_after_damaged_checkpoint("{")

    def test_recovery_survives_a_checkpoint_with_the_wrong_shape(self) -> None:
        self.recover_after_damaged_checkpoint('{"entries": 3}')

    def test_compaction_recovery_includes_only_conversation_through_completion(self) -> None:
        plan = self.bind()
        transcript = self.transcript({
            "type": "user.message", "data": {"content": "before save"},
        })
        self.compaction_event("start", "current")
        self.hook("preCompact", transcriptPath=str(transcript))
        checkpoint = plan.parent / "pre-compact-checkpoint.json"
        pending = self.root / ".copilot-recovery" / f"{KEY}.json"
        initial_marker = pending.read_bytes()
        self.transcript(
            {"type": "user.message", "data": {"content": "during compaction"}},
            {"type": "tool.execution_complete", "data": {"content": "x" * (600 * 1024)}},
            {"type": "assistant.message", "data": {"content": "reply during compaction"}},
        )
        self.compaction_event("complete", "current", success=True)
        self.transcript({"type": "user.message", "data": {"content": "after completion"}})
        self.assertEqual(self.hook("agentStop")["decision"], "block")
        final = checkpoint.read_bytes()
        self.assertEqual(json.loads(final)["entries"], [
            {"role": "user", "text": "before save"},
            {"role": "user", "text": "during compaction"},
            {"role": "assistant", "text": "reply during compaction"},
        ])
        self.assertLessEqual(len(final), 8 * 1024)
        pending.write_bytes(initial_marker)
        self.assertEqual(self.hook("agentStop")["decision"], "block")
        self.assertEqual(checkpoint.read_bytes(), final)

    def test_replaced_log_cannot_confirm_compaction(self) -> None:
        self.bind()
        self.compaction_event("start", "current")
        transcript = self.transcript()
        self.hook("preCompact", transcriptPath=str(transcript))
        transcript.rename(transcript.with_suffix(".old"))
        self.compaction_event("start", "current")
        self.compaction_event("complete", "current", success=True)
        self.assertEqual(self.hook("agentStop"), {})

    def test_compaction_complete_during_tool_is_delivered_after_tool(self) -> None:
        plan = self.bind()
        self.compaction_event("start", "current")
        self.hook("preCompact", transcriptPath=str(self.transcript()))
        self.hook("preToolUse", toolName="view", toolArgs={"path": str(plan)})
        self.compaction_event("complete", "current", success=True)
        output = self.hook("postToolUse", toolName="view", toolArgs={"path": str(plan)})
        self.assertIn("AFTER COMPACTION", output["additionalContext"])
        self.assertEqual(self.hook("agentStop"), {})

    def compaction_event(
        self, phase: str, attempt: str, *, success: bool | None = None,
    ) -> None:
        self.transcript({
            "type": f"session.compaction_{phase}",
            "data": {"compactionAttemptId": attempt, "success": success},
        })

    def test_escalation_announcement_and_range_coverage(self) -> None:
        """Only reads covering the entire escalated range release an edit."""
        path = self.home / "code.py"
        self.read_skills("code-style", "verification")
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
        self.read_skills("code-style", "verification")
        self.escalation(target)
        patch = (
            f"*** Begin Patch\n*** Update File: {self.home / 'other.py'}\n"
            f"@@\n-old\n+new\n*** Move to: {target}\n*** End Patch\n"
        )
        for args in ({"input": patch}, patch):
            output = self.hook("preToolUse", toolName="apply_patch", toolArgs=args)
            self.assertEqual(output["permissionDecision"], "deny")
            self.assertIn(str(target), output["permissionDecisionReason"])

    def test_native_ui_edits_need_the_design_skill_in_every_copilot_shape(self) -> None:
        """Copilot's create, edit and patch reach the shared UI gate translated."""
        design = self.home / ".config/claude/skills/design/SKILL.md"
        design.parent.mkdir(parents=True)
        design.write_text("Fixture design\n")
        pages = [design.parent / name for name in ("stages.md", "critique-rubric.md")]
        for page in pages:
            page.write_text(f"Fixture {page.stem}\n")
        self.read_skills("code-style", "verification")
        lib = self.home / "app" / "lib"
        lib.mkdir(parents=True)
        widget = lib / "panel.dart"
        widget.write_text("import 'package:flutter/material.dart';\n")
        ui = "import 'package:flutter/material.dart';\n"
        cases = {
            "create": {"toolName": "create",
                       "toolArgs": {"path": str(lib / "new.dart"), "file_text": ui}},
            "edit": {"toolName": "edit",
                     "toolArgs": {"path": str(lib / "b.dart"), "old_str": "a", "new_str": ui}},
            "edit of a widget file": {"toolName": "edit",
                                      "toolArgs": {"path": str(widget), "old_str": "a", "new_str": "b"}},
            "apply_patch": {"toolName": "apply_patch", "toolArgs": (
                f"*** Begin Patch\n*** Update File: {widget}\n@@\n-a\n+b\n*** End Patch\n")},
        }
        for label, fields in cases.items():
            with self.subTest(label):
                reason = self.hook("preToolUse", **fields)["permissionDecisionReason"]
                self.assertIn("/design/SKILL.md", reason)
        logic = {"toolName": "create",
                 "toolArgs": {"path": str(lib / "scan.dart"), "file_text": "int scan() => 1;\n"}}
        self.assertEqual(self.hook("preToolUse", **logic), {})
        self.read_skills("design")
        reason = self.hook("preToolUse", **cases["create"])["permissionDecisionReason"]
        for page in pages:
            self.assertIn(str(page), reason)
            self.view_file(page, SESSION)
        self.assertEqual(self.hook("preToolUse", **cases["create"]), {})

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
        self.assertIn("ste.md: 1 lines, 14 bytes; unread lines: 1", header)

    def test_invalid_input_is_visible_and_does_not_deadlock(self) -> None:
        """An invalid pre-tool event returns a denial and a diagnostic."""
        completed = subprocess.run(
            [sys.executable, str(ADAPTER), "preToolUse"],
            input='{"sessionId":"../unsafe"}', text=True, capture_output=True,
            env=self.environment, check=True,
        )
        self.assertEqual(json.loads(completed.stdout)["permissionDecision"], "deny")
        self.assertIn("COPILOT ADMISSION HOOK FAILED", completed.stderr)


if __name__ == "__main__":
    unittest.main()
