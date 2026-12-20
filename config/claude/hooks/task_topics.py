"""Select on-demand instructions from observable actions, not prompt keywords."""

from __future__ import annotations

from pathlib import Path
import re
import shlex

from guide_state import GUIDES_ROOT

SKILLS = Path.home() / ".config" / "claude" / "skills"
TOPICS = frozenset({
    "agent-controls", "agent-evidence", "code-style", "delegation", "design",
    "git", "guides", "locks", "orchestration", "reviews", "rust", "session",
    "verification",
})
CODE = {"code-style", "verification"}
COORDINATION = {"delegation", "orchestration"}
UI_SUFFIXES = {".css", ".scss", ".html", ".jsx", ".tsx", ".vue", ".svelte"}
# Native app sources hold both UI and logic; one counts as UI when it or the
# edit imports a UI toolkit. Flutter, Compose, SwiftUI, UIKit, Android views
NATIVE_SUFFIXES = {".dart", ".kt", ".swift"}
UI_IMPORTS = re.compile(
    r"package:flutter/|androidx\.compose\.|android\.widget\.|^import (?:SwiftUI|UIKit)\b", re.M,
)
# Bytes of an existing file searched for UI_IMPORTS: imports sit at the top
UI_SNIFF_BYTES = 65536
CODE_SUFFIXES = UI_SUFFIXES | NATIVE_SUFFIXES | set(
    ".py .rs .c .cc .cpp .h .hpp .go .java .kts .js .mjs .ts .rb "
    ".sh .bash .zsh .fish .lua .sql .ipynb".split()
)
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)
GIT_ACTIONS = set(
    "add am apply branch checkout cherry-pick clean clone commit config fetch init "
    "merge mv pull push rebase reset restore revert rm stash switch tag worktree".split()
)
REVIEW_TOOLS = {
    "add_pr_review_comment", "edit_pr_review_comment", "reply_to_review_thread",
    "reply_and_resolve_review_thread", "update_pull_request", "create_pull_request",
}


def skill_path(name: str) -> Path:
    """Use the same installed path for receipts, refusals and context resets."""
    return SKILLS / name / "SKILL.md"


def edit_paths(args: dict, cwd: str) -> set[Path]:
    """Include both names of a patch move and every file of a multi-file edit."""
    names = [args.get(key) for key in ("file_path", "notebook_path", "path")]
    for key in ("input", "patch", "patch_text", "command"):
        if isinstance(args.get(key), str):
            names.extend(PATCH_PATH.findall(args[key]))
    return {Path(cwd) / Path(name).expanduser() for name in names if isinstance(name, str)}


def is_ui_file(path: Path, edit_text: str) -> bool:
    """Web UI by suffix, Android layouts by folder, native sources by imports."""
    suffix = path.suffix.lower()
    if suffix in UI_SUFFIXES:
        return True
    if suffix == ".xml":
        return path.parent.name.startswith("layout") and path.parent.parent.name == "res"
    if suffix not in NATIVE_SUFFIXES:
        return False
    if UI_IMPORTS.search(edit_text):
        return True
    try:
        with path.open("rb") as file:
            head = file.read(UI_SNIFF_BYTES).decode("utf-8", "replace")
    except OSError:
        # A new or unreadable file: only the edit's own text can show UI
        return False
    return bool(UI_IMPORTS.search(head))


def edit_text(args: dict) -> str:
    """The text an edit writes, for every edit tool's argument names."""
    keys = ("content", "new_string", "new_str", "input", "patch", "patch_text", "command")
    parts = [args[key] for key in keys if isinstance(args.get(key), str)]
    for edit in args.get("edits") or []:
        if isinstance(edit, dict) and isinstance(edit.get("new_string"), str):
            parts.append(edit["new_string"])
    return "\n".join(parts)


