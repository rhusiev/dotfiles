---
name: code-style
description: Write, revise or review code, comments and tests
---

# Changing code

## Before editing

Read contributor instructions, lints, formatters, nearby code and recent commits; follow the house style unless it hides a correctness problem. Refresh my unfinished work before editing. Propagate the change through callers. After restructuring, check that an old draft did not reintroduce a fixed bug

Make the smallest reviewable change, in place; warn before an unavoidable whole-file rewrite. Move code unchanged. Keep behavior, refactoring and formatting in separate changes; propose remaining cleanup separately. A readability edit preserves effects, order, errors and logging, including visits after the first failure; ask before changing them

## Who owns the decision

For each boundary, name what each side promises, who owns each value and how the caller sees a broken promise. Prefer one writer; document coordination and failure for shared writers. Put unenforced obligations where someone could break them

Search existing types, helpers, formatters and test support, and read current signatures. Improve a mismatched API or explain the workaround. Put common retry and error policy in the callee. Expose what callers need, not every operation of the underlying primitive

Start concrete; use the general concept when it costs nothing. Add machinery for a second real consumer, not a possible one. Split different operations instead of adding a mode flag. Similar lines need not change together. Do not move arguments into hidden state that requires a call order

Weigh owning code (tests, upkeep) against a dependency's trust, maintenance, transitive cost, coupling and upstream support, with the reason in a sentence or two. Prefer an established solution for hard correctness problems; own small stable leaves when cheaper. Bring costly trade-offs to me

## Read from the top

Keep the algorithm visible. Inline pass-throughs and pairs that only make sense together. Keep a local exit with its loop. Extract a meaningful step, predicate, repeated policy, independently tested operation or long loop body with its own exits; the interface must cost less to understand than the behavior. Judge by reading, not line counts

Name intermediate results when an expression reads inside out. Keep familiar idioms and left-to-right chains. Use a loop for ordered checks or side effects. Exit failed steps early. Compute common work once. Remove unused parameters, passes, collections and speculative settings

Give positions meaning: name subsets, units, constants, choices and interchangeable arguments. Derive state instead of synchronizing copies. Key collections by the identity they enforce. Share definitions across consumers and test the real implementation, not a transcription. Keep test injection narrow and document why it exists

Name the actual state or effect: intended or completed, reversible or permanent, requested or blocked. Make expense, danger, stubs and unsafe defaults visible. Use the team's terms, expand ambiguous abbreviations, define thresholds. Name maps by values. Give siblings the same verb and show the difference. Rename only for a concrete gain. A hard name or summary warrants another look at the design

## Failure and output

Handle expected failures or propagate them with context; bad files, stored rows and peer replies are operational failures. Reject unusable configuration at startup. Assert an impossible internal state with the invariant and observed value. Explain any deliberate discard at the site. Trace every skip, drop and abandoned attempt. Return an error if partial output would be false

Plan counters and state dumps with the feature so an operator can locate the fault. Messages give the effect, cause, IDs, operation, both sides of a conflict and expected and observed values, built once. Use consistent error classes across siblings. Choose HTTP status by the client's next action

Bugs, corruption and required intervention are errors; expected degradation is a warning; routine events are info or debug. Report earlier failures even after fallback. Give elapsed wait time. Label each field by source or instant on its own line. Lead with the affected object in product terms; keep internal addresses and components for support unless actionable. Sending a command never confirms its effect

## Maintenance

Start a nontrivial module with its problem, components, state owners and invariants, short explanation first. Document public meaning and guarantees before details; keep implementation reasons by the decision. Explain surprising order, intentional omissions, non-obvious branches, fixed tie breaks and likely mistakes. Short step labels can orient a reader. Keep relevant human jokes alongside a literal explanation

Explanations stand alone and match local summary verbs and field style. Check actor, ownership and direction. No invented terms, compressed slogans, repeated transitions, prompt text or promises nobody made. Keep private helper docs proportionate. After a rename, reread and fix all comments, messages and examples

Before handoff, read the diff as a caller. Fix each place where you jumped, decoded a position, reconstructed a cause or duplicated a block to avoid a helper. Explain each surprising exception at the site when needed

## Size and compatibility

### Must

- Keep the quality of the code around your change intact
- Never log secrets (tokens, passwords, keys) or sensitive payloads. Log identifiers and key context, not full payloads
- Size: for refactors, size-sensitive work or when I ask, report net line changes (product code, tests and docs separately, with scope, exclusions and counting method) and what any added product code buys. When I raise size or verbosity, first measure like for like (product against product, same scope and method), then deliver measured reductions, not a list of candidates, with a non-regression check in repository tooling that only reviewed baseline changes may raise. Over a size, memory or time budget, measure alternatives against the same baseline before asking me to raise it; never raise it yourself. Prefer removing code or work; report a custom subsystem's line cost alongside its saving
- Never add a project-wide document-everything requirement, such as a missing-docs lint. Document published or stable APIs, invariants, units, contracts and non-obvious reasons. If an existing requirement mostly yields comments that restate names, propose narrowing it
- A change to a stored format, ABI or wire version lists every consumer (other repositories, plugins, SDKs, fixtures) from the project's consumer table, with a check per consumer before landing. Add a missing table
- A feature branch bumps each contract, stored-format, ABI or wire version at most once before it merges into main or dev. Nobody depends on a feature branch, so later changes on it fold into the same bump

### Should

- Trailing commas in multi-line literals
- Lightweight constructors: no I/O or network; explicit lifecycle methods like `connect()`/`load()`
- Modern language features (C++: compile-time features, templates, smart pointers; Python typing below)
- Model state with types whose variants carry their own data, not optional fields or parallel collections that must stay aligned
- No redundant type mirrors across layers. Keep distinct types only for different invariants, trust boundaries, dependencies, ownership or versioning; derive or test the conversions
- Split a module that owns more than one of orchestration, storage mechanics, process supervision and presentation
- Slight line-length overflow is fine for URLs or very readable strings
- No excess blank lines inside `if`/`for`/`try` blocks

## Python

Repository tooling (formatter, linter, type checker) wins over these rules

### Must

- Names: `snake_case` for variables, functions, modules, files, packages; `PascalCase` for classes and exceptions, custom errors ending in `Error`; `UPPER_SNAKE_CASE` constants; one leading `_` for internal members, dunder only when name mangling is truly needed; booleans read naturally (`is_*`, `has_*`, `should_*`, `enabled`); test files `*_test.py`
- PEP 8: 4-space indent, no trailing whitespace, 88-char lines. Imports: stdlib, third-party, local, one blank line between groups; no wildcard imports
- Annotate all arguments and returns, especially public APIs
- Google-style docstrings on public modules, classes and functions, matching behavior
- Follow the repository's package and module layout. No mutable global state
- Raise specific exceptions; never swallow one silently

### Should

- Modern typing: `list[int]`, `dict[str, int]`, `tuple[int, ...]`, `X | None` (`from __future__ import annotations` if needed)
- Absolute imports, f-strings, consistent return behavior (no unpredictable mix of values and `None`)
- Chain wrapped exceptions: `raise DomainError(...) from exc`
- Context managers for resources; `finally` only when needed
- Composition over inheritance; `@dataclass` for simple value objects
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
