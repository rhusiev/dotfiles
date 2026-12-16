---
name: verification
description: Design tests, diagnose failures and check acceptance
---

# Verification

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
