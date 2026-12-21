---
name: code-style
description: Write, revise or review code, comments and tests
---

# Changing code

## Before editing

Read contributor instructions, lints, formatters, nearby code and recent commits. Follow house style unless it hides a correctness problem. Refresh my unfinished work first. Propagate the change through callers. After restructuring, check that no old draft reintroduced a fixed bug

Make the smallest reviewable change, in place. Warn before an unavoidable whole-file rewrite. Move code unchanged. Keep behavior, refactoring and formatting in separate changes. Propose further cleanup separately. A readability edit keeps effects, order, errors and logging, visits after the first failure included. Ask before changing them

## Who owns the decision

At each boundary, name what each side promises, who owns each value and how the caller sees a broken promise. Prefer one writer. For shared writers, document coordination and failure. Put unenforced obligations where someone could break them

Search existing types, helpers, formatters and test support. Read current signatures. Improve a mismatched API or explain the workaround. Put common retry and error policy in the callee. Expose what callers need, not every operation of the primitive below

Start concrete. Use the general concept when it costs nothing. Add machinery for a second real consumer, not a possible one. Split different operations instead of adding a mode flag. Similar lines need not change together. Do not move arguments into hidden state that requires a call order

Weigh owning code (tests, upkeep) against a dependency's trust, maintenance, transitive cost, coupling and upstream support. Give the reason in a sentence or two. Prefer an established solution for hard correctness problems. Own small stable leaves when cheaper. Bring costly trade-offs to me

## Read from the top

Keep the algorithm visible. Inline pass-throughs and pairs that only make sense together. Keep a local exit with its loop. Extract a meaningful step, predicate, repeated policy, independently tested operation or long loop body with its own exits, when the interface costs less to understand than the behavior. Judge by reading, not line counts

Name intermediate results when an expression reads inside out. Keep familiar idioms and left-to-right chains. Use a loop for ordered checks or side effects. Exit failed steps early. Compute common work once. Remove unused parameters, passes, collections and speculative settings

Give positions meaning: name subsets, units, constants, choices and interchangeable arguments. Derive state instead of synchronizing copies. Key collections by the identity they enforce. Share definitions across consumers. Test the real implementation, not a transcription. Keep test injection narrow and say why it exists

Name the actual state or effect: intended or completed, reversible or permanent, requested or blocked. Make expense, danger, stubs and unsafe defaults visible. Use the team's terms, expand ambiguous abbreviations, define thresholds. Name maps by values. Give siblings the same verb and show the difference. Rename only for a concrete gain. If a name or summary is hard to write, recheck the design

## Failure and output

Handle expected failures or propagate them with context. Bad files, stored rows and peer replies are operational failures. Reject unusable configuration at startup. Assert an impossible internal state with the invariant and observed value. Explain a deliberate discard at the site. Trace every skip, drop and abandoned attempt. Return an error if partial output would be false

Plan counters and state dumps with the feature, so an operator can locate the fault. A message gives effect, cause, IDs, operation, both sides of a conflict, and expected and observed values, built once. Use consistent error classes across siblings. Choose the HTTP status by the client's next action

Errors: bugs, corruption, required intervention. Warnings: expected degradation. Info or debug: routine events. Report earlier failures even after fallback. Give elapsed wait time. Put each field on its own line, labeled by source or instant. Lead with the affected object in product terms. Keep internal addresses and components for support unless actionable. Sending a command never confirms its effect

## Maintenance

Start a nontrivial module with its problem, components, state owners and invariants, short explanation first. Document public meaning and guarantees before details. Keep implementation reasons at the decision. Explain surprising order, intentional omissions, non-obvious branches, fixed tie breaks and likely mistakes. Short step labels may orient a reader. Keep a relevant human joke next to a literal explanation

An explanation stands alone and matches local summary verbs and field style. Check actor, ownership and direction. No invented terms, compressed slogans, repeated transitions, prompt text or promises nobody made. Keep private helper docs proportionate. After a rename, reread all comments, messages and examples. Fix stale text

