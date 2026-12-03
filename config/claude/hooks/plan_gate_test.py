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


if __name__ == "__main__":
    unittest.main()
