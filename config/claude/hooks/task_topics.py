"""Select on-demand instructions from observable actions, not prompt keywords."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import stat

from guide_state import GUIDES_ROOT

SKILLS = Path.home() / ".config" / "claude" / "skills"
WAKE_PAGE = "coordinator-wake.md"
COMMENTS_PAGE = "reviews-comments.md"
PUBLICATION_PAGE = "reviews-publication.md"
JUDGMENT_PAGE = "reviews-judgment.md"
GIT_PAGE = "git-edge-cases.md"
RUNTIME_PAGE = "delegation-runtime.md"
DELIVERY_PAGE = "orchestration-delivery.md"
DISPATCH_PAGE = "orchestration-dispatch.md"
# Supplemental pages that live beside their skill, not in reference/
SKILL_PAGES = {"stages.md": "design", "critique-rubric.md": "design"}
DESIGN_PAGES = frozenset(name for name, skill in SKILL_PAGES.items() if skill == "design")
REFERENCE_PAGES = frozenset({
    WAKE_PAGE, COMMENTS_PAGE, PUBLICATION_PAGE, JUDGMENT_PAGE,
    GIT_PAGE, RUNTIME_PAGE, DELIVERY_PAGE, DISPATCH_PAGE, *SKILL_PAGES,
})
TOPICS = frozenset({
    "agent-controls", "agent-evidence", "code-style", "delegation", "design",
    "git", "guides", "locks", "orchestration", "reviews", "rust", "session",
    "verification",
})
CODE = {"code-style", "verification"}
COORDINATION = {"delegation", "orchestration"}
UI_SUFFIXES = {".css", ".scss", ".html", ".jsx", ".tsx", ".vue", ".svelte"}
# What a person sees without being code: Flutter and iOS translated copy and
# iOS interface builder files
UI_COPY_SUFFIXES = {".arb", ".strings", ".stringsdict", ".xcstrings", ".storyboard", ".xib"}
# Native app sources hold both UI and logic. One counts as UI when its edit or
# its head imports a UI toolkit: Flutter widgets, Compose UI, Android views,
# SwiftUI, UIKit or AppKit. Flutter's foundation and services libraries and
# Compose's runtime are logic, so they do not count, except `Composable`, the
# mark of a UI function, and a wildcard import that may bring it. Only import
# lines whose path starts with the toolkit count: a comment or
# string naming a toolkit does not. A patch line keeps its leading `+`
NATIVE_SUFFIXES = {".dart", ".kt", ".swift", ".java"}
UI_IMPORTS = re.compile(
    r"^[+]?\ufeff?[ \t]*(?:import|export)[ \t]+(?:static[ \t]+)?['\"]?(?:"
    r"package:flutter/(?!(?:foundation|services)\.dart)"
    r"|androidx\.compose\.(?!runtime\.(?!Composable\b|\*))"
    r"|androidx\.(?:activity|navigation)\.compose\."
    r"|androidx\.wear\.compose\.|androidx\.tv\."
    r"|android\.(?:widget|view)\."
    r"|androidx\.(?:appcompat|fragment|recyclerview|constraintlayout|preference"
    r"|glance|viewpager2?|cardview|coordinatorlayout|swiperefreshlayout|leanback)\."
    r"|android\.webkit\."
    r"|com\.google\.android\.material\.)"
    r"|^[+]?\ufeff?[ \t]*(?:@\w+(?:\([^)\n]*\))?[ \t]+)*"
    r"(?:(?:public|package|internal|fileprivate|private)[ \t]+)?import[ \t]+"
    r"(?:(?:struct|class|enum|protocol|func|var|let|typealias)[ \t]+)?"
    r"(?:SwiftUI|UIKit|AppKit|Cocoa|WatchKit|TVUIKit|WidgetKit|WebKit|MapKit|PhotosUI"
    r"|AVKit|SpriteKit|Charts)\b",
    re.M,
)
# A Dart part has no imports of its own: it is judged by the file it is part of.
# The legacy form `part of a.b;` names a library, not a file, so such a part
# counts only by its own imports
DART_PART = re.compile(r"^[+]?\ufeff?[ \t]*part[ \t]+of[ \t]+['\"]([^'\"]+)['\"]", re.M)
# Android resource folders a person sees: layouts, menus, drawables, colors,
# strings and themes. `raw/` holds data. `xml/` holds configuration, except a
# settings screen, which its root element marks
RES_UI_FOLDERS = ("layout", "menu", "drawable", "mipmap", "anim", "animator",
                  "navigation", "color", "values", "font", "transition", "interpolator")
SETTINGS_SCREEN = re.compile(r"<(?:[\w.]+\.)?PreferenceScreen\b")
# Bytes of an existing file searched for UI_IMPORTS: imports sit at the top
UI_SNIFF_BYTES = 65536
CODE_SUFFIXES = UI_SUFFIXES | NATIVE_SUFFIXES | set(
    ".py .rs .c .cc .cpp .h .hpp .go .js .mjs .ts .rb "
    ".sh .bash .zsh .fish .lua .sql .ipynb".split()
)
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)
# Every runtime's names for a patch: Codex and Copilot `apply_patch`, OpenCode
# `patchText` before its plugin maps it to `patch`
PATCH_KEYS = ("input", "patch", "patch_text", "patchText", "command")
GIT_ACTIONS = set(
    "add am apply branch checkout cherry-pick clean clone commit config fetch init "
    "merge mv pull push rebase reset restore revert rm stash switch tag worktree".split()
)
COMMENT_TOOLS = {
    "add_pr_review_comment", "edit_pr_review_comment", "reply_to_review_thread",
    "reply_and_resolve_review_thread",
}
PULL_REQUEST_TOOLS = {"create_pull_request", "update_pull_request"}
FORGE_COMMENT_ACTIONS = {"comment", "note", "review", "approve"}
FORGE_DRAFT_ACTIONS = {"create", "edit", "update"}


def skill_path(name: str) -> Path:
    """Use the installed core skill for receipts."""
    return SKILLS / name / "SKILL.md"


def reference_path(name: str) -> Path:
    """Use the installed supplemental page for receipts."""
    if name in SKILL_PAGES:
        return SKILLS / SKILL_PAGES[name] / name
    return SKILLS.parent / "reference" / name


def edit_paths(args: dict, cwd: str) -> set[Path]:
    """Include both names of a patch move and every file of a multi-file edit."""
    names = [args.get(key) for key in ("file_path", "notebook_path", "path")]
    for key in PATCH_KEYS:
        if isinstance(args.get(key), str):
            names.extend(name.strip() for name in PATCH_PATH.findall(args[key]))
    return {Path(cwd) / Path(name).expanduser() for name in names if isinstance(name, str)}


def file_head(path: Path) -> str:
    """The first UI_SNIFF_BYTES of a regular file, or "" for anything else."""
    try:
        # A FIFO or device named like a source is never opened. One swapped in
        # after the check opens nonblocking, never as a terminal, and fails the
        # second check on the open file
        if not stat.S_ISREG(os.stat(path).st_mode):
            return ""
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
    except (OSError, ValueError):
        # A new or unreadable file: only the edit's own text can show UI
        return ""
    try:
        file = os.fdopen(fd, "rb")
    except (OSError, ValueError):
        os.close(fd)
        return ""
    with file:
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return ""
            return file.read(UI_SNIFF_BYTES).decode("utf-8", "replace")
        except OSError:
            return ""


def is_ui_file(path: Path, text: str) -> bool:
    """Web UI by suffix, Android resources by folder, native sources by imports."""
    suffix = path.suffix.lower()
    if suffix in UI_SUFFIXES | UI_COPY_SUFFIXES:
        return True
    if suffix == ".xml":
        if path.parent.parent.name != "res":
            return False
        folder = path.parent.name.split("-")[0]
        if folder == "xml":
            return bool(SETTINGS_SCREEN.search(text) or SETTINGS_SCREEN.search(file_head(path)))
        return folder in RES_UI_FOLDERS
    if suffix not in NATIVE_SUFFIXES:
        return False
    if UI_IMPORTS.search(text):
        return True
    head = file_head(path)
    if UI_IMPORTS.search(head):
        return True
    if suffix != ".dart":
        return False
    # A part shares its library's imports, so its library decides. One level
    # only: a library is never a part itself
    part = DART_PART.search(text) or DART_PART.search(head)
    library = dart_library(path, part.group(1)) if part else None
    return bool(library) and bool(UI_IMPORTS.search(file_head(library)))


def dart_library(part: Path, uri: str) -> Path | None:
    """The file a `part of` URI names: relative to the part, or a `package:`
    URI under the nearest `lib/` above it. None when the URI names no file
    there, as the library-name form `part of a.b;` does."""
    if not uri.startswith("package:"):
        return part.parent / uri
    lib = next((folder for folder in part.parents if folder.name == "lib"), None)
    inside = uri.removeprefix("package:").partition("/")[2]
    return lib / inside if lib and inside else None


# Every runtime's names for the text an edit writes: Claude, Codex, Copilot
# (`create` sends `file_text`) and OpenCode (`newString`)
EDIT_TEXT_KEYS = ("content", "new_string", "new_str", "newString", "file_text")
PATCH_SECTION = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
PATCH_MOVE = re.compile(r"^\*\*\* Move to: (.+)$", re.M)


def edit_text(args: dict, path: Path, cwd: str) -> str:
    """The text an edit writes into [path]: its own section of a patch, or the
    edit's text when the tool writes a single file."""
    texts = [args[key] for key in EDIT_TEXT_KEYS if isinstance(args.get(key), str)]
    edits = args.get("edits")
    for edit in edits if isinstance(edits, list) else []:
        if isinstance(edit, dict):
            texts.extend(edit[key] for key in ("new_string", "new_str", "newString")
                         if isinstance(edit.get(key), str))
    for key in PATCH_KEYS:
        patch = args.get(key)
        if not isinstance(patch, str):
            continue
        heads = list(PATCH_SECTION.finditer(patch))
        if not heads:
            continue
        for head, after in zip(heads, heads[1:] + [None]):
            section = patch[head.end():after.start() if after else len(patch)]
            # A moved file's text lands at its `Move to` name
            names = [head.group(1), *PATCH_MOVE.findall(section)]
            if any(Path(cwd) / Path(name.strip()).expanduser() == path for name in names):
                texts.append(section)
    return "\n".join(texts)




