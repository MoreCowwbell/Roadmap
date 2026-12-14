# Project

Some rules.

## Other
- keep me

## Roadmap sessions
- (permanent) The trunk is the branch `git config roadmap.trunk` names, main when unset. When the trunk is not main, never push, merge, or PR into main; `/roadgit:release`, or `/roadmap:done` by its rules, is the only path, and only on the user's own go.
- (permanent) Worktrees live under ~/worktrees, each at the path the state file names, one branch feature/<slice> each; never `EnterWorktree`, never Agent `isolation`.
- (permanent) Never print a secret value anywhere — not in a prompt, a transcript, a log, a raw note or a report. Check a key by name only: `grep -c '^KEY=' .env`.
- Roadmap alpha: state in docs/roadmap/alpha.md; home is $HOME.
- Slice leads open PRs against the trunk and never merge; the roadmap orchestrator merges.
- Under `docs/wiki/`, worktree and feature-branch sessions write raw notes only; pages are written by `/roadwiki:compile`, from the trunk checkout.
- Leads never edit TODOS.md or the repo's changelog, never touch another worktree or home, never ask the user. Blocked after three attempts: report.
