"""Verify topic selection and read enforcement without touching installed hooks."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

import instruction_state as state
import task_topics as topics


class TopicGateTest(unittest.TestCase):
    """Exercise matched and unrelated actions against an isolated session."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.reference = self.root / "skills"
        self.topic = self.reference / "code-style" / "SKILL.md"
        self.topic.parent.mkdir(parents=True)
        self.topic.write_text("first\nsecond\n")
        for patch in (
            mock.patch.object(topics, "SKILLS", self.reference),
            mock.patch.object(state, "ROOT", self.root / "state"),
            mock.patch.object(state, "sources", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.session = {"session_id": "test", "cwd": str(self.root)}
        self.edit = {**self.session, "tool_name": "Edit", "tool_input": {"file_path": "app.py"}}
        self.read = {**self.session, "tool_name": "Read", "tool_input": {"file_path": str(self.topic)}}
        checks = topics.skill_path("verification")
        checks.parent.mkdir()
        checks.write_text("test policy\n")
        for runtime in ("claude", "codex"):
            event = {**self.read, "tool_input": {"file_path": str(checks)}}
            state.before_tool(event, runtime)
            state.after_tool({**event, "tool_response": checks.read_text()}, runtime)

    def assert_blocked(self, event: dict, runtime: str = "claude") -> None:
        result = state.before_tool(event, runtime)
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn(str(self.topic), result["permissionDecisionReason"])

    def test_require_complete_current_topic_only_for_related_actions(self) -> None:
        for _ in range(6):
            self.assert_blocked(self.edit)
        lookup = {**self.session, "tool_name": "Bash", "tool_input": {"command": "git status"}}
        self.assertIsNone(state.before_tool(lookup, "claude"))
        first = {**self.read, "tool_input": {**self.read["tool_input"], "limit": 1}}
        self.assertIsNone(state.before_tool(first, "claude"))
        state.after_tool({**first, "tool_response": "first\n"}, "claude")
        self.assert_blocked(self.edit)
        self.assertIsNone(state.before_tool(self.read, "claude"))
        state.after_tool({**self.read, "tool_response": self.topic.read_text()}, "claude")
        self.assertIsNone(state.before_tool(self.edit, "claude"))
        self.topic.write_text("changed\n")
        self.assert_blocked(self.edit)
        self.topic.unlink()
        self.assert_blocked(self.edit)

    def test_proactive_read_survives_only_in_its_own_context(self) -> None:
        self.assertIsNone(state.before_tool(self.read, "claude"))
        post = {**self.read, "tool_response": self.topic.read_text()}
        state.after_tool(post, "claude")
        self.assertIsNone(state.before_tool(self.edit, "claude"))
        self.assert_blocked({**self.edit, "session_id": "other"})
        self.assert_blocked(self.edit, "codex")
        # A new read started in the old context must not count in the new one.
        self.topic.write_text("new version\n")
        state.before_tool(self.read, "claude")
        state.startup_status({**self.session, "source": "compact"}, "claude")
        state.after_tool({**self.read, "tool_response": self.topic.read_text()}, "claude")
        self.assert_blocked(self.edit)

    def test_copied_topic_needs_matching_bytes_and_successful_result(self) -> None:
        copy = self.root / "copy" / "code-style" / "SKILL.md"
        copy.parent.mkdir(parents=True)
        read = {**self.session, "tool_name": "exec_command", "tool_input": {"cmd": f"cat {copy}"}}
        for text, code in (("different\n", 0), (self.topic.read_text(), 1)):
            copy.write_text(text)
            state.before_tool(read, "codex")
            state.after_tool({**read, "tool_response": {"exit_code": code, "stdout": text}}, "codex")
            self.assert_blocked(self.edit, "codex")
        state.before_tool(read, "codex")
        state.after_tool({**read, "tool_response": {"exit_code": 0, "stdout": copy.read_text()}}, "codex")
        self.assertIsNone(state.before_tool(self.edit, "codex"))

    def test_routes_additive_topics_and_keeps_unrelated_tasks_free(self) -> None:
        cases = [
            ("apply_patch", {"command": "*** Update File: README.md\n*** Move to: ui.tsx\n"},
             {"code-style", "verification", "design"}),
            ("Write", {"file_path": str(topics.GUIDES_ROOT / "subject/README.md")}, {"guides"}),
            ("Write", {"file_path": "docs/guides/README.md"}, set()),
            ("Bash", {"command": "git status && git -C 'another repo' commit -m 'fix: demo'"},
             {"git", "reviews"}),
            ("Bash", {"command": "echo 'git merge branch' && git branch --show-current"}, set()),
            ("Bash", {"command": "~/.copilot/bin/agent-lock acquire bench"}, {"locks"}),
            ("Bash", {"command": "agent-lock release bench"}, set()),
            ("functions.add_pr_review_comment", {}, {"reviews"}),
            ("create_session", {}, {"orchestration", "delegation"}),
            ("functions.bash", {"command": "agent-lock run target -- cargo test && git add ."},
             {"locks", "rust", "verification", "git"}),
            ("Agent", {"subagent_type": "complex-code-reviewer"},
             {"code-style", "verification", "reviews", "delegation"}),
            ("exec_command", {"cmd": "python3 /bin/agent_check.py run"},
             {"agent-evidence", "verification"}),
            ("apply_patch", "*** Update File: config/claude/hooks/test.py\n*** Move to: lib.rs\n",
             {"agent-controls", "code-style", "rust", "verification"}),
            ("Write", {"file_path": "plan.md"}, {"session"}),
        ]
        for name, args, expected in cases:
            with self.subTest(tool=name, args=args):
                event = {**self.session, "tool_name": name, "tool_input": args}
                self.assertEqual(topics.required_topics(event), expected)

    def test_native_ui_sources_require_design_and_their_logic_does_not(self) -> None:
        widget = self.root / "lib" / "panel.dart"
        planner = self.root / "lib" / "scan.dart"
        widget.parent.mkdir(parents=True)
        widget.write_text("import 'package:flutter/material.dart';\nclass Panel {}\n")
        planner.write_text("import 'dart:math';\nint scan() => 1;\n")
        code = {"code-style", "verification"}
        cases = [
            ("Edit", {"file_path": str(widget), "new_string": "x"}, code | {"design"}),
            ("Edit", {"file_path": str(planner), "new_string": "x"}, code),
            ("Write", {"file_path": str(self.root / "new.dart"),
                       "content": "import 'package:flutter/widgets.dart';\n"}, code | {"design"}),
            ("MultiEdit", {"file_path": str(self.root / "Screen.kt"),
                           "edits": [{"new_string": "import androidx.compose.material3.Text"}]},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "View.swift"), "content": "import SwiftUI\n"},
             code | {"design"}),
            ("Write", {"file_path": str(self.root / "Model.swift"), "content": "import Foundation\n"},
             code),
            ("Write", {"file_path": str(self.root / "app/src/main/res/layout/main.xml")}, {"design"}),
            ("Write", {"file_path": str(self.root / "app/src/main/res/values/strings.xml")}, set()),
        ]
        for name, args, expected in cases:
            with self.subTest(tool=name, args=args):
                event = {**self.session, "tool_name": name, "tool_input": args}
                self.assertEqual(topics.required_topics(event), expected)

    def test_every_skill_requires_current_complete_bytes_in_each_context(self) -> None:
        calls = {
            "Edit": {"file_path": "config/claude/hooks/tool.py"},
            "Write": {"file_path": str(topics.GUIDES_ROOT / "sample/index.md")},
            "Agent": {"subagent_type": "complex-code-reviewer"},
            "create_session": {},
            "apply_patch": "*** Update File: page.tsx\n*** Move to: app.rs\n",
            "Bash": {"command": "agent-lock run bench -- git commit && python3 agent_check.py run"},
            "MultiEdit": {"file_path": "plan.md"},
        }
        session = {**self.session, "session_id": "matrix"}
        events = [{**session, "tool_name": tool, "tool_input": args} for tool, args in calls.items()]
        skills = set().union(*(topics.required_topics(event) for event in events))
        self.assertEqual(skills, topics.TOPICS)
        for name in skills:
            path = topics.skill_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{name}\nbody\n")

        for name in sorted(skills):
            with self.subTest(skill=name):
                path = topics.skill_path(name)
                action = next(event for event in events if name in topics.required_topics(event))

                def blocked() -> None:
                    result = state.before_tool(action, "claude")
                    self.assertEqual(result["permissionDecision"], "deny")
                    self.assertIn(str(path), result["permissionDecisionReason"])

                def deliver(offset: int, text: str) -> None:
                    request = {**session, "tool_name": "Read", "tool_input": {
                        "file_path": str(path), "offset": offset, "limit": 1,
                    }}
                    state.before_tool(request, "claude")
                    state.after_tool({**request, "tool_response": text}, "claude")

                blocked()
                deliver(1, f"{name}\n")
                blocked()
                path.write_text(f"{name}\nchanged\n")
                deliver(2, "changed\n")
                blocked()
                deliver(1, f"{name}\n")
        for event in events:
            self.assertIsNone(state.before_tool(event, "claude"))
        state.startup_status({**session, "source": "compact"}, "claude")
        for event in events:
            result = state.before_tool(event, "claude")
            for name in topics.required_topics(event):
                self.assertIn(str(topics.skill_path(name)), result["permissionDecisionReason"])