def git_branch_or_config_action(action: str, args: list[str]) -> bool:
    """Match explicit branch, worktree, merge or config operations covered by Git detail."""
    if "--" in args:
        args = args[:args.index("--")]
    flags = {arg.partition("=")[0] for arg in args if arg.startswith("-")}
    if action == "branch":
        if flags & {"-l", "--list"}:
            return False
        return bool(args and not args[0].startswith("-")) or bool(flags & {
            "-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy",
        })
    if action == "worktree":
        return bool(args and args[0] in {"add", "remove", "move", "prune"})
    if action in {"switch", "checkout"}:
        create = {"-c", "-C", "--create", "--force-create"} if action == "switch" else {"-b", "-B"}
        return bool(flags & (create | {"--orphan"}))
    if action == "config":
        return bool(flags & {
            "--add", "--replace-all", "--unset", "--unset-all", "--rename-section",
            "--remove-section",
        }) or bool(args and args[0] in {"set", "unset", "rename-section", "remove-section"})
    return action == "merge"


def command_topics(words: list[str], pages: set[str]) -> set[str]:
    """Recognize literal command invocations without expanding or executing them."""
    while words and re.fullmatch(r"[A-Za-z_]\w*=.*", words[0]):
        words = words[1:]
    if not words:
        return set()
    command, args = Path(words[0]).name, words[1:]
    if command in {"env", "command"}:
        return command_topics(args, pages)
    if command.startswith("python") and args and Path(args[0]).name in {
        "plan_gate.py", "plan_decisions.py",
    }:
        return {"session"}
    if command == "agent-lock" and args:
        topics = {"locks"} if args[0] in {"acquire", "run", "break", "extend", "alarm"} else set()
        if args[0] == "run" and "--" in args:
            topics.update(command_topics(args[args.index("--") + 1:], pages))
        return topics
    if command == "agent-worker":
        if args and args[0] in {"init", "run", "send", "wait", "last"}:
            pages.add(DELIVERY_PAGE)
        if args and args[0] in {"init", "run", "send"}:
            pages.add(RUNTIME_PAGE)
        return COORDINATION
    if command == "agent-slots":
        if args[:1] == ["recover"]:
            pages.add(RUNTIME_PAGE)
        return COORDINATION
    if command == "coordinator_wake.py" or (
        command.startswith("python") and args and Path(args[0]).name == "coordinator_wake.py"
    ):
        pages.add(WAKE_PAGE)
        return COORDINATION | {"session"}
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
            if args[0] == "commit":
                pages.add(PUBLICATION_PAGE)
                return {"git", "reviews"}
            if git_branch_or_config_action(args[0], args[1:]):
                pages.add(GIT_PAGE)
            return {"git"}
    if command in {"gh", "glab"} and len(args) >= 2 and args[0] in {"mr", "pr", "issue", "release"}:
        kind, action = args[:2]
        if action in FORGE_DRAFT_ACTIONS:
            if kind == "release":
                pages.add(GIT_PAGE)
            else:
                pages.add(PUBLICATION_PAGE)
                if kind in {"mr", "pr"}:
                    pages.add(COMMENTS_PAGE)
        elif action in FORGE_COMMENT_ACTIONS and kind != "release":
            pages.add(COMMENTS_PAGE)
        if action in {"create", "merge"}:
            return {"git", "reviews"}
        if action in FORGE_COMMENT_ACTIONS | FORGE_DRAFT_ACTIONS:
            return {"reviews", "git"} if kind == "release" else {"reviews"}
    return set()


