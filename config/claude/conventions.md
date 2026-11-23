# Repository conventions

Fallback for commits, MR descriptions and test changes in a repository without its own `AGENTS.md` or `CLAUDE.md`. The session-start hook names this file only there, and the instruction gate refuses state-changing work until it is read. A repository's own file wins for any convention it sets. The other global instructions apply everywhere

## Commit messages

- One imperative subject line, at most 110 chars, no trailing dot. No body, bullet list or extra paragraph: that content goes in the MR description
- Conventional commits. Scope only in the repositories `work.md` names as scoped: there, code changes take a scope matching repository history, and changes touching no code take a bare prefix (`docs: ...`). Everywhere else, no scope (`fix: ...`)
- Breaking change: `!` before the `:` (`feat(api)!: remove status endpoint`). Add a `BREAKING CHANGE:` footer only when the subject is not informative enough. One line: text after a space. Several lines: two newlines first
- Types:
  - `feat` adds, changes or removes an API or UI feature
  - `fix` fixes an API or UI bug of an earlier `feat`
  - `refactor` restructures code without changing API or UI behavior. `perf` is a refactor that improves performance
  - `style` formatting only, no behavior change
  - `test` adds or corrects tests
  - `docs` documentation only
  - `build` build tools, dependencies, project version
  - `ops` infrastructure, deployment, CI/CD, backups, monitoring, recovery
  - `chore` everything else, e.g. initial commit, `.gitignore`

## MR descriptions

Format follows `ste.md` and the shared comment format in `reference/reviews.md`: about 1600 chars soft limit, no headings, no Problem/Approach/Verification skeleton

### Must

- Open with the defect or situation as a fact about the code, not the MR. "The server bound its receive socket to the literal address 10.0.0.12", never "This MR changes the socket binding"
- Give the mechanism, not the symptom: the wrong value, the right value, why the wrong one was produced. One equation or command if possible
- Order: what was wrong, the fix, what it was measured against, what remains unverified
- No list of passing tests, lint, formatting, pipelines or generic verification. Keep a measurement only when it is a behavioral result of the change. Mention a pipeline only when it failed or is incomplete, and why that does not reflect the change
- Say what was not verified and why: "The two hardware-smoke paths are unexercised - they need the hardware rig". An omitted gap misleads
- Unrequested changes get their own paragraph: "Not asked for, so reject separately if unwanted"
- A chosen, not derived, constant says so: "256 is chosen, not derived. If there is a figure from real link behavior it should be that instead"
- A defect found but not fixed: what it is, why out of scope, where it belongs
- State MR relationships: stacked on, blocks, superseded by, what to retarget after which merge
- When a timeout, retry, grace period, protocol limit or conservative policy matters, trace the runtime sequence: what arrives or fails, what state remains, the user-visible result, why the mechanism helps, what it still cannot guarantee
- Independent mechanisms: one list item each, one defect and its fix per item
- Before calling something unverified, look for newer evidence. Separate a procedure that did not converge from a completed trial inside it, and a failure before traffic from a later attempt that measured the path
- Identifiers, paths, `file:line`, shas and config keys in backticks. Keep every number and address
- Stale description: rewrite it and say so. Your own earlier error: correct it in place, labeled "Correcting my own description: ..."
- Updating: replace rather than append. Every added paragraph must help the reviewer decide. Report old and new char counts with the draft
- Explain a mechanism once, in the MR that owns it. A dependent MR links it and says only what changes in its own code

### Should

- For a measurement, keep the result and the conditions needed to trust it, not how you got it
- Frame a deliberate change by what it achieves ("now matches production"), not only what it breaks
- Prose paragraphs. Lists only for parallel items: review points, test cases, hostile inputs
- Prefer a one-step reproduction with its two results to an argument

### Avoid

- A list of changed files, or restated commit messages
- Adjectives instead of measurements: "much faster", "more robust"
- Justifying clauses and caveats that argue the point down (see `reviews.md`). "It is not duplicated in this library MR" is one

## Test changes

- Never weaken an assertion to stop a failure or flake. If a change reduces what a test catches, stop and name the regression that would slip through
- Fixing flakiness: touch only what the evidence implicates. Get the failure list first (CI history, repeated runs). A test that has not failed is out of scope
- Prove a flake fix by failure rate before and after, same harness, as N/M. "Should be more robust" is not a result
- For a multi-part fix, isolate each part's contribution
