# Orchestration delivery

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

- Create coordinated children with `notify_on_idle: "always"` per [worker admission](../skills/delegation/SKILL.md#worker-admission). Require a substantive `send_session_message` to the coordinator before every turn ends, even on follow-up. Use the full coordinator ID and supplied `assignment_id` verbatim. For a persistent Project, use `purpose: "handoff"` for a reviewable result, not `progress`. Use `needs_input` or `error` for actionable blockers
- Save the receipt first. Immediately before reporting, the child reads `get_sessions_status`. Check its own `id` and `coordinating_creator_session_id` against the intended route. If scoped out, use `get_session` with the child's full ID from that child. Report within 60 seconds of lookup start. Both creator fields must name the coordinator. On explicit pre-launch denial, record the refusal beside the receipt. Retry only after proof refresh and confirmed non-delivery. Never bypass a cap or pending delivery
- Read `get_sessions_status` before admission and at reconciliation. Inspect the exact child with `get_session` as needed. Idle, notification and accepted send prove neither receipt nor success. Check the matching message and durable evidence even without a notice. Keep uncertain delivery pending under the admission rules. Without a proven wake, use the attached wait or verified fallback above

## Headless CLI workers (Claude Code, Codex, OpenCode, local Copilot)

- Scope: a coordinator in another harness (Claude Code, Codex, Copilot) drives a CLI worker through `agent-worker`. Inside OpenCode itself, delegate with native subagents or child sessions instead; do not wrap your own runtime in `agent-worker`. Cross-harness driving stays `agent-worker`
- When I allow another runtime's CLI, run it directly with `agent-worker` (from another harness; see scope above). No Copilot host child is required. Each running CLI worker counts against its runtime cap
- Drive it with `~/.config/claude/bin/agent-worker` (`--help` lists the commands): `init NAME --backend claude|codex|opencode|copilot --cwd DIR --model M --effort E [--add-dir DIR] [--allow-paid]`. State for new turns lives in `~/.local/share/ai-sessions/.workers/NAME`. `AGENT_WORKER_HOME` can still select legacy state for inspection or stop
- Each `send` runs one turn that ends on its own. The next `send` resumes the same session with its context: `claude -p --resume ID`, `codex exec resume ID` or `opencode run --session ID`
- Use only the OpenCode models I allow; `work.md` lists them. `init` and `send` refuse an unapproved model id. `--allow-paid` records the exception in the worker config; a paid id added later still stops the turn
- On a Mac with `copilot-qwen4` installed, register a [local Qwen4 worker](../skills/delegation/SKILL.md#local-qwen4) with `agent-worker init NAME --backend copilot --cwd DIR`. Registration does not run inference. Each turn requires admission, shares the Copilot cap and takes the `local-inference-gpu` lock. Use the launcher's command sandbox. Subsequent turns resume the same Copilot session
- OpenCode runs on the background service, so its sessions appear in my session UI. I can watch a turn there, but the worker still cannot message you
- A headless turn cannot answer permission prompts. Give it only work you would run yourself, in its own worktree and build directory
- It cannot message you. One turn is one item. The kickoff fixes the handoff format of the turn's final message; read it with `last`. Its session-start hook still runs: name its topic and binding path in the kickoff. Codex gets no binding path from a hook, so name `.by-session/<session id>` for it
- For kickoff and follow-ups, attach `agent-worker run NAME @prompt.md --keep-unread` to the coordinator. Bare `send` detaches without a wake. Keep the wrapper attached while doing independent work. On Copilot, retain the exact shell ID and consume `read_bash` in the same turn unless a later wake is proven. Respect [wait limits](./agent-controls-internals.md#blocking-waits-and-unchecked-pushes)
- At each wake and before dispatch or waiting, check `agent-worker unread` and `status NAME` for owned turns. Match session and turn. A wrapper timeout can leave the worker running. Attach `wait NAME --timeout S` to existing work only for direct consumption: unlike `run --keep-unread`, it acknowledges terminal output. Never resend to recover a wait
- Read `last NAME` yourself on completion. It marks even a missing final message read. Check errors and the agreed receipt, not just the exit code or unread list. Record gaps before reuse. Never use `--force` to skip consumption
- Record name, backend, model, effort, session ID and task in the plan, as for any agent. Same review rules: its output is a lead
