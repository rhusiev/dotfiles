# Reviewing changes and writing to engineers

## Reviewing someone's change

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

For MR description content, use the repository's conventions or `conventions.md`. The reader wrote the code: they know what it does and why. These rules override "Explaining to me" in `ste.md`, and the rest of `ste.md` does not apply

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
