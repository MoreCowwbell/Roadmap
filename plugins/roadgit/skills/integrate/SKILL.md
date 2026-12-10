---
name: integrate
description: Integrate the finished feature branches sitting in parallel git worktrees into one feature/integrate-* branch cut from the trunk (git config roadmap.trunk, main otherwise) — one --no-ff merge at a time, conflicts resolved, project checks run after each merge — then, once the trunk has the work, offer to remove the merged worktrees. Triggers on /roadgit:integrate. Never touches the source branches, never merges or pushes to the trunk or main, never deletes a branch, never creates a worktree. Load the roadgit skill for the commit rules and never-list.
argument-hint: "[<branch> ...]"
disable-model-invocation: true
---

# /roadgit:integrate — merge the worktree branches, then collapse the worktrees

Parallel builds leave one finished branch per worktree. `/roadgit:integrate` brings them together on a
single `feature/integrate-<slug>` branch in the current checkout, proves the combination works, and
hands that branch back to the ladder: `/roadgit` or `/roadgit:go` takes it to the trunk like any feature branch.
Run again after the trunk has the work, it offers to remove the merged worktrees.

The trunk is `trunk` in the probe: the branch `git config roadmap.trunk` names, or `main_branch`
when none is set. Read the roadgit skill (`"${CLAUDE_PLUGIN_ROOT}/skills/roadgit/SKILL.md"`) for the
commit rules and the never-list. Everything there applies.

In the roadgit skill, `ROADGIT` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py"

A file you open with Read keeps its plugin paths unfilled: run each gitstate command the roadgit skill shows as `ROADGIT <subcommand>` (keeping a `cd "<path>" && ` in front when it has one).

