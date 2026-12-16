"""Render a page in headless Chromium and measure what source matching cannot.

The hook runs a local file's scripts unasked, so that file renders without network
and with the Chromium sandbox. On Linux the browser gets an empty network
namespace. Elsewhere only Chromium's own settings block the network, and they are
not a guarantee. A URL given by hand has network access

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

sys.path.insert(0, str(Path(__file__).parent))

from ui_detect import Finding  # noqa: E402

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

MEASURE_JS = r"""
() => {
  const found = [];
  let unmeasured = 0;
  const add = (rule, message, el) => {
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
      + [...el.classList].slice(0, 2).map(c => '.' + c).join('');
    found.push([rule, message, name]);
  };
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const pen = canvas.getContext('2d', {willReadFrequently: true});
  const rgba = color => {
    pen.clearRect(0, 0, 1, 1);
    pen.fillStyle = color;
    pen.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top, under) => [0, 1, 2]
    .map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const scheme = getComputedStyle(document.documentElement).colorScheme;
  const paper = scheme.includes('dark') && !scheme.includes('light')
    ? [18, 18, 18, 1] : [255, 255, 255, 1];
  const background = el => {
    const layers = [];
    for (let node = el; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.backgroundImage !== 'none') return null;
      const color = rgba(style.backgroundColor);
      if (color[3]) layers.push(color);
      if (color[3] === 1) break;
    }
    return layers.reverse().reduce((under, top) => over(top, under), paper);
  };
  const luminance = color => {
    const [r, g, b] = color.slice(0, 3).map(v => {
      const c = v / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const isBoxed = style => style.boxShadow !== 'none'
    || (parseFloat(style.borderTopWidth) > 0 && parseFloat(style.borderLeftWidth) > 0);
  const isCard = el => {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    return isBoxed(style) && parseFloat(style.borderTopLeftRadius) > 0
      && box.width > 120 && box.height > 64
      && !el.matches('input, textarea, select, button, a, dialog, table');
  };

  const width = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth > width + 1)
    add('page-overflow', 'the page scrolls sideways', document.body);
  const margin = width <= 480 ? 12 : 16;

  for (const el of document.body.querySelectorAll('*')) {
    if (el.closest('svg, script, style, noscript, [aria-hidden="true"]')) continue;
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    if (el.tagName === 'IMG' && el.complete && !el.naturalWidth)
      add('broken-image', 'image did not load', el);
    if (style.opacity === '0' && el.textContent.trim().length >= 80
        && !el.closest('[role="tooltip"], [role="menu"], dialog, [popover]'))
      add('hidden-content', 'text stays invisible after load, check its reveal', el);
    if (!el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})
        || !box.width || !box.height) continue;
    if (el.matches('button, a[href], input:not([type=hidden]), select, [role=button]')) {
      const inline = style.display === 'inline' && el.tagName === 'A';
      // A label enlarges a checkbox's target. A 1px box is for screen readers
      const exempt = inline || box.width <= 1 || box.height <= 1
        || (el.matches('[type=checkbox], [type=radio]') && el.labels.length);
      if (!exempt && (box.width < 24 || box.height < 24))
        add('small-target', 'target under 24px', el);
      const label = el.innerText?.trim() || el.getAttribute('aria-label')
        || el.getAttribute('aria-labelledby') || el.title || el.value
        || el.labels?.length || el.querySelector('img[alt]:not([alt=""])');
      if (!label) add('unnamed-control', 'control has no accessible name', el);
    }
    if (isCard(el)) {
      for (let up = el.parentElement; up && up !== document.body; up = up.parentElement)
        if (isCard(up)) { add('nested-cards', 'card inside a card', el); break; }
    }
    const texts = [...el.childNodes]
      .filter(n => n.nodeType === 3 && n.textContent.trim());
    if (!texts.length) continue;
    const length = texts.map(n => n.textContent.trim()).join(' ').length;
    const size = parseFloat(style.fontSize);
    if (size < 12) add('tiny-text', 'text under 12px', el);
    const range = document.createRange();
    range.selectNodeContents(el);
    const rows = [...range.getClientRects()];
    const lines = new Set(rows.map(r => Math.round(r.top))).size;
    const leading = parseFloat(style.lineHeight) / size;
    if (lines >= 3 && size <= 20 && leading < 1.3)
      add('tight-leading', 'line height under 1.3 in running text', el);
    if (lines >= 3 && length / lines > 90)
      add('long-lines', 'lines over 90 characters', el);
    if (length >= 40 && !el.closest('pre, table')) {
      const left = Math.min(...rows.map(r => r.left));
      const right = Math.max(...rows.map(r => r.right));
      if (left >= 0 && right <= width + 1
          && (left < margin || right > width - margin))
        add('edge-text', `text under ${margin}px from the screen edge`, el);
    }
    if (style.overflowX === 'hidden' && style.textOverflow !== 'ellipsis'
        && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 4)
      add('clipped-text', 'text is cut off', el);
    const fill = rgba(style.backgroundColor);
    if ((fill[3] || isBoxed(style)) && el !== document.body && rows.length) {
      const inset = Math.min(...rows.map(r => r.left - box.left));
      if (inset >= 0 && inset < 4)
        add('cramped-padding', 'text touches the edge of its box', el);
    }
    const under = background(el);
    if (!under || style.webkitBackgroundClip === 'text') { unmeasured++; continue; }
    const front = luminance(over(rgba(style.color), under));
    const back = luminance(under);
    const ratio = (Math.max(front, back) + 0.05) / (Math.min(front, back) + 0.05);
    const needed = size >= 24 || (size >= 18.66 && style.fontWeight >= 700) ? 3 : 4.5;
    if (ratio < needed && !el.closest(':disabled, [aria-disabled="true"]'))
      add('low-contrast', `contrast ${ratio.toFixed(2)}:1, needs ${needed}:1`, el);
  }

  let level = 0;
  for (const heading of document.querySelectorAll('h1, h2, h3, h4, h5, h6')) {
    const next = Number(heading.tagName[1]);
    if (level && next > level + 1)
      add('skipped-heading', `h${level} is followed by h${next}`, heading);
    level = next;
  }
  return {found, unmeasured};
}
"""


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
    findings = [
        Finding(rule, f"{message} ({', '.join(viewports)})", selector)
        for rule, message, selector, viewports in result["findings"]
    ]
    notes = []
    if result["unmeasured"]:
        notes.append(f"contrast not measured on {result['unmeasured']} texts over images")
    return findings, notes


def measure(url: str) -> dict:
    """Run the browser, in the child process. Errors end it with a traceback."""
    from playwright.sync_api import sync_playwright

    is_local = url.startswith("file:")
    system_browser = next(
        filter(None, map(shutil.which, ("chromium-browser", "chromium"))), None
    )
    # (rule, message, selector) -> viewports that show it
    seen: dict[tuple[str, str, str], list[str]] = {}
    unmeasured = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=system_browser,
            args=OFFLINE_ARGS if is_local else [],
            chromium_sandbox=is_local,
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
            page.goto(url, timeout=LOAD_TIMEOUT_MS)
            page.wait_for_timeout(SETTLE_MS)
            result = page.evaluate(MEASURE_JS)
            unmeasured = max(unmeasured, result["unmeasured"])
            script_errors = [
                ("script-error", "script failed", (text.splitlines() or ["no message"])[0])
                for text in errors
            ]
            for key in map(tuple, result["found"] + script_errors):
                if viewport not in seen.setdefault(key, []):
                    seen[key].append(viewport)
            context.close()
        browser.close()
    return {
        "findings": [[*key, viewports] for key, viewports in seen.items()],
        "unmeasured": unmeasured,
    }


if __name__ == "__main__":
    signal.alarm(CHECK_TIMEOUT_S)
    print(json.dumps(measure(sys.argv[1])))
