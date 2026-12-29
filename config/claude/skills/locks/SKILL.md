---
name: locks
description: Use shared devices, targets, ports and named resources
---

# Using a shared resource (`lock_rules`)

`~/.config/claude/bin/agent-lock` shares a named resource (device, bench, port) between agents on this machine. In Copilot, use `~/.copilot/bin/agent-lock`: same locks, plus Copilot process ownership. Which resources exist and what each covers is machine- or project-specific: see that machine's or project's guide in `~/.local/share/ai-guides` (for example the grassmaps guide); `work.md` holds only the portable lock rule. `agent-lock --help` lists commands and limits

## Must

- Touch a resource only through the lock. One command: `agent-lock run <name> -- <cmd>`. A sequence whose state must not change between steps (flash, test, inspect): `agent-lock acquire <name> --purpose '<what>'`, then `agent-lock run <name> -- <cmd>` per step, then `agent-lock release <name>`
- Under a lease, run every step through `run`: it keeps the lease alive. A bare command does not, so the lease can expire under it
- Release as soon as the sequence is done, before stopping to wait for my answer, and before ending a session: a session-keyed lease survives its session until the idle limit
- Resource busy: start the `acquire` or `run` as a background command so the harness wakes you on grant. Never poll `status` in a loop. Exit 75 when the wait ends: tell me who holds it and stop
- A command that may run over 1 h needs an explicit `--timeout`. The default kills it after 1 h (exit 124)
- A long command you will not watch: take a lease first, so cleanup stays yours. Start `agent-lock run <name> --timeout <limit> -- <cmd>` and `agent-lock alarm <name> --before 10m` as two background commands. The alarm wakes you 10 min before the kill or when the command ends. Then `agent-lock extend <name> <duration>` and restart the alarm, or let the kill happen and clean up under the lease
- Never `break` a lock another session holds unless I ask in this session. On a semaphore, `break NAME --slot N` stops one slot, `break NAME` stops every holder
- Never delete or edit files in the `agent-locks` directory except `NAME.limit`, and write that only while the resource is idle. A deleted `.lock` lets two agents hold the resource at once
- A long-lived child started under a lease must not inherit the lock file descriptor. Close it in the child and verify the lock is free after the run. A forked server holding the fd blocks every later holder while looking idle

## Should

- After acquiring, check or reset the state you depend on: you get the resource as the last holder left it
- `--priority N` on `run` or `acquire` for an urgent caller. Waiters go highest priority first (default 0), then in arrival order

## How it works

- A kernel `flock` on `agent-locks/<name>.lock` under `~/.local/state`: a crashed holder cannot leave it locked
- Unconfigured: one holder at a time. A hand-written `agent-locks/<name>.limit` with an integer 1-64 makes it a counting semaphore with that many independent slots when above 1. More slots than physical resources only oversubscribes them
- A lease ends on `release`, when the agent process that took it exits, or after 15 min without a `run`. A session-keyed lease belongs to its session, not the shared agent process
- A run keeps its record and lock until its whole process group exits, descendants included. The deadline applies to them too. A command that outlives its lock (killed `run`, ended lease) is killed by the next holder before it gets the resource. Failed cleanup keeps the run record and blocks the next command. Processes that clear their environment (`env -i`, `sudo`) escape cleanup
- Lowering a limit while a higher slot is held makes every command except `break` and `status` fail with exit 2 until you restore the limit or stop the holder. `break NAME --slot N` stops a slot with a live holder record. For a recordless one it only lists pids with the lock file open. `agent-lock status` shows the slot count, each slot, and warns about slot files left by a larger limit
- Every `run` appends one record to `holds.jsonl` in the state directory: resource, holder, label, enqueue, start and end time, slot, lease, exit status. A run that gave up waiting has no start time. `agent-lock report [NAME] [--since 1h]` prints queue wait and hold time per holder, with the longest hold. Leases are logged through their runs. Cleanup failures go to `cleanup.log` there
- A caller already queued keeps the limit it read until it exits. A higher limit need not unblock it
- Before changing or debugging `agent-lock`, read [agent-lock internals](../../reference/agent-controls-internals.md#agent-lock-internals) in full: admission, orphan cleanup, identity checks and `AGENT_LOCK_RUN`
