"""The result type that both UI detector engines report, and how it is listed."""

from __future__ import annotations

from dataclasses import dataclass, replace

# Page text ends up in the agent's context, so each field is bounded
MAX_FIELD_CHARS = 200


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
