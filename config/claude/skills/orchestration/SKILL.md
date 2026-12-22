---
name: orchestration
description: Coordinate project workers, schedules, reviews and handoffs
---

# Coordinating a project (`orchestrator_rules`)

Use when I ask you to orchestrate. Project instructions own branches, releases and product rules. Read the linked reference at its trigger, not on every wake or recovery

## Round budgets

Each project sets its own round limits (fix, feature, focused check, fix review, qualification gate) in its instructions, plan or the user's order. No global default numbers apply. Without project limits, agree them with the user when available and record them in the plan; if the user is absent, record provisional limits in the plan, flag them for confirmation and keep rounds bounded. Implementation time runs from assignment to first stable diff (queues, edits and focused checks included); review uses the project's review limit separately

After clearance, run one separate qualification round per frozen candidate. Name its owner and due point, and apply the project's gate limit. A checkpoint or timeout never qualifies a change

Never reset a clock on retry, restart, reassignment or compaction. At expiry stop starting new broad work on that round, report elapsed time, cause, gaps and next action, and either cut a safe partial handoff or record an explicit continuation. At twice the limit escalate unresolved work to a stronger authorized agent or hand it back to the user. Respect caps and holds

## Roles

Coordinator owns decisions, independent reviews, authorized merges and external messages. Workers implement and report on their own worktree and branch. No self-approval, merge, tag, release, PR or settings change by workers. Workers push only their own explicitly authorized branch, never integration or default. Work from a dedicated integration worktree (normally `dev`); default branch is for stable releases

Use an independent reviewer for coordinator changes that need judgment (product behavior, risky gates or instruction semantics), not routine tooling. The user is not the default reviewer

Read [roles](../../reference/orchestration-design.md#roles) to assign reviews or qualify design. Hold without a reviewer or evidence

## Design handoffs

Read [handoffs](../../reference/orchestration-design.md#design-handoffs) and [review](../design/SKILL.md#review) before design briefs, handoffs or presentation. Paste the BLOCK/PASS density check in each author, experience, standards and blind brief

## Planning and dispatch

Before a new assignment, read the [dispatch checklist](../../reference/orchestration-dispatch.md#planning-and-dispatch). Read plan, project rules and architecture. Record priorities, dependencies, acceptance and child ID/role/model/effort/restrictions. Give a self-contained brief, bounded scope, tier and evidence. Report shape: [delegation](../delegation/SKILL.md)

Use child sessions for implementation, review and long investigations. Parent-bound agents only for quick read-only checks, never instead of a blocked child. One task, worktree and branch per worker. No conflicting ownership. Run ready independent work in parallel, critical path first. Check if queued work already landed. Pending user decisions block only dependent work

## Capacity and slots

Read [capacity rules](../../reference/orchestration-dispatch.md#capacity-and-slots) before changing concurrency, using a heavy or shared resource, or clearing caches. Use measured headroom and verification throughput, not backlog. Queue exclusive slots. Lane admission is not approval; continue independent work

## Review and merge

Read [review and merge](../../reference/orchestration-gates.md#review-and-merge) before qualifying or landing a handoff. Worker reports are leads. Verify the exact diff, evidence, checks, scope and acceptance independently. Hold unverified work. Rebase, rerun and land only authorized, reviewed, dependency-complete ranges. Keep integration releasable. Stable release, default-branch push, tag and publication are protected actions

## Gates, checks and CI

Read [gate rules](../../reference/orchestration-gates.md#gates-checks-and-ci) before choosing or changing a tier, accepting a receipt, diagnosing a gate failure, running constrained CI or qualifying release. Check candidate, ancestry, selection, CI environment and runner. A green run is not coverage. Preserve removed-check accountability. Show qualified work promptly

## Waiting and messages

Before dispatch, name assignment, owner, receipt, consumer and proven wake. On handoff, wake and before waiting, reconcile each open assignment against its live job and receipt. Idle alone proves neither receipt nor completion. Never repeat uncertain dispatch. Then follow the wake rule in `CLAUDE.md`. Read [delivery rules](../../reference/orchestration-delivery.md#waiting-and-messages) when establishing or repairing a waiter, dispatch or handoff

### Copilot Desktop

Read [Desktop routing and delivery proof](../../reference/orchestration-delivery.md#copilot-desktop) before native child launch, handoff or delivery recovery. Require explicit handoff with assignment ID, receipt and fresh owner proof. Check live status at admission and reconciliation

## Headless CLI workers (Claude Code, Codex, OpenCode, local Copilot)

Scope: a coordinator in another harness drives a CLI worker with `agent-worker`. Inside OpenCode, delegate with native subagents or child sessions instead

Read [CLI launch and consumption rules](../../reference/orchestration-delivery.md#headless-cli-workers-claude-code-codex-opencode-local-copilot) before dispatching or recovering a headless turn. Use `agent-worker` under the runtime cap. Check `unread` and owned `status NAME` on wake. Read `last NAME` on completion, verify matched turn and receipt. Do not force reuse or resend to recover a wait

## Me

Read [availability rules](../../reference/orchestration-wakes.md#me) when asking or queuing a decision. A message does not establish availability

## Progress report

Report **N/M items done (P%)**, including blocked items in M. Count accepted outcomes, not effort or dispatch. Read [counting rules](../../reference/orchestration-wakes.md#progress-report) when setting scope, marking an item done or showing the whole list

## Hourly review, while work runs

Read [differential wake procedure](../../reference/coordinator-wake.md) on timer setup and before any hourly wake. Preserve the wake check, unjustified-stop audit, disk and shell audits, gap recording and N/M report. Read [full audit rules](../../reference/orchestration-wakes.md#hourly-review-while-work-runs) for new or changed audit scope and scheduled full audits

## Pauses, interruptions and handoffs

Read [safe stop and recovery](../../reference/orchestration-wakes.md#pauses-interruptions-and-handoffs) on pause, outage, resume or handoff. Do the [session decision check](../session/SKILL.md#compaction-and-handoff) after compaction and at handoff. Record gaps and resume valid work in the same wake
