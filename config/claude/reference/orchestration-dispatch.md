# Orchestration dispatch

## Planning and dispatch

- Before dispatching, read the project's plan, agent rules and architecture. Record priorities, dependencies and acceptance tests in the plan. Start only tasks whose dependencies are met
- For each implementation round, give the check tier, UTC start, project expectation if known and next progress check. Set the [round clock](agent-controls-internals.md#round-admission) where installed. Verify a completion event and a progress check. Supervise work until its wake is proven. Steering needs no new header. Confirm delivery separately from completion
- Delegate to child sessions with their own history and workspace. This includes implementation, reviews and long investigations. Use a parent-bound sub-agent only for a quick read-only check
- If the host cannot start a child session within the agent cap, name the blocker and continue independent work. Do not substitute a parent-bound or standalone worker
- Before a wave, find tasks that touch the same files and state the merge order. No two running agents own the same files, branch, slot or mutable resource without an explicit ownership rule
- One worktree and one branch per sub-agent, from the integration branch, named after its task: `feat/<task>-<slug>`, `fix/<task>-<slug>`, `chore/<task>-<slug>`. One task per branch. Commits follow `git.md` and the repository's conventions
- Every brief is self-contained. For source work include goal, worktree and base, context, edit scope, exclusions, verification tier, acceptance checks and evidence format. Give the worker a durable full-report path. Its reply leads with verdict, evidence paths and gaps, sized to content, no fixed line cap, filler or recap. Use only the information allowed by the role for a blind review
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
