---
name: verification
description: Design tests, diagnose failures and check acceptance
---

# Verification

Run only the smallest targeted check (specific case, module or boundary test, never an unfiltered package, whole suite or full matrix) that reproduces the failure and exercises the changed boundary. When multiple engines or platforms exist, start with one relevant target. Focused feedback stays within the project's focused-check limit, setup and queue included. Stop on failure

Map the diff to callers, shared fixtures, generated inputs, wire consumers and affected modes. Name exact cases and expected counts before launch. Compare actual identities and outcomes. Unknown impact, empty results or unexpected skips need investigation, not a pass or an automatic full run

Default all tests, fixtures and helpers to Sans-I/O. Feed the real core bytes, events, seeds and virtual time. Assert outputs and requested effects

Allow real filesystem, clock, sleep, network, process, device or browser I/O only in an isolated witness proven to exercise an unavoidable interface a fake cannot reproduce. Name that interface in the test. Move all permutations into Sans-I/O tests. Audit isolation before batching. Compare runner and test-body clocks before rewriting slow code

Configure the project gate, not a global edit scanner. Lint resolved APIs and dependencies, including test helpers. Where supported, run an import-free core on a target without host capabilities. Verify each unavoidable interface, exact case and exception against independently reviewed source revisions. Reject missing or stale evidence. Set timing limits per project

When building containers or provisioned test environments, place pinned dependencies, tools and browsers in layers before volatile source so edits never rebuild them; reuse compatible caches and mount changed test files read-only where supported. Rebuild changed embedded assets and their consumers before testing them. Measure queue, compiler units, cache misses, process starts, waits and execution separately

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
