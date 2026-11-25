# Changing code

## All languages

### Must

- Keep the quality of the code around your change intact
- No magic numbers
- No duplicated code or comments. Two or three repetitions are sometimes justified, systematic repetition almost never
- Never log secrets (tokens, passwords, keys) or sensitive payloads. Log identifiers and key context, not full payloads
- Code size is a cost. For substantive changes, report net product, test and doc line deltas, with the repository's scope and exclusions and the counting method. A refactor that grows product code says what the growth buys. Judge quality on more than line count
- When I raise size or verbosity, measure like for like first (product against product, same scope and method), then deliver measured reductions. A list of candidates is not a reduction. Add a non-regression check with repository tooling. Only reviewed baseline changes may raise it
- Never add a project-wide document-everything requirement, such as a missing-docs lint. Document published or stable APIs, invariants, units, contracts and non-obvious reasons. If an existing requirement mostly yields comments that restate names, propose narrowing it
- A measured budget (size, memory, time) is exceeded: try several measured reductions over a few hours before asking me to raise it. Never raise it yourself. Prefer reductions that remove code or work. A reduction that adds a custom subsystem reports its line cost next to its saving
- A change to a stored format, ABI or wire version lists every consumer (other repositories, plugins, SDKs, fixtures) from the project's consumer table, with a check per consumer before landing. Add a missing table
- A feature branch bumps each contract, stored-format, ABI or wire version at most once before it merges into main or dev. Nobody depends on a feature branch: later changes on that branch fold into the same bump
- Tie a measurement or test result to its binary: source SHA and binary digest. A result from a build directory another tree or build can change is diagnostic, not evidence

### Should

- Trailing commas in multi-line literals
- Prefer the industry-standard solution to an ad hoc one. If it adds too much complexity, let me choose
- Small, single-responsibility functions, about 30 lines at most
- Lightweight constructors: no I/O or network. Use explicit lifecycle methods like `connect()`/`load()`
- Modern language features: `list[...]` hints in Python. Compile-time features, templates and smart pointers in C++
- Code that needs a refactor: tell me and suggest it
- Model state with types whose variants carry their own data. Not several optional fields or parallel collections that must stay aligned
- No redundant type mirrors across layers. Keep distinct types only for different invariants, trust boundaries, dependencies, ownership or versioning. Derive or test the conversions
- Split a module that owns more than one of orchestration, storage mechanics, process supervision and presentation
- Slight line-length overflow is fine for URLs or very readable strings

### Avoid

- Excess blank lines inside `if`/`for`/`try` blocks
- Comments except for hard-to-understand code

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
- Globals only in `app/globals.py`, uppercase, no mutable state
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
