---
name: verification
description: Design tests, diagnose failures and check acceptance
---

# Verification

Follow the repository's own checks. Never infer ownership from a path, fork or remote. Do not enroll an upstream, vendored or lightly modified project. Two independent opt-ins:

- [Round controls](../../reference/agent-controls-internals.md#round-admission): `.agent-rounds.json` or an explicit policy at dispatch. Only then apply the round clock, launch restrictions and anomaly notices
- [Sans-I/O](../../bin/sansio-check/README.md): `.sansio.toml` and the project's native lint gate. Only then apply the construction rules below

## General checks

Run the smallest case, module or boundary test that reproduces the failure and exercises the change. Never default to an unfiltered package, suite or full matrix. Start with one relevant target. Include queue and setup in focused feedback. Compare elapsed time with project expectations. Investigate outliers. Stop on failure, not for elapsed time alone

Before writing the first tests or gate, estimate the whole check's cost. Measure the first run. Compare stage shares, longest cases, queue and repeated work with unchanged inputs. No per-test targets. Never infer waits from low CPU or gaps in reporting

In opted-in rounds, check for gradual drift against a fixed anchor. Default: at least 50% growth after three comparable observations. Adjust `drift_pct` to project variation. Timing alone never blocks work

When building containers or provisioned test environments, place pinned dependencies, tools and browsers in layers before volatile source so edits never rebuild them; reuse compatible caches and mount changed test files read-only where supported. Rebuild changed embedded assets and their consumers before testing them. Measure queue, compiler units, cache misses, process starts, waits and execution separately

## Sans-I/O construction

Default tests, fixtures, helpers and declared core modules to Sans-I/O. Feed the real core bytes, events, seeds and virtual time. Assert outputs and requested effects. Leave host adapters outside the core

Allow real filesystem, clock, sleep, network, process, device or browser access only at an unavoidable boundary. Put `io-test: <interface and why a fake cannot prove it>` beside each exception and suppression. Reject missing reasons in the project gate. Move permutations into Sans-I/O tests. Audit isolation before batching

Lint resolved APIs and dependencies, including helpers. Where supported, run an import-free core without host capabilities. Verify each interface, case and exception against independently reviewed revisions. Reject missing or stale evidence. No global edit scanner

## Evidence

Map the diff to callers, shared fixtures, generated inputs, wire consumers and affected modes. Name exact cases and expected counts before launch. Compare actual identities and outcomes. Unknown impact, empty results or unexpected skips need investigation, not a pass or an automatic full run

Compare runner and test-body clocks before rewriting slow code. Report timing separately from correctness

Rank likely causes. Run the cheapest experiment that separates them. Report a failure to reproduce with its conditions. Explain how the defect arises and why the fix prevents it

Add a regression that fails before the fix where the project supports it. Test the public effect, including side effects, or an independent invariant. Describe the behavior, not the implementation. Skip language, framework, exhaustive match and non-requirement tests

Use examples for known cases, property checks for large spaces and systematic schedules for concurrency. Report missing tools and residual risk. Do not claim a run from inspection

Prefer independently runnable cases with shared setup. Iterate production registries for exhaustive coverage. Use realistic, consistent fixtures. Mark irrelevant values as fake. Pass time as input. Regenerate snapshots and golden files through the harness only, never an editor

For binary results record the source SHA and binary digest. Treat mutable shared output as diagnostic only

- Verify the actual requirement against the latest approved reference, in every state it shows. For a check or pilot, record the expected selection and count first, then compare with the output and final stage reached. Explain every discrepancy, extra selections included. A green exit proves neither coverage nor design conformance
- Find callers and non-default, test-only and study build modes from code and CI. Run the cheapest checks that cover the affected modes. Distinguish implemented, validated, landed and qualified. Cite source, artifact, selection and environment for each claim. Say what is untested. For a guard, inspect active callers and trigger the failure it prevents. A fixture test does not prove deployment. A flaky test passing once does not exclude a race
- Try a command, link or artifact as I would, where permitted. Say what you could not check. Release anything that blocks my use

## Test changes

- Never weaken an assertion to stop a failure or flake. If a change reduces what a test catches, stop and name the regression that would slip through
- Fixing flakiness: touch only what the evidence implicates. Get the failure list first (CI history, repeated runs). A test that has not failed is out of scope
- Prove a flake fix by failure rate before and after, same harness, as N/M. "Should be more robust" is not a result
- For a multi-part fix, isolate each part's contribution
