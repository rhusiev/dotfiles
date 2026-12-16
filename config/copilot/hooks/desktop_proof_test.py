import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop_proof


class DesktopProofTest(unittest.TestCase):
    def test_completion_may_name_another_input_in_the_same_steered_task(self) -> None:
        for dispatch, completion, delivery, team, expected in (
            ("first", "steer", "steering", "one", True),
            ("steer", "first", "steering", "one", True),
            ("middle", "steer", "steering", "one", True),
            ("other-parent", "first", "steering", "one", False),
            ("steer", "first", "queued", "one", False),
            ("first", "steer", "steering", "two", False),
            ("steer", "unknown", "steering", "one", False),
        ):
            with self.subTest(dispatch=dispatch, completion=completion, delivery=delivery, team=team):
                state = {"first": True, "matches": 0}

                def event(kind: str, data: dict, **fields: str) -> None:
                    desktop_proof.observe(
                        state, {"type": kind, "data": data, **fields}, "send_session_message",
                        lambda d: d["messageId"] == dispatch, lambda _: 1.0,
                    )

                base = {"hasSubmittedTask": True, "parentAgentTaskId": "parent", "interactionId": "one"}
                event("user.message", {**base, "messageId": "first", "delivery": "idle"})
                event("user.message", {**base, "messageId": "middle", "delivery": "steering"})
                event("user.message", {**base, "messageId": "steer", "interactionId": team, "delivery": delivery})
                if dispatch == "other-parent":
                    event("user.message", {**base, "messageId": dispatch, "delivery": "steering",
                                           "parentAgentTaskId": "other"})
                event("assistant.message", {"originatingMessageId": completion, "interactionId": team,
                                            "phase": "final_answer", "toolRequests": [],
                                            "turnId": "last"}, id="reply")
                event("assistant.turn_end", {"turnId": "last"}, parentId="reply")
                self.assertEqual(bool(state.get("ended_reply")), expected)
                event("assistant.message", {"originatingMessageId": completion, "interactionId": team,
                                            "toolRequests": [{"name": "task_complete", "toolCallId": "finish"}]})
                event("tool.execution_complete", {"interactionId": team, "toolCallId": "finish",
                                                  "success": True}, id="result")
                self.assertFalse(state.get("done"))
                event("session.task_complete", {"success": True}, parentId="result")
                self.assertEqual(bool(state.get("done")), expected)

    def test_scan_resumes_and_rejects_replaced_or_incomplete_evidence(self) -> None:
        def line(kind: str, **fields: object) -> bytes:
            return (json.dumps({"type": kind, "data": fields}) + "\n").encode()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            header = line("session.start", sessionId="child")
            delivery = line("user.message", content="secret fixture", interactionId="turn", messageId="msg")
            path.write_bytes(header + delivery)
            slot = {"task": "send_session_message"}

            def scan() -> tuple[dict, str]:
                return desktop_proof.scan(
                    path, slot, "child", "secret fixture",
                    lambda data: data.get("content") == "secret fixture", lambda _: 1.0,
                )

            with patch.object(desktop_proof, "SCAN_BYTES", len(header)):
                self.assertIn("incomplete", scan()[1])
                self.assertEqual(scan()[0]["matches"], 1)
            with path.open("ab") as stream:
                stream.write(b'{"type"')
            self.assertFalse(scan()[0])
            self.assertNotIn("secret fixture", json.dumps(slot))
            path.write_bytes(header + delivery.replace(b"secret fixture", b"absent fixture"))
            self.assertEqual(scan()[0]["matches"], 0)
            rotated = path.with_suffix(".new")
            rotated.write_bytes(header.replace(b"child", b"other") + delivery)
            rotated.replace(path)
            self.assertFalse(scan()[0])
