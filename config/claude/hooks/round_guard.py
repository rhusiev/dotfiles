"""Recognize costly literal shell launches, including nested agent callbacks.

Only a frozen, single-use command can cross the broad gate. Narrow commands
need no clock. Shell text is not a test-impact map or a script interpreter.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import shlex
import stat

from agent_caps import shell_segments, unwrapped
from round_clock import (
    anomaly_notice, command_rules, enabled, inspect_round, project, turn_off,
)

RUST = "cargo nextest run -p PKG -E 'test(=CASE)'"
PYTHON = "pytest path/test_file.py::test_case"
NODE = "npm test -- path/case.test.js"
BROWSER = "npx playwright test case.spec.ts --project=chromium"
IMAGE = "reuse a pinned image and mount changed tests read-only"
TOOLS = "reuse cached tools and browsers; provision only changed inputs"
OPTIONS = r"(?:\s+(?:-\S+|\+\S+))*\s+"
INSTALL = re.compile(
    rf"\b(?:pip[\d.]*|playwright|cargo|dnf){OPTIONS}install(?:-deps)?\b"
    rf"|\b(?:npm|pnpm|yarn|bun){OPTIONS}(?:install|i|ci|add)\b"
    rf"|\bapt(?:-get)?{OPTIONS}(?:install|update)\b|\bapk{OPTIONS}add\b"
)
VOLATILE = re.compile(
    r"(?:^|/)(?:\.|\*{1,2}|src|source|sources|app|lib|tests?|packages|crates|"
    r"frontend|backend|ui)(?:/\*{1,2})?/?$|"
    r"\.(?:tar(?:\.\w+)?|tgz|zip|patch|diff|rs|py|jsx?|tsx?|go|java|kt|c|cpp)$",
    re.IGNORECASE,
)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
CONTAINERS = {"docker", "podman", "buildah"}
RUNNERS = {
    "cargo", "cargo-nextest", "nextest", "pytest", "py.test", "go",
    "jest", "vitest", "playwright", "npm", "npx", "pnpm", "yarn", "node",
    "make", "pip", "pip3", "apt", "apt-get", "bun", "unittest",
} | SHELLS | CONTAINERS
REDIRECT = re.compile(r"(?:<<<|<>|[<>]&|>\||&?>>?|<)$")
SUBSTITUTION = re.compile(
    r"""'[^']*'|\\.|(?<!\S)\#[^\n]*|`(?P<script>(?:\\.|[^`\\])+)`""",
)


@dataclass(frozen=True)
class Check:
    """One broad operation and a focused alternative for its caller."""

    stage: str
    alternative: str
    recipe: Path | None = None
    cwd: Path | None = None
    scope: str = ""


def _sources(text: str) -> list[str]:
    text = re.sub(r"^(?:--\S+\s+)*", "", text)
    words = json.loads(text) if text.startswith("[") else shlex.split(text)
    if not isinstance(words, list) or len(words) < 2:
        raise ValueError("Cannot identify COPY inputs")
    return words[:-1]


def lint_recipe(path: Path) -> bool:
    """Reject volatile inputs before tool installation, including inherited stages.

    Return whether the recipe provisions tools. Never block on stdin or a FIFO.
    """
    if not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > 1_000_000:
        raise ValueError("Require a local regular recipe under 1 MB")
    text = re.sub(r"\\\r?\n\s*", " ", path.read_text())
    stages: dict[str, bool] = {}
    volatile = installs = False
    stage = ""
    for line in text.splitlines():
        parts = line.strip().split(maxsplit=1)
        if len(parts) != 2:
            continue
        key, value = parts[0].upper(), parts[1]
        if key == "FROM":
            names = [w.lower() for w in value.split() if not w.startswith("--")]
            stage = names[-1] if "as" in names else ""
            volatile = stages.get(names[0], False)
        elif key in {"COPY", "ADD"} and not value.startswith("--from="):
            volatile |= any(bool(VOLATILE.search(src)) for src in _sources(value))
        elif key == "RUN" and INSTALL.search(re.sub(r'["\[\],]', " ", value)):
            if volatile:
                raise ValueError(
                    f"{path.name}: install tools and browsers before volatile COPY/ADD"
                )
            installs = True
        if stage:
            stages[stage] = volatile
    return installs


