# Agent controls reference

Claude, Codex and Copilot use these hooks. OpenCode uses its own local port. The shared policy defines outcomes, approvals and resource ownership. The hooks detect changed global instructions at supported tool boundaries. The optional evidence helper checks declared execution identities. Neither grants approval or replaces project launchers

## Action boundaries

The rules are `action_boundary_rules` in `CLAUDE.md`. Hooks check instruction reads, not approval scope. Examples:

- Approval to implement a CI job does not authorize opening an MR/PR. Implement locally, keep publication pending
- Permission to review or merge video changes does not cover an unrelated repository
- An unchanged, approved, scoped post needs no reapproval while its operation, target, limits and approval stay valid
- Before publishing, inspect the target and full diff. Separate prerequisites, stacked commits and unrelated history. Check selected tests and simulated versus real hardware. Disclose scope and coverage first
- A conditional budget allowance does not cancel optimization or raise other caps. Ask before broadcasting broader scope. Retract a corrected rule with every affected recipient
- A shared signature change needs its callers and build modes from repository and CI config. Run the cheapest affected non-default checks. Name unexercised modes
- An installed wrapper is not a deployed guard. Trace active callers, trigger the prevented failure, check bypasses and existing locks
- A delay or speedup claim needs the configured bound, observed sample, queue time and execution under comparable conditions. An 18 ms sample does not dismiss a permitted six-second delay. Commit percentages do not measure scheduler speedup

These checks use the existing plan or task state. No approval database, permission tokens, shell parser or automatic test skipping. Ordinary local coding, review and status messages need no protected-action relay

## Instruction freshness

State per runtime lives in `~/.local/share/ai-sessions/.instructions`: JSON with acknowledged SHA256 digests and pending read identities, plus owner-only snapshots of acknowledged source bytes, the injected startup baseline included. These files contain instruction text: never copy them into logs or publish them

