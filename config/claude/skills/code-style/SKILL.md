---
name: code-style
description: Write, revise or review code, comments and tests
---

# Changing code

## Before editing

Read contributor instructions, lints, formatters, nearby code and recent commits. Follow the house style unless it hides a correctness problem. Refresh my unfinished work before editing. Propagate the change through callers. After restructuring, check that an old draft did not reintroduce a fixed bug

Make the smallest reviewable change. Edit in place. Warn before an unavoidable whole-file rewrite. Move code unchanged. Separate behavior, refactoring and formatting into different changes. Propose remaining cleanup separately. A readability edit preserves effects, order, errors and logging, including visits after the first failure. Ask before changing them

## Who owns the decision

For each boundary, name what each side promises, who owns each value and how the caller sees a broken promise. Prefer one writer. Document coordination and failure for shared writers. Put unenforced obligations where someone could break them

Search existing types, helpers, formatters and test support. Read current signatures. Improve a mismatched API or explain the workaround. Put common retry and error policy in the callee. Expose what callers need, not every operation of the underlying primitive

Start concrete. Use the general concept when it costs nothing. Add machinery for a second real consumer, not a possible one. Split different operations instead of adding a mode flag. Similar lines need not change together. Avoid moving arguments into hidden state that requires a call order

Compare ownership, tests and upkeep with dependency trust, maintenance, transitive cost, coupling and upstream support. Give the reason in a sentence or two. Prefer an established solution for hard correctness problems. Own small stable leaves when cheaper. Bring costly trade-offs to me

## Read from the top

Keep the algorithm visible. Inline pass-throughs and pairs that only make sense together. Keep a local exit with its loop. Extract a meaningful step, predicate, repeated policy, independently tested operation or long loop body with its own exits. The interface should cost less to understand than the behavior. Judge the result by reading it, not counting lines

Name intermediate results when an expression reads inside out. Keep familiar idioms and left-to-right chains. Use a loop for ordered checks or side effects. Exit failed steps early. Compute common work once. Remove unused parameters, passes, collections and speculative settings

Give positions meaning. Name subsets, units, constants, choices and interchangeable arguments. Derive state instead of synchronizing copies. Key collections by the identity they enforce. Share definitions across consumers and test the real implementation, not a transcription. Keep test injection narrow and document why it exists

Name the actual state or effect. Distinguish intended from completed, reversible from permanent, requested from blocked. Make expense, danger, stubs and unsafe defaults visible. Use the team's terms, expand ambiguous abbreviations and define thresholds. Name maps by values. Give siblings the same verb and show the difference. Rename only for a concrete gain. A hard name or summary warrants another look at the design

## Failure and output

Handle expected failures or propagate them with context. Treat bad files, stored rows and peer replies as operational failures. Reject unusable configuration at startup. Assert an impossible internal state with the invariant and observed value. Explain any deliberate discard at the site. Trace every skip, drop and abandoned attempt. Return an error if partial output would be false

Plan counters and state dumps with the feature. Can an operator locate the fault? Give the effect, cause, IDs, operation, both sides of a conflict and expected and observed values. Build messages once. Use consistent error classes across siblings. Choose HTTP status by the client's next action

Report bugs, corruption and required intervention as errors, expected degradation as warnings and routine events as info or debug. Report earlier failures even after fallback. Give elapsed wait time. Label each field by source or instant on its own line. Lead with the affected object in product terms. Save internal addresses and components for support unless actionable. Never equate sending a command with confirming its effect

## Maintenance

Start a nontrivial module with its problem, components, state owners and invariants. Give the short explanation first. Document public meaning and guarantees before details. Keep implementation reasons by the decision. Explain surprising order, intentional omissions, non-obvious branches, fixed tie breaks and likely mistakes. Short step labels can orient a reader. Keep relevant human jokes alongside a literal explanation

Use complete explanations that stand alone. Match local summary verbs and field style. Check actor, ownership and direction. Avoid invented terms, compressed slogans, repeated transitions, prompt text and promises nobody made. Keep private helper docs proportionate. After a rename, reread all comments, messages and examples. Fix stale text

