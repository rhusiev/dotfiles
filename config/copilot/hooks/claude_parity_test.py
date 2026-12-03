"""Exercise Copilot hook behavior without touching real session state."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ADAPTER = Path(__file__).with_name("claude-parity.py")
SHARED_HOOKS = Path(os.environ.get(
    "HOOK_TEST_SHARED_HOOKS", Path(__file__).resolve().parents[2] / "claude/hooks",
))
SESSION = "00000000-0000-4000-8000-000000000001"
KEY = f"copilot-{SESSION}"


class ClaudeParityTest(unittest.TestCase):
    """Test lifecycle, gates, translations, and explicit failure diagnostics."""

    def setUp(self) -> None:
        """Build a private home with the real shared hook implementations."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name).resolve()
        self.environment = {**os.environ, "HOME": str(self.home)}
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
            [sys.executable, str(ADAPTER), action],
            input=json.dumps(event), text=True, capture_output=True,
            env=self.environment, check=True,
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
        ):
            with self.subTest(tool=tool, args=args):
                result = self.hook("preToolUse", toolName=tool, toolArgs=args,
                                   agentId="nested")
                self.assertEqual(result.get("permissionDecision"), "deny")
        for command in (
            'agent-worker run oc "Explain codex exec"',
            "cat ~/.config/agent-caps.json",
        ):
            result = self.hook("preToolUse", toolName="bash", agentId="nested",
                               toolArgs={"command": command})
            self.assertEqual(result, {})

    def test_native_agent_calls_check_the_copilot_ledger(self) -> None:
        def pre_tool(tool: str, **args: str) -> dict:
            return self.hook("preToolUse", toolName=f"functions.{tool}",
                             toolArgs=args, agentId="nested")

        missing = pre_tool("task")
        self.assertIn("ask the user to configure agent caps", missing["permissionDecisionReason"])
        (self.home / ".config/agent-caps.json").write_text(json.dumps({"copilot": 1}))
        self.assertEqual(pre_tool("task"), {})
        ledger = Path(SHARED_HOOKS).parent / "bin/agent-slots"
        result = subprocess.run(
            [sys.executable, str(ledger), "take", "copilot", "held", "test"],
            env=self.environment, capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout.strip(), "take: held")
        for result in (pre_tool("task"), pre_tool("write_agent", agent_id="other")):
            self.assertEqual(result.get("permissionDecision"), "deny")
            self.assertIn("copilot 1/1 busy", result["permissionDecisionReason"])
        self.assertEqual(pre_tool("write_agent", agent_id="held"), {})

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