Each callback holds a per-runtime/session lock for its whole state transaction (atomic replacement alone does not protect concurrent updates), but not while the tool reads the source. Parallel chunks and different files keep separate pending records and coverage. Only cooperating callbacks use this advisory lock. Never delete a shared lock inode. The separate plan gate uses the same request pairing and result verification. See [Plan recovery](#plan-recovery)

1. A real session-start event sets the injected baseline
2. Before each supported main-agent tool call, the hook compares global sources with it
3. A changed source permits read-only recovery and refuses state-changing tools
4. With an acknowledged snapshot, the refusal names a unified diff with both digests and the current line count
5. A complete verified diff read acknowledges the source only if its digest still matches, and refreshes the snapshot
6. Another edit before acknowledgment regenerates the diff from the same snapshot

Without a matching snapshot, the refusal names the source size and exact unread line ranges. Only complete, gap-free coverage of that version acknowledges the source and creates its snapshot. Copilot refusals recommend `view_range` chunks of at most ~15 KB and give the final line number. A range end past EOF clamps to the last line; the text must still match every requested byte through EOF. Truncated or failed reads never count, diff reads included

Observed sources:

- Claude: `~/.config/claude/CLAUDE.md`, `work.md`, `ste.md`
- Codex: its active `AGENTS.md` plus the two shared modules. Codex does not import modules, so its first supported startup needs explicit reads of `work.md` and `ste.md`. `CODEX_HOME` is honored; fallback order: `CODEX_HOME`, an existing `~/.codex`, `~/.config/codex`
- Copilot: also `~/.copilot/copilot-instructions.md`
- Every runtime: `~/.config/claude/conventions.md` when the working directory is outside a Git repository, or in one whose top level tracks neither `AGENTS.md` nor `CLAUDE.md`. A Git failure counts as no team file. No runtime imports it, so it always needs an explicit complete read. Elsewhere it is not observed and the session-start header says it is skipped

Optional modules may be absent at first. Removing a loaded module or required entry point marks it unread. Mutation then blocks, within the bounded recovery below. Nested agent events with `agent_id` neither read, acknowledge nor arm the parent's gates; this needs host support. Without a startup event, all present sources stay unread. Printing another header never acknowledges a source. Manufactured Copilot compaction recovery is not an injection event: with absent state it marks every present source unread, and existing valid state stays intact

### On-demand topic reads

The shared pre-tool hook checks the current digest only for the topics a recognized main-agent action needs. Topics are never in the startup baseline. `TASK INSTRUCTIONS UNREAD` names missing reads and denies the call; repeating the call does not clear it. Unrelated work and recovery reads stay available. A current, complete read counts even if made before the first refusal. Result shapes are the same as for global instructions. A workspace copy must have the installed reference's filename and bytes

| Observable action | Required topic |
| --- | --- |
| Structured edit or patch of a recognized source file (move destination included) | Code style; also design for known UI suffixes |
| Structured edit under the local `ai-guides` root | Guide maintenance |
| Recognized Git subcommand, e.g. `add`, `merge`, `commit` | Git; `commit` also reviews |
| PR/thread authoring tools or literal `gh`/`glab` review commands | Reviews; PR creation and CLI merge also Git |
| `agent-lock acquire`, `run` or `break` | Locks. `release` and `status` are not gated |
| Creating a child session, running a dynamic workflow, responding to a child plan | Orchestration |

A changed or deleted acknowledged file blocks its next matching action. A startup, resume or compact callback discards topic acknowledgments, partial coverage and unfinished reads, but keeps the global baseline. The bounded global fail-open never releases an unread topic. Missing installed file or usable post-tool result: report the dependency. Never switch tools to dodge a refusal

This is not intent detection or a shell interpreter. It misses design discussions, chat-only reviews, arbitrary scripts and aliases, unlisted languages and direct device access. A nested agent's operation does not use the parent's read state. Some applications run their own tools without callbacks. OpenCode's machine-local plugin is not part of this. On those paths the entry point still binds

Installation check: in a disposable session, edit a disposable Python file before reading code style. The pre-tool event refuses and names `code-style.md`. Read it in full, repeat the edit, compact. The next matching edit requires the file again. A fixture replay does not prove the host emitted those events

### Copied-source recovery

A constrained workspace can forbid reading installed sources. A coordinator with access can place an exact current copy in that workspace, and the agent reads it in the same bounded ranges

- The copy's whole SHA256 must equal a currently changed source's. Before the read, the hook records source path and digest and snapshot path and digest. After it, both whole digests must be unchanged and the bytes must match the requested source range
- Only complete verified coverage acknowledges the actual source. A stale or tampered copy, a matching prefix or a path mention does not
- This is recovery, not an injected baseline or permission to read outside the workspace. No alias allowlist or agent-selected acknowledgment. Host permissions and boundaries stay unchanged

### Supported read results

Requests: bounded `Read` ranges and exact single-file `cat`. Use consecutive ranges for files larger than a transport's result limit; tests cover a 52,600-byte source through results under 20,000 bytes. Copilot's `view_range: [first, last]` maps to offset and limit; `-1` or the final line number reads through EOF

Shell: only `cat path` and `cat -- path`. Operators, substitutions and compound commands are rejected; this is not a shell parser. Other known read tools stay usable for recovery. An unknown tool or shell command counts as state-changing

Delimiter exceptions, all else byte-exact (CR bytes and blank lines included):

- Copilot native `view` omits one terminal LF, EOF included (live captures, 2026-11-16). The adapter tags native view requests; for a paired native range or whole-file request the hook accepts that one omission. Generic reads stay strict
- Copilot native `bash` appends `<shellId: N completed with exit code 0>`. For a paired exact `cat`, the hook strips it and permits one added LF. Nonzero exit, incomplete output or a truncation flag never acknowledges
- Claude Read omits the terminal LF when a range ends before the last line. Claude splits lines on LF, so a file ending in LF has one more line in `numLines` and `totalLines` than LF-terminated lines. The omission is accepted only when `startLine + numLines - 1 < totalLines`
- Claude Bash has no exit code and strips trailing LF bytes from `stdout`. Required: `interrupted: false`, empty `stderr`, `stdout` equal to the source minus trailing LFs. A large output saved to a file returns a non-matching preview and never acknowledges
- Codex desktop Bash sends bare text in `tool_response` for success, failure and truncation alike (live capture, 12 Nov 2026), with no exit status. Acknowledgment needs a paired exact `cat` and every unchanged source byte. Errors, truncated previews and a missing final newline fail the comparison. This proves content delivery, not exit status. Claude and Copilot rules reject this shape. Contract: [OpenAI hook docs](https://learn.chatgpt.com/docs/hooks#posttooluse)

| Runtime | Accepted successful result |
| --- | --- |
| Claude | `tool_response` with the requested Read text, or `file.content` with `startLine`, `numLines`, `totalLines` (LF-split count) |
| Claude Bash | `tool_response` without `exit_code`, `interrupted: false`, empty `stderr`, matching `stdout` except trailing LFs |
| Claude/Codex structured shell | `tool_response` with `exit_code: 0` and complete `stdout` or `output` |
| Codex desktop Bash | `PostToolUse` bare text for an exact single-file `cat`, paired, every byte matching |
| Copilot | Native `toolResult`, `resultType: "success"`, matching `textResultForLlm`, native framing above allowed |
| Copilot captured envelope | Explicit `success: true`, matching `result.content`, paired request arguments |

Rules for all:

- Requests and results pair through the same normalized tool input and any call ID. The source digest stays unchanged across chunks. Each result matches its requested byte range
- Exact raw text and explicit `L<number>:` prefixes are supported. Line numbers and metadata must agree with the range. Missing metadata is never inferred as success. Without line metadata, an explicit success envelope plus exact bytes suffices
- Never acknowledges: a filename in an edit, a fabricated post event, incomplete coverage, normalized CRLF, a failed read, missing bytes beyond the exceptions above, explicit error or truncation flags
- The hook cannot detect host truncation after the post-tool event. Supported framing does not prove enforcement on every host or recovery path: qualify the installed runtime through its real callbacks

## Coverage and failures

### Blocking waits and unchecked pushes

`pre-tool-use.py` refuses main-agent synchronous shell calls with blocking sleeps, long Copilot waits and unchecked pushes

| Pattern or event | Result |
| --- | --- |
| Literal `sleep N` over 30 s, `s`/`m`/`h`/`d` suffixes included | Deny |
| `while`/`until` loop with a literal `sleep` in its `do` body | Deny, any duration |
| Claude Bash `run_in_background: true`, Copilot bash `mode: "async"` | Allowed by this guard |
| Nested event with `agent_id` | Exempt from wait checks |
| `sleep 30`, unrelated commands, `timeout` durations, `wait` builtin | Not a target |
| Copilot `read_bash` `delay` over 60 s | Deny |
| Copilot native bash not `mode: "async"` with `initial_wait` over 300 s | Deny |
| `git push` after `;`, `\|\|` or a newline in the same command, outside quotes | Deny, nested agents included |
| `git push` alone or joined only by `&&` | Not a target |

- Claude Bash is synchronous without `run_in_background: true`. Copilot bash is synchronous when `mode` is absent or `"sync"`. The adapter keeps these arguments and tags native bash with `_copilot_native_bash`
- Instead: run the command as an async/background shell, end the turn, act on the completion notification
- Enforces "start a long job detached, wait on its PID in a background waiter", "prefer completion events to polling", "never wait in a blocking call" and "never chain a push after a check". Child sessions are separate Copilot sessions, so the guard applies to them. Quoted text is blanked before the push check, so a `;` in a commit message does not trigger it
- Pattern check, not a shell parser: literal numeric sleeps at command boundaries and simple loop bodies. Quoted text can match. Aliases, variables, wrappers, scripts and complex syntax can escape. No denial-count or age escape. Other gates and host permissions still apply

### Agent caps

Agents edit `~/.config/agent-caps.json` only with the user's explicit authorization, and record the quote and time in their plan. The ledger, policy, settings, worker state and agent binaries stay protected. Installed hook files are editable under the standing USER authorization recorded below. The gate prevents negligence, not a hostile agent. Set one nonnegative integer per enabled backend (`copilot`, `codex`, `claude`, `opencode`). Zero refuses new managed turns. A lower cap leaves current turns running. Missing or invalid policy, a missing backend key or a missing or invalid ledger refuses admission

- Start Claude and Codex workers with `agent-worker`. The cap hook refuses their native launch and resume tools. Claude permissions also deny those tools. Managed Codex workers disable native delegation on launch and resume. Set `enabled = false` under `[agents]` in user config for interactive Codex sessions that must require managed dispatch. [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- Copilot charges `task`, `write_agent`, session creation with kickoff and `send_session_message`, including reports. Empty session creation does not use a slot. Kickoff must start a coordinated local child without a schedule. Sending needs the full target session ID. Both need a tool call ID
- A consumed handoff and a retained kickoff for the same Desktop runtime count as one. The two exact host receipts and the delivery envelope must agree. Keep both records and count an unconsumed or unidentified message separately. The count can use the runtime header and bounded delivery tail; reclamation still requires the complete transcript
- Reclaim a successful kickoff only after that runtime's first input matches the exact prompt and creator, a successful task completion names that input, and a later status read reports the child idle. Acceptance, a final reply or idle alone is not enough
- A host autopilot reminder can start a different interaction. Accept completion there only when the assistant still names the original input and no intervening input came from another source. Match the completion call in that same interaction
- To reclaim a finished Desktop `send_session_message` reservation, read `get_sessions_status` before the next admission check. The hook matches the parent call and acceptance receipt to the runtime named in the receipt. It requires the same sender and `source_tool_call_id` in the child's host delivery envelope, then a successful `task_complete` for that input. The latest status read must start after completion and report that coordinated child idle. Later child input or turn activity invalidates that read. The check never treats the message body, acceptance or idle alone as completion
- Desktop checks read at most 1 MiB of the parent status log, 64 KiB before and 1 MiB after a pinned send, and 8 MiB for a legacy dispatch or complete child transcript. A kickoff with `workspace_type: folder` is refused before reservation. An old reservation for that request is released only if its exact call completed with the host's matching validation error and no result. Other failed kickoffs and unsuccessful sends stay held. Before user maintenance, confirm the child stopped and no work remains queued. Do not retry an uncertain dispatch
- Copilot releases a synchronous task on explicit success for the same session and call ID. Transcript recovery needs a start and a completion or failure for the same call and agent. It reads complete records after the saved offset, up to 1 MiB from the end of the same file. If the file first appears after admission, it also needs an earlier `tool.execution_start` with that exact call ID and tool name
- Copilot callback call IDs are optional. Nested callbacks can also name a session whose events appear in the parent transcript. If the callback session lacks its own matching transcript, a background turn stays held
- A resumed `write_agent` turn can finish without a `subagent.completed` event. On the next admission check, release its slot only if the pinned transcript links the single dispatch to a consumed input, final reply and host idle notice for that reply. The read covers up to 64 KiB before admission and 1 MiB after it. A receipt, idle notice or stop callback alone cannot release a slot. Ambiguous calls and replaced transcripts stay held. A cap refusal does not discard verified cleanup
- Workers save a pending reservation under the admission lock before spawning. They release it under that lock after a confirmed spawn error or after saving the PID. An interruption with an unknown outcome keeps the slot held. A reused PID can count an unrelated process. A detached child can outlive the registered CLI PID
- The lock wait is capped at 5 seconds. The watchdog denies after 10 seconds or on a failed or missing check result. The host timeout is 30 seconds. Claude Code v2.1.295 and later also block on hook failure. Codex maps wrapper failure to exit 2 if the shell returns. Copilot command errors block, but an outer timeout falls through to normal permissions. A killed Codex shell, skipped callback, disabled hook or unsupported tool can defeat hook enforcement. [Claude hook failures](https://code.claude.com/docs/en/hooks#block-the-action-when-a-hook-fails), [Codex hooks](https://learn.chatgpt.com/docs/hooks#pretooluse), [Copilot hooks](https://docs.github.com/en/copilot/reference/hooks-reference#pretooluse--pretooluse)
- For a Copilot CLI session that must block native dispatch even when the hook returns nothing, start it with `--excluded-tools='task,write_agent,send_session_message,create_session'`. If using `--available-tools`, omit all four there because that flag takes precedence. These controls remove the tools for that CLI session. Copilot Desktop and direct session clients need their own verified tool restrictions. [Copilot CLI tool controls](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/allowing-tools)

`agent-slots status` shows raw reservation IDs, not the deduplicated Copilot admission count. It can show more records than the cap when two records represent one live runtime. `agent-worker list` shows registered workers. No reservation expires by age. The old `reservation_max_age_s` setting has no effect

Run maintenance in the user's terminal. Agent hooks deny direct maintenance commands

- For initial setup, set all configured caps to zero and confirm all prior launches, workers and callbacks have drained. Run `agent-slots init --confirm-drained`, then set the intended caps. For a lost ledger, restore a verified current copy while admissions are paused. Use the same initialization procedure only after confirming all work has drained. Initialization refuses an existing file
- For a stuck reservation, record its exact ID from `agent-slots status`. Set its backend cap to zero and pause dispatch, then confirm the specific turn and any pending launch ended. For an unidentified Copilot call, stop the owner session and confirm its children ended. For an interrupted worker launch, confirm the launcher and any unregistered child exited. Run `agent-slots recover ID --confirm-stopped` and restore the cap. Recovery refuses a registered live worker and releases only the specified ID
- Preserve any ledger needed for inspection and keep the lock inode. Before switching versions, drain prior launches and callbacks and retire manual `slots` claims

#### Copilot Desktop residual limit

If Copilot Desktop times out before it receives a hook decision, normal permissions can admit a task without a reservation

- Accept the gap and keep native Desktop dispatch. The cap can miss turns
- Shorten the hook's work to reduce timeouts. Host fallback still applies
- Require coordinators to use a dispatch path that checks the reservation before starting work. Until verified, keep native Desktop dispatch off limits where the cap must hold

#### Write boundary

- Claude's `Edit` deny rules cover policy, ledger, lock, worker state and Copilot transcripts. The shared hook also checks structured edit and patch targets, recognized literal shell write operands, redirections, and path ancestors and symlink targets. It checks configuration, worker and binary trees. Hook source files are editable but literal callback and backend launches remain refused. Read paths stay available
- USER 4 Dec 13:11 authorized agents to change installed hook files without the hook-specific approval gate. The main agent may edit or install files under `~/.copilot/hooks` and `~/.config/claude/hooks`; plan, instruction, code-style and topic gates still apply. The shared write boundary continues to protect the slot ledger, session state, policy, settings, hook registration, worker state and `~/.config/claude/bin`
- The hooks and workers use the same OS identity as the user. An arbitrary script, shell expansion, unrecognized command or tool without a callback can still write those files if host permissions allow it. Alternate host configuration, hook trust changes, process injection and direct session clients remain outside the boundary. Manually started top-level sessions are outside the count
- A user-only policy and tamper-resistant ledger require host isolation. Give agent tools read-only access to the policy and keep admission writes and transcript evidence outside their writable paths. Use a separate trusted launcher or service for the writes if the host runs agent tools under a restricted identity. These dotfiles supply hook checks and Claude permission rules. They do not configure that isolation
- Before relying on enforcement, use disposable host sessions. Verify direct edit and shell-write denials for policy and state. Force an admission check error and timeout. Start one managed turn at cap 1, check the next request is denied, then verify the terminal evidence and retry. A fixture replay proves only the checked inputs and outputs

### Runtime coverage

- Claude and Codex run `SessionStart` with `source: "compact"` after the context swap and before the next model request. Keep checkpoint capture in `PreCompact`; keep plan and instruction recovery in that post-compaction start
- Claude replaces the conversation with a structured summary, then re-injects the system prompt, project instructions, memory, plan-mode plan, invoked skills, and up to five recently read or edited files. Hook context from before compaction is summarized with the conversation
- Codex replaces active history with a compaction summary, rebuilds initial context and world state, and retains pending client messages. A `SessionStart(source=compact)` hook runs for the immediate continuation, including automatic compaction inside a turn
- Copilot has `preCompact` but emits neither `sessionStart` nor `postCompact` after compaction. Its public contract does not guarantee which generated summary or recent-message tail survives, and `preCompact` output cannot inject context. `preCompact` therefore saves an 8 KiB conversation-only checkpoint and a pending marker. It excludes tool outputs and reasoning. The adapter runs compact recovery in the first model-facing tool callback, or `agentStop` forces one recovery turn when no tool runs
- Compact recovery headers contain only the plan pointer, checkpoint pointer and instruction-freshness delta. Startup headers still list applicable guides and repository conventions
- OpenCode uses the same compact-only header and an 8 KiB conversation-only checkpoint. OpenChamber reads and writes OpenCode config and drives its server. When the global OpenCode config is installed, it runs the same plugin and adds no separate compaction injection path
- Copilot uses native lower-camel-case events through `claude-parity.py`, which normalizes tool names, JSON arguments, inclusive view ranges and results
- Codex support depends on the installed host. The checked-in registration does not prove the host emits these events, and printing success cannot emulate a missing one. Without hooks, apply the shared policy and compare sources explicitly. Pre-tool hooks without complete successful chunk content cannot acknowledge that read path: never disable the gate silently or claim parity; fix the adapter against a captured non-sensitive event schema
- The freshness gate stops denying after four mutation refusals or one hour (from the first refusal) for the same changed-source set, then emits `INSTRUCTION FRESHNESS UNGUARDED` on mutations. This is bounded recovery for an unsupported transport: sources stay unread and policy still requires reading them. Read-only recovery stays available. The plan gate keeps its own limits. Host permissions, security controls and locks stay separate
- Fixture tests cover supported schemas, not every host or live permission flow. No hook observes a tool that bypasses it. A source can change between the check and the action. These hooks are forcing functions, not a sandbox

### Recovery

- `INSTRUCTIONS CHANGED OR UNREAD` names each pending diff or full source. Read it through a supported complete result path. Restore a deleted source rather than acknowledge its absence
- `INSTRUCTION FRESHNESS FAILED` names an adapter or state error. Read-only recovery stays available while it blocks mutation. Preserve the exact session state file before repairing corruption. Never delete another session's state or bypass a host permission denial

### Plan recovery

- At 56,000 bytes or less, only verified, gap-free reads of the current plan version clear the gate. An edit restarts coverage. A path mention or partial read never clears it. Refusals give the plan size and unread line ranges. The existing four-batch and one-hour fail-open limits apply
- Above 56,000 bytes, the header and gate ask for plan compaction first, not another context compaction. The gate refuses whole-plan reads and unrelated tools. It allows line ranges of at most 15,000 plan bytes per call or the exact `head -c 15000` command shown for the prefix. Preview reads do not count as coverage
- Replace only the bound plan. Use `Write` or the atomic shell helper shown in the refusal. The quoted here-document keeps the text literal and out of process arguments. The helper resolves the armed session binding. Neither path accepts an empty or oversized replacement
- Supported reads of instruction sources and their session diffs stay available for separate freshness refusals. Other gates and host permissions still apply
- Preserve live decisions, dependencies and evidence references. Do not load the oversized plan in full. If recovery tools are unavailable, ask the plan owner to compact it from outside the gated session
- Once the plan fits, a fresh full-read gate applies. Read the compacted version from disk before other work. Elapsed time and refusals during oversized recovery do not spend the full-read allowance
- Claude, Codex and Copilot share this gate. OpenCode's separate port still clears on a path mention and does not enforce this limit

## Validation

From the checkout:

```sh
python3 -m unittest discover -s config/claude/hooks -p '*_test.py'
python3 -m unittest discover -s config/claude/bin -p '*_test.py'
python3 -m unittest discover -s config/codex/hooks -p '*_test.py'
python3 -m unittest discover -s config/copilot/hooks -p '*_test.py'
```

Live check in a disposable session: edit one instruction source from outside it. The next mutation refuses, recovery reads work, a complete successful read permits the mutation. Restore the source. Repeat after compaction and with a nested agent. Fixture success is not live-host qualification
