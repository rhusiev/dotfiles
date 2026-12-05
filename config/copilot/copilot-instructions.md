# Copilot runtime mapping

Apply the three symlinked modules in `~/.copilot/instructions/`: the shared entry point, `work.md` and `ste.md`. Copilot does not expand their imports. Read topics from `~/.config/claude/reference/` per the entry point's table. Never link the topics or `conventions.md` as global modules. Keep machine-specific policy out of tracked files
For a role defined in `work.md`, read its named local guides when the user invokes it. Role guides are not global modules

## Hooks and recovery

- `~/.copilot/hooks/claude-parity.json` registers `claude-parity.py`, which calls the shared hooks. Use the printed `copilot-<sessionId>` binding. The adapter prunes no shared plans, topics or bindings
- Only native `sessionStart` sets the injection baseline. Copilot does not emit `sessionStart` or `postCompact` after compaction. Its `preCompact` hook saves an 8 KiB conversation-only checkpoint and a pending marker; the first post-compaction tool hook injects recovery, or `agentStop` forces a recovery turn when there is no tool call. A recovery header marks nothing read and invalidates no valid state
- Read sources with `view` and an inclusive `view_range`; `-1` means through EOF. Only exact, successful, gap-free coverage of one version counts. After four mutation denials or one hour the gate reports UNGUARDED, not read. Details: `~/.config/claude/reference/agent-controls.md`
- `TASK INSTRUCTIONS UNREAD` is a separate gate. Read the named topic with `view`, then retry. Its read state resets on compaction

## Tools and coordinating sessions

- Set `model` and `reasoning_effort` for the assigned work unless user or project instructions override. Use the same defaults for built-in and custom agents. Readers: `bulk-reader` GPT-6.1 Terra High, `careful-reader` MAI Code 2 Medium, `deep-reader` GPT-6.2 Astra Medium
- Use MAI Code 2 Medium for bounded implementation and ordinary review. For a second model to review MAI's work, use Sonnet 5.5 Medium. Use GPT-6.2 Sol High for cross-component implementation or recovery changes; GPT-6.2 Astra Medium for complex reviews, releases and compatibility. Use GPT-6.2 Astra High for unresolved hard problems. Reserve MAI Code 2 Low for mechanical work
- Keep Opus 5.5 Low for design. Use Sonnet 5.5 High for first-time-user walkthroughs and new coordinators. Astra Medium is the coordinator alternative. Do not switch a running session just to match these defaults
- Readers have read and search tools only. Read their escalated ranges with `view` before editing, move destinations in an `apply_patch` included
- Use `~/.copilot/bin/agent-lock` instead of Claude's. Same locks, plus Copilot process ownership
- Send every message to a coordinated session with `delivery_mode: "immediate"`. A queued message waits until the target goes idle, and a busy autopilot worker can stay busy for hours: on 26 Nov 2026 queued orders sat unread for 3-6 hours while later immediate ones arrived
- Autopilot declines `ask_user`. User present: ask in the conversation. Absent: queue the question, context and default in the plan, continue independent work
- Session automations stop with the runtime. On resume, compare the last recorded wake with now, record the gap, reconcile owned work. Prefer long context for long-running coordination when the model and budget allow
