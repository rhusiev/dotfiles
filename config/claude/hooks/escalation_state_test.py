"""Tests for reader escalation parsing and path resolution."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import escalation_state as state

READER_STOP = Path(__file__).parent / "reader-stop.py"


class ParseBlockTest(unittest.TestCase):
    def test_heading_forms_open_a_block(self) -> None:
        for header in ("## 4. ESCALATE", "4. **ESCALATE**", "**ESCALATE:**"):
            with self.subTest(header=header):
                message = f"Answer\n{header}\n- /tmp/a.txt:10-20 - unclear"

                entries = state.parse_block(message)

                self.assertEqual(
                    [(e["path"], e["start"], e["end"]) for e in entries or []],
                    [("/tmp/a.txt", 10, 20)],
                )

    def test_prose_sentence_is_not_a_block(self) -> None:
        message = "1. Escalate the question to the owner\n- /tmp/a.txt:1-2 - x"

        self.assertIsNone(state.parse_block(message))

    def test_timestamp_is_not_a_path(self) -> None:
        message = "ESCALATE:\n- [11-20T01:41-06:01] unclear\n- notes.md:3 - why"

        entries = state.parse_block(message)

        self.assertEqual([e["path"] for e in entries or []], ["notes.md"])


class ResolveTest(unittest.TestCase):
    def test_relative_path_matches_a_mentioned_absolute_path(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            target = Path(root, "artifacts", "chunks", "a.txt")
            message = f"Read {target}:1-9 in full."

            resolved = state.resolve("chunks/a.txt", "/nonexistent-cwd", message)

            self.assertEqual(resolved, str(target.resolve()))

    def test_ambiguous_suffix_falls_back_to_cwd(self) -> None:
        message = "/x/one/a.txt and /x/two/a.txt"

        resolved = state.resolve("a.txt", "/nonexistent-cwd", message)

        self.assertEqual(resolved, str(Path("/nonexistent-cwd/a.txt").resolve()))


class ReaderStopTest(unittest.TestCase):
    def test_refusal_asks_for_the_complete_answer(self) -> None:
        event = {
            "agent_type": "careful-reader",
            "session_id": "test",
            "last_assistant_message": "An answer with no block",
        }

        result = subprocess.run(
            [sys.executable, str(READER_STOP)],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            check=True,
        )

        reason = json.loads(result.stdout)["reason"]
        self.assertIn("resend your complete answer", reason)


if __name__ == "__main__":
    unittest.main()
