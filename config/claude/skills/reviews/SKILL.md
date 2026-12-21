---
name: reviews
description: Review changes or draft commits, releases, issues and PR messages
---

# Reviewing changes and writing to engineers

## Reviewing someone's change

Before reviewing a change, read [judgment rules](../../reference/reviews-judgment.md#reviewing-someones-change). Check actual old and new behavior, callers, declared deferrals and prior decisions. Block incorrect behavior, unsound contracts, lost data and misleading names or status. Cite the failure and propose a fix. Mark taste as a nit

### Must

[Check scope, actual baseline and claims](../../reference/reviews-judgment.md#must)

### Avoid

[Do not re-raise known gaps or widen a first step](../../reference/reviews-judgment.md#avoid)

## Comments, thread replies and MR descriptions

Read the [comment rules and examples](../../reference/reviews-comments.md#comments-thread-replies-and-mr-descriptions) before writing or editing a review comment, thread reply or MR description. Project conventions take precedence. Lead with the point; about 1600 chars for comments, soft. Keep full evidence for the user and plan, not the thread. Check form, content and what the author learns before showing or posting

### Format

[Use the thread's format and shortest useful example](../../reference/reviews-comments.md#format)

### Content

[Write the point and needed evidence](../../reference/reviews-comments.md#content)

### Never

[Cut process narration and unasked side facts](../../reference/reviews-comments.md#never)

### Before showing or posting

[Reread for form, content and effect on the author](../../reference/reviews-comments.md#before-showing-or-posting)

## Repository fallback

Use fallback format only where the repository leaves a gap. Apply the protected-action rules in `CLAUDE.md`

## Commit messages

Read [commit formats and examples](../../reference/reviews-publication.md#commit-messages) before drafting or committing. One imperative subject with the reason, up to 110 chars. No body or trailing dot. Conventional commits, scope only per `work.md`, no trailers. Use `!` for a breaking change

## MR descriptions

Read [description rules and examples](../../reference/reviews-publication.md#mr-descriptions) before drafting, revising or presenting a PR/MR. State the actual defect, mechanism, evidence and unverified cases. Do not present an approval, pipeline badge or test list as proof

### Must

[Keep scope and gaps explicit](../../reference/reviews-publication.md#must)

### Should

[Show the result and the conditions needed to trust it](../../reference/reviews-publication.md#should)

### Avoid

[Cut file lists, vague claims and extra justification](../../reference/reviews-publication.md#avoid)