def _values(args: list[str], *flags: str) -> list[str]:
    values = []
    for index, arg in enumerate(args):
        name, sep, value = arg.partition("=")
        if name in flags:
            following = args[index + 1] if index + 1 < len(args) else ""
            values.append(value if sep else following)
        elif arg[:2] in flags and len(arg) > 2:
            values.append(arg[2:])
    return values


def _literal(value: str) -> bool:
    return bool(re.search(r"[\w]", value) and not value.startswith("-")
                and not re.search(r"[*?$`{}]", value))


def _go_case(value: str) -> bool:
    """Allow literal Go names and subtests with optional regexp anchors."""
    return all(
        re.fullmatch(r"\^?[A-Za-z0-9_:-]+\$?(?:/\^?[A-Za-z0-9_:-]+\$?)*", name)
        and name.removeprefix("^").removesuffix("$") != "Test"
        for name in value.split("|")
    )


def _nextest_selected(expression: str) -> bool:
    """Check each union arm after validating, then masking, regex operands."""
    if re.search(r"\$[{A-Za-z_]|`", expression):
        return False
    pattern = re.compile(r"/((?:\\.|[^/\\])*)/")
    for match in pattern.finditer(expression):
        body = match[1]
        if (not re.search(r"[A-Za-z0-9_]{2,}", body)
                or re.search(r"\.[+*]|(?:^|\|)\.?(?:\||$)", body)):
            return False
    masked = pattern.sub("pattern", expression)
    if re.search(r"\b(?:all|default)\s*\(|\bnot\b|!|\.\*|~\s*test\(", masked):
        return False
    for arm in re.split(r"[|+]|\bor\b", masked):
        # A subtraction narrows the left operand. A test on the right excludes
        # cases but cannot make a package-wide selection focused.
        positive = re.split(r"(?<=\))\s*-", arm, maxsplit=1)[0]
        if not re.search(r"\btest\([^,)]*\w", positive):
            return False
    return True


def _cargo_selected(args: list[str]) -> bool:
    """Option values such as profiles, job counts and manifests are not tests."""
    rust_flags = args[:args.index("--")] if "--" in args else args
    filters = _values(rust_flags, "-E", "--filterset", "--filter-expr")
    if filters:
        return all(_nextest_selected(expr) for expr in filters)
    if set(rust_flags) & {"--workspace", "--all"}:
        return False
    if "--no-run" in rust_flags:
        packages = _values(rust_flags, "-p", "--package")
        return not packages or len(packages) == 1 and _literal(packages[0])
    if any(_literal(v) for v in _values(rust_flags, "--test")):
        return True
    if "--" in args:
        harness = args[args.index("--") + 1:]
        if "--exact" in harness and any(
            _literal(v) for v in _operands(harness, {"--test-threads", "--skip"})
        ):
            return True
    takes_value = {
        "-p", "--package", "--bin", "--example", "--bench", "--test",
        "--features", "-F", "--profile", "--cargo-profile", "--manifest-path",
        "--target", "--target-dir", "--config", "--jobs", "-j", "--color",
        "--message-format", "--test-threads", "--partition", "--status-level",
        "--failure-output", "--success-output", "--retries", "--exclude",
        "--final-status-level", "--run-ignored", "--max-fail", "--config-file",
        "--archive-file", "--archive-format", "--store-dir", "--build-jobs",
    }
    return any(
        _literal(arg) and arg not in {"test", "tests"}
        for arg in _operands(rust_flags, takes_value)
    )


