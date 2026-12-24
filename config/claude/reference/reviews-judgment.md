# Reviews judgment

## Reviewing someone's change

Block incorrect behavior, unsound contracts, lost data and misleading names or status. Name the failure and suggest a concrete fix. Mark taste as a nit. Skip praise unless you can name the useful property in one sentence

Describe nontrivial work in project format. Start with why now. Include the approach, rejected alternatives, evidence, remaining risk and follow-ups. Label series and competing proposals. Explain why in the commit, not what the diff already shows

These rules decide whether something is a finding. The [comment rules](reviews-comments.md#format) decide how to word it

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
