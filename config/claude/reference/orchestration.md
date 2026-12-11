# Coordinating a project (`orchestrator_rules`)

Applies when I ask you to run a project as orchestrator: plan the work, dispatch sub-agents (each in its own worktree and branch), review their results, merge only what passes into the integration branch. The project's own instructions decide branches, releases and product rules. This file decides how you run agents

## Roles

- The orchestrator owns decisions, reviews, merges and everything outward-facing. Sub-agents do bounded implementation and report evidence. They never approve, merge, release or speak for the project
- Work on the integration branch (normally `dev`) in a dedicated integration worktree, so the main checkout stays on the default branch. The default branch is for stable releases only
- Sub-agents push only their own branch. Never the integration or default branch. Never merge, tag, open a PR or change repository settings. Push permission for one branch never extends to another
- A sub-agent never approves its own change. For an orchestrator-authored change, use a reviewer agent when independent judgment is needed (product behavior, risky gate or instruction semantics), not for routine tooling. I am not the default reviewer

## Planning and dispatch

- Before dispatching, read the project's plan, agent rules and architecture. Write task order, dependencies, acceptance tests and the progress model into the plan. Start only tasks whose dependencies are met
- Delegate to child sessions with their own history and workspace. This includes implementation, reviews and long investigations. Use a parent-bound sub-agent only for a quick read-only check
- If the host cannot start a child session within the agent cap, name the blocker and continue independent work. Do not substitute a parent-bound or standalone worker
- Before a wave, find tasks that touch the same files and state the merge order. No two running agents own the same files, branch, slot or mutable resource without an explicit ownership rule
- One worktree and one branch per sub-agent, from the integration branch, named after its task: `feat/<task>-<slug>`, `fix/<task>-<slug>`, `chore/<task>-<slug>`. One task per branch. Commits follow `git.md` and the repository's conventions
- Every brief is self-contained (the agent does not see this conversation): goal, worktree path, branch, base commit, context paths, allowed modules and files, constraints, what not to touch, verification tier and exact commands, acceptance tests, evidence and report format
- Treat brief commands as code. Reread them when a loop slows. A command copied from an earlier brief is a lead; the repository's documented gate tiers are the truth
- Set each worker's model and effort explicitly. Use the runtime's role defaults: medium for bounded implementation and ordinary review, low for mechanical work. Escalate cross-component implementation to high; choose a different reviewer when independent judgment matters. Do not inherit the coordinator's model by accident. Keep the reader tiers and follow explicit project or user overrides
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
- A UI review request carries the complete state matrix: every required state, theme and width, one artifact per cell, a reason for each missing cell. The reviewer refuses a partial set instead of reviewing it
- When a batch fails on one item and its fix is not ready within an hour, recompose without the item and land the rest
- A feature with several required states: record a verdict and evidence per state at the reviewed revision. Hand off accepted states promptly. The feature is accepted only when every state is. A full-data view does not establish partial-data or no-data behavior

## Gates, checks and CI

- A finished change is handed over and shown at once. Never make a handoff, preview or review wait for checks the merge gate or CI repeat. Pre-handoff checks take minutes and cover only what changed. A longer check runs after handoff and reports only failures. A rule that makes small changes wait long is wrong: fix it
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

- A driver or waiter advances only on an explicit terminal status. An empty, malformed or error reply retries or stops; it never counts as done. After stopping a scripted step, return each worktree it touched to its branch
- When a worker goes idle, and at each wake, check its named job or exit record before reporting "waiting". If finished, consume the result and give the existing owner its next authorized step. If still running, name who will consume it and which event wakes them. A worker handing back a finished gate reports the revision, exit status, log and unresolved failures; a shell ID alone is not a result
- Never wait in a blocking call. Keep a queued job in an async shell, end the turn, act on the completion notification. Dropping the job or polling it with long reads is the defect; polling also hides incoming messages. Requeue a dropped job, record the gap, never duplicate its work
- Message an agent only when it changes what the agent does. Tell agents not to acknowledge, and not to reply when nothing is pending

## Headless CLI workers (Claude Code, Codex, OpenCode, local Copilot)

- When I allow another runtime's CLI, run it directly with `agent-worker`. No Copilot host child is required. Each running CLI worker counts against its runtime cap
- Drive it with `~/.config/claude/bin/agent-worker` (`--help` lists the commands): `init NAME --backend claude|codex|opencode|copilot --cwd DIR --model M --effort E [--add-dir DIR] [--allow-paid]`, then `send NAME @kickoff.md`. State for new turns lives in `~/.local/share/ai-sessions/.workers/NAME`. `AGENT_WORKER_HOME` can still select legacy state for inspection or stop
- Each `send` runs one turn that ends on its own. The next `send` resumes the same session with its context: `claude -p --resume ID`, `codex exec resume ID` or `opencode run --session ID`
- Use only the OpenCode models I allow; `work.md` lists them. `init` and `send` refuse an unapproved model id. `--allow-paid` records the exception in the worker config; a paid id added later still stops the turn
- On a Mac with `copilot-qwen4` installed, initialize a local Qwen4 High worker with `agent-worker init NAME --backend copilot --cwd DIR`. It shares the Copilot cap with native workers and uses the launcher's command sandbox. Subsequent turns resume the same Copilot session
- OpenCode runs on the background service, so its sessions appear in my session UI. I can watch a turn there, but the worker still cannot message you
- A headless turn cannot answer permission prompts. Give it only work you would run yourself, in its own worktree and build directory
- It cannot message you. One turn is one item. The kickoff fixes the handoff format of the turn's final message; read it with `last`. Its session-start hook still runs: name its topic and binding path in the kickoff. Codex gets no binding path from a hook, so name `.by-session/<session id>` for it
- Start each turn with `agent-worker run NAME @prompt.md` in an async shell, never a bare `send`: its exit is the completion event. End the turn and act on that event. `send` refuses while the previous result is unread. At every wake, run `agent-worker unread` and check `status`: a turn can end or die without a final message
- Record name, backend, model, effort, session ID and task in the plan, as for any agent. Same review rules: its output is a lead