def _operands(args: list[str], takes_value: set[str]) -> Iterator[str]:
    """Yield non-option operands, excluding option arguments."""
    words = iter(args)
    for arg in words:
        if arg in takes_value:
            next(words, None)
        elif arg and not arg.startswith("-"):
            yield arg


def _test_file(args: list[str], pattern: str) -> bool:
    options = {
        "--config", "-c", "--rootdir", "--ignore", "--ignore-glob",
        "--deselect", "--setupFiles", "--reporter", "--outputFile",
        "--testPathIgnorePatterns",
    }
    return any(
        _literal(word) and re.search(pattern, word)
        for word in _operands(args, options)
    )


def _recipe(tool: str, args: list[str], cwd: Path) -> Path:
    files = _values(args, "-f", "--file")
    if files:
        if len(files) != 1 or not _literal(files[0]):
            raise ValueError("Supply one local recipe with -f PATH")
        return cwd / files[0]
    fields = {
        "-t", "--tag", "--build-arg", "--target", "--iidfile", "--platform",
        "--cache-from", "--cache-to", "--network", "--output", "-o", "--label",
        "--secret", "--ssh", "--progress", "--pull-policy",
    }
    paths = list(_operands(args, fields))
    if len(paths) > 1:
        raise ValueError("Use -f PATH for an ambiguous build context")
    context = cwd / (paths[0] if paths else ".")
    if tool != "docker" and (context / "Containerfile").is_file():
        return context / "Containerfile"
    return context / "Dockerfile"


def _runner(
    tool: str, args: list[str], cwd: Path, provision: bool,
) -> Check | None:
    before_separator = args[:args.index("--")] if "--" in args else args
    if "--help" in before_separator:
        return None
    if (tool == "playwright" or provision) and INSTALL.match(" ".join([tool, *args])):
        return Check("provision", TOOLS)
    if tool == "cargo":
        args = [arg for arg in args if not arg.startswith("+")]
        if args[:1] == ["t"]:
            return _runner("cargo", ["test", *args[1:]], cwd, provision)
        if "nextest" in args:
            return _runner("nextest", args[args.index("nextest") + 1:], cwd, provision)
        if "test" in before_separator and (
            args[0] == "test" or args[0].startswith("-")
        ):
            if not _cargo_selected(args[args.index("test") + 1:]):
                return Check("tests", RUST)
            return None
    if tool in {"nextest", "cargo-nextest"}:
        run = next((i for i, word in enumerate(args) if word in {"run", "r"}), None)
        if run is not None and not _cargo_selected(args[run + 1:]):
            return Check("tests", RUST)
        return None
    if tool in {"pytest", "py.test"}:
        if {"--collect-only", "--co", "--version", "-V"} & set(before_separator):
            return None
        if not (_test_file(args, r"\.py(?:::|$)")
                or any(_literal(v) and v not in {"test", "tests"}
                       and not re.search(r"\bnot\b", v)
                       for v in _values(args, "-k"))):
            return Check("tests", PYTHON)
        return None
    if tool == "unittest":
        cases = list(_operands(args, {"-s", "-t", "-p"}))
        patterns = _values(args, "-p", "--pattern", "-k")
        starts = _values(args, "-s", "--start-directory")
        subdir = (len(starts) == 1 and _literal(starts[0])
                  and cwd in (cwd / starts[0]).resolve().parents)
        if not (any(_literal(p) or subdir and p == "*_test.py" for p in patterns)
                or "discover" not in args and any(_literal(c) for c in cases)):
            return Check("tests", "avoid root discovery; use "
                         "python3 -m unittest module.Class.test_case")
        return None
    if tool == "go" and args[:1] == ["test"]:
        if _values(before_separator, "-list"):
            return None
        filters = _values(args, "-run")
        if not filters or not all(_go_case(v) for v in filters):
            return Check("tests", "go test ./pkg -run '^TestCase$'")
        return None
    if tool == "playwright" and "test" in args:
        engines = _values(args, "--project", "--browser")
        if (len(engines) != 1 or not _literal(engines[0]) or engines[0] == "all"
                or not (_test_file(args, r"\.[cm]?[jt]sx?(?::\d+)?$")
                        or any(_literal(v) for v in _values(args, "--grep", "-g")))):
            return Check("browser", BROWSER)
        return None
    script = tool in {"npm", "pnpm", "yarn", "bun"} and any(
        arg == "test" or arg.startswith("test:") for arg in args
    )
    if tool in {"jest", "vitest"} or script or tool == "node" and "--test" in args:
        selected = args[args.index("--") + 1:] if "--" in args else []
        if not (script and selected and _literal(selected[0])
                or _test_file(args, r"\.[cm]?[jt]sx?$")
                or any(_literal(v) for v in _values(args, "-t", "--testNamePattern"))):
            return Check("tests", NODE)
        return None
    if tool in {"make", "just"} and set(args) & {
        "test", "tests", "test-all", "check-all", "ci", "full-gate",
    }:
        return Check("tests", "select one case through the project runner")
    if tool in CONTAINERS and "compose" in args and "--build" in args:
        return Check("image", IMAGE)
    if tool in CONTAINERS and set(args) & {"build", "bud"}:
        if "compose" in args:
            return Check("image", IMAGE)
        index = next(i for i, arg in enumerate(args) if arg in {"build", "bud"})
        return Check("image", IMAGE, _recipe(tool, args[index + 1:], cwd))
    return None


