# Copilot runtime mapping

Apply the three symlinked modules in `~/.copilot/instructions/`: the shared entry point, `work.md` and `ste.md`. Copilot does not expand imports. Read core skills from `~/.config/claude/skills/` per the entry point's table, not a second copy, and references at their triggers. Never link topics, references or `conventions.md` as global modules. Keep machine-specific policy out of tracked files

For a role defined in `work.md`, read its named local guides when I invoke it. Role guides are not global modules

## Hooks and recovery

- `~/.copilot/hooks/claude-parity.json` registers `claude-parity.py`, which calls the shared hooks. Use the printed `copilot-<sessionId>` binding. The adapter prunes no shared plans, topics or bindings
- Only native `sessionStart` sets the injection baseline. After compaction Copilot emits neither `sessionStart` nor `postCompact`. `preCompact` saves an 8 KiB conversation-only checkpoint and a pending marker. The first tool hook after compaction injects recovery; with no tool call, `agentStop` forces a recovery turn. A recovery header marks nothing read and invalidates no valid state
- Read sources with `view` and an inclusive `view_range`; `-1` means through EOF. Only exact, successful, gap-free coverage of one version counts. After four refused batches or one hour the gate proceeds unguarded, which is not a read. Details: `~/.config/claude/reference/agent-controls.md`
- `TASK INSTRUCTIONS UNREAD` is a separate gate. Read the named source with `view`, then retry. Its read state resets on compaction

## Tools and coordinating sessions

- Before delegation or role selection, read `~/.config/claude/reference/delegation-runtime.md#copilot` for exact model and effort defaults, reader tools and escalated reads
- Use `~/.copilot/bin/agent-lock`, not Claude's: same locks, plus Copilot process ownership
- Round checks and Sans-I/O gates require separate project opt-ins. See `verification`. Round times are expectations, not cutoffs
- Use `delivery_mode: "immediate"` where supported. Otherwise expect queuing. Never substitute `interrupt: true`: it aborts work and drops queued messages
- Autopilot declines `ask_user`. If I am present, ask in the conversation. Otherwise record the question, context and default in the plan and continue independent work
- Session automations stop with the runtime. On resume, record the gap since the last wake and reconcile owned work. Prefer long context for long coordination when model and budget permit