Before handoff, read the diff as a caller. Where did you have to jump, decode a position or reconstruct a cause? Did you duplicate a block to avoid a helper? Check every surprising exception and explain it at the site when needed

## Size and compatibility

### Must

- Keep the quality of the code around your change intact
- Never log secrets (tokens, passwords, keys) or sensitive payloads. Log identifiers and key context, not full payloads
- Report net line changes for refactors, size-sensitive work or when I ask. Separate product code, tests and docs. State scope, exclusions and counting method. If a refactor adds product code, say what the growth buys
- When I raise size or verbosity, measure like for like first (product against product, same scope and method), then deliver measured reductions. A list of candidates is not a reduction. Add a non-regression check with repository tooling. Only reviewed baseline changes may raise it
- Never add a project-wide document-everything requirement, such as a missing-docs lint. Document published or stable APIs, invariants, units, contracts and non-obvious reasons. If an existing requirement mostly yields comments that restate names, propose narrowing it
- If size, memory or time exceeds a budget, measure alternatives against the same baseline before asking me to raise it. Never raise it yourself. Prefer removing code or work. Report a custom subsystem's line cost alongside its saving
- A change to a stored format, ABI or wire version lists every consumer (other repositories, plugins, SDKs, fixtures) from the project's consumer table, with a check per consumer before landing. Add a missing table
- A feature branch bumps each contract, stored-format, ABI or wire version at most once before it merges into main or dev. Nobody depends on a feature branch: later changes on that branch fold into the same bump

### Should

- Trailing commas in multi-line literals
- Lightweight constructors: no I/O or network; use explicit lifecycle methods like `connect()`/`load()`
- Modern language features, such as compile-time features, templates and smart pointers in C++ (Python typing below)
- Model state with types whose variants carry their own data, not several optional fields or parallel collections that must stay aligned
- No redundant type mirrors across layers. Keep distinct types only for different invariants, trust boundaries, dependencies, ownership or versioning. Derive or test the conversions
- Split a module that owns more than one of orchestration, storage mechanics, process supervision and presentation
- Slight line-length overflow is fine for URLs or very readable strings

### Avoid

- Excess blank lines inside `if`/`for`/`try` blocks

## Python

Repository tooling (formatter, linter, type checker) wins over these rules

### Must

- `snake_case` for variables, functions, modules, files, packages. `PascalCase` for classes and exceptions, custom errors ending in `Error`. `UPPER_SNAKE_CASE` constants
- One leading `_` for internal members. Dunder only when name mangling is truly needed
- Booleans read naturally: `is_*`, `has_*`, `should_*`, `enabled`
- Test files: `*_test.py`
- PEP 8: 4-space indent, no trailing whitespace, 88-char lines
- Imports: stdlib, third-party, local, one blank line between groups. No wildcard imports
- Annotate all arguments and returns, especially public APIs
- Google-style docstrings on public modules, classes and functions, matching behavior
- Follow the repository's package and module layout. No mutable global state
- Raise specific exceptions with actionable context. Never swallow exceptions silently

### Should

- Modern typing: `list[int]`, `dict[str, int]`, `tuple[int, ...]`, `X | None` (`from __future__ import annotations` if needed)
- Absolute imports, f-strings, consistent return behavior (no unpredictable mix of values and `None`)
- Chain wrapped exceptions: `raise DomainError(...) from exc`
- Context managers for resources. `finally` only when needed
- Composition over inheritance. `@dataclass` for simple value objects
- Tests: AAA structure, deterministic, fixtures for shared setup
- Constants with units in names: `*_S`, `*_MS`, `*_BYTES`, `*_MB`, `*_PCT`
- A small public API, optionally with `__all__`

### Avoid

- Dumping grounds like `utils.py`, `helpers.py`, `misc.py`, unless narrowly scoped and clearly named
- `Any`, unless necessary and explained
- Side effects (I/O, network, global mutation) in `compute_*`/`build_*` functions
- `except Exception:` unless it re-raises or wraps into a meaningful domain error
- `print()` outside CLI or user-facing script output
- Hard-coded secrets, `eval`/`exec`, string-formatted SQL (parameterize it)
- Time-based flaky tests. Sleeps only as literal `time.sleep(x)` with an explicit reason