def _wrapped(tool: str, args: list[str]) -> bool:
    if not args:
        return False
    if tool in CONTAINERS:
        return args[0] in {"run", "exec"}
    if tool in {"npx", "uv", "uvx", "poetry", "pipenv"}:
        return True
    if tool in {"npm", "pnpm", "yarn", "bun"}:
        return args[0] in {"exec", "dlx", "playwright", "jest", "vitest"}
    return False


def _project_check(
    rules: dict, tool: str, args: list[str], env: list[str],
) -> Check | None:
    """Match additional literal project rules. They cannot relax built-in checks."""
    words = [tool, *(a for a in args if not a.startswith("+"))]
    for rule in rules.get("commands", []):
        prefix = rule["prefix"]
        if words[:len(prefix)] != prefix:
            continue
        if rule.get("any") and not set(rule["any"]).intersection(words[len(prefix):]):
            continue
        if key := rule.get("selector"):
            matches = [w for w in env if w.startswith(key + "=")]
            pair = rule.get("selector_format") == "pair"
            pattern = r"[\w.:-]+=[\w.:-]+" if pair else r"[\w.:-]+"
            if (len(matches) == 1
                    and re.fullmatch(pattern, matches[0].partition("=")[2])):
                continue
        return Check(rule["stage"], rule["focus"])
    return None


def _python_entry(args: list[str]) -> list[str]:
    """Skip interpreter options, not inline code or script arguments."""
    index = 0
    while index < len(args):
        option = args[index]
        if option in {"-m", "--"}:
            return args[index + 1:]
        if option in {"-W", "-X", "--check-hash-based-pycs"}:
            index += 2
        elif re.fullmatch(r"-[BEIOPSbsuvq]+|-[WX].+", option):
            index += 1
        else:
            break
    return args[index:]


def _wrapped_entry(args: list[str], custom: set[str]) -> list[str]:
    """Find a literal runner after wrapper options and their values."""
    for index, word in enumerate(args):
        name = Path(word).name
        if name in RUNNERS or name in custom or name.startswith("python"):
            return args[index:]
    return []


