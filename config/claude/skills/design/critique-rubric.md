# Critique procedure and rubric

Procedure, scales and lists the [critique](SKILL.md#critique) uses

Notice: modified from Impeccable by Paul Bakaus (https://github.com/pbakaus/impeccable), files `skill/reference/critique.md` and `skill/reference/critique-rubric.md`, licensed under the Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0). Changes: condensed, reworded, merged with this skill's review stages and persona choices. Impeccable started from Anthropic's frontend-design skill (Apache-2.0)

## Procedure

1. **Resolve the target.** Name the surface, revision or build, entry point, sizes, data or fixture, locale, and how it renders: browser URL, emulator, device or `flutter run -d`, with the device slot that applies (`work.md`). A screenshot set serves only a static comp. Anything with interactions needs a live render. Without one, hold: A cannot start from source. Both reviewers read [SKILL.md](SKILL.md) and this file in full, and the product's design language, decisions, Rejected list and my verbatim feedback. Withhold the `critiques/` folder, earlier reports and their finding IDs until A is recorded
2. **Run two isolated reviewers**: two fresh child sessions per [orchestration](../orchestration/SKILL.md#roles), neither of them the author. Neither sees the other's output, the author's defense or the coordinator's verdict before submitting. An author never critiques their own change. An author without a way to start reviewers hands the candidate to the coordinator. A coordinator who authored the change and cannot start reviewers holds it
   - **A, experience reviewer**, works on rendered screens at real size, before any scan output, and walks every screen, not one per type. A settles the specificity verdict first, then judges hierarchy, information architecture, composition, type, color, states, copy and edge cases, and runs the [generic look](SKILL.md#generic-look) list, the cognitive load checklist and the ten heuristic scores
   - A walks the emotional journey (reassurance at high-stakes moments, how each task ends), every required audience and outcome pair, and the personas, handoffs included. A records where a user hesitates, recalls, misreads or cannot recover. Every defect is its own finding, never bundled or capped. A names 2-3 strengths to keep
   - **B, standards reviewer**, runs `ui_detect.py` per the [generic look](SKILL.md#generic-look) note and the external checklist ([Industry baseline](SKILL.md#industry-baseline)). B measures on the rendered surface: data correctness, tokens, contrast, legibility, target sizes, keyboard and touch, focus, overflow, clipped text, layout shift, state changes and errors. B covers every state in the contract and records checked states, measurements, false positives and untested checks
   - **B probes behavior on every screen.** Tap the empty space and the edges of each row: only the control and its label act. Change each per-item setting: the global default and sibling items stay. After each clear or reset, wait or advance time and reopen: a time still tracks now, a reset matches the default. Compare each summary or label with the selection under it: it names what is chosen. Open every overflow menu: one with a single action fails
   - B records each probe it could not run as untested; an untested probe holds readiness ([stages](stages.md) step 6). A probe with nothing to act on is "n/a" with a one-line reason. Native screens without a detector: B measures the same on the live render and says so. With only one window, use an isolated view or take turns
   - A build also gets a same-size comparison with its approved prototype and the built-page checklist. Record and resolve every difference
3. **Keep A unanchored.** Hold B's report unopened until A's is recorded. If early delivery cannot be isolated, run A first, then B. Synthesize only after both
4. **Synthesize one critique.** The coordinator merges the reports, not concatenates them: agreement, what only A caught, what only B caught, and each reviewer's false positives with reasons. Every kept finding gets an ID `C<YYYYMMDD><run letter>-F<n>`, such as `C20261220b-F3`, unique across runs. Use the [report format](#report). The coordinator maps finding IDs to A's heuristic scores; B's findings do not change the scores
   - Then give each earlier report's findings to the current A or B, by finding type, for the by-ID retest of [stages](stages.md) step 4. Put the results and the score trend in "Since last run"
   - Then save it as `critique-YYYY-MM-DD<run letter>-<short-rev>.md` in the `critiques/` folder of the product's design notes. With no design notes, create `docs/design/critiques/` and tell me
5. **Close by run type.** A critique I asked for ends with the report's questions; fix after my answers. A qualification run asks nothing and fixes by the review contract. Fixes return as a new candidate

## Heuristic scores

Score each of Nielsen's ten heuristics 0-4. Mark a heuristic "n/a" with a one-line reason only when it cannot apply to the surface. The maximum is 4 times the scored count: print "24/32", never "/40" over a partial set

| # | Heuristic | Check for | 0 | 4 |
| --- | --- | --- | --- | --- |
| 1 | Visibility of system status | loading, confirmation of each action, progress, current location, inline validation | no feedback, the user guesses what happened | every action confirms, progress always visible |
| 2 | Match with the real world | the user's words, logical order, recognizable icons, natural reading flow | pure jargon | speaks the user's language throughout |
| 3 | User control and freedom | undo, cancel, clear back, clear filters, a way out of every step | trapped, only a restart helps | undo, cancel, back and escape everywhere |
| 4 | Consistency and standards | one term per concept, same action same result, platform conventions, one look per control, the same control in the same place on every screen of its kind | feels like several products | one system, predictable |
| 5 | Error prevention | confirms for destructive actions, input constraints, safe defaults, drafts kept | errors easy, no guardrails | constraints leave little room for error |
| 6 | Recognition over recall | visible options, recents, autocomplete, labels on icons, nothing to remember from a past screen | heavy memorization | everything discoverable |
| 7 | Flexibility and efficiency | shortcuts, recents and favorites, bulk actions, an expert path | one rigid path | several paths, power features |
| 8 | Aesthetic and minimalist design | only what the step needs, clear hierarchy, color with a job, no decoration | everything competes equally | nothing on screen without a job |
| 9 | Error recovery | plain words, the exact problem, a next step, the error by its source, work kept | cryptic codes or nothing | pinpoints, suggests a fix, keeps the work |
| 10 | Help and documentation | help at the decision point, short, task-shaped, easy to reach | no help anywhere | the right fact at the right moment |

Between the anchors: 1 rare or broken, 2 partial with major gaps, 3 good with minor gaps

Bands, as a share of the applicable maximum (24/32 is 75 %, good): 90-100 % excellent, polish only. 70-89 % good, fix the weak areas. 50-69 % acceptable, significant work before users are happy. 30-49 % poor, the core task is broken. Under 30 % critical, redesign. On 40 the bands are 36-40, 28-35, 20-27, 12-19 and 0-11

For each heuristic below 4, name the finding IDs whose fixes earn the next point ("C20261220b-F3, -F7 -> 3"), P0 and P1 first. Severities P0-P3 are defined in [Review](SKILL.md#review)

## Cognitive load

Pass or fail each. 0-1 failures low, 2-3 moderate, 4 or more high

1. Single focus: the primary task finishes without competing elements
2. Chunking: a group over 4 items is justified or split
3. Grouping: related items share proximity or a surface
4. Hierarchy: the most important thing is obvious
5. One decision at a time
6. A decision point with over 4 visible options is justified or simplified
7. Working memory: nothing must be remembered from another screen
8. Progressive disclosure: complexity appears only when needed

Name each decision point with more than 4 visible options and its justification or fix. Typical violations: a wall of options, a memory bridge between screens, hidden navigation, jargon, a noise floor with no single primary, inconsistent patterns, two tasks at once, a forced context switch

## Personas

Walk the primary task as the product's own audiences, plus 2-3 of these where they expose a different risk, labeled as assumed lenses. Invent no audience details. Name the exact elements and interactions that fail each one, not generic traits

- **Expert in a hurry:** knows the product, skips onboarding. Fails on: no shortcut for a frequent task, unskippable steps or animation, one at a time where a batch is natural, confirms for low-risk actions
- **First-timer:** never used this kind of product, leaves rather than explores. Fails on: no obvious first action within 5 s, icon-only controls, jargon, ambiguous next step, no sign of success
- **Assistive-technology user:** screen reader, keyboard only, low vision or limited motion. Fails on: pointer-only actions, missing focus ring, meaning by color alone, unlabeled controls, time limits, custom controls that break reading order
- **Stress tester:** empty, one, a thousand items; very long text; refresh mid-task; odd input. Fails on: silent failures, technical errors, lost work, an empty state with no next step, similar actions that behave differently
- **One-handed phone user:** interrupted, on a slow link. Fails on: frequent controls at the top, state lost on return, heavy assets, targets under 44 px, typing where a choice would do

Default picks by surface:

- Map or transit tool: one-handed, first-timer, stress tester
- Dashboard or admin: expert in a hurry, assistive
- Form or wizard: first-timer, assistive, one-handed
- Landing page: first-timer, stress tester, one-handed

## Report

The first line, before item 1, names the method: "Method: two isolated reviewers (A: <id>, B: <id>)", or "DEGRADED: single context (<date and my words declining separate sessions>)". A silent degraded critique is a failed critique. The second line is "Covers: <revision>[, <revision>...]": every revision the report and its addenda cover

1. Design health: the ten scores in a table (`# | Heuristic | Score | Key issue`), the total over the applicable maximum and its band
2. Specificity verdict: could an unrelated product use this unchanged? Then the [generic look](SKILL.md#generic-look) hits and the detector counts, each labeled by source
3. Overall: gut reaction, what fails, the single biggest opportunity
4. What works: 2-3 strengths to keep, each with why
5. Priority issues: the 3-5 most severe, or all of them when there are fewer, each with ID and severity, what, why it matters, the fix
6. Persona red flags: per persona, the exact elements that fail them
7. Cognitive load: failures and decision points over 4 options
8. Minor observations
9. All findings: `ID | P | Heuristic | Where | What | Fix`, one row each, never bundled or capped
10. Since last run: each earlier finding ID as fixed, partly fixed, open or unchecked, and the score trend. Retest results do not change this run's scores
11. Run notes: skipped or failed steps with reasons and fallbacks
12. Questions, last: on a critique I asked for, 2-4 questions grounded in findings, each with 2-3 options and a default. Cover priority, design intent where the tone misfits, scope (top 3, P0-P1 only, all) and what is off limits. On a qualification run, write "Questions skipped: qualification run" here instead

Be direct: exact element, user effect, concrete fix. No vague suggestions, no softened criticism
