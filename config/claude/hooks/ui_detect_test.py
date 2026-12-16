"""Tests for the UI detector: source rules, rendered rules and the hook."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).parent
sys.path.insert(0, str(HOOKS))

from ui_detect import check_target  # noqa: E402
from ui_source_checks import check_source  # noqa: E402

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None

SLOPPY_CSS = """
h1 { font-family: Inter, sans-serif; letter-spacing: -0.06em; }
.a { background: linear-gradient(90deg, #7c3aed, #ec4899); background-clip: text; }
.b { border-radius: 12px; border-left: 4px solid teal; }
.c { border: 1px solid #ddd; box-shadow: 0 8px 32px rgba(0,0,0,.1); }
.d { box-shadow: 6px 6px 0 black; border-radius: 32px; backdrop-filter: blur(8px); }
.e { font-size: 0.6rem; text-align: justify; transition: all .2s; }
.f:focus { outline: none; }
.g { animation: bounce 1s; }
"""

CLEAN_CSS = """
body { font-family: "Source Serif 4", serif; font-size: 1rem; }
.card { border-radius: 8px; border: 1px solid #ddd; }
.pill { border-radius: 999px; }
.a:focus { outline: none; box-shadow: 0 0 0 2px blue; }
/* text-align: justify; */
.b { background: linear-gradient(#fff, #eee); transition: opacity .2s; }
.c { animation-timing-function: cubic-bezier(.2, .8, .2, 1); }
"""

BROKEN_PAGE = """<!doctype html><meta name="viewport" content="width=device-width">
<style>
body { margin: 16px; font: 16px/1.5 serif }
.pale { color: #bbb }
.small { font-size: 9px }
.wide { width: 2000px }
.card { border: 1px solid; border-radius: 8px; padding: 16px; height: 100px }
button.tiny { width: 16px; height: 16px; padding: 0 }
.hidden { opacity: 0 }
</style>
<h1>Title</h1><h3>Skipped</h3>
<p class="pale">Pale text</p><p class="small">Small text</p>
<div class="wide">wide</div>
<div class="card"><div class="card">nested</div></div>
<button class="tiny"></button>
<img src="missing.png" alt="x">
<p class="hidden">{long}</p>
<script>missingFunction()</script>
""".replace("{long}", "Hidden words. " * 8)

CLEAN_PAGE = """<!doctype html><meta name="viewport" content="width=device-width">
<style>body { margin: 24px; font: 16px/1.5 serif; max-width: 60ch }</style>
<h1>Title</h1><h2>Section</h2><p>A short paragraph that reads well.</p>
<button style="padding: 8px 16px">Save</button>
"""


HANGING_PAGE = "<p>x</p><script>setTimeout(() => { for (;;) {} }, 100)</script>"
MARKER = "UI_DETECT_TEST_MARKER"


def processes_with(marker: str) -> list[int]:
    """Return the processes that inherited `marker` in their environment."""
    found = []
    for environ in Path("/proc").glob("[0-9]*/environ"):
        pid = int(environ.parent.name)
        try:
            if pid != os.getpid() and marker.encode() in environ.read_bytes():
                found.append(pid)
        except OSError:
            continue
    return found


def rules(findings: list) -> set[str]:
    return {finding.rule for finding in findings}


class SourceTest(unittest.TestCase):
    def test_generic_styles_are_reported(self) -> None:
        self.assertEqual(
            rules(check_source(SLOPPY_CSS, ".css")),
            {
                "default-font", "crushed-tracking", "purple-gradient",
                "gradient-text", "side-stripe", "border-plus-shadow",
                "hard-shadow", "large-radius", "frosted-glass", "tiny-text",
                "justified-text", "transition-all", "no-focus-ring",
                "bounce-easing",
            },
        )

    def test_ordinary_styles_are_clean(self) -> None:
        pointer_only = ".d:focus:not(:focus-visible) { outline: none }"
        self.assertEqual(check_source(CLEAN_CSS + pointer_only, ".css"), [])

    def test_large_text_without_braces_is_matched_in_linear_time(self) -> None:
        text = "<style>.a { color: red }</style>" + "word " * 200_000
        started = time.monotonic()

        check_source(text, ".html")

        self.assertLess(time.monotonic() - started, 2)

    def test_globs_do_not_open_a_comment(self) -> None:
        text = 'accept="image/*"\n<b style="font-size: 9px"></b>\n/* note */'

        self.assertEqual(rules(check_source(text, ".tsx")), {"tiny-text"})

    def test_zoom_block_and_identifiers(self) -> None:
        text = '<meta content="maximum-scale=1.0">{streamlineData}'

        self.assertEqual(rules(check_source(text, ".tsx")), {"zoom-disabled"})

    def test_repeats_are_counted_and_bad_numbers_skipped(self) -> None:
        text = ".a{text-align:justify}\n.b{text-align:justify}\n.c{font-size:..px}"

        [finding] = check_source(text, ".css")

        self.assertEqual(finding.count, 2)

    def test_copy_is_checked_in_markup_only(self) -> None:
        text = "<p>Supercharge your day" + " — " * 8 + "</p>"

        self.assertEqual(
            rules(check_source(text, ".tsx")), {"marketing-copy", "em-dashes"}
        )
        self.assertEqual(check_source(text, ".css"), [])

    def test_tailwind_and_inline_styles_are_reported(self) -> None:
        text = '<div class="from-violet-500" style="font-size: 9px">x</div>'

        self.assertEqual(
            rules(check_source(text, ".html")), {"purple-gradient", "tiny-text"}
        )


@unittest.skipUnless(HAS_PLAYWRIGHT, "needs Python Playwright and Chromium")
class PageTest(unittest.TestCase):
    def check(self, html: str) -> tuple[list, list[str]]:
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "page.html"
            page.write_text(html)
            return check_target(str(page))

    def test_broken_page_is_measured(self) -> None:
        findings, _ = self.check(BROKEN_PAGE)

        self.assertLessEqual(
            {
                "low-contrast", "tiny-text", "page-overflow", "nested-cards",
                "small-target", "unnamed-control", "broken-image",
                "hidden-content", "script-error", "skipped-heading",
            },
            rules(findings),
        )

    def test_local_page_cannot_reach_the_network(self) -> None:
        requests: list[bytes] = []
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        server.settimeout(0.1)
        port = server.getsockname()[1]
        self.check(
            f"<img src='http://127.0.0.1:{port}/a'><script>"
            f"fetch('http://localhost:{port}/b');"
            f"new WebSocket('ws://127.0.0.1:{port}/c');</script>"
        )

        with contextlib.suppress(TimeoutError):
            requests.append(server.accept()[0].recv(100))
        self.assertEqual(requests, [])

    def test_local_page_sends_no_udp(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
            # A routed address, because browsers do not use loopback for WebRTC
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
            probe.close()
            server.bind((address, 0))
            server.settimeout(0.5)
            stun = f"stun:{address}:{server.getsockname()[1]}"
            self.check(
                "<script>const c = new RTCPeerConnection("
                f"{{iceServers: [{{urls: '{stun}'}}]}}); c.createDataChannel('x');"
                "c.createOffer().then(o => c.setLocalDescription(o));</script>"
            )

            with self.assertRaises(TimeoutError):
                server.recv(100)

    @unittest.skipUnless(Path("/proc/self/environ").exists(), "needs /proc")
    def test_a_stuck_page_leaves_no_process(self) -> None:
        for killed_parent in (False, True):
            with self.subTest(killed_parent=killed_parent):
                marker = f"{MARKER}={os.getpid()}-{killed_parent}"
                name, value = marker.split("=")
                with tempfile.TemporaryDirectory() as directory:
                    page = Path(directory) / "page.html"
                    page.write_text(HANGING_PAGE)
                    run = subprocess.Popen(
                        [sys.executable, str(HOOKS / "ui_detect.py"), str(page)],
                        env={**os.environ, name: value, "UI_DETECT_TIMEOUT_S": "8"},
                        stdout=subprocess.PIPE,
                        text=True,
                    )
                    if killed_parent:
                        time.sleep(4)  # let the browser reach the endless loop
                        run.kill()
                    output, _ = run.communicate(timeout=60)
                    deadline = time.monotonic() + 15
                    while processes_with(marker) and time.monotonic() < deadline:
                        time.sleep(0.5)  # the browser needs a moment to exit

                self.assertEqual(processes_with(marker), [])
                if not killed_parent:
                    self.assertIn("no result in 8 s", output)

    def test_highlights_and_named_controls_are_not_faults(self) -> None:
        findings, _ = self.check(
            '<body style="margin: 24px"><p>A <mark>marked</mark> word</p>'
            '<input type="submit" style="height: 30px">'
            '<button style="padding: 8px 16px"><svg width="24" height="24">'
            "<title>Close</title></svg></button>"
        )

        self.assertEqual(rules(findings) & {"cramped-padding", "unnamed-control"}, set())

    def test_blocked_remote_resources_are_named_not_blamed(self) -> None:
        findings, notes = self.check(
            '<script src="https://cdn.example/lib.js"></script>'
            '<img src="https://img.example/a.png" alt="a">'
            "<script>lib.start()</script>"
        )

        self.assertEqual(rules(findings) & {"script-error", "broken-image"}, set())
        self.assertIn("cdn.example, img.example", notes[0])

    def test_clean_page_has_no_findings(self) -> None:
        self.assertEqual(self.check(CLEAN_PAGE), ([], []))


class CommandTest(unittest.TestCase):
    def test_exit_status_tells_clean_findings_and_not_run_apart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for name, content, expected in (
                ("clean.css", ".a {}", 0),
                ("bad.css", ".a { text-align: justify }", 1),
                ("gone.css", None, 2),
            ):
                path = Path(directory) / name
                if content:
                    path.write_text(content)

                result = subprocess.run(
                    [sys.executable, str(HOOKS / "ui_detect.py"), str(path)],
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.returncode, expected, name)


class HookTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def run_hook(self, event: object) -> str:
        result = subprocess.run(
            [sys.executable, str(HOOKS / "ui_detect.py"), "--hook"],
            input=json.dumps(event),
            env={**os.environ, "XDG_STATE_HOME": str(self.root / "state")},
            capture_output=True,
            text=True,
            check=True,
        )
        if not result.stdout:
            return ""
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def edit(self, name: str, content: str) -> str:
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(content)
        return self.run_hook(
            {"session_id": "s", "cwd": str(self.root), "tool_input": {"file_path": name}}
        )

    def test_finding_is_reported_once_until_it_returns(self) -> None:
        bad = ".a { text-align: justify }"

        self.assertIn("justified-text [line 1]", self.edit("a.css", bad))
        self.assertEqual(self.edit("a.css", "\n" + bad), "")
        self.assertEqual(self.edit("a.css", ".a {}"), "")
        self.assertIn("justified-text", self.edit("a.css", bad))

    def test_another_place_with_the_same_fault_is_reported(self) -> None:
        one = ".a{text-align:justify}"
        self.edit("a.css", one)

        self.assertIn("(2 places)", self.edit("a.css", one + "\n.b" + one[2:]))

    @unittest.skipUnless(HAS_PLAYWRIGHT, "needs Python Playwright and Chromium")
    def test_a_second_bad_element_with_the_same_tag_is_reported(self) -> None:
        pale = '<p style="color: #ccc">{}</p>'
        self.edit("a.html", pale.format("First"))

        report = self.edit("a.html", pale.format("First") + pale.format("Second"))

        self.assertIn("`Second`", report)
        self.assertNotIn("`First`", report)

    @unittest.skipUnless(HAS_PLAYWRIGHT, "needs Python Playwright and Chromium")
    def test_like_elements_share_a_line(self) -> None:
        pale = '<p style="color: #ccc">{}</p>'

        report = self.edit("a.html", "".join(map(pale.format, "abc")))

        self.assertEqual(report.count("low-contrast"), 1)
        self.assertIn("(+2 more like it)", report)

    @unittest.skipUnless(HAS_PLAYWRIGHT, "needs Python Playwright and Chromium")
    def test_a_second_identical_element_is_reported(self) -> None:
        button = '<button class="icon" style="width: 30px; height: 30px"></button>'
        self.edit("a.html", button)

        self.assertIn("(2 places)", self.edit("a.html", button * 2))

    @unittest.skipUnless(HAS_PLAYWRIGHT, "needs Python Playwright and Chromium")
    def test_a_second_script_error_is_not_hidden_by_the_first(self) -> None:
        page = "<script>first()</script>{}"
        self.edit("a.html", page.format("<script>second()</script>"))

        report = self.edit("a.html", page.format("<script>third()</script>"))

        self.assertIn("third is not defined", report)

    def test_damaged_state_does_not_stop_checks(self) -> None:
        self.edit("a.css", ".a {}")
        record = self.root / "state" / "ui-detect" / "s.json"
        for damaged in ("{}}", "[]"):
            record.write_text(damaged)
            self.assertIn("justified-text", self.edit("a.css", ".a{text-align:justify}"))

    def test_project_under_a_generated_name_is_checked(self) -> None:
        self.root = self.root / "build"
        self.root.mkdir()

        self.assertIn("justified-text", self.edit("a.css", ".a{text-align:justify}"))

    @unittest.skipUnless(HAS_PLAYWRIGHT, "needs Python Playwright and Chromium")
    def test_html_edit_is_rendered(self) -> None:
        report = self.edit("a.html", '<p style="color: #ccc">Pale</p>')

        self.assertIn("low-contrast [p]", report)

    def test_other_and_generated_files_are_ignored(self) -> None:
        bad = ".a { text-align: justify }"

        self.assertEqual(self.edit("a.py", bad), "")
        self.assertEqual(self.edit("dist/a.css", bad), "")

    def test_a_broken_event_is_reported_not_raised(self) -> None:
        self.assertIn("was not checked", self.run_hook(["not an object"]))


if __name__ == "__main__":
    unittest.main()