def command_topics(words: list[str]) -> set[str]:
    """Recognize literal command invocations without expanding or executing them."""
    while words and re.fullmatch(r"[A-Za-z_]\w*=.*", words[0]):
        words = words[1:]
    if not words:
        return set()
    command, args = Path(words[0]).name, words[1:]
    if command in {"env", "command"}:
        return command_topics(args)
    if command.startswith("python") and args and Path(args[0]).name in {
        "plan_gate.py", "plan_decisions.py",
    }:
        return {"session"}
    if command == "agent-lock" and args:
        topics = {"locks"} if args[0] in {"acquire", "run", "break", "extend", "alarm"} else set()
        if args[0] == "run" and "--" in args:
            topics.update(command_topics(args[args.index("--") + 1:]))
        return topics
    if command in {"agent-worker", "agent-slots"}:
        return COORDINATION
    if command in {"agent_check.py", "agent-check"} or (
        command.startswith("python") and args and Path(args[0]).name == "agent_check.py"
    ):
        return {"agent-evidence", "verification"}
    if command == "cargo" and set(args) & {"test", "nextest", "check", "clippy"}:
        return {"verification", "rust"}
    if command.startswith("python") and args[:2] in (["-m", "unittest"], ["-m", "pytest"]):
        return {"verification"}
    if command in {"pytest", "jest", "vitest"} or (
        command in {"go", "npm", "pnpm", "yarn", "make"} and args[:1] == ["test"]
    ):
        return {"verification"}
    if command == "git":
        while args and args[0].startswith("-"):
            args = args[2:] if args[0] in {"-C", "-c", "--git-dir", "--work-tree"} else args[1:]
        if (args in (["branch"], ["branch", "--show-current"], ["worktree", "list"],
                     ["stash", "list"], ["tag"], ["remote", "-v"])
                or args[:2] in (["config", "--get"], ["config", "--get-all"])):
            return set()
        if args and args[0] in GIT_ACTIONS:
            return {"git", "reviews"} if args[0] == "commit" else {"git"}
    if command in {"gh", "glab"} and len(args) >= 2 and args[0] in {"mr", "pr", "issue", "release"}:
        if args[1] in {"create", "merge"}:
            return {"git", "reviews"}
        if args[1] in {"comment", "note", "review", "edit", "update", "approve"}:
            return {"reviews", "git"} if args[0] == "release" else {"reviews"}
    return set()


def shell_topics(command: str) -> set[str]:
    """Handle literal shell commands and common lists/pipelines, not scripts."""
    topics: set[str] = set()
    for line in command.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        words: list[str] = []
        try:
            for word in lexer:
                if word in {";", "&&", "||", "|", "&"}:
                    topics.update(command_topics(words))
                    words = []
                else:
                    words.append(word)
        except ValueError:
            # A multiline quotation is outside this recognizer.
            continue
        topics.update(command_topics(words))
    return topics


def required_topics(event: dict) -> set[str]:
    """Return only the topics required for this tool call."""
    name = event.get("tool_name", "").removeprefix("functions.")
    args = event.get("tool_input") or {}
    if isinstance(args, str) and name == "apply_patch":
        args = {"input": args}
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "edit", "create"}:
        paths = edit_paths(args, event.get("cwd") or ".")
        text = edit_text(args)
        topics = set()
        for path in paths:
            suffix = path.suffix.lower()
            if suffix in CODE_SUFFIXES:
                topics.update(CODE)
            if path.parent.name == "bin" and path.name in {"agent-worker", "agent_worker_test.py"}:
                topics.update(CODE | {"agent-controls"})
            if suffix == ".rs" or path.name == "Cargo.toml":
                topics.update(CODE | {"rust"})
            if is_ui_file(path, text):
                topics.add("design")
            if path.resolve().is_relative_to(GUIDES_ROOT.resolve()):
                topics.add("guides")
            if path.name == "plan.md" or ".by-session" in path.parts:
                topics.add("session")
            if path.name in {"CLAUDE.md", "AGENTS.md", "copilot-instructions.md", "SKILL.md"} or (
                {"claude", "copilot", "codex", ".claude", ".copilot", ".codex"} & set(path.parts)
                and ("hooks" in path.parts or path.name in {
                    "work.md", "ste.md", "conventions.md", "hooks.json", "settings.json",
                })
            ):
                topics.add("agent-controls")
        return topics
    if name in {"Bash", "bash", "exec_command"}:
        return shell_topics(args.get("command", args.get("cmd", "")))
    if name in REVIEW_TOOLS:
        return {"reviews", "git"} if name == "create_pull_request" else {"reviews"}
    if name == "rename_branch":
        return {"git"}
    if name in {"create_session", "run_dynamic_workflow", "respond_to_session_plan_v2",
                "send_session_message", "write_agent", "stop_agent"}:
        return COORDINATION
    if name in {"Agent", "Task", "task", "spawn_agent"}:
        role = args.get("agent_type", args.get("subagent_type", ""))
        if role in {"code-review", "standard-code-reviewer", "complex-code-reviewer"}:
            return CODE | {"delegation", "reviews"}
        if role == "design-specialist":
            return {"delegation", "design"}
        if role == "implementer":
            return CODE | {"delegation"}
        return {"delegation"}
    return set()
