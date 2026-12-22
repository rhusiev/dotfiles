# Differential hourly wake

Read this page on timer setup and before any hourly wake, including with unchanged state. First use and runtime resume are full reconciliations. Ordinary hourly wakes in the same context are differential

Timer prompt: "Read `~/.config/claude/reference/coordinator-wake.md` in full, then follow its checklist and run `coordinator_wake.py probe` for the bound plan and owner."

Replace legacy prompts at the next authorized timer update. Until then, ignore embedded assignments, grants, branch names and cached plans. Read this page on a legacy wake too. The current plan governs assignments, not state or the timer

The sole coordinator writes `wake-state.json` beside the bound `plan.md`. It is private operational state: do not track, publish or delegate its write. It records observations and evidence pointers, not authority. Never skip a hook refusal, startup or compaction recovery, required audit, changed applicable skill, or fresh grant check because a hash matches. The 30,000-byte plan gate is unchanged

## Timer checklist

Hourly review is a backstop, not a primary wake. Do not poll or sleep until the hourly tick

1. Start with the wake check in `CLAUDE.md`: consume results or check a named condition that can unblock authorized work. Probe the bound plan. Use the probe for prior state. Compare elapsed time with the active timer cadence and verified wake history. Record missed wakes, outages and pauses. If cadence or history is unknown, record a gap, not an inferred count. Reconcile before dispatch
2. No state, unusable baseline, changed plan SHA256, new context or gate demand: read the current plan in full as the gate permits. Read required skills as directed. Matching SHA256 with only an mtime change does not require a plan reread in the same ungated context. Compare current authority against its actual source before protected actions
3. Reconcile every open assignment and visible round change against the plan, receipts and fresh host state. Reread the plan on ownership conflicts
   - Run `agent-worker unread` and `agent-worker status NAME` for each owned headless worker. On Desktop use fresh `get_sessions_status` and exact `get_session` as needed. Match worker, session and turn
   - Consume unread or newly terminal results. Check their durable receipts. Read new or changed handoffs, requests, decisions and findings in full. Read all at a full audit
   - Compare starts, selections, receipts and owners. Check missing steers, duplicate gates, unfiltered tests, stale builds, reinstalls, queue delays and hidden failures. Never rerun tests for status
   - Probe each active clock. Compare elapsed time with the project expectation or comparable history. Report anomalies and the queue, edits, builds, tests, review and rerun breakdown. Record unknowns, cause, owner, remedy, measured result and next check. Apply [round timing](../skills/orchestration/SKILL.md#round-timing), not a cutoff
   - A missing row, reused ID, unread error or failed status is a gap, never completion. The six observation keys have no closed-round watermark. Record unknown coverage in `gaps`
4. For each authorized worktree, check its current HEAD against the prior wake's HEAD. If it changed, verify that the old HEAD is an ancestor, then read the range since it. Example: `git -C "$tree" merge-base --is-ancestor "$old" "$head"`, then `git -C "$tree" log --oneline "$old..$head"`. Use verified object IDs. For a rebase, missing ref, replaced repo or no prior HEAD, reconcile the branch and exact diff; do not assume continuity. Same HEAD does not account for uncommitted changes, new evidence or a live gate
5. Recheck ready work and priorities. Run any project-required unjustified-stop audit: inspect the previous coordinator stop and intervening queue, authorizations and dependencies. Did it stop with ready authorized work? Record the evidence, missed action and owner, then start the highest-priority ready step immediately. Mark missing proof pending. Do not copy forward a prior verdict
6. Check disk free now, on the topic and relevant build volumes. Run the [background task audit](orchestration-wakes.md#hourly-review-while-work-runs), including `list_bash` even with no expected jobs, before/after counts, verified cleared IDs, retained jobs and gaps. Get owners' readbacks. Do not infer completion or kill a PID from the index. Check other resource, output/time, checks and consistency items in the full audit; refresh evidence for changed conditions and any required periodic measurement
7. Reconcile the progress list and record the current N/M, including blockers in M. Report changes, blockers and decisions per project rules. Record gaps with owner and next check. Run the [full audit](orchestration-wakes.md#hourly-review-while-work-runs) every few hours or after compaction, even with no deltas. Use `previous.full_audit_at_ns` to check when the last one completed. Audit now if the timestamp is absent, invalid or from a clock that moved backwards. Update the plan for material changes, not just to duplicate the hourly state. Save the final observation before ending the wake. Keep or stop the timer under project and [hourly review rules](orchestration-wakes.md#hourly-review-while-work-runs). Verify it stopped when appropriate

## Probe and record

Run the helper from the installed config only after review and deployment. Use its copy by absolute path in isolated tests. `PLAN` is the current bound `plan.md`. `OWNER` is its full binding ID, e.g. `copilot-<sessionId>`. The helper checks the binding, not host identity or handoff permission

```sh
python3 ~/.config/claude/bin/coordinator_wake.py --plan "$PLAN" --owner "$OWNER" probe
```

Add `--round-root WORKTREE` after `probe`, plus `--round-scope NAME` for a named clock. `round_summary` reports observed elapsed time and [reported phase seconds](agent-controls-internals.md#round-admission). It never starts, stops or extends a job. Missing timing is a gap. Keep the six observation keys unchanged

`previous` holds the last validated observation. `elapsed_s` measures time since recording, not time spent running a task. `full_audit_at_ns` is Unix time in nanoseconds, or `null` if unknown. `requires_full_plan` covers missing or unusable state, a backward clock or different plan bytes. The helper hashes the plan without outputting its text and reports free bytes on the plan filesystem. It does not collect host-specific worker, Git, authorization or job evidence

Save observations from the current wake (example IDs and values below). Use only the named keys. Use single-line labels and non-sensitive evidence pointers. Never put secrets, credentials, sensitive text or raw tool output in any field, the input file or wake state. Validation checks structure, not whether a label contains sensitive text. Keep details in protected evidence, not this file

`turn`, `head`, `unread` and `receipt` may be `null` for unknown or not applicable. Say which in `gaps`. Otherwise use a full Git object ID for `head` and a boolean for `unread`. Use `clear`, `missed` or `pending` for `stop_audit.result`

```json
{
  "workers": {
    "worker-id": {
      "state": "running", "turn": "worker-session/7", "head": null,
      "unread": false, "receipt": "artifacts/task-7/result.md"
    }
  },
  "assignments": {
    "T7": {
      "owner": "worker-id", "next": "verify receipt",
      "wake": "matching owned turn terminal"
    }
  },
  "shells": {"before": 2, "after": 1, "cleared": ["42"], "retained": ["43"], "gaps": []},
  "stop_audit": {"result": "clear", "evidence": "at prior stop both ready steps had owners"},
  "progress": {"project": {"done": 3, "total": 8}},
  "gaps": ["T7: no Git worktree for this investigation"]
}
```

Pass the probe's `state_revision` (`absent` on first use) and the SHA256 of the plan version you reconciled. If you edited the plan, probe its final version and reconcile the edits before recording. Never copy a digest for unread external changes. Do not record a competing writer's newer revision without consuming its evidence. For invalid state, inspect the issue and rebaseline from the plan and authoritative sources

Add `--full-audit` to `record` only if you completed the full audit in this wake. This records the completion at write time. Other writes retain the last timestamp from a usable baseline unless the clock moved backwards. An older schema requires a fresh baseline

```sh
python3 ~/.config/claude/bin/coordinator_wake.py --plan "$PLAN" --owner "$OWNER" record \
  --plan-sha256 "$PLAN_SHA" --state-revision "$WAKE_REVISION" < observations.json
```

The helper rejects a stale state revision or plan hash and writes under a per-topic lock with atomic replacement. It cannot certify audit accuracy or authorize any subsequent step. The 12,000-byte state bound keeps the read small; keep long evidence in artifacts. A failed record leaves the old baseline; report the gap and reconcile on the next verified wake
