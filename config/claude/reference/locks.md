# Using a shared resource

lock_rules:
  ABOUT:
    - "~/.config/claude/bin/agent-lock shares a named resource between the agents on
       this machine - a device, a bench, a port. It holds a kernel flock on
       agent-locks/<name>.lock under ~/.local/state, so a holder that crashes cannot
       leave it locked. An unconfigured resource holds one agent at a time. A
       hand-written agent-locks/<name>.limit file holding an integer from 1 to
       64 turns the resource into a counting semaphore with that many
       independent slots when the value is above 1.
       `agent-lock --help` lists the commands and limits"
    - "A lease ends on `release`, when the agent process that took it exits, or after
       15 min without a `run`. A session-keyed lease is bound to the session that
       took it, not to the shared agent process: ending that session without
       `release` leaves the lease in place until the idle limit expires. Always
       release before ending a session. Waiters are served by highest `--priority`
       first, then first-come-first-served inside one priority level"
    - "A command can outlive the lock - its `run` was killed, or its lease ended. The
       next holder kills such a command before it gets the resource. Failed
       cleanup keeps the run record and prevents the next command from entering"
    - "Reaping checks a runner's uncached start time before signaling its pid,
       so a cached identity cannot authorize signaling a reused pid"
    - "Reaping rechecks the recorded group identity before each group signal,
       including escalation to SIGKILL after the grace period"
    - "The runner also checks its recorded group identity for probes, forwarded
       signals, deadline kills and final cleanup after the direct child exits"
    - "A command executes only after its run record is published. A runner that
       dies before publication closes the launch pipe, so the command never executes.
       Failed publication closes the pipe before waiting for the child"
    - "A run retains its record and lock until its whole process group exits,
       including descendants left after the direct child exits. The deadline
       still applies to those descendants"
    - "New commands inherit AGENT_LOCK_RUN, derived from recorded process identities
       without changing the record schema. Cleanup also stops detached token holders.
       It rechecks their token and start time before each TERM, KILL or probe.
       Only a whole environment entry from Darwin KERN_PROCARGS2 authorizes a signal.
       Flattened ps output is only a pre-filter, never authorization"
    - "When the child and group exit, detached holders are stopped immediately.
       The resource stays held through cleanup, and failed cleanup keeps its record.
       Old commands without the environment token retain process-group cleanup"
    - "Processes that clear their environment (env -i, sudo) still escape"
    - "Every command scans all resources for expired runs with dead runners.
       Cleanup uses a nonblocking resource lock and rechecks the current deadline.
       A background worker stops the recorded group without delaying the command.
       Busy resources are skipped. Failed cleanup keeps the record and reports
       errors in the state directory's cleanup.log. The worker closes caller pipes"
    - "A CLI that inherits AGENT_LOCK_RUN restarts without it before taking locks,
       because Darwin exposes the original environment even after unsetenv.
       Cleanup workers clear the token, and identity helpers never inherit it.
       Cleanup never signals its own pid or process group"
    - "Every `run` appends one record to holds.jsonl in the state directory: resource,
       holder, label, enqueue, start and end time, slot, lease and exit status. A run
       that gave up waiting has no start time. `agent-lock report [NAME] [--since 1h]`
       prints queue wait and time held per holder, with the longest hold. Leases are
       logged through their runs, not as a whole"
    - "Which resources exist and what each one covers is machine-specific. It lives
       in ~/.config/claude/work.md, never in this file"

  MUST:
    - "Touch a resource only through the lock. For one command:
       `agent-lock run <name> -- <cmd>`. For a sequence whose state must not change
       between steps - flash, then test, then inspect: `agent-lock acquire <name>
       --purpose '<what>'`, then `agent-lock run <name> -- <cmd>` for each step, then
       `agent-lock release <name>`"
    - "Run every step under a lease through `run` too. `run` keeps the lease alive
       while it works - a bare command does not, so the lease can expire under it"
    - "Release as soon as the sequence is done, and before you stop to wait for my
       answer"
    - "When the resource is busy, start the acquire or run as a background command,
       so the harness wakes you when the lock is granted. Do not poll `status` in a
       loop. When the wait ends with exit 75, tell me who holds it and stop"
    - "Give a command that may run longer than 1 h an explicit `--timeout`. The
       default kills the command after 1 h, and exit 124 means that happened"
    - "For a long command you will not watch, take a lease first, so the resource stays
       yours for the cleanup. Start `agent-lock run <name> --timeout <limit> --
       <cmd>` and `agent-lock alarm <name> --before 10m` as two background commands.
       The alarm wakes you 10 min before the kill, or when the command ends. Then
       either `agent-lock extend <name> <duration>` and start the alarm again, or let
       the kill happen and clean up under the lease"
    - "Never `break` a lock that another session holds unless I ask for it in this
       session. On a semaphore, `break NAME --slot N` stops one slot; `break NAME`
       stops every holder of the resource"
    - "Never delete or edit files in the agent-locks directory except NAME.limit. A
       deleted .lock file lets two agents hold the same resource at once"
    - "A long-lived child started under a lease must not inherit the lock file
       descriptor; close it in the child and verify the lock is free after the run.
       A forked server that keeps the fd alive blocks every later holder while
       looking idle"

  SHOULD:
    - "After you acquire a resource, check or reset the state you depend on. The lock
       does not reset anything - you get the resource as the last holder left it"
    - "Write NAME.limit only while the resource is idle. Each command reads it on
       admission and counts all held mutex and numbered slots together.
       Before admission, orphan cleanup covers the mutex, configured slots and
       slots beyond the current limit. Failed cleanup blocks the whole group.
       Old callers already queued before an upgrade retain their cached limit until exit.
       Increasing the limit preserves existing mutex leases and their run,
       release, extend, alarm, status and break operations.
       A slot count above the number of physical resources only
       oversubscribes them. Lowering a limit while a higher slot is held makes
       every command except `break` and `status` fail with exit 2 until you
       restore the limit or stop the holder. `break NAME --slot N` stops a slot
       with a live holder record
       and only lists the pids with the lock file open for a recordless one; it
       never signals a bystander. `agent-lock status` shows the slot count, each
       slot and a warning for any slot files left by a larger limit"
    - "Pass `--priority N` to `run` or `acquire` when an urgent caller must go first.
       Higher values go first, the default is 0, and equal priorities keep arrival
       order"
    - "Queue pruning uses uncached process identities and states. A reused pid
       cannot preserve an old ticket or lose its new ticket to cached zombie state"
