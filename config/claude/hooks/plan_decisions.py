"""Compare the active decision records in two versions of a topic plan."""

import argparse
import re
import subprocess
from pathlib import Path

HEADING = "## Decisions"
MARKER = "<!-- decision-records:v1 -->"
ID = r"D-[A-Za-z0-9][A-Za-z0-9_-]*"
ENTRY = re.compile(
    rf"- ({ID}) \| (user|project|agent): ([^|]+?) \| "
    rf"(?:replaces: ({ID}) \| )?(\S.*)"
)


def records(text: str) -> dict[str, tuple[str, str, str | None, str]]:
    """Parse one opt-in section. Keep legacy plans without that section readable."""
    entries = {}
    active = seen = heading = False
    for line in text.splitlines():
        if line == HEADING:
            heading, active = True, False
        elif heading and line == MARKER:
            if seen:
                raise ValueError("Repeated Decisions section")
            active = seen = True
            heading = False
        elif line.startswith(("# ", "## ")):
            heading = active = False
        elif active and line.strip():
            match = ENTRY.fullmatch(line)
            if not match:
                raise ValueError("Invalid Decisions entry; expected ID, source and terms")
            key, kind, source, replaces, terms = match.groups()
            if key in entries or not source.strip() or replaces == key:
                raise ValueError(f"{key}: duplicate, empty source or self-replacement")
            entries[key] = (kind, source, replaces, terms)
        elif line.strip():
            heading = False
    return entries


def compare(before: str, after: str) -> None:
    """Flag changed terms or lost IDs; the coordinator must verify source and scope."""
    old, new = records(before), records(after)
    for key, entry in old.items():
        if key in new:
            if entry != new[key]:
                raise ValueError(f"{key}: changed in place; cite a new decision ID and source")
            continue
        replacements = [v for k, v in new.items() if k not in old and v[2] == key]
        if len(replacements) != 1 or (entry[0] == "user" and replacements[0][0] != "user"):
            raise ValueError(f"{key}: removed without one sourced replacement of the required kind")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--git-base", action="store_true", help="read BEFORE:plan.md in AFTER's topic repo")
    parser.add_argument("before")
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        if args.git_base:
            if not re.fullmatch(r"HEAD|[0-9a-f]{7,64}", args.before):
                parser.error("Use HEAD or a commit ID as the base")
            before = subprocess.run(
                ["git", "-C", str(args.after.parent), "show", f"{args.before}:plan.md"],
                check=True, stdout=subprocess.PIPE, text=True,
            ).stdout
        else:
            before = Path(args.before).read_text()
        compare(before, args.after.read_text())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
