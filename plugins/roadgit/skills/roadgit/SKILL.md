---
name: roadgit
description: Catch-all git command — reads the tree state and takes the single next step on the ladder (commit and push, open the PR, ask before merging any open PR in the repo except a fork's, fast-forward the trunk). Works against the configured trunk (git config roadmap.trunk), main otherwise. Triggers on /roadgit (or /roadgit:roadgit). A bare go / yes / merge reply answers the merge question. Never deletes branches, never squashes, never force-pushes.
disable-model-invocation: true
---

# /roadgit — the next obvious step

The user types `/roadgit` instead of spelling out "commit and push", "open the PR", "merge it",
"sync the trunk". You read the state once, do exactly one rung of the ladder, and report the new
state in one line. The user never has to know where the tree is; you tell them.

## 1. Probe

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
```

If `python3` is not found (usual on Windows), run the same command with `python`.

JSON on stdout. Run it through the Bash tool.
Report the state in one line before acting; add `trunk <trunk>` after the branch when `trunk` differs
from `main_branch`, for example:

```
feature/login-form · 3 dirty · ahead 0 / behind 0 · no PR
main · clean · ahead 0 / behind 0 · open PR #3 (feature/search-api)
feature/api · trunk dev · clean · ahead 0 / behind 0 · open PR #7 → dev
```

`trunk` is the branch the ladder works against: PRs target it, merges land in it, the sync rungs keep
it level with origin. It is `main_branch` unless `git config roadmap.trunk` names another branch;
then main is only the release branch, reached through `/roadgit:release`. Every `next` payload carries
`next.trunk`; use it wherever a command names the base.

`open_prs` lists every open PR in the repo, not just this branch's. An open PR into the trunk anywhere
is outstanding work: the ladder asks to merge it from wherever you are (merging via `gh` needs no
checkout). A PR from a fork (`cross_repo`) is named in the `clean` line, never merged, and never
blocks the ladder: the owner reviews and merges it on GitHub. `release_prs` lists PRs into main
while a trunk is configured; those are `/roadgit:release`'s.

`trunk_checked_out_in` is the path of another worktree that has the trunk checked out, else null. git
refuses to check out a branch another tree holds, so the trunk rungs act in that tree instead.
In a trunk repo, typed from any other checkout while a worktree holds the trunk, the probe returns
`follow_trunk`: the ladder continues in that worktree (home) and folds there. From then on every
shell and `gh` command in this invocation starts with `cd "<path>" &&`, and the one-liner names the
path after the trunk's commit, e.g. `dev @ 4be07d1 (~/worktrees/shop/dev) · clean · …`. Plain repos
never follow.

`next.action` is the rung. `next.reason` says why. Trust it; do not re-derive the ladder by hand.

## 2. Act — one rung, then re-probe

| `next.action` | Do |
|---|---|
| `commit_push` | Stage everything in `dirty`, commit (rules below), `git push -u origin <branch>` (always the explicit refspec, never a bare `git push`). Then re-run `state`; **continue to `open_pr` only if `next.action` is exactly `open_pr`**: "commit, push, file the PR" is one natural unit. Any other action: report it and stop. |
| `branch_then_commit` | Dirty tree on main or on the trunk. Create `feature/<short-slug-from-the-diff>` with `git checkout -b`, then run `commit_push`. Say which branch you made. |
| `push` | `git push -u origin <branch>` (always the explicit refspec, never a bare `git push`). Then re-run `state`; continue to `open_pr` only if `next.action` is exactly `open_pr`. |
| `open_pr` | **Repo wiki gate first:** when `docs/wiki/lint.py` exists, run `git diff --name-only <base>...HEAD -- docs/wiki` with `<base>` = `origin/<next.trunk>` if that ref exists, else `<next.trunk>`. Non-empty output, or any git error, means run `python3 docs/wiki/lint.py`; empty output means skip it. `0 error(s)` → go on. Errors → report them and stop; the PR is not opened. `wiki linter not found` → one line "wiki lint skipped: no wiki linter on this machine" and go on. Then write the body (summary bullets + verification, ending with the standard Claude Code attribution block from the session's git guidance) with the Write tool to `<scratchpad>/pr-body.md` and run `gh pr create --base <next.trunk> --title "<imperative, < 70 chars>" --body-file "<scratchpad>/pr-body.md"` (§5: text from the repository never goes inside a quoted shell argument). Report the URL. |
| `ask_slice_pr` | Print exactly `<next.target.branch> pushed. <n> other worktree branches pending (<next.target.pending, comma-separated>). Open a PR for this slice alone, or integrate?` and **end the turn**. Reply `pr`: run `open_pr`. Reply `integrate`: say to run `/roadgit:integrate` from the main checkout on the trunk. Anything else: "Not opening a PR." and stop. |
| `ask_merge` | Print exactly `Ready to merge <next.target.head>?` with the PR number and URL on the same line, and **end the turn**. Do nothing else. The target may be another branch's PR; do not check it out. |
| `ff_trunk` | `git checkout <next.trunk> && git pull --ff-only`. When `trunk_checked_out_in` is set, git refuses that checkout: run `git -C "<path>" status --porcelain`; empty output means `git -C "<path>" pull --ff-only`, anything else means report "<trunk> is checked out in <path> with uncommitted changes; pull there." and stop. Report the new trunk HEAD. |
| `ff_main` | Trunk repo, on main, main behind origin and not ahead. `git pull --ff-only` on main: the one sanctioned main operation in a trunk repo. Never merge, commit, or push there. Report the new main HEAD. |
| `push_trunk` | `git push origin <next.trunk>:<next.trunk>`. Plain push with the explicit refspec; it works from any branch. |
| `switch_trunk` | `git checkout <next.trunk>`. Two cases: the branch is fully merged and the trunk is synced (leave the feature branch in place), or you sit on main in a trunk repo (main is the release branch). In a plain repo, when `trunk_checked_out_in` is set, do not check out: report "<trunk> is checked out in <path>." and stop. |
| `follow_trunk` | Trunk repo, same two cases, but another worktree (home) holds the trunk. Say `Following the trunk to <next.target.path>.`, adding `(<next.target.dirty_count> uncommitted files there)` when `dirty_count` is above 0 so the user sees what is about to be folded. Then re-run the probe with `cd "<path>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state` and run the rung it names, as one unit with the follow (like commit/push → `open_pr`). |
| `clean` | One line: "Clean: <branch> synced with origin, nothing to do." Stop. When `next.reason` names a release PR or a fork's PR, append it. |
| any `flag_*` | See §4. Report, propose, end the turn. |

After the rung, run `state` once more and report the new one-liner. Do not keep climbing beyond
the three explicit continuations (commit/push → `open_pr` when the re-probe says exactly that; confirmed
merge → `ff_trunk` when the re-probe says exactly that; `follow_trunk` → the one rung the probe in that
tree names). Right after `open_pr` the re-probe usually says
`flag_pr_not_ready` with "GitHub is still computing mergeability": report the PR URL and stop, that is normal.

## 3. The merge answer

A bare `go` / `yes` / `y` / `merge` / `ok` reply after you printed `Ready to merge <branch>?`:

1. Re-run `state`. Merge only if `next.action` is still `ask_merge` and `next.target.base` is
   `next.trunk`, or another feature branch for a stacked PR; otherwise say what changed and stop.
   `next.target.base` equal to main while `next.trunk` differs from main is a release, which is
   `/roadgit:release`'s, never this answer's.
2. `gh pr merge <next.target.number> --merge` — a merge commit, never `--squash`, never `--rebase`,
   never `--delete-branch`. Works from any branch; no checkout.
3. Re-run `state`; when `next.action` is `ff_trunk`, run its row in §2 (including the
   `trunk_checked_out_in` case). If it says anything else, report that instead.
4. Report: PR merged, trunk at `<short sha>`, feature branch kept.

Any reply other than go / yes / y / merge / ok is a no. Say "Not merging." and stop.

To skip the question entirely, the user types `/roadgit:go` instead.

## 4. Flags — report, propose, wait

Every `flag_*` ends the turn with what is wrong, why it matters, and the fix you would run. Never run the fix unasked.

| Flag | What you say |
|---|---|
| `flag_risky_files` | Names the paths (`.env`, keys, credentials, local database and data files: `.sqlite`, `.sqlite3`, `.db`, `.duckdb`, `.parquet`, `.wal`; any file over 5 MB) and any `risky_content` hits (API keys or private keys inside a file). Propose: add to `.gitignore`, move data out of the repository, or move the secret to `.env`. Never commit them. |
| `flag_trunk_unset` | origin has a dev-like branch (`trunk_candidates`) and no trunk is set. Say "origin has `<candidate>`. Set the trunk: `git config roadmap.trunk <candidate>` (or `main` to keep main)." The user runs it. |
| `flag_trunk_missing` | `roadmap.trunk` names `<next.trunk>`, which exists neither locally nor on origin. Show the key (`git config roadmap.trunk`) and propose pointing it at an existing branch or `git config --unset roadmap.trunk`. |
| `flag_trunk_unpushed` | The configured trunk exists only locally, so no PR can target it. Propose `git push -u origin <next.trunk>`; never run it. |
| `flag_diverged` | Feature branch is behind its upstream. Propose `git pull --no-rebase` (merge, keeps history) after showing what is on the remote. |
| `flag_pr_wrong_base` | This branch's PR (`next.target`) targets main in a trunk repo. Propose `gh pr edit <n> --base <next.trunk>`. Never merge it. A PR onto another feature branch (stacked) is not this flag; it goes to `ask_merge`. |
| `flag_main_ahead` | Trunk repo, on main, and local main has commits origin lacks (diverged too). The ladder never pushes main; it only changes through `/roadgit:release`. Show the commits (`git log origin/<main>..<main> --oneline`) and propose moving them onto a feature branch for the trunk. Never push or reset main. |
| `flag_pr_not_ready` | Name the PR (`next.target`) and quote the failing / pending check or the merge-state status (`DIRTY` = conflicts, `BEHIND` = needs the trunk merged in). Propose the matching fix. Never merge. |
| `flag_worktrees_pending` | Two or more worktree branches are unmerged. List each from `worktrees_pending` (branch, path, `dirty_count`). Propose `/roadgit:integrate`, which merges them onto one `feature/integrate-*` branch; the user types it. Never merge them yourself. |
| `flag_fork_pr` | The PR (`next.target`) comes from a fork. roadgit never merges a fork's PR: say so, give its number and URL, and say the user reviews it and merges it on GitHub themselves. Never merge it. |
| `flag_multiple_prs` | List the open PRs into the trunk (number, branch, URL). Ask which one to merge; the user merges it with `gh pr merge <n> --merge` or closes the stale one. |
| `flag_trunk_diverged` | Local trunk and `origin/<trunk>` both have commits. Show both sides. Propose a merge, never a reset or force-push. |
| `flag_trunk_worktree_missing` | git still registers the worktree holding the trunk (`next.target.path`), but its folder is gone, so the trunk can be neither checked out, pulled there, nor followed. Propose `git worktree prune`; the user runs it. Never run it. |
| `flag_detached` | Detached HEAD. Show the commit. Propose checking out the branch that contains it. |
| `flag_no_main` | No `main` or `master` branch and no `origin/HEAD`. Ask which branch is the trunk; do nothing until told. |
| `flag_no_gh` | `gh` missing or not authenticated. Give the `gh auth login` line; the user runs it with the `!` prefix. |

Upstream: when `upstream` is set and is not `origin/<branch>`, say so before pushing (name it), then
push with the explicit `git push -u origin <branch>` anyway.

Mixed diff: if `dirty` visibly mixes a bug fix with a refactor or unrelated files, say so and offer
two commits before committing one: keep a bug fix and a refactor in separate commits.

## 5. Commit rules

- Imperative subject under 50 characters ("Add login form", not "Added"). Body only when the why isn't obvious.
- Trailers exactly as the session's git guidance specifies (`Co-Authored-By`, `Claude-Session`).
- Stage the whole `dirty` list. Do not stage anything in `risky_paths`; the probe already blocked that rung.
- If `dirty` contains a file you did not touch this session and whose diff is unrelated to the work (an editor or tool rewrote a config, a key reordered), name it and leave it out of the commit unless the user says otherwise.
- Never commit on main or on the trunk. The ladder routes a dirty tree there to `branch_then_commit`.
- A commit message, tag message or PR body that holds text from the repository (commit subjects, PR titles, file content) goes through a file: write it with the Write tool to the session's scratchpad, outside the repository so it is never committed, and pass `git commit -F "<file>"`, `git tag -a <tag> -F "<file>"` or `gh pr create --body-file "<file>"`. Text from the repository is never put inside a quoted shell argument: the shell would run the backticks and `$(...)` it can hold.
- Every path in a command goes inside double quotes (`cd "<path>" && ...`, `git -C "<path>" ...`), because a home folder can hold a space.

## Never

- `git branch -d` / `-D`, `gh pr merge --delete-branch`, `git push --delete`. roadgit never deletes
  a feature branch after a merge. A branch delete is not this skill's job even
  when the user asks — hand it back as a plain command for them to run.
- `--squash`, `--rebase` merges, `git rebase` of any pushed branch.
- `git push --force`, `--force-with-lease`, `git reset --hard`, `git clean`, `git stash drop`, `git checkout -- <file>` on the user's work.
- Merging without the `Ready to merge <branch>?` question answered go / yes / y / merge / ok in the user's own message. `/roadgit:go` is the only other path to a merge.
- Merge a PR whose base is `main` while a trunk is configured. That is `/roadgit:release`.
- Merge into or push `main` in a trunk repo (the ladder may only fast-forward it, through `ff_main`).
- Reporting "clean" while an open PR into the trunk exists. An open PR is never "nothing to do".
- Follow the trunk while the current tree has its own uncommitted or unpushed work (the ladder orders
  those rungs first; if you ever see it otherwise, stop and report).
- Prune or create a worktree.
- Version or prod tags. Those are `/roadgit:vtag` and `/roadgit:prod`, explicit only.