Before handoff, read the diff as a caller. Fix each place where you jumped, decoded a position, reconstructed a cause or duplicated a block to avoid a helper. Check every surprising exception and explain it at its site when needed

## Size and compatibility

### Must

- Keep the quality of the code around your change intact
- Never log secrets (tokens, passwords, keys) or sensitive payloads. Log identifiers and key context, not full payloads
- Size: for refactors, size-sensitive work or on request, report net line changes (product code, tests and docs separately, with scope, exclusions and counting method) and what added product code buys. When I raise size or verbosity, first measure like for like (product against product, same scope and method). Then deliver measured reductions, not candidates, plus a non-regression check in repository tooling that only reviewed baseline changes may raise. Over a size, memory or time budget, measure alternatives against the same baseline before asking me to raise it. Never raise it yourself. Prefer removing code or work. Report a custom subsystem's line cost with its saving
- Never add a project-wide document-everything rule, such as a missing-docs lint. Document published or stable APIs, invariants, units, contracts and non-obvious reasons. If an existing rule mostly yields comments that restate names, propose narrowing it
- A change to a stored format, ABI or wire version lists every consumer (other repositories, plugins, SDKs, fixtures) from the project's consumer table, with a check per consumer before landing. Add a missing table
- A feature branch bumps each contract, stored-format, ABI or wire version at most once before merging into main or dev. Nobody depends on a feature branch, so later changes on it fold into that bump

### Should

- Trailing commas in multi-line literals
- Lightweight constructors without I/O or network. Explicit lifecycle methods like `connect()`/`load()`
- Modern language features (C++: compile-time features, templates, smart pointers; Python typing below)
- State as types whose variants carry their own data, not optional fields or parallel collections kept aligned
- No redundant type mirrors across layers. Distinct types only for different invariants, trust boundaries, dependencies, ownership or versioning. Derive or test the conversions
- Split a module that owns more than one of orchestration, storage mechanics, process supervision and presentation
- Slight line overflow is fine for URLs or very readable strings

### Avoid

- Excess blank lines inside `if`/`for`/`try` blocks

## Python

Repository tooling (formatter, linter, type checker) wins over these rules

### Must

- Names: `snake_case` for variables, functions, modules, files, packages; `PascalCase` for classes and exceptions, custom errors ending in `Error`; `UPPER_SNAKE_CASE` constants; one leading `_` for internal members, dunder only when name mangling is truly needed; booleans read naturally (`is_*`, `has_*`, `should_*`, `enabled`); test files `*_test.py`
- PEP 8: 4-space indent, no trailing whitespace, 88-char lines. Imports: stdlib, third-party, local, one blank line between groups, no wildcard imports
- Annotate all arguments and returns, especially public APIs
- Google-style docstrings on public modules, classes and functions, matching behavior
- Follow the repository's package and module layout. No mutable global state
- Raise specific exceptions with actionable context. Never swallow one silently

### Should

- Modern typing: `list[int]`, `dict[str, int]`, `tuple[int, ...]`, `X | None` (`from __future__ import annotations` if needed)
- Absolute imports, f-strings, consistent returns (no unpredictable mix of values and `None`)
- Chain wrapped exceptions: `raise DomainError(...) from exc`
- Context managers for resources, `finally` only when needed
- Composition over inheritance, `@dataclass` for simple value objects
- Tests: AAA structure, deterministic, fixtures for shared setup
- Units in constant names: `*_S`, `*_MS`, `*_BYTES`, `*_MB`, `*_PCT`
- A small public API, optionally with `__all__`

### Avoid

- Dumping grounds like `utils.py`, `helpers.py`, `misc.py`, unless narrowly scoped and clearly named
- `Any`, unless necessary and explained
- Side effects (I/O, network, global mutation) in `compute_*`/`build_*` functions
- `except Exception:` unless it re-raises or wraps into a meaningful domain error
- `print()` outside CLI or user-facing script output
- Hard-coded secrets, `eval`/`exec`, string-formatted SQL (parameterize it)
- Time-based flaky tests. Sleeps only as literal `time.sleep(x)` with an explicit reason
