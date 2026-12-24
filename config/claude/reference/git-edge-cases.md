# Git edge cases

## Branches and worktrees

- New fix, feature or change: new branch, never the main ones. Check it out in its own worktree directory
- Name every branch you create in the repository's style: `feat/<slug>`, `fix/<slug>`, `ops/<slug>`, `test/<slug>`. Temporary and exploration branches too. No user or host prefix such as the app's session prefix: rename such a branch, or push it under a normal name
- Before changing a repository's common Git config, extensions, hooks or `core.*` keys, check whether other worktrees or sessions share it. If they do, or you cannot tell, get my approval and pass one-off settings with `git -c`. Before enabling `extensions.worktreeConfig`, move `core.bare` and `core.worktree` into the main worktree's `config.worktree` (git-worktree(1)). Left in the common config, `core.bare=true` can make every linked worktree act bare
- Local merge when told: if the target has commits this branch lacks, rebase onto it and resolve conflicts. Then merge. Then delete leftover local branches
- You may delete branches, local and remote, that agents created (predecessor sessions included) once they hold nothing uniquely useful. Prove it first: every commit's patch is in the integration branch, no uncommitted change, no plan, guide or report cites the branch as evidence. Delete remote branches one by one by name. Record each name and SHA. Never for branches with a human or unknown creator

## Releases

- Write every GitHub release description by hand, and the F-Droid changelog when the app ships there. Replace an auto-generated "What's Changed"
- GitHub description: `**What's new**` with one bullet per user-visible change (what happened before, what happens now), then `**Pull requests**` with `#N <short>` each, then the workflow's `**Full Changelog**` compare link
- F-Droid changelog: the same release's app-side bullets, cut to the metadata length limit, one file per APK version code. Server, web and data changes go only in the GitHub description. The files go into the version cut, because they are read at the tag
- The two agree: a change is a bullet in both or neither, except where the length limit forces shorter wording. Write both after the workflow publishes and before calling the release done. No verification, file names or adjectives instead of numbers
