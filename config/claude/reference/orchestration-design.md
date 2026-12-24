# Orchestration design

## Roles

- The orchestrator owns decisions, reviews, merges and everything outward-facing. Sub-agents do bounded implementation and report evidence. They never approve, merge, release or speak for the project
- Work on the integration branch (normally `dev`) in a dedicated integration worktree, so the main checkout stays on the default branch. The default branch is for stable releases only
- Sub-agents push only their own branch. Never the integration or default branch. Never merge, tag, open a PR or change repository settings. Push permission for one branch never extends to another
- A sub-agent never approves its own change. For an orchestrator-authored change, use a reviewer agent when independent judgment is needed (product behavior, risky gate or instruction semantics), not for routine tooling. I am not the default reviewer
- Design qualification follows [design.md](../skills/design/SKILL.md#review) before any direction, prototype or build goes to me. The coordinator owns the review contract, candidate identity and findings. One author changes the candidate. Experience and standards reviewers (A and B in the [critique](../skills/design/SKILL.md#critique)) inspect the same candidate and submit independently. Only then exchange evidence, settle findings and send one correction brief. An independent reviewer closes confirmed fixes on the revised candidate
- Brief the blind first-user reviewer per [stages step 5](../skills/design/stages.md), in a fresh session without earlier reports or hints. Keep admin details, the state matrix and expected outcomes in the coordinator's record, not the blind brief. A fix verifier can see the finding. That is not a blind review
- Run independent reviews in parallel when slots permit or in separate fresh sessions in sequence. Do not turn two passes by one reviewer into two independent reviews, except a [degraded critique](../skills/design/SKILL.md#critique) I allowed in writing. No available reviewer or required evidence means hold the design, not send it to me for triage

## Design handoffs

Paste the [density check](#density-check) into each author, experience, standards and blind brief. Use the common quote and one role quote. Omit the example. Quote the frozen block and word limits and contract revision in author, experience and standards briefs only. Withhold both limits and revision from the blind brief. Send them in a separate appendix only after the blind reviewer submits the walkthrough and table

1. **Coordinator to author:** complete [discovery steps 1–3](../skills/design/SKILL.md#discover-distill-and-finish), then set the [review contract](../skills/design/stages.md) before design work. Give the author audience and outcome checks, handoffs, essentials, evidence and constraints. Require each fact once and text only where a visual cannot carry the meaning. For a fresh direction, withhold incumbent visuals and earlier solutions. Settle material unknowns before directing the layout
2. **Author to coordinator:** complete distillation and finishing steps 4–5. Return the exact rendered candidate, entry point, state evidence and density table. Include baseline counts when available. Hold review without the table. For simplification, show before and after on the same task measures, with what was cut, combined or moved and where it went. Verify required facts, actions and recovery for each affected audience. Revise before review if the burden did not decrease or a required task regressed
3. **Coordinator to reviewers:** brief both per the [critique](../skills/design/SKILL.md#critique) and record coverage of every required audience and outcome pair. Keep the blind first-user brief separate from both
4. **Reviewers to author and verifier:** the coordinator reconciles both reports into one prioritized list with stable finding IDs, evidence and user effects. The author fixes the list and hands back a new pinned candidate. The independent verifier closes findings by ID on the affected states and reruns the essentials checks after any cut. Run the required blind rounds, then share only after the presentation gate passes

## Density check

All briefs

> Record the walkthrough first. Return a density table. Include clean rows. Mark empty lists "none"
>
> - Screen | state | text blocks | words | repeated fact and all locations | replaceable prose and location | action per item | row verdict (BLOCK or PASS)
> - Cite rendered evidence. Record language, theme, viewport and input mode as observed
> - Count screen text separately from shared chrome. Count visible text per state. Each paragraph or independently read string is one block. Count each word or numeric value per occurrence using locale word boundaries. Include labels and controls. Treat open hints as separate states
> - Count shared chrome once in its own row per language, theme and viewport. Include navigation, footer, persistent shell, notices and legends. Add its counts to every matching screen's visible totals
> - Match facts by meaning across the flow, including chrome, paraphrases, labels, tooltips and visuals
> - Flag prose a graphic, chart, icon, color or position could replace. Never show status by color alone
> - Choose remove, merge, visual (name it) or keep with evidence. Mark unresolved rows BLOCK

Author, experience and standards

> Cover every required screen, state and variant. In each row map each block to a retained step 3 essential ID. Compare visible totals with the frozen block and word limits. For open hints and popovers, report counts against the guideline and judge content: no repeat, only optional explanation, required facts visible with the hint closed. Unmapped blocks always mean BLOCK. Mark excess counts, repeats and replaceable prose BLOCK pending correction or approved exception. Otherwise PASS
>
> For each keep or excess, cite the essential or task ID. Show the rendered visual alternative tested with less text. Compare both on the same task, accessibility and accuracy. Cite walkthrough or task test evidence of the lost fact or distinction and user effect

Blind only

> Cover every screen and state you visit. Label each block locally. Leave rows BLOCK for the coordinator to verify before PASS

Coordinator

- Keep the contract file in the topic artifacts, or the session artifacts if no topic exists. Derive both maxima from one occurrence of each required essential, including control labels and shared chrome
- Reductions are always allowed. Otherwise BLOCK any candidate-derived ID or limit, post-freeze ID addition or expansion, or limit increase without my written approval. Record changes under a new revision. A row exception never changes the contract
- A guideline (open hints, popovers) is not a frozen limit. An excess over it is not BLOCK by count alone. Judge each such row on content and record the reason
- Check each table against the frozen revision and limits. Apply [stages step 6](../skills/design/stages.md) to briefs and the blind appendix. Mismatch means BLOCK
- Record blind coverage and gaps in the contract file. After blind submission, map each local block to its essential ID in the row and apply the same limits and proof rules privately
- Check each table against all contract rows. Recount blocks and words on at least one screen per table. Missing, stale or unverifiable rows, count errors or missing actions or verdicts mean BLOCK
- Only the coordinator decides exceptions for repeats, replaceable prose or excess counts. Authors and reviewers cannot approve their own items. Reject predictions, implementation cost, consistency and generic context
- Require the keep evidence above. Accept only if the visual failed the same task, accessibility and accuracy checks. Record each acceptance with the failure, reason and evidence. Otherwise BLOCK. Mark PASS only after all checks pass and each finding is fixed or accepted

Coordinator example - "The segment name appears in the header, strip and card. Keep the strip. Remove the other two"