def _commands(command: str) -> Iterator[list[str]]:
    """Remove redirect operands, retaining arguments on either side."""
    pending = []
    operand = ""
    for segment, separator in shell_segments(command.replace("\\\n", "")):
        try:
            words = shlex.split(segment, comments=True)
        except ValueError:
            # Preserve a literal launch prefix, not arbitrary prose or data.
            words = segment.split()
        if operand == "<<<" and words and pending and Path(pending[0]).name in SHELLS:
            # A shell interprets its stdin. Never execute it in the hook.
            pending.extend(["-c", words[0]])
        if operand:
            words = words[1:]
        # shell_segments groups adjacent operators. In `cmd;>log next`, the
        # semicolon ends cmd but the redirect belongs to next.
        redirect = REDIRECT.search(separator)
        operand = redirect.group() if redirect else ""
        inline = redirect is not None and redirect.start() == 0
        if inline and words and words[-1].isdigit() and segment.endswith(words[-1]):
            words.pop()
        pending.extend(words)
        if not inline and pending:
            yield pending
            pending = []


def _stage(tool: str, args: list[str], rules: dict) -> str:
    """Group related runner commands without treating status probes as stages."""
    if set(args) & {"--version", "-V", "-h", "--help", "--collect-only", "--co"}:
        return ""
    if ("list" in args and (tool in {"nextest", "cargo-nextest"}
                           or tool == "cargo" and "nextest" in args)):
        return ""
    if tool == "go" and _values(args, "-list"):
        return ""
    if tool == "playwright":
        return "browser" if "test" in args else ""
    if tool in {"pytest", "py.test", "unittest", "jest", "vitest", "nextest",
                "cargo-nextest"} or set(args) & {"test", "nextest", "t", "--test"}:
        return "tests"
    if set(args) & {"check", "clippy", "fmt"}:
        return "check"
    if "build" in args:
        return "build"
    for rule in rules.get("commands", []):
        prefix = rule["prefix"]
        if [tool, *args][:len(prefix)] == prefix:
            return rule["stage"]
    return ""


def _checks(
    command: str, cwd: Path, depth: int = 0, *, container: bool = False,
    scope: str = "", focused: list[tuple[Path, str, str]] | None = None,
) -> Iterator[Check]:
    """Inspect literal wrappers without executing commands or expanding variables."""
    if depth > 8:
        raise ValueError("Too many nested shell commands to inspect")
    if "`" in command:
        for token in SUBSTITUTION.finditer(command):
            if token["script"]:
                yield from _checks(
                    token["script"], cwd, depth + 1, container=container, scope=scope,
                    focused=focused,
                )
    cache = {}
    for words in _commands(command):
        env = [w for w in words if "=" in w]
        selected = next((s.split("=", 1)[1] for s in env
                         if s.startswith("AGENT_ROUND_SCOPE=")), scope)
        key = (cwd, selected)
        if key not in cache:
            root = project(cwd)
            try:
                cache[key] = command_rules(root, selected) if enabled(root, selected) else None
            except (OSError, ValueError, KeyError, TypeError):
                # A broken optional project mapping cannot disable built-in checks.
                cache[key] = {}
        rules = cache[key] or {}
        custom = {r["prefix"][0] for r in rules.get("commands", [])}
        inside = container
        words = unwrapped(words)
        while words:
            tool = Path(words[0]).name
            args = words[1:]
            if tool == "cd" and args:
                cwd = (cwd / Path(args[-1]).expanduser()).resolve()
                break
            if tool in {"if", "then", "do", "else", "!", "{"}:
                words = unwrapped(args)
            elif tool in {"xargs", "caffeinate", "arch", "stdbuf"}:
                words = _wrapped_entry(args, custom)
            elif tool == "agent-lock" and "--" in args:
                words = unwrapped(args[args.index("--") + 1:])
            elif tool in rules.get("wrappers", []) and tool not in RUNNERS:
                words = unwrapped(args)
                if words and words[0].startswith("-"):
                    words = _wrapped_entry(args, custom)
            elif tool == "eval":
                yield from _checks(
                    " ".join(args), cwd, depth + 1, container=inside, scope=selected,
                    focused=focused,
                )
                break
            elif tool in SHELLS:
                for i, arg in enumerate(args[:-1]):
                    if re.fullmatch("-[a-zA-Z]*c[a-zA-Z]*", arg):
                        yield from _checks(
                            args[i + 1], cwd, depth + 1,
                            container=inside, scope=selected, focused=focused,
                        )
                        break
                else:
                    if args and Path(args[0]).name in custom:
                        words = args
                        continue
                break
            elif tool.startswith("python"):
                words = _python_entry(args)
                if words and Path(words[0]).name in {"round_clock", "round_clock.py"}:
                    changes = {
                        "start", "repair", "retry", "reassign", "close", "record",
                        "off", "on",
                    }
                    if set(words[1:]) & changes:
                        yield Check("dispatch", "ask the coordinator to set the clock")
                    break
            elif _wrapped(tool, args):
                inside |= tool in CONTAINERS
                words = _wrapped_entry(args, custom)
            else:
                if cache[key] is None:
                    break
                check = _runner(tool, args, cwd, inside)
                if not check:
                    check = _project_check(rules, tool, args, env)
                if check:
                    yield replace(check, cwd=cwd, scope=selected)
                elif focused is not None and not focused and tool in RUNNERS | custom:
                    if stage := _stage(tool, args, rules):
                        focused.append((project(cwd), selected, stage))
                break


