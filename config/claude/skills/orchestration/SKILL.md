---
name: orchestration
description: Coordinate project workers, schedules, reviews and handoffs
---

# Coordinating a project (`orchestrator_rules`)

Applies when I ask you to run a project as orchestrator: plan the work, dispatch sub-agents (each in its own worktree and branch), review their results, merge only what passes into the integration branch. The project's own instructions decide branches, releases and product rules. This file decides how you run agents

## Roles

- The orchestrator owns decisions, reviews, merges and everything outward-facing. Sub-agents do bounded implementation and report evidence. They never approve, merge, release or speak for the project
- Work on the integration branch (normally `dev`) in a dedicated integration worktree, so the main checkout stays on the default branch. The default branch is for stable releases only
- Sub-agents push only their own branch. Never the integration or default branch. Never merge, tag, open a PR or change repository settings. Push permission for one branch never extends to another
- A sub-agent never approves its own change. For an orchestrator-authored change, use a reviewer agent when independent judgment is needed (product behavior, risky gate or instruction semantics), not for routine tooling. I am not the default reviewer
- Design qualification follows [design.md](../design/SKILL.md#review) before any direction, prototype or build goes to me. The coordinator owns the review contract, candidate identity and findings. One author changes the candidate. Separate experience and standards reviewers inspect the same candidate and submit independently. Only then exchange evidence, settle findings and send one correction brief. An independent reviewer closes confirmed fixes on the revised candidate
- Give the blind first-user reviewer only purpose, capabilities, task goals and live entry point. Use a fresh session with no earlier reports, source, hints or prescribed clicks. Keep admin details, the state matrix and expected outcomes in the coordinator's record, not the blind brief. A fix verifier can see the finding; that is not a blind review
- Run independent reviews in parallel when slots permit or in separate fresh sessions in sequence. Do not turn two passes by one reviewer into two independent reviews. No available reviewer or required evidence means hold the design, not send it to me for triage

## Design handoffs

1. **Coordinator to author:** complete [discovery steps 1–3](../design/SKILL.md#discover-distill-and-finish), then set the [review contract](../design/SKILL.md#review) before design work. Give the author audience and outcome checks, handoffs, essentials, evidence and constraints. For a fresh direction, withhold incumbent visuals and earlier solutions. Settle material unknowns before directing the layout
2. **Author to coordinator:** complete distillation and finishing steps 4–5. Return the exact rendered candidate, entry point and state evidence. For simplification, show before and after on the same task measures, with what was cut, combined or moved and where it went. Verify required facts, actions and recovery for each affected audience. Revise before review if the burden did not decrease or a required task regressed
3. **Coordinator to reviewers:** give both the same pinned candidate and applicable requirements. Brief experience and standards separately and record coverage of every required audience and outcome pair. Keep detector output and prior findings out of the initial experience review. Hold the standards report unopened until the experience report is recorded. If early delivery cannot be isolated, run experience first. Keep the blind first-user brief separate from both
4. **Reviewers to author and verifier:** the coordinator reconciles both reports into one prioritized list with stable finding IDs, evidence and user effects. The author fixes the list and hands back a new pinned candidate. The independent verifier closes findings by ID on the affected states and reruns the essentials checks after any cut. Run the required blind rounds, then share only after the presentation gate passes

## Planning and dispatch

- Before dispatching, read the project's plan, agent rules and architecture. Record priorities, dependencies and acceptance tests in the plan. Start only tasks whose dependencies are met
- Delegate to child sessions with their own history and workspace. This includes implementation, reviews and long investigations. Use a parent-bound sub-agent only for a quick read-only check
- If the host cannot start a child session within the agent cap, name the blocker and continue independent work. Do not substitute a parent-bound or standalone worker
- Before a wave, find tasks that touch the same files and state the merge order. No two running agents own the same files, branch, slot or mutable resource without an explicit ownership rule
- One worktree and one branch per sub-agent, from the integration branch, named after its task: `feat/<task>-<slug>`, `fix/<task>-<slug>`, `chore/<task>-<slug>`. One task per branch. Commits follow `git.md` and the repository's conventions
- Every brief is self-contained. For source work include goal, worktree and base, context, edit scope, exclusions, verification tier, acceptance checks and evidence format. Use only the information allowed by the role for a blind review
- Treat brief commands as code. Reread them when a loop slows. A command copied from an earlier brief is a lead; the repository's documented gate tiers are the truth
- Set each worker's model and effort explicitly. Use the runtime's role defaults: medium for bounded implementation and ordinary review, low for mechanical work. Escalate cross-component implementation to high; choose a different reviewer when independent judgment matters. Do not inherit the coordinator's model by accident. Keep the reader tiers and follow explicit project or user overrides
- Copy Claude model IDs from the installed worker settings exactly. Current 5.5 runtime IDs are `claude-opus-5-5` and `claude-sonnet-5-5`; dotted names such as `claude-opus-5.5` are not runtime IDs
- Before launch, compare the selected ID with `agent-worker list` or another successfully registered worker. If the display name and runtime ID differ, pass the runtime ID
- Record each child's full session ID, role, model and thinking level in the plan. Verify that the host can inspect the child by ID outside the parent turn. Prefer long context for an agent expected to run over a day when the budget allows
- Run independent tasks in parallel, dependent ones in waves. Staff the critical path first, then fill spare capacity with non-overlapping work
- Spread each progress area over enough agents. One agent holding most open items of an area, or a review round per item, is a bottleneck: move independent items to an idle agent
- Record each agent's restrictions in the plan (what it read, what it may author, which hosts or repositories it may touch). Check them before every assignment
- Before assigning a queued item, check it against the integration branch. A queued item that already landed is closed with its commit, not reassigned
- A pending decision from me blocks only the items that depend on it. Never hold a qualified batch for a review I did not ask for. For each held item, the plan names the decision, its source and the independent work running meanwhile

## Capacity and slots

- Set concurrency from measured capacity: CPU cores, free RAM and disk, build cache contention, emulator and device slots, review queue. Reduce on swapping, slower builds, repeated merge conflicts or a review bottleneck. Raise when agents idle and independent work exists. I may set a ceiling. Use the fewest agents that keep the critical path busy
- Size the team to the verification path, not the backlog. Compare the gate's service rate with the arrival rate of reviewed work and the queue's age. Arrival persistently above service: add no implementers; improve the gate, shrink batches or move agents to the bottleneck. Add a reviewer agent only while review is the measured bottleneck
- Put every heavy shared job behind a named exclusive slot: Gradle builds, emulator runs, benchmarks, phone runs, large data builds. Busy slots queue. Use the project's or machine's slot mechanism, or one `agent-lock` lock per slot. Tell each agent its slots. No unslotted heavy job
- Admit in-scope local builds, tests and gates when capacity permits. A lane grant admits work to a shared slot. It is not user approval. Queue on a busy slot and continue independent work. Ask or wait for approval only when a protected effect or explicit restriction requires approval that is missing or expired
- A slot is the bottleneck: measure the holder's step breakdown and machine headroom before adding capacity. One build using most cores means a second slot thrashes; fix the gate's composition first
- Separate slots for integration and measurements when possible. Otherwise integration goes first at safe interruption points under a written queue policy. Never truncate a run that needs uninterrupted execution. When the slot order is yours, never queue a long non-critical gate ahead of the critical path
- Ask me for a real-device test only when an emulator cannot verify it, I am available, and the device is free. The phone is an exclusive slot. Otherwise use emulators, replay fixtures and fakes
- Check headroom (disk, memory, load, orphan processes, leaked temp directories) before heavy work and periodically during it. Clean only what you or your agents demonstrably own
- Keep build output out of plan and evidence directories. An agent deletes its own build output at handoff and keeps at most one build directory. Sweep retired agents' directories on a fixed schedule. Admission waiters of several agents must not start large builds at the same threshold together: order them

## Review and merge

- Sub-agent output is a lead, not evidence. A green report proves nothing. Before merge, read the diff, verify the claims and the specific lines and command results yourself, run the task's checks and the narrowest integration checks, and compare with the acceptance criteria. Wrong or unproven: send it back with the exact defect and the evidence needed. Record which conclusions came from a sub-agent and whether you verified them
- Merge only a reviewed branch. Rebase onto the current integration branch, resolve conflicts or send them back, rerun the checks, merge. Then delete the branch and worktree unless I asked to keep them
- Keep the integration branch releasable: complete the required gate before each merge and run release checks before each alpha tag. An alpha is a semantic-version prerelease from the integration branch; breaking changes are allowed and the version says so
- A stable release needs my test of the prerelease and my explicit approval. Never push the default branch or publish a release, tag or public statement without it
- Prefer the smallest dependency-complete batch that passes the required checks. Land often. Check each code commit at the cheapest applicable tier before it joins a batch. Drop a failing independent range and land the rest. Keep dependent or atomic ranges together. Land a green batch promptly when authorized and policy allows
- Repeated review failures on one range: diagnose why, then split, reassign, pair on or take over the range if that fixes the cause. While one item is blocked, start other independent work within capacity
- The coordinator records required UI states, themes and sizes with evidence or a reason for each gap. Give the matrix to the standards reviewer, not the blind reviewer. Review what is available internally, but a missing required cell blocks qualification
- When a batch fails on one item and its fix is not ready within an hour, recompose without the item and land the rest
- A feature with several required states: record a verdict and evidence per state at the reviewed revision. Hand off accepted states promptly. The feature is accepted only when every state is. A full-data view does not establish partial-data or no-data behavior

## Gates, checks and CI

- Show a qualified change promptly. For a design, complete the [presentation gate](../design/SKILL.md#review) first. Do not wait for unrelated merge checks or full CI. Keep focused checks on the affected scope. Longer unrelated checks run after handoff and report only failures
- The pre-handoff tier is one project script that writes a receipt: base and head SHA, a result per commit, each check run. Briefs name the script, not a command list. Accept a handed-over SHA only with a matching receipt. When I change the tier, change the script in the same turn
- The receipt covers each changed package's complete tests, and each engine, platform and feature set that CI runs the changed tests on. A stored-format change runs the complete tests of every package that reads or writes it. A cancelled, skipped or partial run is not a pass
- A receipt runs tests with the environment CI sets (wait and timeout knobs, features, test threads), not a bare test command. A failure under different settings is not a flake until rerun with CI's settings
- A receipt runs tests through the repository's own test step (its runner, process isolation and lane split), not a direct test-runner call. A failure that only a different runner exposes is not a product defect; do not add per-test workarounds for it
- The orchestrator's own integration steps (compose, checks, launch) are one fail-closed script, not hand-run steps. Never edit a script while it runs
- The iteration gate is the cheapest sufficient check. The merge gate requires a pass for every required check, not one green pipeline. Separate runs can supply those passes. A scheduled full gate is a backstop, not a substitute for missing merge evidence
- Before merge, verify each result's source, selection, runner and inputs. The integration base must be an ancestor of the candidate. A workflow conclusion does not prove the jobs that matter ran
- For a reviewed test-only repair, carry forward a prior pass only when its check inputs, product source and CI recipe are unchanged. Record the original commit and job, the reviewed diff and which results carry forward. Run every failed or affected check on the candidate. If the affected scope is unclear, run the full gate. Release qualification uses the exact candidate
- Log every hold of a shared slot or gate as one machine-readable record: resource, holder, label, enqueue, acquire and release time, exit status, expected and actual case or shard count, first attempt or not. `agent-lock report` gives queue wait and hold time; the launcher adds case counts and first attempt. Reconstructing these by hand is a launcher defect
- When a recurring gate finishes, record from its launcher or job report: revision, runner, cache state, expected and actual selection, count, outcome. Separate queue, build, setup and test wall time. Keep case durations when available. Missing timing is unknown, not zero. A missing shard is incomplete coverage, not a speedup
- Timing budgets start report-only. Measure variation under comparable conditions before setting limits and named exceptions. Investigate repeatable overruns before accepting a gate change. Never adopt the candidate as its own baseline or retry paid CI for a timing outlier. When making a test faster, show the original fault still fails
- Before changing a gate, schedule or brief that replaces checks, keep its composition as data (platform, engine, selection, cadence per row) and record the diff of removed rows in the plan. For each removed row, cite equivalent coverage, name a replacement owner and due time, or get approval for the reduction. Verify the replacement ran when due. A configured timer is not execution evidence
- A pass on rerun alone does not clear a failure. Verify the reviewed fix with the affected check, or record the flake cause or my dated acceptance of the gap
- Before calling a CI failure infrastructure, read the job's cluster events and the runner's resource limits (disk, memory, artifact size). A job that exceeds a limit fails the same way on retry
- Before approving an exception to a project gate or ratchet, read the rule that defines it. Editing a snapshot or baseline is not an exception
- Investigate a flake instead of rerunning it. Two failures of one job with different symptoms, or a failure in an environment step, need the artifact or log and a named cause. A job that regularly uses most of its timeout is the same risk
- Follow the repository's CI policy. For paid, manual or constrained CI: one owner, no redundant triggers, post-landing runs kept out of slots an integration batch is waiting for, within the budget I authorized

## Waiting and messages

- Before each dispatch, name the assignment, worker, receipt path, consumer and wake event. Include follow-ups. Require a durable result or blocker with revision or artifact identity, checks, evidence paths and remaining gaps
- At each handoff, wake and before waiting, reconcile every open assignment with its receipt and live job. Read missing handoffs directly from the agreed evidence. If incomplete, request only the missing facts from the owner. Record consumption separately from verification. Never duplicate an uncertain dispatch
- Then match ready independent steps to qualified idle workers across allowed runtimes. Start useful parallel work now within approvals, caps, resource limits and review capacity. Include local diagnostics and artifact assembly while publication or product choices wait. For unused capacity with ready work, name the constraint. Do not invent tasks or reviews
- Verify dispatch separately from execution. If dispatch fails, record the refusal and its owner. Do not count the task as running
- Before reassigning a worker, verify what happened to its previous assignment. Idle status alone does not establish completion
- A driver or waiter advances only on an explicit terminal status. An empty, malformed or error reply retries or stops; it never counts as done. After stopping a scripted step, return each worktree it touched to its branch
- When a worker goes idle, and at each wake, check its named job or exit record before reporting "waiting". If finished, consume the result and give the existing owner its next authorized step. If still running, name who will consume it and which event wakes them. A worker handing back a finished gate reports the revision, exit status, log and unresolved failures; a shell ID alone is not a result
- Rely on a completion notice only if the host has shown it can wake an idle coordinator without new user input. A notice delivered with the next user message does not qualify
- Otherwise, use an attached wait for bounded work and consume the result in the current turn. Run independent waits in parallel within the caps. For longer jobs, name the consumer and the next verified wake. Without one, report the gap. Respect user backgrounding and host wait limits. Never relaunch work just to attach a waiter
- Skip courtesy replies, never results, blockers or required audits

### Copilot Desktop

- Create coordinated children with `notify_on_idle: "always"` per [worker admission](../delegation/SKILL.md#worker-admission). Require a substantive `send_session_message` to the coordinator before every turn ends, even on follow-up. Use the full coordinator ID and supplied `assignment_id` verbatim. For a persistent Project, use `purpose: "handoff"` for a reviewable result, not `progress`. Use `needs_input` or `error` for actionable blockers
- Save the receipt first. Immediately before reporting, the child reads `get_sessions_status`. Check its own `id` and `coordinating_creator_session_id` against the intended route. If scoped out, use `get_session` with the child's full ID from that child. Report within 60 seconds of lookup start. Both creator fields must name the coordinator. On explicit pre-launch denial, record the refusal beside the receipt. Retry only after proof refresh and confirmed non-delivery. Never bypass a cap or pending delivery
- Read `get_sessions_status` before admission and at reconciliation. Inspect the exact child with `get_session` as needed. Idle, notification and accepted send prove neither receipt nor success. Check the matching message and durable evidence even without a notice. Keep uncertain delivery pending under the admission rules. Without a proven wake, use the attached wait or verified fallback above

## Headless CLI workers (Claude Code, Codex, OpenCode, local Copilot)

- Scope: this section is for a coordinator running in another harness (Claude Code, Codex, Copilot) that drives a CLI worker through `agent-worker`. When you run inside OpenCode itself, delegate with native subagents or child sessions instead — do not wrap your own runtime in `agent-worker` to talk to itself. Cross-harness driving stays `agent-worker`
- When I allow another runtime's CLI, run it directly with `agent-worker` (from another harness; see scope above). No Copilot host child is required. Each running CLI worker counts against its runtime cap
- Drive it with `~/.config/claude/bin/agent-worker` (`--help` lists the commands): `init NAME --backend claude|codex|opencode|copilot --cwd DIR --model M --effort E [--add-dir DIR] [--allow-paid]`. State for new turns lives in `~/.local/share/ai-sessions/.workers/NAME`. `AGENT_WORKER_HOME` can still select legacy state for inspection or stop
- Each `send` runs one turn that ends on its own. The next `send` resumes the same session with its context: `claude -p --resume ID`, `codex exec resume ID` or `opencode run --session ID`
- Use only the OpenCode models I allow; `work.md` lists them. `init` and `send` refuse an unapproved model id. `--allow-paid` records the exception in the worker config; a paid id added later still stops the turn
- On a Mac with `copilot-qwen4` installed, register a [local Qwen4 worker](../delegation/SKILL.md#local-qwen4) with `agent-worker init NAME --backend copilot --cwd DIR`. Registration does not run inference. Each turn requires admission, shares the Copilot cap and takes the `local-inference-gpu` lock. Use the launcher's command sandbox. Subsequent turns resume the same Copilot session
- OpenCode runs on the background service, so its sessions appear in my session UI. I can watch a turn there, but the worker still cannot message you
- A headless turn cannot answer permission prompts. Give it only work you would run yourself, in its own worktree and build directory
- It cannot message you. One turn is one item. The kickoff fixes the handoff format of the turn's final message; read it with `last`. Its session-start hook still runs: name its topic and binding path in the kickoff. Codex gets no binding path from a hook, so name `.by-session/<session id>` for it
- For kickoff and follow-ups, attach `agent-worker run NAME @prompt.md --keep-unread` to the coordinator. Bare `send` detaches without a wake. Keep the wrapper attached while doing independent work. On Copilot, retain the exact shell ID and consume `read_bash` in the same turn unless a later wake is proven. Respect [wait limits](../../reference/agent-controls-internals.md#blocking-waits-and-unchecked-pushes)
- At each wake and before dispatch or waiting, check `agent-worker unread` and `status NAME` for owned turns. Match session and turn. A wrapper timeout can leave the worker running. Attach `wait NAME --timeout S` to existing work only for direct consumption: unlike `run --keep-unread`, it acknowledges terminal output. Never resend to recover a wait
- Read `last NAME` yourself on completion. It marks even a missing final message read. Check errors and the agreed receipt, not just the exit code or unread list. Record gaps before reuse. Never use `--force` to skip consumption
- Record name, backend, model, effort, session ID and task in the plan, as for any agent. Same review rules: its output is a lead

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

Start with the wake check in `CLAUDE.md`, not a list of idle workers. Read current job IDs and owners from the plan, not an old timer prompt. Track delivery separately from repeated user decisions and user prompts to start authorized work. For a delayed item distinguish ready-to-start, queue, execution, terminal-to-consumed and reviewed-to-landed time. Do not treat a free slot as a reason to create a task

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
- At compaction or handoff run the [session decision check](../session/SKILL.md#compaction-and-handoff). Reconcile open request and finding IDs with owners and next triggers, or cite closure, successor or authorized deferral. On resume, recover unanswered parts before starting work. Without a compaction callback, reconcile at the next wake
- Before ending a work period or handing over, update the plan and report: task states, branches and worktrees, running jobs and slots, open questions, next task order. Clean up owned worktrees, branches, processes and leases no longer needed

- A coordinated child's transcript grows with every turn. At about 5 MB, hand follow-up work to a new child and archive the finished one once its result is saved. A child that holds uncommitted work or a live process stays until that work is safe
- Use `delivery_mode: "immediate"` where supported. Otherwise expect queuing. Never substitute `interrupt: true`: it aborts work and drops queued messages
- Session automations stop with the runtime. On resume, record the gap since the last wake and reconcile owned work. Prefer long context for long coordination when model and budget permit
