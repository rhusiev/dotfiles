#!/usr/bin/env python3
"""Deterministic detector for generic-looking and broken interfaces. No model calls.

Two engines report `Finding`s:

- this module matches the source of style, markup and component files
- `ui_page_checks` renders an HTML file or URL and measures the page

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

import colorsys
import json
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

STYLE_SUFFIXES = {".css", ".scss", ".sass", ".less"}
PAGE_SUFFIXES = {".html", ".htm"}
MARKUP_SUFFIXES = PAGE_SUFFIXES | {".jsx", ".tsx", ".vue", ".svelte", ".astro"}
# Build output, third-party code and test data: not an interface anyone designs
GENERATED_DIRS = {
    "node_modules", "dist", "build", "vendor", "external", ".git",
    "testdata", "fixtures", "__fixtures__", "__snapshots__",
}
MAX_SOURCE_BYTES = 1_000_000
MAX_REPORTED = 20
# Page text ends up in the agent's context, so each field is bounded
MAX_FIELD_CHARS = 200
EM_DASH_LIMIT = 8
MIN_FONT_PX = 12
ROOT_FONT_PX = 16
CRUSHED_TRACKING_EM = -0.04
WIDE_SHADOW_PX = 24
HARD_SHADOW_PX = 4
LARGE_RADIUS_PX = 24
PILL_RADIUS_PX = 100
# Note prefixes that mean a check did not run, so a hand run must not look clean
NOT_RUN = ("rendered checks did not run", "skipped", "cannot read")
DEFAULT_FONTS = {
    "inter", "roboto", "geist", "plus jakarta sans", "space grotesk", "fraunces",
}
# Word forms only, so identifiers such as `streamlineData` do not match
COPY_WORDS = re.compile(
    r"\b(streamline|empower|supercharge|world-class|enterprise-grade|"
    r"next-generation|cutting-edge)(?:s|d|ed|ing)?\b", re.I,
)
# A `/*` glued to a word, quote or `*` is a path or MIME glob, not a comment
COMMENT = re.compile(r"(?<![\w\"'*])/\*.*?\*/", re.S)
# The lookbehind lets a match start only at the text start or after a brace.
# Without it, text with no braces takes quadratic time
CSS_BLOCK = re.compile(r"(?<![^{}])([^{}]*)\{([^{}]*)\}")


@dataclass(frozen=True)
class Finding:
    """One problem. `location` is a line number or a page selector."""

    rule: str
    message: str
    location: str = ""
    evidence: str = ""
    count: int = 1

    @property
    def key(self) -> str:
        """Identity that survives moved lines."""
        where = "" if self.location.startswith("line ") else self.location
        return f"{self.rule}|{where}|{self.evidence}"

    def __str__(self) -> str:
        where = f" [{self.location}]" if self.location else ""
        quote = f": `{self.evidence[:MAX_FIELD_CHARS]}`" if self.evidence else ""
        places = f" ({self.count} places)" if self.count > 1 else ""
        message = self.message[:MAX_FIELD_CHARS]
        return f"- {self.rule}{where[:MAX_FIELD_CHARS]} {message}{places}{quote}"


# (rule, message, pattern) checked on every line
LINE_RULES = [
    ("gradient-text", "gradient text",
     r"background-clip\s*:\s*text|\bbg-clip-text\b"),
    ("purple-gradient", "default purple gradient",
     r"\b(?:from|via|to)-(?:purple|violet|fuchsia)-\d"),
    ("frosted-glass", "frosted glass", r"backdrop-filter\s*:\s*blur|\bbackdrop-blur"),
    ("bounce-easing", "bounce or elastic easing",
     r"\banimate-bounce\b|animation[^;{}]*\b(?:bounce|elastic)\w*|"
     r"cubic-bezier\(\s*[\d.]+\s*,\s*(?:-[\d.]+|1\.[1-9]\d*|[2-9][\d.]*)\s*,|"
     r"cubic-bezier\([^,()]+,[^,()]+,[^,()]+,\s*(?:-[\d.]+|1\.[1-9]\d*|[2-9][\d.]*)\s*\)"),
    ("transition-all", "`transition: all` animates layout too",
     r"transition\s*:\s*all\b|\btransition-all\b"),
    ("justified-text", "justified text leaves uneven gaps",
     r"text-align\s*:\s*justify|\btext-justify\b"),
    ("zoom-disabled", "the viewport blocks zoom",
     r"user-scalable\s*=\s*(?:no|0)|maximum-scale\s*=\s*1(?:\.0+)?(?![.\d])"),
]


def line_of(text: str, index: int) -> str:
    """Return the location label for a character index."""
    return f"line {text.count(chr(10), 0, index) + 1}"


def to_px(number: str, unit: str) -> float:
    """Convert a `px`, `rem` or `em` length, assuming the default root size."""
    return float(number) * (1 if unit == "px" else ROOT_FONT_PX)


def is_purple(color: str) -> bool:
    """Tell whether a `#rgb` or `#rrggbb` color is a saturated purple."""
    digits = color.lstrip("#")
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    red, green, blue = (int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4))
    hue, _, saturation = colorsys.rgb_to_hls(red, green, blue)
    return 250 <= hue * 360 <= 300 and saturation > 0.4


def declarations(body: str) -> dict[str, str]:
    """Parse the `name: value` pairs of one CSS block, last one winning."""
    pairs = (part.split(":", 1) for part in body.split(";") if ":" in part)
    return {name.strip().lower(): value.strip() for name, value in pairs}


def css_blocks(text: str) -> Iterator[tuple[int, str, dict[str, str]]]:
    """Yield (index, selector, declarations) of rule blocks and `style` attributes."""
    for match in CSS_BLOCK.finditer(text):
        selector = match[1].strip().splitlines()
        yield match.start(2), selector[-1] if selector else "", declarations(match[2])
    for match in re.finditer(r"\bstyle\s*=\s*\"([^\"]*)\"", text):
        yield match.start(1), "style attribute", declarations(match[1])


def block_problems(
    selector: str, block: dict[str, str]
) -> Iterator[tuple[str, str, str]]:
    """Yield (rule, message, evidence) for declarations that only clash together."""
    radius = re.match(r"(\d*\.?\d+)(px|rem|em)", block.get("border-radius", ""))
    radius_px = to_px(*radius.groups()) if radius else 0
    if LARGE_RADIUS_PX <= radius_px < PILL_RADIUS_PX:
        yield "large-radius", "very large corner radius", block["border-radius"]
    for side in ("border-left", "border-right"):
        width = re.match(r"(\d+)px", block.get(side, ""))
        if radius_px and width and int(width[1]) >= 3:
            yield "side-stripe", "accent stripe on a rounded card", block[side]
    shadow = block.get("box-shadow", "")
    lengths = re.match(r"(-?\d+)(?:px)?\s+(-?\d+)(?:px)?(?:\s+(\d+)(?:px)?)?", shadow)
    if lengths:
        x, y, blur = (int(value or 0) for value in lengths.groups())
        if blur >= WIDE_SHADOW_PX and re.match(r"1px", block.get("border", "")):
            yield "border-plus-shadow", "hairline border and wide soft shadow", shadow
        if blur == 0 and max(abs(x), abs(y)) >= HARD_SHADOW_PX:
            yield "hard-shadow", "hard offset shadow", shadow
    outline = block.get("outline", "")
    # `:focus:not(:focus-visible)` drops the ring for pointers only, which is fine
    hides_keyboard_focus = (
        re.search(r":focus(?!-within)", selector)
        and ":not(:focus-visible)" not in selector
    )
    if hides_keyboard_focus and re.match(r"(none|0)\b", outline):
        replacements = {"box-shadow", "border", "border-color", "background"}
        if not (replacements | {"background-color"}) & block.keys():
            yield "no-focus-ring", "focus outline removed, no replacement", selector


def value_problems(block: dict[str, str]) -> Iterator[tuple[str, str, str]]:
    """Yield (rule, message, evidence) for single declarations with bad values."""
    family = block.get("font-family", "").split(",")[0].strip().strip("'\"")
    if family.lower() in DEFAULT_FONTS:
        yield "default-font", "a generator's default font, keep only if chosen", family
    size = re.match(r"(\d*\.?\d+)(px|rem)\b", block.get("font-size", ""))
    if size and 0 < to_px(*size.groups()) < MIN_FONT_PX:
        yield "tiny-text", f"text under {MIN_FONT_PX}px", block["font-size"]
    tracking = re.match(r"(-\d*\.?\d+)em", block.get("letter-spacing", ""))
    if tracking and float(tracking[1]) <= CRUSHED_TRACKING_EM:
        yield "crushed-tracking", "crushed letter spacing", block["letter-spacing"]
    for value in block.values():
        if "gradient(" not in value:
            continue
        colors = re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", value)
        if any(map(is_purple, colors)) or re.search(r"\b(purple|violet)\b", value):
            yield "purple-gradient", "default purple gradient", value


def merged(findings: list[Finding]) -> list[Finding]:
    """Join findings with one identity, adding their counts and source lines."""
    joined: dict[str, Finding] = {}
    for finding in findings:
        first = joined.get(finding.key)
        if not first:
            joined[finding.key] = finding
            continue
        location = first.location
        if finding.location.startswith("line "):
            location += ", " + finding.location.removeprefix("line ")
        count = first.count + finding.count
        joined[finding.key] = replace(first, location=location, count=count)
    return list(joined.values())


def check_source(text: str, suffix: str) -> list[Finding]:
    """Match one file's source. Comments of CSS style are ignored."""
    code = COMMENT.sub(lambda m: "\n" * m[0].count("\n"), text)
    findings = []
    for number, line in enumerate(code.splitlines(), 1):
        for rule, message, pattern in LINE_RULES:
            if match := re.search(pattern, line, re.I):
                findings.append(
                    Finding(rule, message, f"line {number}", match[0].strip())
                )
    for index, selector, block in css_blocks(code):
        for rule, message, evidence in (
            *block_problems(selector, block),
            *value_problems(block),
        ):
            findings.append(Finding(rule, message, line_of(code, index), evidence))
    if suffix in MARKUP_SUFFIXES:
        for match in COPY_WORDS.finditer(code):
            where = line_of(code, match.start())
            findings.append(Finding("marketing-copy", "filler word", where, match[0]))
        dashes = code.count("—") + code.count("&mdash;")
        if dashes >= EM_DASH_LIMIT:
            findings.append(Finding("em-dashes", f"{dashes} em dashes in the copy"))
    return merged(findings)


def report_lines(findings: list[Finding]) -> list[str]:
    """Format findings, one line for all that share a rule and a selector."""
    groups: dict[tuple[str, str], list[Finding]] = {}
    for finding in findings:
        # Without a location, as for script errors, each one is its own problem
        place = finding.location or finding.evidence
        groups.setdefault((finding.rule, place), []).append(finding)
    return [
        f"{first}" + (f" (+{len(rest)} more like it)" if rest else "")
        for first, *rest in groups.values()
    ]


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
    if path.is_relative_to(cwd):
        return bool(GENERATED_DIRS & set(path.relative_to(cwd).parts))
    return bool({"node_modules", ".git"} & set(path.parts))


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
    if path.suffix.lower() not in STYLE_SUFFIXES | MARKUP_SUFFIXES:
        return ""
    if is_generated(path, cwd) or not path.is_file():
        return ""
    findings, notes = check_target(str(path))
    record = state_file(event.get("session_id", ""))
    seen = load_seen(record)
    old = seen.get(str(path))
    old = old if isinstance(old, dict) else {}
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