def shell_topics(command: str, pages: set[str]) -> set[str]:
    """Handle literal shell commands and common lists/pipelines, not scripts."""
    topics: set[str] = set()
    for line in command.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        words: list[str] = []
        try:
            for word in lexer:
                if word in {";", "&&", "||", "|", "&"}:
                    topics.update(command_topics(words, pages))
                    words = []
                else:
                    words.append(word)
        except ValueError:
            # A multiline quotation is outside this recognizer.
            continue
        topics.update(command_topics(words, pages))
    return topics


def required_topics(event: dict, pages: set[str] | None = None) -> set[str]:
    """Return required skills and collect any triggered supplemental pages."""
    if pages is None:
        pages = set()
    topics = _event_topics(event, pages)
    # The design stages and critique procedure bind like the design skill itself
    if "design" in topics:
        pages.update(DESIGN_PAGES)
    return topics


def _event_topics(event: dict, pages: set[str]) -> set[str]:
    """Map one tool event to skills and collect its own supplemental pages."""
    name = event.get("tool_name", "").removeprefix("functions.")
    args = event.get("tool_input") or {}
    if isinstance(args, str) and name == "apply_patch":
        args = {"input": args}
    if name in {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "edit", "create"}:
        cwd = event.get("cwd") or "."
        paths = edit_paths(args, cwd)
        topics = set()
        for path in paths:
            suffix = path.suffix.lower()
            if suffix in CODE_SUFFIXES:
                topics.update(CODE)
            if path.parent.name == "bin" and path.name in {
                "agent-worker", "agent_worker_test.py",
                "coordinator_wake.py", "coordinator_wake_test.py",
            }:
                topics.update(CODE | {"agent-controls"})
            if suffix == ".rs" or path.name == "Cargo.toml":
                topics.update(CODE | {"rust"})
            if is_ui_file(path, edit_text(args, path, cwd)):
                topics.add("design")
            if path.resolve().is_relative_to(GUIDES_ROOT.resolve()):
                topics.add("guides")
            if path.name == "plan.md" or ".by-session" in path.parts:
                topics.add("session")
            shared_reference = (
                path.parent.name == "reference"
                and path.parent.parent.name in {"claude", ".claude"}
            )
            if shared_reference or path.name in {
                "CLAUDE.md", "AGENTS.md", "copilot-instructions.md", "SKILL.md",
            } or (
                {"claude", "copilot", "codex", ".claude", ".copilot", ".codex"} & set(path.parts)
                # A skill's other pages bind like its SKILL.md
                and ("hooks" in path.parts or ("skills" in path.parts and path.suffix == ".md")
                     or path.name in {
                    "work.md", "ste.md", "conventions.md", "hooks.json", "settings.json",
                })
            ):
                topics.add("agent-controls")
        return topics
    if name in {"Bash", "bash", "exec_command"}:
        return shell_topics(args.get("command", args.get("cmd", "")), pages)
    if name in COMMENT_TOOLS:
        pages.add(COMMENTS_PAGE)
        return {"reviews"}
    if name in PULL_REQUEST_TOOLS:
        pages.update({COMMENTS_PAGE, PUBLICATION_PAGE})
        return {"reviews", "git"} if name == "create_pull_request" else {"reviews"}
    if name == "create_issue":
        pages.add(PUBLICATION_PAGE)
        return {"reviews"}
    if name == "rename_branch":
        pages.add(GIT_PAGE)
        return {"git"}
    if name in {"create_session", "open_pr_session", "open_issue_session"}:
        coordinated = args.get("coordinate_with_creator") is not False and not args.get("detached")
        if args.get("kickoff") and coordinated:
            pages.update({RUNTIME_PAGE, DELIVERY_PAGE, DISPATCH_PAGE})
            return COORDINATION
        return COORDINATION if name == "create_session" else set()
    if name in {"run_dynamic_workflow", "respond_to_session_plan_v2",
                "send_session_message", "write_agent", "stop_agent"}:
        return COORDINATION
    if name in {"Agent", "Task", "task", "spawn_agent"}:
        role = args.get("agent_type", args.get("subagent_type", ""))
        if name == "task":
            pages.add(RUNTIME_PAGE)
        if role in {"code-review", "standard-code-reviewer", "complex-code-reviewer"}:
            pages.add(JUDGMENT_PAGE)
            return CODE | {"delegation", "reviews"}
        if role == "design-specialist":
            return {"delegation", "design"}
        if role == "implementer":
            return CODE | {"delegation"}
        return {"delegation"}
    return set()
