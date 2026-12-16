"""The result type that both UI detector engines report, and how it is listed."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

STYLE_SUFFIXES = {".css", ".scss", ".sass", ".less"}
PAGE_SUFFIXES = {".html", ".htm"}
MARKUP_SUFFIXES = PAGE_SUFFIXES | {".jsx", ".tsx", ".vue", ".svelte", ".astro"}
# Plain scripts carry class names and CSS in template strings, but no copy rules
SCRIPT_SUFFIXES = {".js", ".ts", ".mjs", ".cjs"}
# Page text ends up in the agent's context, so each field is bounded
MAX_FIELD_CHARS = 200
MAX_LINES_CHARS = 60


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
        """Identity that survives moved lines and changing numbers in page text."""
        if not self.location or self.location.startswith("line "):
            return f"{self.rule}||{self.evidence}"
        return f"{self.rule}|{self.location}|{re.sub(chr(92) + 'd+', '0', self.evidence)}"

    def __str__(self) -> str:
        where = f" [{self.location}]" if self.location else ""
        quote = f": `{self.evidence[:MAX_FIELD_CHARS]}`" if self.evidence else ""
        places = f" ({self.count} places)" if self.count > 1 else ""
        message = self.message[:MAX_FIELD_CHARS]
        return f"- {self.rule}{where[:MAX_FIELD_CHARS]} {message}{places}{quote}"


def with_line(location: str, other: str) -> str:
    """Add the line of `other` to a list of lines, up to a marked cut."""
    if not other.startswith("line ") or location.endswith("…"):
        return location
    number = other.removeprefix("line ")
    if number in location.removeprefix("line ").split(", "):
        return location
    if len(location) > MAX_LINES_CHARS:
        return f"{location}, …"
    return f"{location}, {number}"


def merged(findings: list[Finding]) -> list[Finding]:
    """Join findings with one identity, adding their counts and source lines."""
    joined: dict[str, Finding] = {}
    for finding in findings:
        first = joined.get(finding.key)
        if not first:
            joined[finding.key] = finding
            continue
        location = with_line(first.location, finding.location)
        count = first.count + finding.count
        joined[finding.key] = replace(first, location=location, count=count)
    return list(joined.values())


def report_lines(findings: list[Finding]) -> list[str]:
    """Format findings, one line for all that share a rule and a selector."""
    groups: dict[tuple[str, str], list[Finding]] = {}
    for finding in findings:
        # Only a selector stands for like elements. Source findings and script
        # errors differ by what they quote
        is_selector = finding.location and not finding.location.startswith("line ")
        place = finding.location if is_selector else finding.evidence
        groups.setdefault((finding.rule, place), []).append(finding)
    return [
        f"{first}" + (f" (+{len(rest)} more like it)" if rest else "")
        for first, *rest in groups.values()
    ]