## 1. Probe

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
GITSTATE_NO_FETCH=1 python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" worktrees
```

If `python3` is not found (usual on Windows), run the same command with `python`.

Run through the Bash tool (`state` already fetched; the second call skips it). Report one line before acting, for example:

```
dev · clean · 3 worktree branches pending (feature/api, feature/ui, feature/docs) · 0 blocked
feature/integrate-checkout · clean · 1 pending (feature/docs) · 2 merged into HEAD
dev · clean · 0 pending · 3 removable worktrees
```

"Merged into HEAD" counts the entries with `merged_into_head` true. An entry that has a `branch` and
is `missing` or `prunable` (its directory was deleted behind git's back) is in none of the lists:
name it in the report. Its commits are safe on the branch; the user decides whether it belongs in
this integration, and passes it as an argument if so. A worktree holding the trunk or main is never
a candidate: it is never pending, never removable.

`pending` picks the phase. Non-empty: §2. Empty with `removable` non-empty: §3. Both empty: when
`integration_branches` is non-empty say "`<branch>` holds the integrated work; /roadgit takes it to
`<trunk>`.", otherwise "No worktree branches to integrate and no merged worktrees to remove." Stop.

## 2. Phase A — integrate

### Preconditions

Stop with the reason in one line unless all of these hold:

- `clean` is true (the current checkout has no uncommitted changes).
- `blocked` is empty. A dirty worktree holds work its branch does not have yet; integrating now would
  silently leave it out. Name each blocked branch, its path, and its `dirty_count`; the user commits there.
- `state` shows the trunk synced with origin (`trunk_ahead_of_origin` and `trunk_behind_origin` both 0).
  Otherwise: "run /roadgit first".
- `on_trunk` is true, or `on_integration_branch` is true (resume). On any other branch, main included
  in a trunk repo: say to run from the main checkout on the trunk, or from a worktree already on
  `feature/integrate-*`.

### Set up

`integration_branches` lists integration branches the trunk does not have yet. Non-empty while you are
on the trunk: an integration is already under way. `git checkout` that branch and resume there; never
start a second one. (Branches it already holds show `integrated_in` and are no longer `pending`.) With
`pending` empty and that branch unmerged, there is nothing to integrate: say `/roadgit` takes it to the trunk.

Otherwise, on the trunk: `git checkout -b feature/integrate-<slug>` (slug from what the branches build
together). No new worktree. Before the first merge, confirm `git rev-parse --abbrev-ref HEAD` prints
the integration branch; a merge must never land on the trunk or main. `$ARGUMENTS`, when given, narrows
the set to those branches; each must be in `pending`. Default is every `pending` branch.

### Understand before merging

For each branch: `git log --oneline <trunk>..<branch>` and the probe's `changed_files`. If the
project has a plan that says how the branches integrate (`docs/plans/`, or any plan file it
keeps), read it: a stated order wins.

### Order

The plan's order when there is one. Otherwise: branches whose `preview.clean` is true first, then
fewest `preview.conflicts`. A null `preview` (old git, or git could not say) sorts last; merge it
anyway and let the real merge report the conflicts. Re-run `worktrees` after every merge; previews are computed against the
new HEAD, so the order can change.

### Merge, one branch at a time

```
git merge --no-ff <branch> -m "Merge <branch> into <integration branch>"
```

- **Conflicts:** read both sides and the commits that made them; resolve so both intents survive;
  the resolution lives in the merge commit. Two branches that change the same behavior in
  contradictory ways are a plan problem, not a git problem: `git merge --abort`, show both sides,
  ask which wins, end the turn.
- **Checks after each merge:** the project's own tests, type check, lint, and build, as its
  `CLAUDE.md`, README, `pyproject.toml`, `package.json`, or CI config define them. Found none: say so
  in the report; never invent a command or call a check green that did not run. A failure that
  appears after merging `<branch>` belongs to that merge: fix the interaction in a separate commit
  whose subject names it ("Fix ui import of renamed api client"). The same failure surviving three
  distinct fixes: stop and report.
- A failure that also fails on the trunk before any merge is a baseline failure: log it, keep going.

### Finish

No push, no PR, nothing on the trunk: that is `/roadgit`'s job. Final report:

```
Integrated (in order): feature/api, feature/ui, feature/docs → feature/integrate-checkout
Conflicts: src/client.py (api × ui) — kept ui's retry wrapper around api's new signature
Integration fixes: 1 commit — Fix ui import of renamed api client
Checks: pytest 212 passed · mypy clean · ruff clean · build ok
Concerns: none
Ready: yes — /roadgit:go takes feature/integrate-checkout to dev
```

The last line names the trunk (`trunk` from the probe). `Ready: no` names what is left (a pending
branch, a failing check, an unanswered conflict).

## 3. Phase B — collapse

`removable` lists linked worktrees that are clean, unlocked, not the current one, not on the trunk
or main, and whose branch is fully merged into the trunk (`merged_into_trunk`). Detached worktrees
are never listed; mention them, leave them. Print one line and **end the turn**:

```
Remove 3 merged worktrees? ../proj-api, ../proj-ui, ../proj-docs (branches stay)
```

When a path is inside a synced folder (Dropbox, iCloud, OneDrive), add: pause sync first.

On go / yes / y / remove / ok: re-run `worktrees --approved <every path the question named>`.
Run `git worktree remove "<path>"` for each path in `approved_removal.remove`, and for nothing else.
An approved path missing from `remove` changed after the question: report it as skipped. A path in
`approved_removal.new` became removable after the question: it is a new question, asked with the
same line once this one is done, never removed on this answer. Report what was removed and that the
branches are kept. A removal git refuses (it found changes after all) is reported, never forced.

Any other reply is a no. Say "Not removing." and stop.

## Never

- Commit to, rebase, reset, or otherwise modify a source branch or anything inside its worktree.
- Merge into the trunk or main, push either, push the integration branch, or open its PR. Hand off to `/roadgit`.
- `--squash`, `--ff-only` shortcuts that drop the merge commit, `git rebase`, any force flag.
- `git worktree remove --force`, or removing a worktree that is dirty, locked, current, primary, on the
  trunk or main, detached, or whose branch is not merged into the trunk. Remove only paths the probe
  lists in `removable`.
- Remove worktrees without the `Remove <n> merged worktrees?` line answered in the user's own message.
  A standing go from `/roadgit:go` or a roadmap run does not pre-approve it.
- `git worktree prune`. A missing worktree's registration is the user's to prune.
- `git worktree add`. Creating worktrees needs the user's explicit yes and is not this skill's job.
- `git branch -d` / `-D`. Branches stay after their worktree goes.
- Refactor or tidy beyond what a conflict or a failing check requires.
- Report `Ready: yes` with a check that failed, did not run, or was not found.
