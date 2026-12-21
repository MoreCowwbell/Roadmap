# Git rules for roadmap sessions

Copied from the roadgit plugin's `/roadgit` skill (§5 and "Never") because roadmap
commands and slice leads run plain `git` and `gh`, never `/roadgit`. When the two files disagree,
the roadgit skill wins; update this copy. `STATE` below names the roadmap state tool: the
commands shown with it are the orchestrator's, and a subagent's kickoff gives it in full any
command it must run.

Roadmap additions
1. Trunk commits. A roadmap session commits on the trunk only with the subject
   `Update roadmap <slug>`, pushed from home with `STATE trunk push`, never with `git push`: it
   never forces, and when another machine pushed first it replays this machine's unpushed
   commits onto `origin/<trunk>` and pushes again. An error that starts
   `roadmap <slug> was taken over` is a stop: say the message, start nothing more. That commit carries
   the state file `docs/roadmap/<slug>.md` (with the generated `<slug>.you.md`), and `docs/specs/*-<id>-design.md` and
   `docs/plans/*-<id>.md` for the roadmap's slices. At setup or the tail it also carries
   `TODOS.md`, the CLAUDE.md rules section, and, at the tail, the repo's changelog when it
   keeps one and the roadmap's raw note.
   `/roadmap:done` makes one more `Update roadmap <slug>` commit before its release question,
   when `docs/roadmap/` or `TODOS.md` holds a change after `STATE todo sync`; it carries both. It comes
   before the question because after the approved commit the close commits nothing outside
   `docs/roadmap/`.
   Two other commits land on the trunk. `Add repo wiki scaffold` is made once, by
   `STATE wiki init <home> --branch <trunk>`, when setup installs the wiki. The librarian's
   `Compile <author> <slug>` commits are made under the compile lock and pushed by the
   orchestrator with `STATE trunk push`. `/roadmap:done` makes one `Close roadmap <slug>` commit (the state file,
   the deleted instruction file) when it closes, after the user's release go and before the
   release merge, so the release carries it to main. When `origin/<main>` holds commits the
   trunk lacks and merging them is conflict-free, `/roadmap:done` also lands one
   `Merge <main> into <trunk>` commit (`git merge --no-ff -m "Merge <main> into <trunk>" origin/<main>`,
   which the `main_ahead_of_trunk` fix of `STATE release-fixes` makes and pushes itself) before the release PR; a conflict stops it
   with the conflicted paths. Nothing else lands on the trunk directly. In another repository a roadmap
   session commits nothing on its trunk; only its merged slice PRs land there.
2. Merges. Slice PRs (`gh pr create --base <trunk>`) and integration PRs merge with
   `gh pr merge <n> --merge --match-head-commit <oid>`, into the trunk of the repository the PR
   belongs to, the trunks the approval line names, under the standing approval that typing
   `/roadmap:run` gives. An other-repo slice's PR is created and merged from that repository's
   home. A red CI rollup is never merged: run
   `gh run rerun <id> --failed` once, and when the rollup is still red the slice is blocked.
3. Worktrees. Run creates `<worktree root>/<repo>/<id>` for the owning repository and
   `<worktree root>/<other repo>/<id>` for each other repository the approval line names, and
   `<worktree root>/<repo>/integrate-<slug>[-w<N>]`, with `git worktree add`; `<worktree root>`
   is the worktree location from the settings. A path the state file already holds is kept, in
   whichever layout it was made. It removes only those,
   by the list stored in the state file, with `git worktree remove` and never `--force`;
   never git worktree prune. `STATE worktrees remove` alone may, for a worktree on
   that list, first stop the build and test processes that hold it (never an editor, shell,
   terminal, `claude` or the calling session) and, when git has unregistered a folder it could
   not delete, delete that folder itself: only a path on the stored list, never home, the
   main checkout or an ancestor of either, never a folder holding a `.git` directory, and only
   once its branch is merged. No session deletes a worktree folder or stops a process by hand.
4. Merge-forward: `git merge origin/<trunk>` into the slice branch, resolve, run checks, push.
   Never rebase.
