# Copilot runtime mapping

Apply the three symlinked modules in `~/.copilot/instructions/`: the shared entry point, `work.md` and `ste.md`. Copilot does not expand their imports. Read topics from `~/.config/claude/reference/` per the entry point's table. Never link the topics or `conventions.md` as global modules. Keep machine-specific policy out of tracked files
For a role defined in `work.md`, read its named local guides when the user invokes it. Role guides are not global modules

## Hooks and recovery

- `~/.copilot/hooks/claude-parity.json` registers `claude-parity.py`, which calls the shared hooks. Use the printed `copilot-<sessionId>` binding. The adapter prunes no shared plans, topics or bindings
- Only native `sessionStart` sets the injection baseline, and Copilot does not emit it after compaction. The pre-compaction hook saves the tail and arms the plan gate: read the bound plan on the next main-agent tool call. A recovery header marks nothing read and invalidates no valid state
- Read sources with `view` and an inclusive `view_range`; `-1` means through EOF. Only exact, successful, gap-free coverage of one version counts. After four mutation denials or one hour the gate reports UNGUARDED, not read. Details: `~/.config/claude/reference/agent-controls.md`
- `TASK INSTRUCTIONS UNREAD` is a separate gate. Read the named topic with `view`, then retry. Its read state resets on compaction

## Tools and coordinating sessions

- For implementation, design and code review, use the matching custom agent and its model and effort. For built-in roles doing the same work, use the same defaults: implementation MAI Code 2 medium, design Opus 5.5 low, ordinary review GPT-6.2 Sol medium, complex review Gemini 4 Neon medium. Follow user and project overrides. Keep the existing reader models and use GPT-6.1 Sol low for other built-in roles
- Reserve `hard-problem-solver` for complex planning, novel solutions, or debugging that has already stalled. When using a built-in role for that work, use GPT-6.2 Astra high or Opus 5.5 high
- Readers have read and search tools only. Read their escalated ranges with `view` before editing, move destinations in an `apply_patch` included
- Use `~/.copilot/bin/agent-lock` instead of Claude's. Same locks, plus Copilot process ownership
- Send every message to a coordinated session with `delivery_mode: "immediate"`. A queued message waits until the target goes idle, and a busy autopilot worker can stay busy for hours: on 26 Nov 2026 queued orders sat unread for 3-6 hours while later immediate ones arrived
- Autopilot declines `ask_user`. User present: ask in the conversation. Absent: queue the question, context and default in the plan, continue independent work
- Session automations stop with the runtime. On resume, compare the last recorded wake with now, record the gap, reconcile owned work. Prefer long context for long-running coordination when the model and budget allow
