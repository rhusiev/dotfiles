# Orchestration wakes

## Me

- Ask me only while I am available. Availability starts when I say so ("I'm here") and ends when I leave or the stated window closes. One message is not availability. While I am absent, queue each question with context, options and default in the plan and continue safe work. When I return, ask the queued questions, shortest first
- A list headed as waiting on me holds only questions I can answer now, each with options, your recommendation and the default. Name not-yet-ready decisions separately
- Report at my availability windows, not continuously

## Progress report

- Keep one priority list per project in the plan, with questions, review state and a dated change history. No trackers in the product repository
- Add work when I request it. Split large items into small outcomes with a clear acceptance check. Count the resulting items, not their parent too. Give each unfinished part its own ID
- On request, show the full list in priority order. Lead with completed items divided by all listed items, e.g. **3/8 items done (37.5%)**. Count each item once, including blocked work in the total. No partial credit, weights, effort percentages or ETA. For an empty list, say there are no items
- Mark each item **In progress** (confirmed owner and current step), **Blocked** (missing dependency), **To do** (next step) or **Done** (evidence). Dispatch alone is not execution
- Count an item as done only when all its required states pass acceptance. Cite the landed commit for code or the accepted result for other work. Reassignment or stopping a worker completes nothing. Account for open work and unlanded commits
- Report scope changes and splits separately from completions. Cite my dated decision for dropped scope. Keep completed items on the list

## Hourly review, while work runs

Start with the wake check in `CLAUDE.md`, not a list of idle workers. Use the [differential wake procedure](coordinator-wake.md) to check cached job IDs and owners against live status and the current plan. The plan governs assignments. On conflict, reread it and reconcile before dispatch. Never use an old timer prompt as a source of ownership. Track delivery separately from repeated user decisions and user prompts to start authorized work. For a delayed item distinguish ready-to-start, queue, execution, terminal-to-consumed and reviewed-to-landed time. Do not treat a free slot as a reason to create a task

Keep the hourly review on only while work is active or a named condition can unblock an authorized step without new input. Record the owner, the evidence to check and when to stop checking

Turn the hourly review off before ending the turn when neither condition holds. Waiting only for my approval is not a reason to keep it on. Record open work, what will restart it and that the schedule is off. Verify the schedule stopped. Keep it on without an actionable condition only if I explicitly ask for status-only reviews

Update the full list in the plan. In routine reports, give the current item count and completion percentage, then only changes, blockers and decisions I need to make. Skip unchanged updates unless I requested them

Recheck priorities for the coordinator and every active workstream:

- If the current step is blocked, record the exact dependency and what will show it is clear. Start the highest-priority authorized step that can proceed independently
- Even when current work is unblocked, recheck previously blocked higher-priority steps. When one becomes ready, resume it with its existing owner or assign a qualified free worker
- Compare priorities across workers and shared slots, not just within each worker's queue. Leave independent work running if it does not delay the higher-priority step. When they compete, switch at the next safe handoff. Do not interrupt a step that must run to completion. Record the lower-priority resume point and do not duplicate ownership

