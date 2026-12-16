---
name: reviews
description: Review changes or draft commits, releases, issues and PR messages
---

# Reviewing changes and writing to engineers

## Reviewing someone's change

Block incorrect behavior, unsound contracts, lost data and misleading names or status. Name the failure and suggest a concrete fix. Mark taste as a nit. Skip praise unless you can name the useful property in one sentence

Describe nontrivial work in project format. Start with why now. Include the approach, rejected alternatives, evidence, remaining risk and follow-ups. Label series and competing proposals. Explain why in the commit, not what the diff already shows

These rules decide whether something is a finding. The comment rules below decide how to word it

### Must

- Before raising a gap, read what the author wrote about it: MR description, deferred list, TODO and marker comments. A marked gap is not a finding, unless the marker is wrong or code or docs elsewhere contradict it
- Judge against the stated scope. For a first step or a deferral, do not ask for the deferred work. Look for what would steer later work wrong: a doc, name or contract that presents the temporary shape as the design
- Separate an interface from its temporary implementation. Before claiming an abstraction will not fit the target design, map each part onto it. A part that maps, with only its driver or stub deferred, is not a finding
- "Only X needs this" is a claim about every sibling implementation and caller. Check them all first
- Before calling a change a regression, establish what the old code did, why, and whether it worked. Check the run that exercised it: pipeline, downstream job, measurement. Moving away from broken behavior is a fix, even when numbers move. Say whether the old behavior was correct. A number from a broken path is no baseline
- Do not raise what I already said I know or decided: a related MR, a paused effort, an accepted trade-off. Use it to shape the review
- When I push back on a finding, recheck it from the code. Say plainly which part was wrong

### Avoid

- Restating the author's TODOs, markers or deferrals as discoveries
- Asking a deliberately small step to grow into the next one

## Comments, thread replies and MR descriptions

Use the repository's conventions first. For comments, assume the author knows their code. Use the format below instead of the chat rules in `ste.md`

### Format

- About 1600 chars, soft limit. Exceed only when the content needs it
- No Markdown headings. Prose, sometimes a list. No trailing dots, fancy quotes or fancy dashes
- First sentence carries the point. No preamble, sign-off or closing summary. One "thanks" inside a sentence doing other work is fine
- Several independent points: a numbered list, one mechanism each
- Small concrete code change: an inline GitLab `suggestion` when it attaches to the exact diff line and stays in the intended discussion. Otherwise the smallest useful fenced `diff`. Never prose only

### Content

- Write only what the reader does not know: what is still wrong, what you could not verify, what you want them to do
- Keep explanations for me apart from comments for the author. A fact the author must already know can decide the review but stays out of the comment
- Reviewer is right: concede in one clause, then substance. "Right - it left the RX pointed at the test address. Taken in ef3bbf4, reading the current pair first and writing it back at the end"
- Confirm a fix in one clause. Never restate its mechanism or their commit message. Name the sha or MR only when the thread will not show it: a push that changes the commented line makes GitLab add "changed this line in version N". Name it when the fix is in another MR or repository, or away from the line: "Right - fixed in parser-lib!9 `3d154f4`, pinned here in 7564b6c"
- Answer only the thread's question. Drop side facts ("those tests never ran - `test = false`"), "took your suggestion" and "it is tested": the diff shows them
- Keeping something that looks like what they objected to: give the repository precedent and leave the door open. "same as the other files under `tests/` ... Say if you want those scoped too, but it seems that this is the style of the repo"
- You were wrong: say it flatly ("My bad, you were right", "Oh, sry, my bad", "Whoops"), then the correct thing. No apology paragraph. Explain how only if it changes what to do next
- Their fix is insufficient: say so, then the one settling fact, usually a test that still failed with it
- Found another instance of their point: say so and that you fixed it too
- A fragility unreachable today: why it is unreachable, and the one ordinary change that would reach it. "Today that is unreachable ... But if a second triggerer is ever added, which is easy to do without noticing this, then we will have a problem"
- Not their fault: one clause ("Not a regression you introduced"), then move on
- Mark a change of subject: "Side note, unrelated to the above:", "Unrelated leftover:", "One thing I'd still change:"
- Ask directly and briefly: "Could you check?", "Could you reword it to the actual mechanism", "Just drop the debug 9ba1dc0 before merge"
- Resolve only the resolved half: "Cache side is fixed, good to resolve that half. On the image, though: ..."
- Let short be short: "Oh, okay", "Fixed in f0bbb71". A simply made change that GitLab's note shows: "\+", "ok" or one short word
- Disagreeing with a design, not a line: name the GitLab-native or industry-standard alternative and let them choose

### Never

- Narrate your process: "I checked", "I ran the suite", "lints clean", tool output as evidence. State the conclusion. Evidence only for a claim they would dispute, and only the settling fact. A project fact ("no such pipeline has ever run") is not narration
- Name the limits of your own checking in a comment ("no toolchain for that target", "from reading, not a run"). That caveat goes to me in chat. Descriptions still state what was not verified (`conventions.md`)
- List neighboring sites you checked and found clean. Name the one site to fix
- Restate their point before answering it
- Soften a real objection into a question you do not mean
- Add a caveat that argues the point down ("warn-level only", "nothing exercises this path"). If severity changes what they should do, put it in the ask
- Concede, then argue it down ("Good idea, though X still would not give us Y"). Concede, say what you will do, stop. The objection goes in chat or into the work
- Add justifying clauses ("since it changes how much that buys", "so it is better as its own MR") unless removing one changes what they would do

### Before showing or posting

Give me the full evidence in chat and the plan, not the comment. Then reread the draft in separate passes. Having the rules in context is not applying them: this has already produced a draft that broke a rule

1. Form: trailing dots, fancy quotes and dashes, headings, length
2. Content: test lists or verification narration, a mechanism another MR explains, justifying clauses, caveats arguing the point down, unasked side facts, shas the thread shows, measurement detail beyond the result. Cut each one
3. Read it as the author would: what it implies about their understanding and care. Cut implications the facts do not carry ("you missed", "nobody should build on this"). If the author learns nothing new, drop the comment

## Repository fallback

Use the following defaults only where the repository leaves a gap

## Commit messages

- One imperative subject line, at most 110 chars, no trailing dot. Give the reason in the subject. No body, bullet list or extra paragraph. Put the full explanation in the MR description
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

Use the comment format above. No Problem/Approach/Verification skeleton

### Must

- Open with the defect or situation as a fact about the code, not the MR. "The server bound its receive socket to the literal address 10.0.0.12", never "This MR changes the socket binding"
- Give the mechanism, not the symptom: the wrong value, the right value, why the wrong one was produced. One equation or command if possible
- Order: what was wrong, the fix, what it was measured against, what remains unverified
- Say how you checked the behavior and what you observed. No list of passing tests, lint, formatting, pipelines or generic verification. Keep a measurement only when it shows a behavioral result. Mention a pipeline only if it failed or is incomplete. Explain whether the change caused it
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
