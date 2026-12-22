# sansio-check

Run the project's native lints **and** this companion check. A native lint resolves API calls. This tool verifies the selected configuration and checks suppression reasons. Neither proves the reason is true. Review the interface and its callers

Python 3.11+, standard library. No agent, network, compiler invocation or test execution. Git is needed only for `--base`. Run from the repository root

1. Copy this directory to `tools/sansio-check/`. Keep the reviewed presets with the script
2. Copy `example.toml` to `.sansio.toml`. Select owned tests, helpers and core paths. Keep adapters, vendored and generated code out. No file means disabled. No global edit hook. Project CI owns this choice
3. Install the selected snippets in your normal linter configs. Match native lint scopes to the selected paths. Use separate targets for adapters. Require native jobs in CI
4. Run `python3 -I tools/sansio-check/sansio-check --json`. Exit 0: companion checks passed, disabled, audit or update. Exit 1: findings. Exit 2: invalid configuration, baseline, source or base. Read `status` and `required_external_gates`

`tests`, `core` and `exclude` use root-relative `Path.glob` patterns. Exclusions win. Tests take precedence over core. Each selected file is checked in full, including helpers. Use separate globs for inline test modules. Empty overall selection is an error. Check actual coverage against compiler targets

## Exceptions

Put `io-test: <real interface and why a fake cannot witness it>` in the suppression comment or immediately above it. Use at least 12 letters or digits. The same marker applies to exceptional core access. Prefer moving the effect to an adapter. Blanket and file-wide suppressions also require a reason. The checker cannot decide whether their scope is justified. `--list-exceptions` prints recognized exceptions without expiry. It is an audit, not a passing gate

### Rust

Copy `presets/clippy.toml`. The checker verifies the required method, type and macro paths, including optional dependencies. It checks `allow` and `expect` suppressions. The native check resolves aliases. Use a narrow item and its specific lint:

```rust
#[allow(clippy::disallowed_methods)] // io-test: exercise the actual clock binding
#[test]
fn host_clock() { let _ = std::time::Instant::now(); }
```

```sh
cargo clippy --offline --all-targets --message-format=json -- \
  -D clippy::disallowed_methods -D clippy::disallowed_types \
  -D clippy::disallowed_macros > clippy.jsonl
python3 -I tools/sansio-check/sansio-check --clippy-report clippy.jsonl
```

Fail on **either** exit. For migration, generate a complete report with `-W` instead of `-D`. The checker counts selected compiler diagnostics against the committed baseline. Use a single package root with matching source paths. Never reuse a stale report. Without a report the checker audits configuration and suppressions, not unresolved Rust calls

`presets/pure.rs` uses a cursor, path composition, a constant table and a seeded `StdRng`. These need no exception. Test against a compatible `rand` with `std_rng`. The preset restricts host randomness (`thread_rng` or `rng`), UUID v4 and temporary files. Optional paths only resolve when the dependency and feature exist

For a pure core prefer `#![no_std]` without host dependencies. `presets/deny.toml` is an optional cargo-deny bans template. Run `cargo deny --manifest-path core/Cargo.toml --config deny.toml check bans` against that dependency graph. Move required dependencies to adapters instead of adding inline dependency waivers

### Python

Merge `presets/pyproject.toml`. Replace `example` with your package. Run `ruff check`, `lint-imports` and your usual pytest gate separately. The checker verifies Ruff TID rules and banned names, a forbidden import contract and strict pytest marker registration. It also resolves simple imports and aliases with `ast`. Use a literal `reason` on I/O tests:

```python
from time import sleep as wait  # noqa: TID251  # io-test: actual scheduler handoff

import pytest


@pytest.mark.io(reason="io-test: exercise the actual scheduler handoff")
def test_handoff():
    wait(0)
```

This preset assumes pytest. Every detected I/O operation inside a `test*` function or method in test scope needs the decorator, including `unittest.TestCase` methods. A comment alone does not replace it. Use `# io-test: ...` on core and helper operations. Ruff suppressions need their own adjacent reason. Use `pytest -m "not io"` only for an appropriate focused run. Keep I/O witnesses in qualification