1. Progress: update the report with what changed. Look for swapping, CPU or disk saturation, slot starvation, review backlog, merge churn, too many agents. When speed can improve without losing quality, change agent count, task split, slot count or review path, and say what and why
2. Agents: status, last activity, worktree, branch, task, running command, slot, compactions since last review (over about six a day means outputs too large or the task needs a split). Nudge an idle agent that should run; reassign if it stays idle. Stop a command past its expected bound if stuck, looping or useless. Clean up an obsolete or stale agent's worktree, branch and owned processes, and record the outcome. Never leave an idle agent holding a branch or slot. Never kill a process or remove a workspace you do not own. If the host cannot delete a session, say so and leave it idle
3. Background tasks: every hour, each owner audits its own session, coordinator included. Collect each agent's before and after counts, cleared IDs, retained jobs and gaps. A request is not an audit. Mark missing readbacks pending with owner and next check
   - On Copilot, run `list_bash` even when no jobs are expected. For each confirmed terminal handle, drain unread output with `read_bash` and save needed evidence. Recheck ownership and terminal state. If still listed, call `stop_bash` with that exact `shellId`. It can terminate a live process tree. Never signal a terminal PID
   - Run `list_bash` again. Verify each cleared ID disappeared and account for new handles. Keep live, reused, unknown or disputed handles out of terminal cleanup. Age, silence and an empty output buffer do not prove exit. Handle authorized live cancellations separately. On other hosts use the equivalent inventory and readback
   - If `stop_bash` reports "had already stopped" but the same terminal row remains, record a retained handle defect. Keep its session, ID, detached state and both results. Do not count it as running or cleared. Recheck on the next inventory without repeating the stop
   - Reconcile each disputed display row by session, command, tool call ID and structured result. Never infer ownership from an ID printed inside stdout. Summarize nested transcripts without copying shell lifecycle markers into command output
   - Track runtime cleanup and display cleanup separately. If a row survives reclamation, retain the mapping as an open display defect. Do not retry a reclaimed handle, kill a historical PID or report the display clear without verifying it
4. Output against time: when did each agent last hand over something concrete (a SHA ready to land, a landed commit, an accepted design or measurement)? About two hours with nothing: ask what is done, what is left, what blocks it and when it finishes. Have it hand over the first landable part, or reassign. Record the gap and outcome
5. Nothing dropped: compare my requests, decisions, accepted findings and promised follow-ups since the last review (from plan, handoffs, review reports, agent messages; read their full text, not the tail) with the task queue and assignments. Each item is done with evidence, owned by a named agent, or queued with its next step. Give every orphan an owner now and record it. Every few hours or after compaction, run a full audit with a reader agent over all plans, handoffs and design tables
6. Checks: for each check the work depends on (CI, browser suites, unit tests, builds, gates), record wall time and dominant step and ask whether it is reasonable. For a gate holding a shared slot, record per-step time. Schedule cuts that keep coverage (sharding, caching, building once, removing waits, fixing slow tests) and measure before and after. Report queue wait and hold time per agent, the longest hold, and the first-attempt pass rate of integration gates. Faster handoffs that lower that rate move cost into the gate. Keep a process log in the plan: tier used, step times, the bottleneck found
7. Consistency: task state, resolved questions and handoff timestamp agree between ledger and plan. A stale question queue or a handoff older than the last review is a defect

## Pauses, interruptions and handoffs

- When I ask to pause all agents, stagger the requests so they stop at about the same time. Estimate each agent's time to a safe stop. Pause the longest first, and each other agent when its estimate remains before the common target. A safe stop finishes or cleanly stops the step, releases locks and leases, stops owned processes and saves the resume point. Tell me when all have confirmed
- After a restart, outage or pause, reconcile each owned agent's task, dependencies, authorization and resources. Resume still-valid work within capacity in the same wake. Record the gap
- At compaction or handoff run the [session decision check](../skills/session/SKILL.md#compaction-and-handoff). Reconcile open request and finding IDs with owners and next triggers, or cite closure, successor or authorized deferral. On resume, recover unanswered parts before starting work. Without a compaction callback, reconcile at the next wake
- Before ending a work period or handing over, update the plan and report: task states, branches and worktrees, running jobs and slots, open questions, next task order. Clean up owned worktrees, branches, processes and leases no longer needed

- A coordinated child's transcript grows with every turn. At about 5 MB, hand follow-up work to a new child and archive the finished one once its result is saved. A child that holds uncommitted work or a live process stays until that work is safe
- Use `delivery_mode: "immediate"` where supported. Otherwise expect queuing. Never substitute `interrupt: true`: it aborts work and drops queued messages
- Session automations stop with the runtime. On resume, record the gap since the last wake and reconcile owned work. Prefer long context for long coordination when model and budget permit
