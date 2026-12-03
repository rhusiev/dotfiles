# dotfiles

## Usage
1. Clone this git repository to ~/dotfiles
2. Run `scripts/move.sh` on Linux or `scripts/move_macos.sh` on macOS
3. If you want to add some files to dotfiles but don't want them to be added to git, add their location to .gitignore
4. Settings that differ per machine and can't branch on the OS live in untracked files:
   `config/alacritty/platform.toml` (symlink made by the move scripts), `config/claude/work.md`, `config/nvim/lua/work/`
5. Agent guides in `~/.local/share/ai-guides` are per machine and never go in this repository. A machine either keeps them local-only, with a plain `config/claude/work.md`, or syncs them through its own private guides repository. On a synced machine, `config/claude/work.md` is a symlink to `~/.local/share/ai-guides/work.md`. Never point two unrelated machines, such as a work and a personal one, at the same guides repository. See `config/claude/reference/guides.md`

Fish's generated `HEAD.fish` and `head.fish` completions stay untracked because their names collide on case-insensitive macOS volumes. Fish can generate completions from local man pages with `fish_update_completions`.
If Git refuses to fast-forward an older checkout because of this collision, move the single `HEAD.fish` file outside the checkout. Fast-forward, then restore it as the ignored `head.fish` file.

## macOS language shortcuts

Run `sh scripts/install_macism.sh` to install the checksum-verified macism 4.0.0 release in `~/.local/bin`
Its login agent starts `macism --serve` to keep the input-source connection ready between switches
macism can also restart its server on demand after it exits
The Homebrew formula still installs 3.1.1, so use the local binary explicitly in `~/.config/skhd/skhdrc`

```text
ctrl + alt - 1 : "$HOME/.local/bin/macism" com.apple.keylayout.ABC
ctrl + alt - 2 : "$HOME/.local/bin/macism" com.apple.keylayout.Ukrainian-PC
```

These select English and Ukrainian directly without Karabiner-Elements
Keep other skhd bindings as they are, including the commands that use yabai to move windows between desktops
Uninstall an older Homebrew macism only after updating any callers that name `/opt/homebrew/bin/macism`
Use `HOMEBREW_NO_AUTOREMOVE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 brew uninstall macism` to preserve unrelated packages

## Replacing macOS input utilities

1. Read saved preferences and active process arguments before mapping enabled features
2. Compare raising, pointer movement, pause modifiers, exclusions and startup behavior
3. Keep configured delays and polling tick counts separate from measured elapsed time

