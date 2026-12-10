---
name: go
description: Run the whole /roadgit ladder to the end in one call with the merge pre-approved — commit, push, open the PR, merge the green PR, fast-forward the trunk — and report the final state. Typing /roadgit:go IS the merge approval; never ask "Ready to merge?". Flags (secrets, failing checks, diverged branches, several open PRs) still stop it. Load the roadgit skill for the ladder, commit rules, and never-list; this skill only switches on go mode.
disable-model-invocation: true
---

# /roadgit:go — climb to the top, merge included

`/roadgit:go` is `/roadgit` with the merge answer given up front. The user typed it because they want
the PR merged and the trunk synced, not a question. Read the roadgit skill
(`"${CLAUDE_PLUGIN_ROOT}/skills/roadgit/SKILL.md"`) for the probe, the rung table, the flags, the
commit rules, and the never-list. Everything there applies, with three changes:

1. **Climb.** Run the rung `next.action` names, re-probe, repeat. Stop only at `clean`, at a
   flag, at `ask_slice_pr`, or after 8 rungs (report where it stopped). No per-rung reports.
   `follow_trunk` counts as a rung: the climb continues in `next.target.path`, with `cd "<path>" &&`
   on every later command.
2. **`ask_merge` → merge now.** Do not print `Ready to merge`. The command was the go:
   `gh pr merge <next.target.number> --merge` (merge commit only; never `--squash`, `--rebase`,
   or `--delete-branch`). This covers any single green PR the ladder targets, including one
   another session opened: the user types `/roadgit:go` to merge what is waiting. A PR from a fork
   is never merged and never stops the climb; `flag_fork_pr`, if it appears, stops go mode.
   **`ask_slice_pr` is not a merge question.** It is a fork in the road (this slice alone, or
   integrate?): print its line per the roadgit skill and end the turn, like a flag. A `pr` reply runs
   `open_pr` as the roadgit skill says and stops; the next `/roadgit:go` resumes climbing from the open PR.
3. **A fresh PR gets one wait.** Right after `open_pr`, GitHub takes a moment to compute
   mergeability, so `flag_pr_not_ready` can be a false alarm. Read the PR record (`pr` or the
   matching `open_prs` entry):
   - `checks.failing` non-empty, `merge_state_status` `DIRTY` / `BEHIND`, or `mergeable`
     `CONFLICTING`: a real flag. Report it per the roadgit skill and stop.
   - `checks.pending` non-empty: `gh pr checks <n> --watch --fail-fast` (Bash timeout 600000), then re-probe once.
   - `merge_state_status` `UNKNOWN`, empty, or `BLOCKED` with no checks listed: wait with the
     Monitor tool on `gh pr view <n> --json mergeStateStatus -q .mergeStateStatus` until it
     leaves `UNKNOWN` (about 2 minutes at most), then re-probe once.
   - Still not ready after the one wait: report it as a flag and say `/roadgit:go` resumes from here.

The probe and every re-probe, and after `follow_trunk` the re-probe in that tree:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
cd "<path>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
```

The roadgit skill file shows these commands too, but the plugin folder is spelled out only in this
document: run them in the form given here.

In the roadgit skill, `ROADGIT` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py"

A file you open with Read keeps its plugin paths unfilled: run each gitstate command the roadgit skill shows as `ROADGIT <subcommand>` (keeping a `cd "<path>" && ` in front when it has one).

If `python3` is not found (usual on Windows), run the same command with `python`.

## Final report

One or two lines, nothing else:

```
PR #20 merged · main @ 1a9c2c6 · clean · ahead 0 / behind 0 · no open PRs
PR #21 merged · dev @ 4be07d1 · clean · ahead 0 / behind 0 · no open PRs
```

Name the trunk the merge landed in (`next.trunk`); in a trunk repo that is never main. When the
climb followed the trunk into another worktree, name that path:

```
PR #21 merged · dev @ 4be07d1 (~/worktrees/shop/dev) · clean · ahead 0 / behind 0 · no open PRs
```

When the climb made commits or opened the PR, prefix one short line naming them (branch, commit
subjects, PR URL). When it stopped at a flag, report the flag per the roadgit skill instead, plus the
rungs it did finish.

## Never (in addition to the roadgit skill's list)

- Print `Ready to merge <branch>?` or wait for an answer. That question is what this command replaces.
- Run a flag's fix. Go approves the merge, not the fixes for secrets, conflicts, divergence, or failing checks.
- Merge a PR whose base is `main` while a trunk is configured. That is `/roadgit:release`, which always
  asks, even under a standing go from `/roadgit:go` or a roadmap run.
- Answer `ask_slice_pr` for the user. `/roadgit:go` approves a merge, not the choice between a slice PR
  and `/roadgit:integrate`.
- Merge when several PRs are open. `flag_multiple_prs` stops go mode like any other flag.
- Prune or create a worktree. `flag_trunk_worktree_missing` stops go mode like any other flag.
- Integrate worktree branches or remove worktrees. `flag_worktrees_pending` stops go mode; that work is `/roadgit:integrate`, typed by the user.