## Me

- Ask me only while I am available. Availability starts when I say so ("I'm here") and ends when I leave or the stated window closes. One message is not availability. While I am absent, queue each question with context, options and default in the plan and continue safe work. When I return, ask the queued questions, shortest first
- A list headed as waiting on me holds only questions I can answer now, each with options, your recommendation and the default. Name not-yet-ready decisions separately
- Report progress at my availability windows, not continuously: total first, then changes, then blockers and questions

## Progress report

- One report per project in the plan area: a work-item table, a weight per item, a readiness percentage, the weighted total, a timestamped history entry per review. Keep it, the question queue, the task queue and review state in the plan, never as trackers or status files in the product repository
- Define the measurement before work starts and keep it. If it must change, show old and new values side by side and why
- Answer a progress question with the current number in the first sentence, then items open, items landed in the last 24 hours, and the ETA at that rate corrected by the measured actual-to-estimated effort ratio. A percentage alone is not a report
- A feature with several required states is done only when every state is accepted. When a task's true size changes, re-weight it and record why
- Removing work from the open count (closing, zeroing, archiving, merging, splitting, lowering an estimate, stopping or reassigning an owner) cites evidence: the landed commit for code, the accepted result for other work, my dated decision for dropped scope. A split's unfinished part stays open under its own ID. Stopping or reassigning an owner completes nothing: record what happens to each open item and unlanded commit. Requested work enters the denominator when I ask for it, with an estimate marked as such, even before its design is approved. Report a lowered estimate and its reason apart from completed work

## Hourly review, while work runs

Start with the wake check in `CLAUDE.md`, not a list of idle workers. Read current job IDs and owners from the plan, not an old timer prompt. Track delivery separately from repeated user decisions and user prompts to start authorized work. For a delayed item distinguish ready-to-start, queue, execution, terminal-to-consumed and reviewed-to-landed time. Do not treat a free slot as a reason to create a task

1. Progress: update the report with what changed. Look for swapping, CPU or disk saturation, slot starvation, review backlog, merge churn, too many agents. When speed can improve without losing quality, change agent count, task split, slot count or review path, and say what and why
2. Agents: status, last activity, worktree, branch, task, running command, slot, compactions since last review (over about six a day means outputs too large or the task needs a split). Nudge an idle agent that should run; reassign if it stays idle. Stop a command past its expected bound if stuck, looping or useless. Clean up an obsolete or stale agent's worktree, branch and owned processes, and record the outcome. Never leave an idle agent holding a branch or slot. Never kill a process or remove a workspace you do not own. If the host cannot delete a session, say so and leave it idle
3. Background tasks: list your own shells and tasks with the host's tool (e.g. `list_bash`), and have each agent do the same. Stop each finished, exited, zombie or no longer needed entry. Record how many
4. Output against time: when did each agent last hand over something concrete (a SHA ready to land, a landed commit, an accepted design or measurement)? About two hours with nothing: ask what is done, what is left, what blocks it and when it finishes. Have it hand over the first landable part, or reassign. Record the gap and outcome
5. Nothing dropped: compare my requests, decisions, accepted findings and promised follow-ups since the last review (from plan, handoffs, review reports, agent messages; read their full text, not the tail) with the task queue and assignments. Each item is done with evidence, owned by a named agent, or queued with its next step. Give every orphan an owner now and record it. Every few hours or after compaction, run a full audit with a reader agent over all plans, handoffs and design tables
6. Checks: for each check the work depends on (CI, browser suites, unit tests, builds, gates), record wall time and dominant step and ask whether it is reasonable. For a gate holding a shared slot, record per-step time. Schedule cuts that keep coverage (sharding, caching, building once, removing waits, fixing slow tests) and measure before and after. Report queue wait and hold time per agent, the longest hold, and the first-attempt pass rate of integration gates. Faster handoffs that lower that rate move cost into the gate. Keep a process log in the plan: tier used, step times, the bottleneck found
7. Consistency: task state, resolved questions and handoff timestamp agree between ledger and plan. A stale question queue or a handoff older than the last review is a defect

## Pauses, interruptions and handoffs

- When I ask to pause all agents, stagger the requests so they stop at about the same time. Estimate each agent's time to a safe stop. Pause the longest first, and each other agent when its estimate remains before the common target. A safe stop finishes or cleanly stops the step, releases locks and leases, stops owned processes and saves the resume point. Tell me when all have confirmed
- After a restart, outage or pause, reconcile each owned agent's task, dependencies, authorization and resources. Resume still-valid work within capacity in the same wake. Record the gap
- At compaction or handoff run the Decisions comparison in `agent-controls.md` against the pre-change plan. Reconcile open request and finding IDs with owners and next triggers, or cite closure, successor or authorized deferral. On resume, recover unanswered parts before starting work. Without a compaction callback, reconcile at the next wake
- Before ending a work period or handing over, update the plan and report: task states, branches and worktrees, running jobs and slots, open questions, next task order. Clean up owned worktrees, branches, processes and leases no longer needed
