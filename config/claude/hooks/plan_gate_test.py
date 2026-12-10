"""The plan gate clears only on verified, gap-free coverage of the current plan."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import plan_gate  # noqa: E402
import plan_state  # noqa: E402

SESSION = "plan-gate-test"
PLAN_TEXT = "".join(f"line {number}\n" for number in range(1, 11))


def load_pre_tool_use():
    path = Path(__file__).with_name("pre-tool-use.py")
    spec = importlib.util.spec_from_file_location("pre_tool_use_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PlanGateTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        patcher = mock.patch.object(plan_state, "GATES", root / "gates")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.plan = root / "plan.md"
        self.plan.write_text(PLAN_TEXT)
        binding_patcher = mock.patch.object(plan_gate, "plan_for", return_value=self.plan)
        binding_patcher.start()
        self.addCleanup(binding_patcher.stop)
        plan_state.arm_gate(SESSION, self.plan, "compact", None)
        self.hook = load_pre_tool_use()

    def pre(self, tool_input: dict, name: str = "Read") -> str:
        event = {"session_id": SESSION, "tool_name": name, "tool_input": tool_input}
        output = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))),
            mock.patch.object(sys, "stdout", output),
        ):
            self.hook.main()
        return output.getvalue()

    def read(self, first: int, limit: int, text: str | None = None) -> None:
        tool_input = {"file_path": str(self.plan), "offset": first, "limit": limit}
        self.assertEqual(self.pre(tool_input), "")
        lines = self.plan.read_text().splitlines(keepends=True)
        returned = "".join(lines[first - 1:first - 1 + limit]) if text is None else text
        plan_gate.verify_read(
            {
                "session_id": SESSION,
                "tool_name": "Read",
                "tool_input": tool_input,
                "tool_response": returned,
            },
            "claude",
        )

    def armed(self) -> bool:
        return plan_state.load_gate(SESSION) is not None

    def test_path_mention_does_not_clear_gate(self) -> None:
        output = self.pre({"command": f"rg -n Beam {self.plan}"}, "Bash")
        self.assertIn("deny", output)
        self.assertTrue(self.armed())

    def test_partial_read_keeps_gate_and_names_unread_lines(self) -> None:
        self.read(1, 4)
        self.assertTrue(self.armed())
        self.assertIn("Unread lines: 5-10", self.pre({"command": "ls"}, "Bash"))

    def test_consecutive_chunks_clear_gate(self) -> None:
        self.read(1, 4)
        self.read(5, 6)
        self.assertFalse(self.armed())

    def test_mismatched_text_does_not_count(self) -> None:
        self.read(1, 10, text="line 1\n")
        self.assertTrue(self.armed())

    def test_edit_between_chunks_restarts_coverage(self) -> None:
        self.read(1, 4)
        self.plan.write_text(PLAN_TEXT + "line 11\n")
        self.read(5, 7)
        self.assertTrue(self.armed())
        self.read(1, 11)
        self.assertFalse(self.armed())

    def test_limit_still_requires_full_read(self) -> None:
        self.plan.write_text("x" * (plan_gate.PLAN_MAX_BYTES - 1) + "\n")
        denied = self.pre({"command": "pwd"}, "Bash")
        self.assertIn("Unread lines: 1-1", denied)
        self.assertNotIn("Compact", denied)
        self.read(1, 1)
        self.assertFalse(self.armed())

    def test_oversized_plan_blocks_full_reads_and_requires_compaction(self) -> None:
        self.plan.write_text("x\n" * (plan_gate.PLAN_MAX_BYTES // 2) + "x")
        for args, name in (
            ({"file_path": str(self.plan)}, "Read"),
            ({"file_path": str(self.plan), "limit": 8_000}, "Read"),
            ({"command": f"cat {self.plan}"}, "Bash"),
            ({"command": "pwd"}, "Bash"),
        ):
            with self.subTest(name=name, args=args):
                denied = self.pre(args, name)
                self.assertIn("56,001 bytes, over the 56,000-byte limit", denied)
                self.assertIn(f"Compact {self.plan} first", denied)
                self.assertNotIn("Unread lines", denied)
        self.assertEqual(self.pre({"file_path": str(self.plan), "limit": 1}), "")
        preview = plan_gate.prefix_command(self.plan)
        self.assertEqual(self.pre({"cmd": preview}, "exec_command"), "")
        self.assertIn("deny", self.pre({"cmd": preview + "; pwd"}, "exec_command"))
        self.assertNotIn("pending", plan_state.load_gate(SESSION))

    def test_compaction_only_updates_the_plan_then_requires_a_new_full_read(self) -> None:
        self.plan.write_text("x" * (plan_gate.PLAN_MAX_BYTES + 1))
        gate = plan_state.load_gate(SESSION)
        gate.update(armed_at=0, denials=plan_state.GATE_MAX_DENIALS)
        plan_gate.save_gate(SESSION, gate)

        replacement = (
            f"{plan_gate.replace_header(SESSION)}\n{PLAN_TEXT}{plan_gate.PLAN_INPUT_END}"
        )
        chained = f"{replacement}\npwd\n{plan_gate.PLAN_INPUT_END}"
        self.assertIn("deny", self.pre({"cmd": chained}, "exec_command"))
        self.assertIn("deny", self.pre({"file_path": "other", "content": PLAN_TEXT}, "Write"))
        self.assertEqual(self.pre({"cmd": replacement}, "exec_command"), "")
        self.assertEqual(self.pre({
            "file_path": str(self.plan), "content": PLAN_TEXT,
        }, "Write"), "")

        self.plan.write_text(PLAN_TEXT)
        self.assertIn("Unread lines: 1-10", self.pre({"command": "pwd"}, "Bash"))
        self.read(1, 10)
        self.assertFalse(self.armed())

    def test_oversized_write_cannot_drop_a_live_decision(self) -> None:
        decision = "## Decisions\n<!-- decision-records:v1 -->\n- D-review | user: msg-1 | Reviewed only\n"
        self.plan.write_text(decision + "## History\n" + "x" * plan_gate.PLAN_MAX_BYTES)
        write = {"file_path": str(self.plan), "content": PLAN_TEXT}
        self.assertIn("deny", self.pre(write, "Write"))
        with mock.patch.object(plan_gate, "plan_for", return_value=self.plan):
            with self.assertRaisesRegex(SystemExit, "D-review"):
                plan_gate.replace_plan(SESSION, PLAN_TEXT)
            plan_gate.replace_plan(SESSION, decision)
        self.assertEqual(self.plan.read_text(), decision)

    def test_replacement_rejects_plan_from_a_wrong_binding(self) -> None:
        original = "x" * (plan_gate.PLAN_MAX_BYTES + 1)
        self.plan.write_text(original)
        other = self.plan.with_name("other-plan.md")
        other.write_text(original)
        with mock.patch.object(plan_gate, "plan_for", return_value=other):
            self.assertIn("deny", self.pre({
                "file_path": str(self.plan), "content": PLAN_TEXT,
            }, "Write"))
            with self.assertRaisesRegex(SystemExit, "No oversized regular plan"):
                plan_gate.replace_plan(SESSION, PLAN_TEXT)
        self.assertEqual(self.plan.read_text(), original)
        self.assertEqual(other.read_text(), original)

    def test_invalid_or_oversized_replacement_preserves_original(self) -> None:
        original = "x" * (plan_gate.PLAN_MAX_BYTES + 1)
        self.plan.write_text(original)
        with mock.patch.object(plan_gate, "plan_for", return_value=self.plan):
            for replacement in ("", "x" * (plan_gate.PLAN_MAX_BYTES + 1)):
                with self.subTest(size=len(replacement)):
                    with self.assertRaisesRegex(
                        SystemExit, "nonempty and at most 56,000 bytes",
                    ):
                        plan_gate.replace_plan(SESSION, replacement)
                    self.assertEqual(self.plan.read_text(), original)


if __name__ == "__main__":
    unittest.main()
