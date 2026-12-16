---
name: agent-evidence
description: Qualify artifacts, compare measurements or cite log bytes
---

# Execution evidence reference

Evidence names what ran and what it establishes. Four separate facts, none implying another:

- A binary digest identifies bytes
- A source-to-output receipt records a witnessed production step from declared source and inputs
- A test selection identifies the checks that ran
- A target environment identifies platform, features and toolchain for that result

## Checked execution (`agent_check.py`)

`config/claude/bin/agent_check.py` checks explicit requirements, then launches an argv list. It:

- requires a clean Git worktree at the exact full commit ID and checks required-fix ancestry
- rejects sparse checkout, assume-unchanged and skip-worktree states that can hide tracked edits
- hashes declared inputs, artifacts and the resolved argv executable, keeping the executable's invocation path (so a Python environment's interpreter symlink keeps its behavior)
- binds the receipt to the argv hash, specification, check selection, declared context and actual OS/architecture
- never infers semantic coverage or skips a check

Paths are absolute or relative to the specification:

```json
{
  "version": 1,
  "kind": "check",
  "source": {
    "root": "/path/to/clean/worktree",
    "commit": "<full-commit-id>",
    "required_ancestors": ["<full-required-fix-id>"]
  },
  "inputs": {
    "/path/to/test-input": "<sha256>"
  },
  "context": {
    "selection": "named integration checks",
    "platform": "intended target platform",
    "toolchain": "compiler identity",
    "features": "explicit feature set or none"
  }
}
```

Run, or verify, with the exact same declaration and argv:

```sh
python3 ~/.config/claude/bin/agent_check.py run --spec check.json --receipt check.receipt.json -- program argument
python3 ~/.config/claude/bin/agent_check.py verify --spec check.json --receipt check.receipt.json -- program argument
```

The helper inherits the caller's environment and streams. Receipts hold hashes and explicit non-secret context labels, never arguments, output, environment values or input payloads. Pass secrets through the project's protected input mechanism

### Producers and consumers

A producer sets `"kind": "build"` and declares new paths in `"outputs"`. Each output must be absent before launch and present after success. Outputs under the source root refuse launch, even in a Git-ignored directory. A consumer extends the check specification with `"artifacts": {"path": "sha256"}` and pins producer receipts:

```json
{
  "provenance": [
    {"receipt": "/path/to/build.receipt.json", "sha256": "<receipt-sha256>"}
  ]
}
```

Each artifact must match an output of a successful producer receipt for the same declared source, with the producer's inputs still matching. Launch refuses on: an artifact digest without a pinned receipt, a missing receipt, a wrong ancestor, or a changed source, input or artifact

### Limits

- Receipts are local evidence, not signed attestations. Trust a source-to-output claim only when producer, recipe and complete declared inputs are trustworthy. Review them before expensive qualification
- The helper does not prove a command compiles the source or that a build is isolated from undeclared inputs. A no-op command cannot establish provenance for an old binary
- Source, inputs and artifacts are rechecked after execution; persistent changes invalidate the run. A change made and reversed between checks goes undetected
- Context labels are assertions, not detection of nested compilers, remote targets or feature flags. Declare relevant compilers, config and external assets as inputs. Ignored files, environment values, submodule config and undeclared assets are not a complete source snapshot

### Receipt lifecycle

- The receipt moves atomically from `running` to `success`, `failed`, `interrupted`, `refused` or `invalidated`. An accepted failed run replaces earlier success
- One run owns a receipt through a stable POSIX lock file. A competing run refuses before launch and keeps the owner's evidence. Never delete the shared lock inode
- Preflight rejection of an unsafe receipt destination writes nothing. An invalid specification can refuse before a safe destination exists
- SIGKILL or a host crash can leave `running`, which never verifies as success
- The helper cleans its owned process group on completion, failure and catchable interruption. It installs signal handlers before spawn and defers interruption until it owns the process. It does not block signals the command inherits. On macOS, a final group signal can return EPERM after the group ends: the helper accepts cleanup only for absent or zombie-only members; a live group or failed query stays an error. It cannot clean a daemon that escapes the group
- Resource locks and project cleanup stay the caller's job. Failed outputs are never removed automatically: inspect and remove only declared outputs before retrying a producer

## Comparative measurements

Separate cold from incremental work. Record cache state and external compiler or cache daemons when accounting for process CPU: child-process CPU can omit daemon work. One anomalous run does not establish a compiler-cache or artifact-reuse diagnosis

## Isolated configuration

Linked worktrees share one stash (see `action_boundary_rules`). For an isolated test, set `HOME` and the needed XDG directories per subprocess and pass assets explicitly. Keep unrelated environment variables unless the test shows they affect the result. Never clear the whole environment as unexplained isolation

## Reading and citations

Follow the current question through the code. Treat unrelated types as opaque until their internals matter. No note files just to log every file read

For byte-exact log citations, read original bytes and split records on `b"\n"`. Python text reads can normalize CR and CRLF, and `splitlines()` also splits on CR, changing both cited bytes and line numbers

- Before a rig, device, VM, container or remote run, check mode, cabling, binary architecture (helpers included) and loaded config. Prefer read-only probes. Name unchecked assumptions. Reuse a test point only if qualified on this setup. For costly qualification, establish source and binary identity, fix ancestry, and review producer and recipe. Keep specs, receipts and outputs outside the worktree, secrets out of arguments and labels
- Compare like with like: freeze both revisions, commands, inputs, features, selection, target and cache state. Give both totals and one counting method. Distinguish upper bounds from samples, execution from queue time. Label figures measured, derived or chosen. Date reused figures, mark ones older than a reporting period stale and request fresh ones. Never diagnose from one outlier