5. Release. `/roadmap:done` merges the trunk → main release PR by `/roadgit:release`'s own
   procedure: `release-state` (its sync refusals fixed through `STATE release-fixes`
   or proposed with a yes), the project's checks, one wait on GitHub's checks, the
   `Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?`
   question (one question for every repository to release; with several it reads
   `Release <k> repositories. Each push to main may deploy a live site. Go?`) answered in the
   user's own message. On go the other
   repositories' PRs merge first, `gh pr merge <n> --merge --match-head-commit <trunk_sha>`.
   The owning repository's PR merges last: the `Close roadmap <slug>` commit is pushed first,
   `git diff --name-only <approved sha> <new head>` must list only `docs/roadmap/` paths, one
   wait on the new head's checks, then `gh pr merge <n> --merge --match-head-commit <new head>`.
   After the merges it fast-forwards a clean main checkout (`git -C "<main checkout>" pull --ff-only`)
   and, last, may move the `prod` tag by `/roadgit:prod`'s procedure after its own
   `Move prod: ...?` question is answered go in the user's own message.

Items 1 to 3 and 5 are the roadmap's exceptions to the copied rules below: the commits in item 1 are
the only commits made on the trunk, and typing `/roadmap:run` is the standing merge approval
for the PRs that run creates, into the trunks the approval line names.

## Commit rules

- Imperative subject under 50 characters ("Add login form", not "Added"). Body only when the why isn't obvious.
- Trailers exactly as the session's git guidance specifies (`Co-Authored-By`, `Claude-Session`).
- Stage the whole `dirty` list. Do not stage anything in `risky_paths`; the probe already blocked that rung.
- If `dirty` contains a file you did not touch this session and whose diff is unrelated to the work (an editor or tool rewrote a config, a key reordered), name it and leave it out of the commit unless the user says otherwise.
- Never commit on main or on the trunk. The ladder routes a dirty tree there to `branch_then_commit`.
- A commit message, tag message or PR body that holds text from the repository (commit subjects, PR titles, file content) goes through a file: write it with the Write tool to the session's scratchpad, outside the repository so it is never committed, and pass `git commit -F "<file>"`, `git tag -a <tag> -F "<file>"` or `gh pr create --body-file "<file>"`. Text from the repository is never put inside a quoted shell argument: the shell would run the backticks and `$(...)` it can hold.
- Every path in a command goes inside double quotes (`cd "<path>" && ...`, `git -C "<path>" ...`), because a home folder can hold a space.

## Never

- `git branch -d` / `-D`, `gh pr merge --delete-branch`, `git push --delete`. Roadmap and roadgit
  never delete a feature branch after a merge. A branch delete is not this skill's job even
  when the user asks — hand it back as a plain command for them to run.
- `--squash`, `--rebase` merges, `git rebase` of any pushed branch.
- `git push --force`, `--force-with-lease`, `git reset --hard`, `git clean`, `git stash drop`, `git checkout -- <file>` on the user's work.
- Merging without the `Ready to merge <branch>?` question answered go / yes / y / merge / ok in the user's own message. `/roadgit:go` is the only other path to a merge.
- Merge a PR whose base is `main` while a trunk is configured. That is `/roadgit:release`, or
  `/roadmap:done` by its rules (item 5).
- Merge into or push `main` in a trunk repo (the ladder may only fast-forward it, through `ff_main`).
- Reporting "clean" while an open PR into the trunk exists. An open PR is never "nothing to do".
- Version or prod tags. Those are `/roadgit:vtag` and `/roadgit:prod`, explicit only; the one
  exception is the `prod` move `/roadmap:done` makes by `/roadgit:prod`'s procedure after the
  user answered go to its `Move prod: ...?` question (item 5), whose
  `git push -f origin refs/tags/prod:refs/tags/prod` is the only force-push a roadmap command
  makes.
- Never switch to, commit in, or follow the trunk into home while home is dirty; the `/roadgit` fold into a dirty home is the user's, typed, never a roadmap session's.
- Never `git worktree add` outside the paths a roadmap manifest's approval line names. Those
  paths include the other-repository homes it names as missing, which `/roadmap:run` §6 creates
  in that repository with `git worktree add "<home>" <trunk>`. The one
  exception is home (`<worktree root>/<repo>/<trunk>`), which `/roadmap:intake` §4 creates with
  `git worktree add "<home_path>" <trunk>` before any manifest exists, after the user's yes.
- Never `git worktree prune`, with no exception.
