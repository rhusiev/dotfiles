#!/usr/bin/env python3
"""Deterministic detector for generic-looking and broken interfaces. No model calls.

Two engines report `ui_findings.Finding`s, and this module runs them:

- `ui_source_checks` matches the source of style, markup, component and script files
- `ui_page_checks` renders an HTML file or URL, and `ui_page_checks.js` measures it

`--hook` takes the PostToolUse event of an edit: Claude registers it, the OpenCode
plugin calls it. It reports each finding once per session and file, and again when
it occurs in more places or came back after going away. The only state is
`$XDG_STATE_HOME/ui-detect/<session>.json`, owned by the hook

`ui_detect.py TARGET...` checks files and URLs by hand. It exits 0 when clean, 1
with findings and 2 when a check could not run

The rules follow the design skill. The idea of an automatic detector comes from
Impeccable (pbakaus/impeccable, Apache-2.0), none of its code is used
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# The engines are imported where used: a broken rule file then shows as a failed
# check of one UI file, not as a failing hook on every edit
from ui_findings import (  # noqa: E402
    MARKUP_SUFFIXES,
    MAX_FIELD_CHARS,
    PAGE_SUFFIXES,
    SCRIPT_SUFFIXES,
    STYLE_SUFFIXES,
    Finding,
    report_lines,
)

# Build output, third-party code and test data: not an interface anyone designs
GENERATED_DIRS = {
    "node_modules", "dist", "build", "vendor", "external", ".git",
    "testdata", "fixtures", "__fixtures__", "__snapshots__",
    "htmlcov", "lcov-report", "site-packages", ".venv", "venv",
    ".next", ".nuxt", ".svelte-kit",
}
# Ordinary folder names in source trees, but build output when they hold HTML
HTML_OUTPUT_DIRS = {"target", "out", "coverage"}
# Documentation and report generators, whose pages nobody designs by hand
GENERATOR_META = re.compile(
    r"<meta[^>]+name=[\"']generator[\"'][^>]+content=[\"']"
    r"(?:doxygen|docutils|sphinx|rustdoc|jacoco|coverage|pytest|javadoc|dokka|lcov)",
    re.I,
)
# Minified, declaration and test scripts
SKIPPED_SCRIPTS = re.compile(r"\.(min|test|spec)\.|\.d\.ts$")
MAX_SOURCE_BYTES = 1_000_000
MAX_REPORTED = 20
# Note prefixes that mean a check did not run, so a hand run must not look clean
NOT_RUN = ("rendered checks did not run", "skipped", "cannot read")


def check_target(target: str) -> tuple[list[Finding], list[str]]:
    """Run every engine that applies to a file or URL.

    Returns:
        The findings and the notes about checks that did not run.
    """
    findings, notes = [], []
    is_url = re.match(r"https?://", target) is not None
    suffix = Path(target).suffix.lower()
    if not is_url:
        path = Path(target)
        if path.stat().st_size > MAX_SOURCE_BYTES:
            return [], [f"skipped, larger than {MAX_SOURCE_BYTES} bytes"]
        from ui_source_checks import check_source

        findings = check_source(path.read_text(errors="replace"), suffix)
    if is_url or suffix in PAGE_SUFFIXES:
        from ui_page_checks import PageCheckError, check_page

        try:
            url = target if is_url else Path(target).resolve().as_uri()
            page_findings, notes = check_page(url)
            findings += page_findings
        except PageCheckError as error:
            notes = [f"rendered checks did not run: {error}"]
    return findings, notes


def state_file(session_id: str) -> Path:
    """Return the per-session record of reported findings."""
    root = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    name = re.sub(r"[^\w.-]", "_", session_id) or "unknown"
    return Path(root) / "ui-detect" / f"{name}.json"


def is_generated(path: Path, cwd: Path) -> bool:
    """Tell whether a file is build output or third-party code.

    Only directories below `cwd` count, so a project that lives under a directory
    named `build` or `vendor` is still checked.
    """
    if not path.is_relative_to(cwd):
        return bool({"node_modules", ".git"} & set(path.parts))
    skipped = GENERATED_DIRS
    if path.suffix.lower() in PAGE_SUFFIXES:
        skipped = skipped | HTML_OUTPUT_DIRS
    return bool(skipped & set(path.relative_to(cwd).parts))


def load_seen(record: Path) -> dict:
    """Read what was reported. A missing or damaged record only repeats reports."""
    try:
        seen = json.loads(record.read_text())
    except (OSError, ValueError):
        return {}
    return seen if isinstance(seen, dict) else {}


def save_seen(record: Path, seen: dict) -> None:
    """Replace the record atomically, because parallel sub-agents share it."""
    record.parent.mkdir(parents=True, exist_ok=True)
    partial = record.with_name(f"{record.name}.{os.getpid()}")
    partial.write_text(json.dumps(seen))
    partial.replace(record)


def note_key(note: str) -> str:
    """Identity of a note. A changed number alone is not news."""
    return "note|" + re.sub(r"\d+", "N", note)


def hook_report(event: dict) -> str:
    """Return the context to add after an edit, empty when there is nothing new."""
    raw_path = (event.get("tool_input") or {}).get("file_path")
    if not raw_path:
        return ""
    cwd = Path(event.get("cwd") or ".")
    path = cwd / raw_path
    suffix = path.suffix.lower()
    if suffix not in STYLE_SUFFIXES | MARKUP_SUFFIXES | SCRIPT_SUFFIXES:
        return ""
    if suffix in SCRIPT_SUFFIXES and SKIPPED_SCRIPTS.search(path.name):
        return ""
    if is_generated(path, cwd) or not path.is_file():
        return ""
    if suffix in PAGE_SUFFIXES:
        with path.open(errors="replace") as page:
            if GENERATOR_META.search(page.read(4096)):
                return ""
    findings, notes = check_target(str(path))
    record = state_file(event.get("session_id", ""))
    seen = load_seen(record)
    old = seen.get(str(path))
    old = old if isinstance(old, dict) else {}
    old = {key: value for key, value in old.items() if isinstance(value, int)}
    fresh = [f for f in findings if f.count > old.get(f.key, 0)]
    new_notes = [note for note in notes if note_key(note) not in old]
    keys = {f.key: f.count for f in findings} | {note_key(n): 1 for n in notes}
    if any(note.startswith(NOT_RUN) for note in notes):
        # What was not checked did not go away
        keys = old | keys
    seen[str(path)] = keys
    try:
        save_seen(record, seen)
    except OSError as error:
        new_notes.append(f"these findings will repeat, state not saved: {error}")
    if not fresh and not new_notes:
        return ""
    advice = "Fix each, or say why the design chose it. " if fresh else ""
    shown = report_lines(fresh)
    lines = [
        f"UI DETECT {path}: {len(fresh)} new, {len(findings) - len(fresh)} reported "
        f"before. {advice}A clean scan is not a design review",
        *shown[:MAX_REPORTED],
    ]
    if len(shown) > MAX_REPORTED or len(shown) < len(fresh):
        lines.append(f"- list every one: python3 {Path(__file__)} {path}")
    return "\n".join(lines + [f"- {note[:MAX_FIELD_CHARS]}" for note in new_notes])


def run_hook() -> int:
    """Handle one PostToolUse event. Always exits 0: a detector never blocks."""
    try:
        report = hook_report(json.load(sys.stdin))
    except Exception as error:  # reported to the agent instead of breaking its edit
        report = f"UI DETECT failed, this edit was not checked: {error!r}"
    if report:
        output = {"hookEventName": "PostToolUse", "additionalContext": report}
        print(json.dumps({"hookSpecificOutput": output}))
    return 0


def main(arguments: list[str]) -> int:
    """Run the hook or check the targets given by hand."""
    if arguments == ["--hook"]:
        return run_hook()
    if not arguments:
        print("usage: ui_detect.py FILE|URL... | --hook", file=sys.stderr)
        return 2
    status = 0
    for target in arguments:
        try:
            findings, notes = check_target(target)
        except OSError as error:
            findings, notes = [], [f"cannot read: {error}"]
        print(f"{target}: {len(findings)} findings")
        print("\n".join([*map(str, findings), *(f"- {note}" for note in notes)]))
        did_not_run = any(note.startswith(NOT_RUN) for note in notes)
        status = max(status, 2 if did_not_run else int(bool(findings)))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
