# Critique rubric

Scales and lists the [critique](SKILL.md#critique) uses. Adapted from the Impeccable critique method (pbakaus/impeccable, `skill/reference/critique-rubric.md` and `critique.md`, Apache-2.0), which started from Anthropic's frontend-design skill (Apache-2.0). Wording is ours unless quoted

## Heuristic scores

Score each of Nielsen's ten heuristics 0-4. Mark one "n/a" with a one-line reason only when it cannot apply to the surface. The maximum is 4 times the scored count: print "24/32", never "/40" over a partial set. Most real interfaces land at 20-32 of 40

| # | Heuristic | Check for | 0 | 4 |
| --- | --- | --- | --- | --- |
| 1 | Visibility of system status | loading, confirmation of each action, progress, current location, inline validation | no feedback; the user guesses what happened | every action confirms; progress always visible |
| 2 | Match with the real world | the rider's words, logical order, recognizable icons, natural reading flow | pure jargon | speaks the user's language throughout |
| 3 | User control and freedom | undo, cancel, clear back, clear filters, a way out of every step | trapped; only a restart helps | undo, cancel, back and escape everywhere |
| 4 | Consistency and standards | one term per concept, same action same result, platform conventions, one look per control | different products stitched together | one system, predictable |
| 5 | Error prevention | confirms for destructive actions, input constraints, safe defaults, drafts kept | errors easy, no guardrails | errors nearly impossible |
| 6 | Recognition over recall | visible options, recents, autocomplete, labels on icons, nothing to remember from a past screen | heavy memorization | everything discoverable |
| 7 | Flexibility and efficiency | shortcuts, recents and favorites, bulk actions, an expert path | one rigid path | several paths, power features |
| 8 | Aesthetic and minimalist design | only what the step needs, clear hierarchy, color with a job, no decoration | everything competes equally | every element earns its pixel |
| 9 | Error recovery | plain words, the exact problem, a next step, the error by its source, work kept | cryptic codes or nothing | pinpoints, suggests a fix, keeps the work |
| 10 | Help and documentation | help at the decision point, short, task-shaped, easy to reach | no help anywhere | the right fact at the right moment |

Between the anchors: 1 rare or broken, 2 partial with major gaps, 3 good with minor gaps

Bands of 40, scaled for a partial set: 36-40 excellent, polish only. 28-35 good, fix the weak areas. 20-27 acceptable, significant work before users are happy. 12-19 poor, the core task is broken. 0-11 critical, redesign

For each heuristic below 4, name the finding IDs whose fixes earn the next point ("F3, F7 -> 3"), P0 and P1 first

## Cognitive load

Pass or fail each. 0-1 failures low, 2-3 moderate, 4 or more high

1. Single focus: the primary task finishes without competing elements
2. Chunking: groups of at most 4 items
3. Grouping: related items share proximity or a surface
4. Hierarchy: the most important thing is obvious
5. One decision at a time
6. At most 4 visible options at a decision point; more go in a menu
7. Working memory: nothing must be remembered from another screen
8. Progressive disclosure: complexity appears only when needed

Name each decision point with more than 4 visible options. Typical violations: a wall of options, a memory bridge between screens, hidden navigation, jargon, a noise floor with no single primary, inconsistent patterns, two tasks at once, a forced context switch

## Personas

Walk the primary task as 2-3 of these, plus 1-2 personas from the product's own docs. Invent no audience details. Name the exact elements and interactions that fail each one, not generic traits

- **Expert in a hurry:** knows the product, skips onboarding. Fails on: no shortcut for a frequent task, unskippable steps or animation, one at a time where a batch is natural, confirms for low-risk actions
- **First-timer:** never used this kind of product, leaves rather than explores. Fails on: no obvious first action within 5 s, icon-only controls, jargon, ambiguous next step, no sign of success
- **Assistive-technology user:** screen reader, keyboard only, low vision or limited motion. Fails on: pointer-only actions, missing focus ring, meaning by color alone, unlabeled controls, time limits, custom controls that break reading order
- **Stress tester:** empty, one, a thousand items; very long text; refresh mid-task; odd input. Fails on: silent failures, technical errors, lost work, an empty state with no next step, similar actions that behave differently
- **One-handed phone user:** interrupted, on a slow link. Fails on: frequent controls at the top, state lost on return, heavy assets, targets under 44 px, typing where a choice would do

Pick by surface: map or transit tool: one-handed, first-timer, stress tester. Dashboard or admin: expert, assistive. Form or wizard: first-timer, assistive, one-handed. Landing page: first-timer, stress tester, one-handed

## Report

Line 1 names the method: "Method: two isolated reviewers (A: <id>, B: <id>)", or "DEGRADED: single context (<reason>)". A silent degraded critique is a failed critique

1. Design health: the ten scores in a table (`# | Heuristic | Score | Key issue`), the total over the applicable maximum and its band
2. Specificity verdict: could an unrelated product use this unchanged? Then the [generic look](SKILL.md#generic-look) hits and the detector counts, each labeled by source
3. Overall: gut reaction, what fails, the single biggest opportunity
4. What works: 2-3 strengths to keep, each with why
5. Priority issues: 3-5, each with ID and severity, what, why it matters, the fix
6. Persona red flags: per persona, the exact elements that fail them
7. Cognitive load: failures and decision points over 4 options
8. Minor observations
9. Questions that could unlock a stronger solution
10. All findings: `ID | P | Heuristic | Where | What | Fix`, one row each, never bundled or capped
11. Since last run: each earlier finding ID as fixed, partly fixed, open or unchecked. Scores are not changed by this section
12. Run notes: skipped or failed steps with reasons and fallbacks

Then 2-4 questions grounded in findings, each with 2-3 options and a default: priority, design intent where the tone misfits, scope (top 3, P0-P1 only, all), and what is off limits. Nothing follows the questions. Skip them only with fewer than 3 priority issues or on a delegated run, and say "Questions skipped: <reason>"

Be direct: exact element, user effect, concrete fix. Never "consider exploring". Never soften
