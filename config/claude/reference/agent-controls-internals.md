# Agent controls - maintainer reference

Claude, Codex, Copilot and the OpenCode plugin share the Python instruction checker. OpenCode keeps its own plan and escalation hooks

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

`~/.local/share/ai-sessions/.instructions` holds private per-session and per-runtime SHA256 digests, verified ranges and pending read identities. Never publish it. Older installations also stored instruction text there

Each callback holds a per-runtime/session lock for its whole state transaction (atomic replacement alone does not protect concurrent updates), but not while the tool reads the source. Parallel chunks and different files keep separate pending records and coverage. Only cooperating callbacks use this advisory lock. Never delete a shared lock inode. The separate plan gate uses the same request pairing and result verification. See [Plan recovery](#plan-recovery)

1. Startup clears receipts. Neither automatic injection nor old diff receipts count
2. Before each supported main-agent tool call, the hook compares global sources with verified reads
3. A changed source permits read-only recovery and refuses state-changing tools
4. A refusal names outstanding lines. Read every range of the same version. A diff no longer counts

Copilot `view_range` chunks should stay below 15 KB. A range past EOF ends at the last line. Failed or truncated results do not count

Observed sources:

- Claude: `~/.config/claude/CLAUDE.md`, `work.md`, `ste.md`
- Codex: its active `AGENTS.md` plus the two shared modules. Codex does not import modules, so its first supported startup needs explicit reads of `work.md` and `ste.md`. `CODEX_HOME` is honored; fallback order: `CODEX_HOME`, an existing `~/.codex`, `~/.config/codex`
- Copilot: also `~/.copilot/copilot-instructions.md`
- OpenCode: `~/.config/opencode/AGENTS.md` and the two configured modules. Use exact `cat` with completed status, exit zero and full text, or `read`. A `read` result must have the `Read file <path>, lines A-B` header and every `N: ` line exact. A partial read covers only the lines it returned. Clipped lines cannot establish coverage. The plugin maps the tool names `shell`, `read`, `subagent`, `webfetch` and `websearch` and the input key `path`. The two web tools count as read-only, as on Claude
- Every runtime: `~/.config/claude/conventions.md` when the working directory is outside a Git repository, or in one whose top level tracks neither `AGENTS.md` nor `CLAUDE.md`. A Git failure counts as no team file. No runtime imports it, so it always needs an explicit complete read. Elsewhere it is not observed and the session-start header says it is skipped

Optional modules may be absent initially. Removing a loaded module or required entry point blocks mutations. All present sources need reads. The checker cannot see which bytes the host injected

### On-demand topic reads

`task_topics.py` selects skills and specific supplemental pages for each recognized main-agent operation. `instruction_state.py` checks current bytes at that call. `TASK INSTRUCTIONS UNREAD` names every required unread source. Recovery reads and unrelated work remain available. An exact workspace copy must retain `<name>/SKILL.md` or the supplemental page's filename. Discovery, invocation by name, a summary or partial output is not a receipt

| Observable action | Required topic and supplemental page |
| --- | --- |
| Structured source edits, including both paths of moves | Code style and verification, plus Rust for Rust files, and design for web UI suffixes, native sources with a UI-toolkit import (Dart parts by their library file; a legacy `part of a.b;` only by its own imports), Android `res/` UI folders and `xml/` settings screens, and `.arb`/`.strings`/`.stringsdict`/`.xcstrings`/`.storyboard`/`.xib`. Dart, Kotlin, Swift and Java edits also need code style and verification |
| Policy and hook edits, plan and binding edits, plan helper | Agent controls or session |
| Selected test commands, Cargo checks, `agent_check.py` | Verification, plus Rust or agent evidence where applicable |
| Structured edit under the local `ai-guides` root | Guide maintenance |
| Recognized Git subcommand | Git. `commit` also needs reviews and `reviews-publication.md` |
| Explicit Git branch creation, rename or removal, worktree maintenance, config mutations with explicit verbs or flags, local merge, `rename_branch` | Git and `git-edge-cases.md` |
| Review comments, thread replies and literal forge comment, note, review or approval commands | Reviews and `reviews-comments.md` |
| Native or literal `gh`/`glab` PR/MR and issue creation or editing | Reviews and `reviews-publication.md`. PR/MR descriptions also need `reviews-comments.md`. Existing Git requirements still apply |
| Literal forge release creation or editing | Git, reviews and `git-edge-cases.md` |
| `agent-lock acquire`, `run`, `extend`, `alarm` or `break` | Locks and recognized wrapped commands. Keep release and status available |
| Task launch, child messages, workflows and worker commands | Delegation, plus recognized role skills or orchestration |
| Recognized code-review role launch | Also `reviews-judgment.md` |
| Native Copilot `task`, headless worker init or turn launch, `agent-slots recover` | Also `delegation-runtime.md` |
| Headless worker init, run, send, wait or last | Also `orchestration-delivery.md` |
| Coordinated Desktop child launch with kickoff | Also `orchestration-dispatch.md`, `orchestration-delivery.md` and `delegation-runtime.md` |
| Literal `coordinator_wake.py` probe or record | Orchestration, delegation and session, plus `coordinator-wake.md` |
| Any action that requires design | Also `skills/design/stages.md` and `skills/design/critique-rubric.md` |

Receipts cover core `skills/<name>/SKILL.md` files, the mapped pages in `reference/` and the design pages beside their skill. A change to the required page's bytes or a compact callback invalidates its receipt. A missing page blocks the matching operation. Supplemental pages are not startup sources or substitutes for core bytes. Legacy reference symlinks to `SKILL.md` still resolve to the core. Structured edits to shared `reference/` pages require agent controls. Normal global and plan gates still apply

Only mapped actions require supplemental receipts. The checker cannot infer a prose draft in chat or a generic edit, the scope of a private grant, a project exception or an unstated role decision. It does not detect unread or changed `work-*.md` pages from general Git, CI or shell actions. Before relying on such a rule, read its current page. Hold the action if the applicable page is missing, stale or unread. Private work pages are Git-ignored and not recoverable from the tracked config

A startup or resume clears skill receipts and unfinished reads. A compact callback also requires fresh global reads. Neither elapsed time nor repeated denials authorizes an action

The checker cannot see understanding, intent, chat-only work, hidden script effects, aliases, unlisted formats, direct device access or missing callbacks. Nested events marked with `agent_id` and OpenCode auxiliary agents do not use the parent's receipts. A source can change after the check. The checker does not verify permission, lock ownership or a review's quality

Installation check: edit a disposable Python file before reading skills. Expect both code style and verification. Read both, retry and compact. Expect both again. A fixture does not prove a host delivered events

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

### Round admission

`pre-tool-use.py` checks recognized shell launches on hosts that call it, including nested Copilot tools. OpenCode does not call it. Verify live callbacks after installation. This is not a runner, dispatch-header check, coordinator identity check or runtime timeout

- Default silent. Opt in with `.agent-rounds.json` (`{}` suffices) or `start ... --policy PATH` by explicit project instruction. A dispatch pins that opt-in until close. Never infer ownership or inherit across Git roots. Follow unconfigured upstream conventions. [Sans-I/O lint](../bin/sansio-check/README.md) uses a separate `.sansio.toml` and CI gate
- Top-level sessions only. The hook records overrides but cannot authenticate a coordinator. `AGENT_ROUNDS_OFF='reason' pytest` exempts one literal runner command. `round_clock.py off --reason 'upstream checkout'` disables round checks locally for this root. `on` restores project policy. The clock stores reason, time and root, plus a digest for one command. Restore archives the override. No clock reset, claim refund, permission grant or change to other hooks or CI
- From the worktree root: `python3 ~/.config/claude/hooks/round_clock.py start fix ID`. Use `feature` or `qualification` as appropriate. Resume with `status`, not `start`. Use `close ID` on completion or `--after ID` at the next start after reconciliation
- Use `.agent-rounds.json` or `--policy PATH`. Set `expectations_s` to a map of positive project seconds for `fix`, `feature`, `focused`, `review` or `qualification`. A Markdown source uses one `round-expectations: {…}` line. Legacy flat keys, `--limits`, `round-limits:` and existing clocks remain readable. No defaults or expiry
- `status` and `close ID` show wall time, including sleep and waits, against the baseline pinned at assignment. Flag a stated expectation when exceeded. Otherwise use the median of up to seven recent valid closed rounds in the same root, scope and kind. Require three positive samples per metric or say `no baseline yet`. Flag history at 3x or more. These are diagnostics, never cutoffs
- Pin a dated anchor per metric: median of the first three comparable observations. Alert after three prior samples at 50% cumulative growth or more. Override with a positive integer `drift_pct`. Set `0` or `false` to disable only drift alerts. Three successive increases add "growing" but never trigger alone. Compare measured phases with the reference round. No time cutoff
- `start ... --reanchor 'reason'` records why and uses the latest three eligible observations per metric. If the anchor file is missing or corrupt, restore the eligible metrics immediately. Missing metrics wait for enough samples without blocking the round or its successor
- Use `close ID --outcome abandoned` for abandoned work. Qualification history requires `--outcome completed` after independent verification. A label never qualifies a change. Exclude timing gaps, corrupt or future records and rounds under 5 seconds. Exclude unlabeled rounds of 8 hours or more without reported activity
- Report cumulative whole seconds from receipts: `python3 ~/.config/claude/hooks/round_clock.py record ID queue=120 rebuild=105`. Other fields: `edits`, `builds`, `tests`, `review`, `reruns`. Attribute parallel time once. Keep rebuilds separate from builds. `focused` is the longest focused check including setup and queue, not an additive phase. Missing shares stay unattributed
- Count lock waits in `queue`. Optional `record ID --facts PATH` replaces the launcher's cumulative JSON snapshot: `{"round":"ID","cases_ms":{"case":42},"runs":{"attempt-id":{"command":"<sha256>","inputs":"<sha256>"}}}`. Use distinct attempt IDs and hash the full inputs, selection and environment. Report the three longest cases and repeats of identical command/input pairs. Case shares use round wall time and can overlap. No inferred waits, per-case targets or proof of execution
- Each stage announces each anomalous metric once per round, then again when its ratio at least doubles since its last alert. Returning to a stage does not reset it. Status and hourly probes never consume notices. Timing never grants or denies work. Recognized broad launches fail closed on missing dispatch, wrong selection, invalid frozen inputs or repeated claims
- Optional `commands` add broad launches. Example: `[{"prefix":["check","run"],"any":["suite"],"stage":"tests","focus":"check run case"}]`. `any` matches later tokens. Omit it to match the whole prefix. `selector` names a case variable. `selector_format` accepts `single` (default, `CASE`) or `pair` (`TARGET=CASE`). `wrappers` lists project launchers. Dispatch pins these rules
- Independent jobs in one checkout use `--scope NAME` before the subcommand and `AGENT_ROUND_SCOPE=NAME` before the complete shell command. A scope selects a clock, not authority. Round IDs stay unique per root
- Unfiltered tests, matrices, image builds and test provisioning need a clean frozen Git candidate. Select cases instead: `cargo nextest run -p app -E 'test(=CASE)'` or `pytest test_file.py::test_case`. Direct recipe checks reject recognized volatile source before tool installs. Check Compose service recipes separately
- Qualification needs `--candidate FULL_SHA --owner ID --allow 'exact command'`. Repeat `--allow` for distinct commands. Include wrappers and scope. Use the nested agent ID or callback session ID (`copilot-` prefix for Copilot). Provisioning, including first browser installation, requires qualification with `--inputs SHA256`. After reconciliation, `reassign ID --owner NEW_ID` preserves time and claims
- Each stage and exact command spends one claim per candidate or provisioning key. Uncertain launches stay charged. After checking a failed receipt, use `retry PATH` once. JSON fields: `round`, `candidate`, `owner`, `stage` (`tests`, `browser`, `image`, `provision`), `command` (SHA-256), `outcome` (`failed`), `cause`, `correction`
- Private state: `~/.local/state/ai-rounds/<root-sha256>/`. Check dispatch and claims before `repair ID`. Repair takes the greatest elapsed time from the verified dispatch and both valid timing copies. Keep the phase record with the highest recorded time. Mark mirror recovery and preserve prior gaps. If both copies failed, mark lost phases. Never reset claims. Restore lost authority evidence from backup. Plan errors warn and leave recovery available
- Nested workers cannot use recognized clock mutations. Top-level workers share the coordinator's OS identity. Scripts, expansions, unusual syntax and missed callbacks can escape. Verify selection and exceptions in the [project gate](orchestration-gates.md#gates-checks-and-ci)

### Blocking waits and unchecked pushes

`pre-tool-use.py` checks main and nested agents for blocking waits and unchecked pushes. Use completion events, not fixed sleeps

| Pattern or event | Result |
| --- | --- |
| Literal `sleep N` over 30 s, `s`/`m`/`h`/`d` suffixes included | Deny |
| `while`/`until` loop with a literal `sleep` in its `do` body | Deny, any duration |
| Claude Bash `run_in_background: true`, Copilot bash `mode: "async"` | Allowed by this guard |
| Nested event with `agent_id` | Same wait and push checks, no parent plan gate |
| `sleep 30`, unrelated commands, `timeout` durations, `wait` builtin | Not a target |
| Copilot `read_bash` `delay` over 60 s | Deny |
| Copilot native bash not `mode: "async"` with `initial_wait` over 300 s | Deny |
| `git push` after `;`, `\|\|` or a newline in the same command, outside quotes | Deny, nested agents included |
| `git push` alone or joined only by `&&` | Not a target |

- Claude Bash is synchronous without `run_in_background: true`. Copilot bash is synchronous when `mode` is absent or `"sync"`. The adapter keeps these arguments and tags native bash with `_copilot_native_bash`
- For attached waits and background jobs, follow [Waiting and messages](orchestration-delivery.md#waiting-and-messages) within the limits above. The guard does not verify that completion wakes the coordinator
- The guard limits long blocking waits and chained pushes. Child sessions are separate Copilot sessions, so the guard applies to them. Quoted text is blanked before the push check, so a `;` in a commit message does not trigger it
- Pattern check, not a shell parser: literal numeric sleeps at command boundaries and simple loop bodies. Quoted text can match. Aliases, variables, wrappers, scripts and complex syntax can escape. No denial-count or age escape. Other gates and host permissions still apply

### Agent caps

Agents edit `~/.config/agent-caps.json` only with the user's explicit authorization, and record the quote and time in their plan. The ledger, policy, settings, worker state and agent binaries stay protected. Installed hook files are editable under the standing USER authorization recorded below. The gate prevents negligence, not a hostile agent. Set one nonnegative integer per enabled backend (`copilot`, `codex`, `claude`, `opencode`). Zero refuses new managed turns. A lower cap leaves current turns running. Missing or invalid policy, a missing backend key or a missing or invalid ledger refuses admission

- Start Claude and Codex workers with `agent-worker`. The cap hook refuses their native launch and resume tools. Claude permissions also deny those tools. Managed Codex workers disable native delegation on launch and resume. Set `enabled = false` under `[agents]` in user config for interactive Codex sessions that must require managed dispatch. [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- Copilot reserves a worker for a new `task` or session kickoff. Empty session creation does not use a slot. Kickoff must start a coordinated local child without a schedule. Sending needs a full target session ID. Use one identified recipient per native `write_agent` call
- Count each serial worker once across its launch and follow-ups, including pending sends to the same known destination. An unidentified launch costs one slot until resolved. A send to the child's own coordinator costs no new worker only when a host kickoff or status proves the relationship. Its delivery still needs confirmation. Purpose and message text never establish ownership. An unconfirmed send prevents another send to that recipient. Zero capacity still pauses new dispatch
- A kickoff must match the runtime's first input, exact prompt and creator. A send must match the sender and `source_tool_call_id` in the host delivery envelope. Acceptance, a final reply or idle alone is not enough
- A host autopilot reminder can start a different interaction. Accept completion there only when the assistant still names the original input and no intervening input came from another source. Match the completion call in that same interaction
- Read `get_sessions_status` before the next admission check. After a successful `task_complete` or a tool-free final answer with its matching host turn end, require fresh idle or owner archival evidence. For an ended final reply, a different non-autopilot input and its actual turn start also prove the old dispatch ended. They do not release the new turn's reservation
- Desktop checks correlate the parent's accepted call with delivery and completion in the named child. See `agent_admission.py` for read bounds. A kickoff with `workspace_type: folder` is refused before reservation. A matching host validation error with no result can close its old reservation. Other ambiguous outcomes stay held. Never retry an uncertain dispatch
- Copilot releases a synchronous task on explicit success for the same session and call ID. Transcript recovery needs a start and a completion or failure for the same call and agent. If the file first appears after admission, it also needs an earlier `tool.execution_start` with that exact call ID and tool name
- Claude frees a native slot when `SubagentStop` names the call through the subagent `.meta.json`, or when the next admission finds proof in the parent transcript. Proof is a `completed` or error tool result, or a harness task notification with a terminal status. An `async_launched` result is not proof. Codex `SubagentStop` names no call, so it frees the oldest reservation of the parent
- Copilot callback call IDs are optional. Nested callbacks can also name a session whose events appear in the parent transcript. If the callback session lacks its own matching transcript, a background turn stays held
- A confirmed `write_agent` input opens that worker's queue, not its slot. Match exact call ID, recipient, successful acceptance, sender, content and sole causal dependency. Steering follows the receiving interaction and task. Without an explicit terminal event, require the linked final answer and idle notice. A receipt, idle notice or stop callback alone cannot release a slot
- Native scans start up to 64 KiB before admission. Each pass advances through complete records, up to 64 MiB per direction within a shared 2-second deadline. The next admission resumes incomplete scans. Ambiguous, oversized or replaced evidence stays held. A cap refusal preserves verified cleanup
- Workers save a pending reservation under the admission lock before spawning. They release it under that lock after a confirmed spawn error or after saving the PID. An interruption with an unknown outcome keeps the slot held. A reused PID can count an unrelated process. A detached child can outlive the registered CLI PID
- The lock wait is capped at 5 seconds. The watchdog denies after 10 seconds or on a failed or missing check result. The host timeout is 30 seconds. Claude Code v2.1.295 and later also block on hook failure. Codex maps wrapper failure to exit 2 if the shell returns. Copilot adapter errors block except for Read, Glob, Grep and `task_complete`. An outer timeout falls through to normal permissions. A killed Codex shell, skipped callback, disabled hook or unsupported tool can defeat hook enforcement. [Claude hook failures](https://code.claude.com/docs/en/hooks#block-the-action-when-a-hook-fails), [Codex hooks](https://learn.chatgpt.com/docs/hooks#pretooluse), [Copilot hooks](https://docs.github.com/en/copilot/reference/hooks-reference#pretooluse--pretooluse)
- For a Copilot CLI session that must block native dispatch even when the hook returns nothing, start it with `--excluded-tools='task,write_agent,send_session_message,create_session'`. If using `--available-tools`, omit all four there because that flag takes precedence. These controls remove the tools for that CLI session. Copilot Desktop and direct session clients need their own verified tool restrictions. [Copilot CLI tool controls](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/allowing-tools)

`agent-slots status` uses the installed Copilot adapter's worker count and lists raw dispatch IDs separately. Without the adapter it labels the count as reservations. Status does not modify the ledger. `agent-worker list` shows registered workers. No reservation expires by age

Run broad maintenance in the user's terminal. Agent hooks permit `agent-slots status` and one narrow repair: `agent-slots recover ID --confirm-stopped`. The coordinator runs that repair after proving the exact turn and any pending launch stopped. The hook still denies `init`, `release`, cap changes and raw ledger edits

- For initial setup, set all configured caps to zero and confirm all prior launches, workers and callbacks have drained. Run `agent-slots init --confirm-drained`, then set the intended caps. For a lost ledger, restore a verified current copy while admissions are paused. Use the same initialization procedure only after confirming all work has drained. Initialization refuses an existing file
- For a stuck reservation, record its exact ID from `agent-slots status`. Pause dispatch, then confirm the specific turn and any pending launch ended. For an interrupted worker launch, confirm the launcher and any unregistered child exited. For identified turns, the coordinator runs `agent-slots recover ID --confirm-stopped` and verifies the count. Recovery takes the ledger lock, refuses a registered live worker and preserves the configured caps and all other reservations
- A generated reservation ID cannot identify a missing Copilot call. Only the user may recover it, with the Copilot cap at zero, after stopping the owner session and confirming its children ended
- Preserve any ledger needed for inspection and keep the lock inode. Before switching versions, drain prior launches and callbacks and retire manual `slots` claims

#### Copilot Desktop residual limit

If Copilot Desktop times out before it receives a hook decision, normal permissions can admit a task without a reservation

- Accept the gap and keep native Desktop dispatch. The cap can miss turns
- Shorten the hook's work to reduce timeouts. Host fallback still applies
- Require coordinators to use a dispatch path that checks the reservation before starting work. Until verified, keep native Desktop dispatch off limits where the cap must hold

#### Write boundary

- Claude's `Edit` deny rules cover policy, ledger, lock, worker state and Copilot transcripts. The shared hook also checks structured edit and patch targets, recognized literal shell write operands, redirections, and path ancestors and symlink targets. It checks configuration, worker and binary trees. Hook source files are editable but literal callback and backend launches remain refused. Read paths stay available
- USER 4 Dec 13:11 authorized agents to change installed hook files without the hook-specific approval gate. The main agent may edit or install files under `~/.copilot/hooks` and `~/.config/claude/hooks`; plan, instruction, code-style and topic gates still apply. USER 14 Dec 2026 authorized the main agent to fix `agent-worker` and its regression tests. The shared write boundary permits only `~/.config/claude/bin/agent-worker` and `~/.config/claude/bin/agent_worker_test.py`; it continues to protect the slot ledger, session state, policy, settings, hook registration, worker state and every other `~/.config/claude/bin` file
- The hooks and workers use the same OS identity as the user. An arbitrary script, shell expansion, unrecognized command or tool without a callback can still write those files if host permissions allow it. Alternate host configuration, hook trust changes, process injection and direct session clients remain outside the boundary. Manually started top-level sessions are outside the count
- A user-only policy and tamper-resistant ledger require host isolation. Give agent tools read-only access to the policy and keep admission writes and transcript evidence outside their writable paths. Use a separate trusted launcher or service for the writes if the host runs agent tools under a restricted identity. These dotfiles supply hook checks and Claude permission rules. They do not configure that isolation
- Before relying on enforcement, use disposable host sessions. Verify direct edit and shell-write denials for policy and state. Force an admission check error and timeout. Start one managed turn at cap 1, check the next request is denied, then verify the terminal evidence and retry. A fixture replay proves only the checked inputs and outputs

### Runtime coverage

- Claude and Codex run `SessionStart` with `source: "compact"` after the context swap and before the next model request. Keep checkpoint capture in `PreCompact`; keep plan and instruction recovery in that post-compaction start
- Claude replaces the conversation with a structured summary, then re-injects the system prompt, project instructions, memory, plan-mode plan, invoked skills, and up to five recently read or edited files. Hook context from before compaction is summarized with the conversation
- Codex replaces active history with a compaction summary, rebuilds initial context and world state, and retains pending client messages. A `SessionStart(source=compact)` hook runs for the immediate continuation, including automatic compaction inside a turn
- Copilot has `preCompact` but emits neither `sessionStart` nor `postCompact` after compaction. Its public contract does not guarantee which generated summary or recent-message tail survives, and `preCompact` output cannot inject context. `preCompact` therefore saves an 8 KiB conversation-only checkpoint and a pending marker. It excludes tool outputs and reasoning. The adapter runs compact recovery in the first model-facing tool callback, or `agentStop` forces one recovery turn when no tool runs
- Compact recovery names the plan, checkpoint and sources to reread. Startup headers also list applicable guides and repository conventions
- OpenCode uses the same compact-only header and an 8 KiB conversation-only checkpoint. OpenChamber reads and writes OpenCode config and drives its server. When the global OpenCode config is installed, it runs the same plugin and adds no separate compaction injection path
- Copilot uses native lower-camel-case events through `claude-parity.py`, which normalizes tool names, JSON arguments, inclusive view ranges and results
- Codex support depends on the installed host. The checked-in registration does not prove the host emits these events, and printing success cannot emulate a missing one. Without hooks, apply the shared policy and compare sources explicitly. Pre-tool hooks without complete successful chunk content cannot acknowledge that read path: never disable the gate silently or claim parity; fix the adapter against a captured non-sensitive event schema
- Copilot waits for a matching successful attempt in the same transcript before invalidating reads. Missing lifecycle records or log replacement prevent confirmation. OpenCode uses the next context callback after its compaction notification, even without a bound plan
- Fixture tests cover supported schemas, not every host or live permission flow. No hook observes a tool that bypasses it. A source can change between the check and the action. These hooks are forcing functions, not a sandbox

### Recovery

- `INSTRUCTIONS CHANGED OR UNREAD` names each pending source. Restore a deleted source rather than acknowledge its absence
- `INSTRUCTION FRESHNESS FAILED` names an adapter or state error. Read-only recovery stays available while it blocks mutation. Preserve the exact session state file before repairing corruption. Never delete another session's state or bypass a host permission denial

### Plan recovery

- At 30,000 bytes or less, only verified, gap-free reads of the current plan version clear the gate. An edit restarts coverage. A path mention or partial read never clears it. Refusals give the plan size and unread line ranges. The existing four-batch and one-hour fail-open limits apply
- Above 30,000 bytes, the header and gate ask for plan compaction first, not another context compaction. The gate refuses whole-plan reads and unrelated tools. It allows line ranges of at most 15,000 plan bytes per call or the exact `head -c 15000` command shown for the prefix. Preview reads do not count as coverage
- Replace only the bound plan. Use `Write` or the atomic shell helper shown in the refusal. The quoted here-document keeps the text literal and out of process arguments. The helper resolves the armed session binding. Neither path accepts an empty or oversized replacement
- Supported reads of global sources and the session skill stay available during oversized plan recovery. Other checks and host permissions still apply
- Preserve live decisions, dependencies and evidence references. Do not load the oversized plan in full. If recovery tools are unavailable, ask the plan owner to compact it from outside the gated session
- Once the plan fits, a fresh full-read gate applies. Read the compacted version from disk before other work. Elapsed time and refusals during oversized recovery do not spend the full-read allowance
- Claude, Codex and Copilot share this gate. OpenCode's separate port still clears on a path mention and does not enforce this limit

## agent-lock internals

Read before changing or debugging `agent-lock`. Caller rules are in [locks](../skills/locks/SKILL.md)

- Queue pruning uses uncached process identities and states, so a reused pid cannot keep an old ticket or lose a new one to cached zombie state
- Each command reads `NAME.limit` on admission and counts held mutex and numbered slots together. Before admission, orphan cleanup covers the mutex, configured slots and slots beyond the current limit. Failed cleanup blocks the whole group. Callers queued before an upgrade keep their cached limit until exit. Raising the limit keeps existing mutex leases and their `run`, `release`, `extend`, `alarm`, `status` and `break`
- `break NAME --slot N` on a recordless slot never signals a bystander
- Every command scans all resources for expired runs with dead runners. Cleanup takes a nonblocking resource lock, rechecks the deadline, and a background worker stops the recorded group without delaying the command. Busy resources are skipped. Failures stay recorded. The worker closes caller pipes
- Identity checks: reaping checks a runner's uncached start time before signaling its pid, and rechecks the recorded group identity before each group signal, SIGKILL escalation included. The runner checks it too for probes, forwarded signals, deadline kills and final cleanup after the direct child exits
- A command executes only after its run record is published. A runner that dies first closes the launch pipe, so the command never runs. Failed publication closes the pipe before waiting for the child
- New commands inherit `AGENT_LOCK_RUN`, derived from recorded process identities without changing the record schema. Cleanup also stops detached token holders, rechecking token and start time before each TERM, KILL or probe. Only a whole environment entry from Darwin `KERN_PROCARGS2` authorizes a signal. Flattened `ps` output is only a prefilter. When the child and group exit, detached holders stop at once. The resource stays held through cleanup, and failed cleanup keeps the record. Old commands without the token keep process-group cleanup
- A CLI that inherits `AGENT_LOCK_RUN` restarts without it before taking locks, because Darwin exposes the original environment even after `unsetenv`. Cleanup workers clear the token, and identity helpers never inherit it. Cleanup never signals its own pid or process group

## UI detector

`ui_detect.py --hook` runs after Claude `Edit`, `Write` and `MultiEdit`, also in sub-agents. The OpenCode plugin calls it after `edit`, `write`, `multiedit` and `patch` and appends the report to the tool result. Codex and Copilot have no registration. It only adds context and never blocks. It skips other suffixes, generated directories, HTML under `target`, `out` or `coverage`, pages whose leading `generator` meta tag names a known documentation or report tool such as Doxygen or Sphinx, and minified, test and declaration scripts. Plain `.js`, `.ts`, `.mjs` and `.cjs` get the style rules only. A file over 1 MB gets a note instead of a check. Rules live in `ui_source_checks.py` and `ui_page_checks.js`. It reports a finding once per session and file, and again when it occurs in more places or came back after going away. State: `$XDG_STATE_HOME/ui-detect/<session>.json`

HTML files render in a child process with a 25 s deadline and the Chromium sandbox. The page's own scripts run, without network: remote resources do not load, and the report names their hosts. Where `unshare` can create one, the child also has an empty network namespace. Without it, only Chromium settings block the network. Needs Python Playwright, with system or bundled Chromium. A check that cannot run says so

## Validation

From the checkout:

```sh
python3 -m unittest discover -s config/claude/hooks -p '*_test.py'
python3 -m unittest discover -s config/claude/bin -p '*_test.py'
python3 -m unittest discover -s config/codex/hooks -p '*_test.py'
python3 -m unittest discover -s config/copilot/hooks -p '*_test.py'
```

Live check in a disposable session: edit one instruction source from outside it. The next mutation refuses, recovery reads work, a complete successful read permits the mutation. Restore the source. Repeat after compaction and with a nested agent. Fixture success is not live-host qualification