def refusal(
    event: dict, command: str, *, original: str | None = None,
    notices: list[str] | None = None,
) -> str | None:
    """Deny a recognized broad launch unless its exact stage can be claimed."""
    args = event.get("tool_input") or {}
    cwd = (Path(event.get("cwd") or ".") / (args.get("workdir") or ".")).resolve()
    once = command.lstrip().startswith("AGENT_ROUNDS_OFF=")
    focused = [] if notices is not None or once else None
    checks = list(_checks(command, cwd, focused=focused))
    if once and (checks or focused):
        if (event.get("agent_id") or len(checks) > 1 or len(list(_commands(command))) != 1
                or checks and checks[0].stage == "dispatch"):
            return "ROUND: only a top-level session can exempt one separate runner command"
        try:
            reason = shlex.split(command)[0].partition("=")[2]
            receipt = turn_off(project(cwd), reason, original or command)
        except (OSError, ValueError) as error:
            return f"ROUND: cannot record one-command exception: {error}"
        if notices is not None:
            notices.append(receipt)
        return None
    if not checks:
        if focused and notices is not None:
            if timing := anomaly_notice(*focused[0]):
                notices.append(timing)
        return None
    check = checks[0]
    if check.stage == "dispatch":
        if event.get("agent_id") or len(checks) > 1:
            return f"ROUND: {check.alternative} in a separate call"
        return None
    cwd = check.cwd or cwd
    root = project(cwd)
    reason = ""
    if len(checks) > 1:
        reason = "Split broad stages; freeze one command per stage"
    elif check.recipe:
        try:
            provisions = lint_recipe(check.recipe)
            if provisions and re.search(r"(?<!\S)--no-cache(?![-\w])", command):
                reason = "Do not disable the tool and browser layer cache"
        except (OSError, ValueError, TypeError) as error:
            reason = f"Recipe not approved: {error}"
    owner = event.get("agent_id") or event.get("session_id", "")
    try:
        if cwd != root:
            reason = reason or "Run qualification at the frozen project root"
        if reason:
            reason += ". " + inspect_round(
                root, scope=check.scope, denied_stage=check.stage,
            )
        else:
            summary = inspect_round(
                root, check.stage, original or command, owner, scope=check.scope,
            )
            if notices is not None and summary:
                notices[:] = [summary]
            return None
    except ValueError as error:
        reason = f"{reason}. {error}" if reason else str(error)
    return f"ROUND: {check.stage}: {reason}. Instead: {check.alternative}"
