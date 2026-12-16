---
name: delegation
description: Select a reader or worker and check admission
---

# Delegation

- Delegate reads and searches when it saves context or lets independent investigations run in parallel. File size alone is not a reason. Read known symbols and the exact ranges you edit or quote yourself
- Give readers a self-contained question, paths and answer shape. Bulk reader for lookups, careful reader for behavior, deep reader for subtle judgment. Run independent reads together. Never duplicate a running search
- Require an `ESCALATE` range for unresolved questions, then read it or send it to a stronger reader before acting. Verify the evidence behind reader conclusions. Decisions, edits and outward actions stay with the main agent, except bounded implementation in requested orchestrator mode

## Copilot

- Set `model` and `reasoning_effort` for the assigned work unless user or project instructions override. Use the same defaults for built-in and custom agents. Readers: `bulk-reader` GPT-6.1 Terra High, `careful-reader` MAI Code 2 Medium, `deep-reader` GPT-6.3 Astra Medium
- Use MAI Code 2 Medium for bounded implementation and ordinary review. For a second model to review MAI's work, use Sonnet 5.5 Medium. Use GPT-6.2 Sol High for cross-component implementation or recovery changes; GPT-6.3 Astra Medium for complex reviews, releases and compatibility. Use GPT-6.3 Astra High for unresolved hard problems. Reserve MAI Code 2 Low for mechanical work
- Keep Opus 5.5 Low for design. Use Sonnet 5.5 High for first-time-user walkthroughs and new coordinators. Sol High is the coordinator alternative. Do not switch a running session just to match these defaults
- Readers have read and search tools only. Read their escalated ranges with `view` before editing, move destinations in an `apply_patch` included

## Local Qwen4

Prefer local Qwen4 High for narrow, reversible work with a cheap independent check. No per-task approval is needed when resources permit. Use an authorized hosted worker for architecture, policy, cross-component changes, time-critical work and independent acceptance

Skip local inference during resource holds, GPU contention, memory pressure or planned intensive work such as benchmarks. Follow the [worker launch rules](../orchestration/SKILL.md#headless-cli-workers-claude-code-codex-opencode-local-copilot). Set a hard turn budget and stop at expiry. Accept only after the independent check passes. On timeout or failed verification, hand the same scope to the hosted role owner within normal admission limits

## Worker admission

Create coordinated Copilot Desktop sessions with `notify_on_idle: "always"`, even when the first assignment looks one-shot. Idle means a turn ended, not that the work passed. Read its result or blocker before deciding what runs next. For an existing child with one-shot or unknown notifications, request an explicit result message before it ends each follow-up. Do not rely on its final summary alone to wake the coordinator

Reserve before launch. Count each identified worker once. A queued turn can lack a PID. A follow-up to the same worker needs its own delivery record, not another worker slot. A report to the sender's verified coordinator needs no worker slot. Keep unknown launches charged and unknown deliveries pending. A timeout, quiet child or old reservation alone proves nothing. Never raise caps or edit the ledger to get past a refusal

`agent-slots status` shows the Copilot worker count and lists the underlying dispatch records. `agent-worker unread` identifies completed headless turns not yet consumed. A cap change requires the user's approval. Maintenance affecting other workers requires confirmation that their turns and queued work stopped

When exact host or worker evidence proves one identified reservation stopped, the coordinator must recover it directly with `agent-slots recover ID --confirm-stopped`. Do not ask the user to perform this narrow repair. Broader resets, cap changes, raw ledger edits and recovery of unproven turns still need the user's decision

For a headless worker, a process that started after its PID was recorded cannot be that worker. The runner ignores that process for counting and stopping. If the start time is unavailable or indistinguishable, the slot stays charged

If the original coordinator stopped checking, read `get_sessions_status` in the sending session. A newer host result must explicitly list the idle child under the original coordinator. It does not replace the exact completion receipt. A child missing from a peer's list is not proof of archival

A reused Desktop session can be busy on unrelated work. For a uniquely delivered dispatch, the hook also recognizes its final reply, matching host turn end and subsequent start of a different input. An autopilot continuation or a queued input does not establish that boundary

A host steering message joins an active interaction. Its confirmed task completion can name the initial input or a steering input in that interaction. An unrelated or queued input does not share this proof
