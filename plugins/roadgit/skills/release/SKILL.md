---
name: release
description: Release the configured trunk (git config roadmap.trunk) to main — refuses unless the trunk is clean, synced and strictly ahead of main, runs the project's checks, opens or reuses the trunk → main PR, waits for GitHub's checks, then asks once and merges it with a merge commit; that push to main may deploy your live site. Triggers on /roadgit:release. Explicit only; always asks, even under a standing go from /roadgit:go or a roadmap run; the only sanctioned way the trunk reaches main. Never squashes, never force-pushes, never tags, never deletes a branch.
disable-model-invocation: true
---

# /roadgit:release — the trunk reaches main

In a trunk repo, main is the release branch: a merge into it may deploy your live site. The ladder
never touches it. `/roadgit:release` prepares the trunk → main PR, asks once, and merges only on the
user's own go. `/roadgit:prod` tags the result afterwards.

Read the roadgit skill (`"${CLAUDE_PLUGIN_ROOT}/skills/roadgit/SKILL.md"`) for the never-list. Everything
there applies.

In the roadgit skill, `ROADGIT` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py"

A file you open with Read keeps its plugin paths unfilled: run each gitstate command the roadgit skill shows as `ROADGIT <subcommand>` (keeping a `cd "<path>" && ` in front when it has one).

## 1. Probe and refuse

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
GITSTATE_NO_FETCH=1 python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" release-state
```

If `python3` is not found (usual on Windows), run the same command with `python`.

Run through the Bash tool (`state` already fetched; the second call skips it). `<trunk>` and
`<main>` below are `trunk` and `main_branch` from `release-state`. Refuse with one line, in this
order, unless each holds:

| Must hold | Otherwise say |
|---|---|
| `trunk_configured` and `trunk` ≠ `main_branch` | "No trunk configured; nothing to release." |
| `on_trunk` | "Run /roadgit:release on `<trunk>`; you are on `<branch>`." |
| `clean` | "`<trunk>` has uncommitted changes; run /roadgit first." |
| `trunk_synced` | "`<trunk>` is not synced with origin; run /roadgit first." |
| `main_synced` | "Local `<main>` is not level with `origin/<main>`; run /roadgit from `<main>` (it fast-forwards main)." |
| `main_ahead_of_trunk` == 0 (it leaves out release merges that add nothing `<trunk>` lacks) | "`<main>` has N commits `<trunk>` lacks; merge main into `<trunk>` first: `git merge --no-ff origin/<main>`, then /roadgit." |
| `trunk_ahead_of_main` > 0 | "Nothing to release: `<main>` already has every `<trunk>` commit." |
| `gh_available` | The `gh auth login` line, per the roadgit skill's `flag_no_gh`. |

Report one line before going on:

```
dev → main · 7 commits · release PR #31 open
```

## 2. Project checks

On the trunk HEAD, run the project's own tests, type check, lint, and build, as its `CLAUDE.md`,
README, `pyproject.toml`, `package.json`, or CI config define them. Found none: say so; never invent
a command or call a check green that did not run. A failure stops the release: report it and stop.
The fix goes through a feature branch and `/roadgit`, never here.

## 3. The PR

Reuse `release_pr` when it is set. Otherwise:

```
gh pr create --base <main> --head <trunk> --title "Release <trunk> to <main>" --body-file "<scratchpad>/release-body.md"
```

The body is the subjects from `commits`, one bullet each (drop the short sha; when
`trunk_ahead_of_main` exceeds the list, end with "and N more"), then the standard Claude Code
attribution block from the session's git guidance. Write it with the Write tool to
`<scratchpad>/release-body.md` (the session's scratchpad, outside the repository, so it is
never committed) before the command runs. Text from the repository is never put inside a quoted shell argument: the shell would run the backticks and `$(...)` it can hold.

Re-run `release-state` and read `release_pr`. GitHub gets one wait, as in `/roadgit:go`:

- `checks.failing` non-empty, `merge_state_status` `DIRTY` / `BEHIND`, or `mergeable` `CONFLICTING`:
  report the PR, the check or status, and stop.
- `checks.pending` non-empty: `gh pr checks <n> --watch --fail-fast` (Bash timeout 600000), then
  re-probe once.
- `merge_state_status` `UNKNOWN`, empty, or `BLOCKED` with no checks listed: wait with the Monitor
  tool on `gh pr view <n> --json mergeStateStatus -q .mergeStateStatus` until it leaves `UNKNOWN`
  (about 2 minutes at most), then re-probe once.
- Still not ready after the one wait: report it and say `/roadgit:release` resumes from here.

## 4. Confirm

Print one line, with the PR number and URL after it, and **end the turn**:

```
Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?
```

`<n>` is `trunk_ahead_of_main`. Record `trunk_sha` from the same `release-state` with the question:
it pins the exact commits the user approves, where a count would not. This question is asked every
time: a standing go from `/roadgit:go` or a roadmap run does not answer it.

## 5. On go / yes / y / release / ok

1. Re-run both probes. Every §1 condition still holds, `release_pr` is the same PR and still green,
   and `trunk_sha` equals the sha recorded with the question. Otherwise say what changed and stop.
2. `gh pr merge <n> --merge --match-head-commit <trunk_sha>`. GitHub refuses the merge if the PR head
   moved after the check.
3. `main_checked_out_elsewhere` false: `git checkout <main> && git pull --ff-only`. True: git refuses
   both the checkout and `git fetch origin <main>:<main>`; find the path with `git worktree list` and
   leave it.
4. Report:

```
Released: main @ <short sha> · PR #<n> · /roadgit:prod tags it · /roadgit returns you to <trunk>
```

With main in another worktree, replace the tail: "`<main>` is checked out in `<path>`: pull there,
then /roadgit:prod from it."

Any other reply is a no. Say "Not releasing." and stop.

## Never

- `--squash`, `--rebase`, `--delete-branch`, any force flag, `git reset`. A release is a merge commit.
- Delete a branch. The trunk and main both stay.
- Tag. That is `/roadgit:prod`, typed by the user.
- Merge with a failing, pending, or unrun check, GitHub's or the project's, or a conflicting PR.
- Release from any branch but the trunk, or merge any PR here but the trunk → main one.
- Run when `/roadgit:prod`'s refusals would apply to main afterwards (main dirty or off origin).
- Merge without the `Release …?` line answered go / yes / y / release / ok in the user's own message.
- Push to main or the trunk directly, or commit anything. The merge happens on GitHub through the PR.
