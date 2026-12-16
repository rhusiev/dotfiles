---
name: agent-controls
description: Change or diagnose agent policy, hooks and installation
---

# Agent controls

Hooks detect observable events. They do not grant permission, prove a review sufficient or decide which tasks are independent

## Repair broken agent tooling

Fix the cause in an isolated copy. Reproduce the failure and test both the repair and normal operation before touching the live installation

Have two reviewers other than the author independently check the same patch, test evidence and installation target. Both must approve the exact version before installation. Record their findings and the reviewed revision or digest. If the fix changes, get both reviews again

Once both reviews pass, automatically install the local repair without asking again. Verify the affected operation through the installed tool. If either review is missing or the live base changed, hold installation. This grant does not override an explicit hold, bypass a lock, change shared policy or authorize a protected action

## Hook maintenance

Check the installed runtime, not just the checkout. Preserve shared settings, permissions, locks, registration and symlinks. Before installation, compare the live bytes with the reviewed base. Use the dotfiles README for install steps. Test the original fault and its ordinary success case, then distinguish fixture coverage from a verified live callback

For exact read formats, timeout behavior, limits, recovery, platform differences and regression commands, see [the maintainer reference](../../reference/agent-controls-internals.md). Read the relevant section before changing a hook or relying on a host-specific guarantee

- Employer and machine details go in `work.md`, never public dotfiles. Each machine has its own, untracked by dotfiles. On a synced machine, `~/.config/claude/work.md` is a symlink into its guides repository. A cloud session gets the work.md of the machine whose guides it clones: apply only what fits there. Transferable rules go in these files
- Sync entry points only for runtimes installed on this machine. An uninstalled runtime's missing or stale link needs no repair. A config directory alone does not prove installation. Never replace another checkout's live edits
