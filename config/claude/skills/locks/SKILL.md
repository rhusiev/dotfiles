---
name: locks
description: Use shared devices, targets, ports and named resources
---

# Using a shared resource (`lock_rules`)

`~/.config/claude/bin/agent-lock` shares a named resource (device, bench, port) between agents on this machine. Which resources exist and what each covers is machine-specific: see `~/.config/claude/work.md`. `agent-lock --help` lists commands and limits

## Must

- Touch a resource only through the lock. One command: `agent-lock run <name> -- <cmd>`. A sequence whose state must not change between steps (flash, test, inspect): `agent-lock acquire <name> --purpose '<what>'`, then `agent-lock run <name> -- <cmd>` per step, then `agent-lock release <name>`
- Under a lease, run every step through `run`. `run` keeps the lease alive; a bare command does not, so the lease can expire under it
- Release as soon as the sequence is done, and before stopping to wait for my answer. Release before ending a session: a session-keyed lease survives its session until the idle limit
- Resource busy: start the `acquire` or `run` as a background command, so the harness wakes you on grant. Never poll `status` in a loop. Exit 75 when the wait ends: tell me who holds it and stop
- A command that may run over 1 h needs an explicit `--timeout`. The default kills it after 1 h (exit 124)
- A long command you will not watch: take a lease first, so cleanup stays yours. Start `agent-lock run <name> --timeout <limit> -- <cmd>` and `agent-lock alarm <name> --before 10m` as two background commands. The alarm wakes you 10 min before the kill or when the command ends. Then `agent-lock extend <name> <duration>` and restart the alarm, or let the kill happen and clean up under the lease
- Never `break` a lock another session holds unless I ask in this session. On a semaphore, `break NAME --slot N` stops one slot; `break NAME` stops every holder
- Never delete or edit files in the `agent-locks` directory except `NAME.limit`. A deleted `.lock` lets two agents hold the resource at once
- A long-lived child started under a lease must not inherit the lock file descriptor. Close it in the child and verify the lock is free after the run. A forked server holding the fd blocks every later holder while looking idle

## Should

- After acquiring, check or reset the state you depend on. You get the resource as the last holder left it
- Write `NAME.limit` only while the resource is idle
- `--priority N` on `run` or `acquire` for an urgent caller. Higher goes first, default 0, equal priorities keep arrival order

## How it works

- A kernel `flock` on `agent-locks/<name>.lock` under `~/.local/state`: a crashed holder cannot leave it locked
- Unconfigured: one holder at a time. A hand-written `agent-locks/<name>.limit` with an integer 1-64 makes it a counting semaphore with that many independent slots when above 1
- A lease ends on `release`, when the agent process that took it exits, or after 15 min without a `run`. A session-keyed lease belongs to its session, not the shared agent process
- Waiters: highest `--priority` first, then first come, first served. Queue pruning uses uncached process identities and states, so a reused pid cannot keep an old ticket or lose a new one to cached zombie state
- Limits: each command reads `NAME.limit` on admission and counts held mutex and numbered slots together. Before admission, orphan cleanup covers the mutex, configured slots and slots beyond the current limit; failed cleanup blocks the whole group. Callers queued before an upgrade keep their cached limit until exit. Raising the limit keeps existing mutex leases and their `run`, `release`, `extend`, `alarm`, `status` and `break`. More slots than physical resources only oversubscribes them
- Lowering a limit while a higher slot is held makes every command except `break` and `status` fail with exit 2 until you restore the limit or stop the holder. `break NAME --slot N` stops a slot with a live holder record; for a recordless one it only lists pids with the lock file open and never signals a bystander. `agent-lock status` shows the slot count, each slot, and warns about slot files left by a larger limit
- Orphans: a command can outlive its lock (killed `run`, ended lease). The next holder kills it before getting the resource. Failed cleanup keeps the run record and blocks the next command
- Every command scans all resources for expired runs with dead runners. Cleanup takes a nonblocking resource lock, rechecks the deadline, and a background worker stops the recorded group without delaying the command. Busy resources are skipped. Failures stay recorded and go to `cleanup.log` in the state directory. The worker closes caller pipes
- Identity checks: reaping checks a runner's uncached start time before signaling its pid, and rechecks the recorded group identity before each group signal, SIGKILL escalation included. The runner checks it too for probes, forwarded signals, deadline kills and final cleanup after the direct child exits
- A command executes only after its run record is published. A runner that dies first closes the launch pipe, so the command never runs. Failed publication closes the pipe before waiting for the child
- A run keeps its record and lock until its whole process group exits, descendants included. The deadline applies to them too
- New commands inherit `AGENT_LOCK_RUN`, derived from recorded process identities without changing the record schema. Cleanup also stops detached token holders, rechecking token and start time before each TERM, KILL or probe. Only a whole environment entry from Darwin `KERN_PROCARGS2` authorizes a signal; flattened `ps` output is only a prefilter. When the child and group exit, detached holders stop at once. The resource stays held through cleanup, and failed cleanup keeps the record. Old commands without the token keep process-group cleanup. Processes that clear their environment (`env -i`, `sudo`) still escape
- A CLI that inherits `AGENT_LOCK_RUN` restarts without it before taking locks, because Darwin exposes the original environment even after `unsetenv`. Cleanup workers clear the token, and identity helpers never inherit it. Cleanup never signals its own pid or process group
- Every `run` appends one record to `holds.jsonl` in the state directory: resource, holder, label, enqueue, start and end time, slot, lease, exit status. A run that gave up waiting has no start time. `agent-lock report [NAME] [--since 1h]` prints queue wait and hold time per holder, with the longest hold. Leases are logged through their runs

- Use `~/.copilot/bin/agent-lock` instead of Claude's. Same locks, plus Copilot process ownership
