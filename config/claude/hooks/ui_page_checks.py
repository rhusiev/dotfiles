"""Render a page in headless Chromium and measure what source matching cannot.

The hook runs a local file's scripts unasked, so that file renders without network.
Where `unshare` can create one, the browser also gets an empty network namespace.
Without it only Chromium's own settings block the network, and they are not a
guarantee. A URL given by hand has network access. The Chromium sandbox is on for
both

The browser runs in a child process (this file as a script), because a page script
that never yields blocks Playwright with no timeout of its own. The child also
ends itself at the deadline, in case its parent was killed first
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).parent))

from ui_findings import Finding, merged  # noqa: E402

VIEWPORTS = {"desktop": (1280, 800), "phone": (390, 844)}
LOAD_TIMEOUT_MS = 10_000
SETTLE_MS = 800
# Under the hook's 30 s timeout, so a stuck page is reported instead of killed.
# Tests shorten it through the environment
CHECK_TIMEOUT_S = int(os.environ.get("UI_DETECT_TIMEOUT_S", "25"))
# `unshare` prefix that leaves a process with no network but loopback, as this user
NO_NETWORK = ["unshare", "--map-current-user", "--net", "--"]
OFFLINE_ARGS = [
    "--host-resolver-rules=MAP * ~NOTFOUND",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
]

MEASURE_JS = (Path(__file__).parent / "ui_page_checks.js").read_text()


class PageCheckError(RuntimeError):
    """The page could not be rendered or measured."""


def isolation_prefix(url: str) -> list[str]:
    """Return the command prefix that cuts a local file off from the network."""
    if not url.startswith("file:") or not shutil.which("unshare"):
        return []
    probe = subprocess.run([*NO_NETWORK, "true"], capture_output=True, check=False)
    return [] if probe.returncode else NO_NETWORK


def check_page(url: str) -> tuple[list[Finding], list[str]]:
    """Measure a page at each viewport.

    Args:
        url: A `file:` or `http(s):` address.

    Returns:
        The findings, merged across viewports, and notes on unmeasured parts.

    Raises:
        PageCheckError: Playwright or Chromium is missing, or the page failed.
    """
    child = subprocess.Popen(
        [*isolation_prefix(url), sys.executable, __file__, url],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        output, errors = child.communicate(timeout=CHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        os.killpg(child.pid, signal.SIGKILL)
        child.communicate()
        raise PageCheckError(f"no result in {CHECK_TIMEOUT_S} s") from error
    if child.returncode:
        lines = errors.strip().splitlines() or ["no output"]
        raise PageCheckError(next((l for l in lines if "Error:" in l), lines[-1]))
    result = json.loads(output)
    findings = merged(
        [
            Finding(rule, f"{message} ({', '.join(viewports)})", selector, text, count)
            for rule, selector, text, message, viewports, count in result["findings"]
        ]
    )
    notes = []
    if result["unmeasured"]:
        notes.append(f"contrast not measured on {result['unmeasured']} texts over images")
    if result["blocked"]:
        # The advice comes first, because a long host list gets cut in the report
        lost = " Script errors are not reported." if result["blocked_script"] else ""
        notes.append(
            "local files render offline, so results may differ: check the URL of a "
            f"served page instead.{lost} Not loaded: {', '.join(result['blocked'])}"
        )
    return findings, notes


def measure(url: str) -> dict:
    """Run the browser, in the child process. Errors end it with a traceback."""
    from playwright.sync_api import sync_playwright

    is_local = url.startswith("file:")
    system_browser = next(
        filter(None, map(shutil.which, ("chromium-browser", "chromium"))), None
    )
    # (rule, selector, text) -> [first message, viewports, most such elements in one]
    seen: dict[tuple[str, str, str], list] = {}
    unmeasured = 0
    # Remote hosts a local page asked for, and whether a script was among them
    blocked: set[str] = set()
    blocked_scripts: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=system_browser,
            args=OFFLINE_ARGS if is_local else [],
            chromium_sandbox=True,
        )
        for viewport, (width, height) in VIEWPORTS.items():
            context = browser.new_context(
                viewport={"width": width, "height": height},
                offline=is_local,
                reduced_motion="reduce",
            )
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            if is_local:

                def record(request: object) -> None:
                    address = urlsplit(request.url)
                    if address.scheme in ("http", "https"):
                        blocked.add(address.netloc)
                        if request.resource_type == "script":
                            blocked_scripts.append(address.netloc)

                page.on("request", record)
            page.goto(url, timeout=LOAD_TIMEOUT_MS)
            page.wait_for_timeout(SETTLE_MS)
            result = page.evaluate(MEASURE_JS, is_local)
            unmeasured = max(unmeasured, result["unmeasured"])
            script_errors = [
                ("script-error", "script failed", "", (text.splitlines() or ["no message"])[0])
                for text in errors
                # Without its remote scripts, a page's errors prove nothing
                if not blocked_scripts
            ]
            here: dict[tuple[str, str, str], int] = {}
            for rule, message, selector, text in result["found"] + script_errors:
                key = (rule, selector, text)
                here[key] = here.get(key, 0) + 1
                entry = seen.setdefault(key, [message, [], 0])
                if viewport not in entry[1]:
                    entry[1].append(viewport)
                entry[2] = max(entry[2], here[key])
            context.close()
        browser.close()
    return {
        "findings": [[*key, *entry] for key, entry in seen.items()],
        "unmeasured": unmeasured,
        "blocked": sorted(blocked),
        "blocked_script": bool(blocked_scripts),
    }


if __name__ == "__main__":
    signal.alarm(CHECK_TIMEOUT_S)
    print(json.dumps(measure(sys.argv[1])))
