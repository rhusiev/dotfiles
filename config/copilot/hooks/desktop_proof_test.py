import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop_proof


class DesktopProofTest(unittest.TestCase):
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
