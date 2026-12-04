import unittest

from plan_decisions import compare


class PlanDecisionsTest(unittest.TestCase):
    section = "## Decisions\n<!-- decision-records:v1 -->\n"
    original = section + "- D-land | user: msg-1 | Reviewed fast-forward only\n"

    def test_compaction_preserves_decisions_not_history(self) -> None:
        compare(self.original + "## History\nold notes", self.original)
        compare("## Decisions\nUnstructured legacy notes", self.original)

    def test_dropped_or_reworded_decision_fails(self) -> None:
        for after in ("", self.original.replace("Reviewed ", ""), self.original * 2):
            with self.subTest(after=after), self.assertRaises(ValueError):
                compare(self.original, after)

    def test_sourced_supersession_is_not_an_agent_choice(self) -> None:
        after = self.section + "- D-stop | user: msg-2 | replaces: D-land | No fast-forward\n"
        compare(self.original, after)
        with self.assertRaisesRegex(ValueError, "D-land"):
            compare(self.original, after.replace("user:", "agent:"))