Check effects, not whole mixed-use libraries. In-memory buffers, URL parsing, path composition and explicitly seeded local generators need no marker. Ruff TID251 alone misses bare `open()` and `print()`. The AST companion checks both. Import-linter covers adapters, requests and sockets rather than banning pure uses of `os`, `threading` or `subprocess`

For ambiguous `.open()`, `.exists()` and `.stat()` calls, the companion uses `Path` constructors, parameter annotations and conventional path names. Renamed paths may escape. Path-like fake names and `read_text`/`write_bytes` methods can still match. Review false positives instead of inventing an I/O reason. Module-level uppercase and dunder tables are trusted by convention, not proven immutable

### Other presets - unverified native templates

The fixtures test suppression detection and configuration matching, not these native tools. Copy a template unchanged or review and update the reference alongside the project version. The checker compares these files with the bundled templates, ignoring outer whitespace. Confirm that each tool actually loads it

| Scope | Native check | Example exception |
| --- | --- | --- |
| Go | `golangci-lint run -c .golangci.yml` with `presets/golangci.yml` (v2 depguard, forbidigo, nolintlint) | `//nolint:depguard // io-test: verify kernel socket binding` |
| JS/TS | `eslint` with `presets/eslint.config.mjs` after parser setup. `depcruise --config .dependency-cruiser.cjs src` with `presets/dependency-cruiser.cjs` | `// eslint-disable-next-line no-restricted-imports -- io-test: verify filesystem encoding` |
| Java/Kotlin | Apply `presets/forbiddenapis.txt` to compiled JVM classes. Adapt the ArchUnit sketch `CoreBoundaryTest.java` to your package | `@SuppressForbidden // io-test: verify actual host clock` where the plugin accepts that annotation |
| C/C++ | Text fallback only. Common file, network, process, time, thread and randomness spellings | `// io-test: verify an actual socket bind` immediately before the operation |

Keep dependency boundaries strict. Split a witness into an adapter target if a native rule has no local suppression. The checker does not execute JS, load plugins, resolve macros, trace transitive call graphs or prove tool invocation. Dynamic calls, helper indirection, raw strings and unusual multiline suppressions can escape. Aliases, shadowed names and unrelated suppression directives can cause false positives. Add native tests for project-specific APIs

## Adoption and CI

- `--update-baseline --reason "initial migration"` writes `.sansio-baseline.json`. Commit the reviewed path, API, count, date, legacy label and update record. Later `--update-baseline` can only shrink counts. Shrinking also reduces `approved_count`. For an older mismatched row verify its history and lower `approved_count` to the actual reviewed count. Increases require a new recorded reason. Review all policy, scope, preset and baseline changes
- `--base REV` checks changed and untracked selected paths against the baseline. It compares baseline increases with the local Git revision. A policy or baseline change rescans the scope. `--new-only --base REV` also tolerates prior unbaselined source counts. Count matching can miss replacement at equal count. Renames start fresh. Compiler diagnostics need a committed allowance, not a guessed source comparison
- Use a protected CI base already present locally. No base means a full source scan. The working tree is the candidate. Keep staged-only checks in a pre-commit framework that hides unstaged changes

```yaml
# .pre-commit-config.yaml
repos:
  - repo: local
    hooks:
      - id: sansio
        name: Sans-I/O
        language: system
        entry: python3 -I tools/sansio-check/sansio-check
        pass_filenames: false
        always_run: true
```

```yaml
# GitLab merge requests, checkout and native lint jobs configured separately
sansio:
  rules: [{if: '$CI_MERGE_REQUEST_DIFF_BASE_SHA'}]
  script: ['python3 -I tools/sansio-check/sansio-check --base "$CI_MERGE_REQUEST_DIFF_BASE_SHA" --new-only']
```

```yaml
# GitHub Actions pull_request job, after checkout with the base available
- name: Sans-I/O
  env:
    BASE: ${{ github.event.pull_request.base.sha }}
  run: python3 -I tools/sansio-check/sansio-check --base "$BASE" --new-only
```

Test this distribution from a writable checkout with `python3 -I tools/sansio-check/sansio_test.py`. Optional `native_fixture.py rust` uses the installed `clippy-driver`. `native_fixture.py python` needs Ruff, import-linter and pytest. It only collects the fixture tests
