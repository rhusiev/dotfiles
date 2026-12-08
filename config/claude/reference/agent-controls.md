# Agent controls

Hooks detect observable events. They do not grant permission, prove a review sufficient or decide which tasks are independent

## On-demand topic reads

If a gate names a source, read the reported diff or every unread range of that version. A filename, digest or truncated result is not a read. If a read fails, report what is missing and continue unrelated work. Do not switch tools to bypass a refusal. A fail-open warning is not clearance

## Compaction and handoff

Keep stable decisions in the existing plan. Under `## Decisions`, put `<!-- decision-records:v1 -->` on the next line. Give each decision one line:

```
- D-land | user: message ID and date | Named holder and target; conditions; exclusions; expiry
- D-host | agent: design note and date | Run the permitted CLI directly
```

Use `project:` for a project rule. Cite the actual source. Verify the terms against it: a message ID alone cannot prove attribution. To retire an entry, give its replacement a new ID and source. Put `replaces: D-old |` before the new terms. A user decision requires a user-sourced replacement. Do not convert a permission named for a session into a grant to a role

Before handing off or committing a compacted plan, compare the pre-change committed plan with the candidate. From the topic root:

```sh
python3 ~/.config/claude/hooks/plan_decisions.py --git-base HEAD plan.md
```

If the change is already committed, use the pre-change commit ID instead of `HEAD`. The oversized-plan helper also checks before replacing the file. Unmarked legacy sections have no mechanical coverage: reconcile them manually before adoption. The checker compares records, not permission. A fresh coordinator must be able to identify who may act, the required review, how workers run, and the next ready item

If recovery reports an oversized plan, use the bounded reads and atomic replacement command in the refusal. Then read the new plan. Never remove another session's binding

## Worker admission

Create coordinated Copilot Desktop sessions with `notify_on_idle: "always"`, even when the first assignment looks one-shot. Idle means a turn ended, not that the work passed. Read its result or blocker before deciding what runs next. For an existing child with one-shot or unknown notifications, request an explicit result message before it ends each follow-up. Do not rely on its final summary alone to wake the coordinator

Reserve before launch. Count each identified worker once. A queued turn can lack a PID. A follow-up to the same worker needs its own delivery record, not another worker slot. A report to the sender's verified coordinator needs no worker slot. Keep unknown launches charged and unknown deliveries pending. A timeout, quiet child or old reservation alone proves nothing. Never raise caps or edit the ledger to get past a refusal

`agent-slots status` shows the Copilot worker count and lists the underlying dispatch records. `agent-worker unread` identifies completed headless turns not yet consumed. A cap change requires the user's approval. Maintenance affecting other workers requires confirmation that their turns and queued work stopped

For a headless worker, a process that started after its PID was recorded cannot be that worker. The runner ignores that process for counting and stopping. If the start time is unavailable or indistinguishable, the slot stays charged

If the original coordinator stopped checking, read `get_sessions_status` in the sending session. A newer host result must explicitly list the idle child under the original coordinator. It does not replace the exact completion receipt. A child missing from a peer's list is not proof of archival

A reused Desktop session can be busy on unrelated work. For a uniquely delivered dispatch, the hook also recognizes its final reply, matching host turn end and subsequent start of a different input. An autopilot continuation or a queued input does not establish that boundary

A host steering message joins an active interaction. Its confirmed task completion can name the initial input or a steering input in that interaction. An unrelated or queued input does not share this proof

## Hook maintenance

Check the installed runtime, not just the checkout. Preserve shared settings, permissions, locks, registration and symlinks. Before installation, compare the live bytes with the reviewed base. Use the dotfiles README for install steps. Test the original fault and its ordinary success case, then distinguish fixture coverage from a verified live callback

For exact read formats, timeout behavior, limits, recovery, platform differences and regression commands, see [the maintainer reference](agent-controls-internals.md). Read the relevant section before changing a hook or relying on a host-specific guarantee