## AI agents
Claude, Codex and Copilot share `config/claude/CLAUDE.md` (= `config/codex/AGENTS.md`) and the hooks in `config/claude/hooks`.
OpenCode loads the same file through `~/.config/opencode/AGENTS.md` and uses its own plan-gate plugin in `config/opencode/plugins`. Its config, agents and plugin source are tracked, while `config/opencode/service.json` and the installed `node_modules` stay local
Copilot's portable mappings, adapters and custom agents live in `config/copilot`
Codex's default active configuration is `~/.codex`, not `~/.config/codex`
On Linux, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` can select other directories
On macOS, `scripts/move_macos.sh` links the default Claude and Codex directories to `~/.config`
Per-session plans live in `~/.local/share/ai-sessions`, long-lived per-subject guides in `~/.local/share/ai-guides`
Cloud sessions use the personal environment `ai-guides`. Its setup script clones this repository, links `config/claude` into `~/.claude` and `~/.config/claude`, and merges the hooks into `~/.claude/settings.json`. It also links `ai-guides/work.md` into the clone's `config/claude`: Claude resolves `@work.md` relative to the real path of `CLAUDE.md`

### Task agents

| Agent | Claude Code | Codex | Copilot |
| --- | --- | --- | --- |
| `implementer` | Sonnet 5.5 medium | GPT-6.2 Sol medium | MAI Code 2 medium |
| `design-specialist` | Opus 5.5 low | Use Claude Code or Copilot | Opus 5.5 low |
| `standard-code-reviewer` | Sonnet 5.5 medium | GPT-6.2 Sol medium | GPT-6.2 Sol medium |
| `complex-code-reviewer` | Sonnet 5.5 high | GPT-6.2 Sol high | Gemini 4 Neon medium |
| `hard-problem-solver` | Opus 5.5 high | GPT-6.2 Astra high | GPT-6.2 Astra high |

Use the matching role instead of raising effort on a general worker. Copilot can also use Sonnet 5.5 or GPT-6.2 Sol medium for implementation and ordinary review. For complex review, it can also use Sonnet 5.5 or GPT-6.2 Sol high. Give read-only reviewers a readable diff and the exact base and head

Reserve `hard-problem-solver` for complex planning, novel solutions, or persistent bugs after ordinary debugging stalls. Copilot can also use Opus 5.5 high for this role. For file questions, `bulk-reader` handles lookups and `careful-reader` traces behavior. Both keep their `ESCALATE` prompts. `deep-reader` remains for narrow escalated reads, not planning or diagnosis

See [agent controls](config/claude/reference/agent-controls.md) for the three hook runtimes' installation, freshness enforcement, failure recovery and coverage limits
See [execution evidence](config/claude/reference/agent-evidence.md) for checked execution, provenance, measurements, shared stashes and accurate citations
Transferable operating knowledge belongs in these reference files, not machine-local guides

The [shared entry point](config/claude/CLAUDE.md#read-by-task-not-at-startup) names the instructions to read before each kind of work. An interface review needs design and review rules. A Git sync does not need design. The [task-read gate](config/claude/reference/agent-controls.md#on-demand-topic-reads) blocks recognized main-agent tool calls until the relevant Markdown files have been read. It does not import the whole directory. Chat, unrecognized operations and hosts without matching callbacks still depend on the entry point

Before landing instruction changes, check the tracked, always-loaded Copilot text from the repository root. The 17 KiB review threshold leaves a little room for core rules. Move task details into references instead of raising it. This counts source bytes, not runtime tokens. It excludes machine-local `work.md` and conditionally read files

```sh
cmp config/claude/CLAUDE.md config/codex/AGENTS.md &&
test "$(cat config/claude/CLAUDE.md config/claude/ste.md config/copilot/copilot-instructions.md | wc -c)" -le 17408
```

### Installing or updating the agent controls

Requirements: Python 3.10 or later and Git. The state locks use POSIX `flock` on Linux and macOS. Windows needs a state-lock adapter. The execution helper supports Linux and macOS process groups, not Windows.
Use one checkout for the shared policy, hooks and runtime adapters. Do not install over another session's live configuration without checking its current bytes. Use a session whose workspace includes the target checkout. A permission prompt does not expand that workspace. Allow old callbacks to finish before updating their shared state protocol.

1. Compare `config/claude/CLAUDE.md` with `config/codex/AGENTS.md` using `cmp`.
2. Install the files in `config/claude/reference/` under `~/.config/claude/reference/` before updating any entry point. All four runtimes read topics from that path. Install the rest of `config/claude` at `~/.config/claude`. Preserve the untracked `work.md`. Do not add the topic files to startup imports, runtime instruction globs or `~/.copilot/instructions/`.
3. Link `~/.claude` to `~/.config/claude` when Claude uses its default directory.
4. Install the Codex mirror and adapters at the active `CODEX_HOME`, normally `~/.codex`.
5. Merge the hook registrations from `config/claude/settings.json` and `config/codex/hooks.json` with existing registrations.
6. Copy `config/copilot` to the corresponding paths under `~/.copilot`.
7. Keep `~/.copilot/instructions/claude.instructions.md` as a symlink to `~/.config/claude/CLAUDE.md`.
8. Link `work.instructions.md` and `ste.instructions.md` in that directory to the shared modules.
9. Keep machine-specific content in the untracked `work.md`.
10. Start disposable sessions in each runtime and check the coverage in the agent controls reference before relying on enforcement.

On systems that link `~/.config/codex` and `~/.codex`, update the shared target once. On systems with a separate active copy, synchronize `~/.codex/AGENTS.md`.
Do not replace an existing Codex or Copilot directory to install these files. The move scripts do not install Copilot or migrate separate runtime copies.
Before replacing a live file, compare its hash with the reviewed original. Stop on a mismatch. Apply only the task delta when the checkout has staged or unstaged work. Preserve the index, unrelated files, symlinks and executable modes. Patches preserve executable bits, not every POSIX permission. Restore the reviewed modes after a task overlay. Repeat `cmp` against the active Codex copy after installation.
