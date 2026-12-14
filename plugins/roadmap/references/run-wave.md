# Run: the wave

Part of `/roadmap:run`: this file holds §3, §10, §12, §13 and §14 of the run skill.
The index in the run skill names the file that holds each section.
Read this file when that index or the `next:` line of `brief` sends you to one of its sections.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the run skill;
write `STATE` out in full in every command you run.

## 3. Baseline, once per wave

In home (`<home>`) on the trunk `<trunk>`, before any worktree of the wave exists: on the first run, and at each
wave boundary (§13). Skip it when the Log already holds a `baseline:` line for wave `<N>` (a
resume).

Before the command, run `STATE baseline reuse`: after a landed integration at a wave boundary (§13), the tip's run
of the integration may already be this baseline, and the script then takes it. It never fails: it returns
`reused` and a reason. `reused: true`: the baseline is taken; make the bookkeeping commit and skip the command
below. `reused: false`: run the baseline as follows.

```
cd "<home>" && <setup-checks> > <scratchpad>/baseline-w<N>.txt 2>&1; code=$?; STATE baseline capture --from <scratchpad>/baseline-w<N>.txt --exit "$code"
```

One Bash call, so `--exit` gets the check's own exit status.
`<setup-checks>` is the header's `setup-checks` value. A non-zero exit is expected when the
trunk already has failures: keep going. `baseline capture` stores the failing test ids in the
header's `baseline-failures` and logs the count; make the bookkeeping commit. An empty
`setup-checks`: skip the baseline and say `No setup-checks; baseline skipped.`
An `error` that the check command could not start (exit 126, 127 or 9009, or the shell's
`command not found` / `is not recognized` line, or the Windows Store `python` stub's
`Python was not found` line) records nothing: stop before dispatching, the
wave's stop (§15). Run `log "wave <N> blocked: check command could not start"` (never a
`baseline:` line), make the bookkeeping commit, print this one line, and never rewrite the
command yourself:

```
The check command `<setup-checks>` could not start: `<word>` is not installed here. Fix: install it or correct setup-checks (the state tool's `set header "setup-checks=<command>"`), for example `python3`, then type /roadmap:run again.
```

`<word>` and the example come from the error; drop `, for example ...` when it names none,
and write `could not start (exit <code>).` when it names no word.
The next `/roadmap:run` finds no `baseline:` line for the wave and runs §3 again.

## 10. Integrate policy, in its own worktree

Integration starts after the wave's last owning-repo lead has reported, with every
owning-repo slice PR of the wave open and green (§9 step 2). Other-repo slices of the wave are
not waited for: they never enter the integration branch, keep their per-slice path, and
dispatch once their dependencies are merged (for a dependency on an owning-repo slice of the
same wave, after the integration PR lands); the wave boundary (§12 compile, next-wave planning)
still waits for every work slice of the wave to be merged. Home stays on the trunk `<trunk>` for the
bookkeeping commits and the compile, so integration happens in a dedicated worktree; it runs
under the standing approval and does not stop before landing.

1. **Record first.** `STATE integrate order` returns
   `branch, worktree, order, trunk, wave`. Run
   `STATE set header integration-worktree=<worktree>` and the bookkeeping commit
   before the worktree exists, so the stored list names it. Every step of the integration is a Log line
   the script writes (`STATE integrate step <N> <kind> [<id>]`; `log` refuses a text that starts
   `integration `), each in the bookkeeping commit of its step: `integrate step <N> started` here, unless
   `STATE integrate steps` already shows `started: true` (a re-entry), in the same commit.
2. **Create.** `cd "<home>" && git fetch origin && git worktree add "<worktree>" -b <branch> origin/<trunk>`.
   A branch that survived an interrupted run: `git worktree add "<worktree>" <branch>`, no `-b`.
   A worktree already registered at that path on that branch is adopted as is. Then set it up
   as §6 step 3 does for a slice (`setup-install`, the `.env` copy and its `info/exclude` line); it gets no port.
3. **Merge every slice, then run the checks once.** Per id in `order`, in turn:
   `integrate step <N> merging <id>`, `cd "<worktree>" && git merge --no-ff <that slice's branch>`, then
   `integrate step <N> merged <id>`; one bookkeeping commit per merge holds its steps. A branch that is already an
   ancestor of the integration branch is not merged again. Run no checks between two clean merges: the next merge
   follows at once.
   A conflict merging `<id>` goes first to the cut's resolution, then, if that does not take it, to the
   integrator. A merge that needed a resolution (a `--via` merge, or the integrator's after a conflict) gets its own
   run of the checks before the next merge, under the red-check rule (§9):
   `cd "<worktree>" && <setup-checks> > <scratchpad>/integrate-w<N>-<id>.txt 2>&1; echo "exit $?"`, then
   `integrate step <N> checks-passed <id>` or `checks-failed <id>`, and the bookkeeping commit.
   `STATE integrate steps` lists such a merge under `needs_checks` until its run passes (`next` is `checks`). A new red there goes to the integrator.
   After the last merge, run the checks once at the tip, in the worktree on its branch, in one Bash call:

   ```
   cd "<worktree>" && <setup-checks> > <scratchpad>/integrate-w<N>-tip.txt 2>&1; code=$?; cd "<home>" && STATE integrate tip --from <scratchpad>/integrate-w<N>-tip.txt --exit "$code"
   ```

   then the bookkeeping commit. `integrate tip` judges the run in place of the red-check rule's comparison: it subtracts
   the flaky ids of every slice of the wave, records the known ones, and writes `tip <sha> passed` or `failed`.
   An `error` that the check command could not start is the §3 stop, as today.
   An `error` that the worktree holds uncommitted changes is a stop (§15): print the paths it names; never commit,
   stash or discard them yourself. Nothing was written, so no bookkeeping commit follows.
   A tip that passed: step 4. A tip that failed: follow `next` of `STATE integrate steps` (the loop below).
   **A resume** (a re-entry, a compaction, the integrator's restart of §11.1) runs `STATE integrate steps`. When
   `detached` is true, run `cd "<worktree>" && git checkout <branch>` first. Then follow `next`: `merge` (the next id of
   `order` not yet in), `checks` (the checks of a merge in `needs_checks`), `tip` (the tip run above), `probe`,
   `integrator`, `land` (step 4), `close` (step 5), `blocked`; null: nothing is left.
   - **The search.** While `next` is `probe`, `integrate steps` gives `probe_at`, a commit of the integration
     branch. Probe it in one Bash call, so `--exit` gets the run's own status: check it out with
     `cd "<worktree>" && git checkout --detach <probe_at sha>`, run the checks into
     `<scratchpad>/integrate-w<N>-probe.txt`, go back with `cd "<worktree>" && git checkout <branch>`, and judge it
     in `<home>` with
     `STATE integrate probe --at <probe_at sha> --from <scratchpad>/integrate-w<N>-probe.txt --exit "$code"`:

     ```
     cd "<worktree>" && git checkout --detach <probe_at sha> || exit 1; <setup-checks> > <scratchpad>/integrate-w<N>-probe.txt 2>&1; code=$?; git checkout <branch> || exit 1; cd "<home>" && STATE integrate probe --at <probe_at sha> --from <scratchpad>/integrate-w<N>-probe.txt --exit "$code"
     ```

     A checkout that fails ends the call before any run is judged. Then the bookkeeping commit. Never judge a probe
     yourself: the script does, and names the next `probe_at`, or the culprit.
   - **After the search,** `next` is `integrator`: write the problem with
     `STATE integrate problem --to <scratchpad>/integrate-w<N>-problem.md` (the tip's failing ids, the culprit, every
     probe), then the integrator as below. After its `done`, `next` is `tip`: run the tip again.
     `next` is `blocked` (the same ids red after two integrator rounds, or a third search): the wave is blocked as in
     step 3.4 below: write `integration: <failing ids>` with the Write tool to `<scratchpad>/blocked-<id>.txt` and run
     `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"` on the culprit's slice, or on the last
     merge's when none is named; the bookkeeping commit; it is a stop (§15).
   - **The cut's resolution.** A pair of slices that conflicted at a cut was resolved there, by the cut agent or
      by the owner's answer, and it is not resolved a second time. On a conflict merging `<id>`, run
      `STATE integrate carried <id>`; it returns `{id, tips: [{slice, tip, whole}]}`: the cut tips
      (the `base-sha` of a later slice of the wave, when that is a merge commit) that hold a commit of `<id>`'s
      own work, in the merge order of the wave. A tip that holds none of `<id>`'s work, and a tip of a slice
      outside the wave, is not offered. With no tip, go to the integrator at once.
      1. Take the first tip. `cd "<worktree>" && git merge --abort`, then `git merge --no-ff --no-edit <tip>`.
      2. Clean: `STATE integrate step <N> merged <id> --via <slice>`, run the checks as
         above, and go on with the next id in `order`. A tip with `whole` false is merged the same way, and
         then `<id>` is merged again: that merge brings only what `<id>` gained since the cut, and a conflict
         there is a new one, which goes to the integrator.
      3. Not clean: `git merge --abort`, merge `<id>` again, and go to the integrator as below; the tips
         that follow are not tried.
      A tip that conflicts too is no failure: `integrate carried` still lists it, and the orchestrator falls back to the integrator.
   1. Write the problem to `<scratchpad>/integrate-w<N>-problem.md`. A conflict: the pair of
      slices (the one just merged and the earlier one whose files it touches) and the
      conflicted paths (`git diff --name-only --diff-filter=U`); leave the merge in progress.
      A failure of a resolved merge's own run: the failing test ids and that merge. A failed tip: the file
      `STATE integrate problem` wrote, so write nothing by hand.
   2. `STATE kickoff integrator --problem-from <scratchpad>/integrate-w<N>-problem.md --prompt-to <runfiles>/integrator-w<N>.md`,
      for a conflict `STATE integrate step <N> conflict <id>` (a failure is the
      `checks-failed` step or the failed `tip` line already written), `STATE agent start integrator-w<N> --role integrator --subject <N>`, then
      `Agent({name: "integrator-w<N>", prompt: <its prompt>})`. Pass
      `model: <roles.integrator from models show>` on this Agent call; when it is null, pass no `model`.
   3. `<reply>` is the report file its reply names (§9); run
      `STATE report <reply> --kind integrator`.
   4. `status: done`: `STATE agent end integrator-w<N> --outcome done --from <reply>`, follow
      `next` of `STATE integrate steps` (the checks of the merge it resolved, or the tip after a fix).
      `status: blocked`: the wave is blocked. Run
      `STATE agent end integrator-w<N> --outcome blocked --from <reply>` (the script writes the
      reply's concerns into the Log line, so they never pass through a shell line),
      then write `integration: ` and its `concerns` with the Write tool to `<scratchpad>/blocked-<id>.txt` and run
      `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"` on the slice whose merge failed, and the
      bookkeeping commit; it is a stop (§15). Nothing is pushed.
      A reply the script refuses, or none: `agent end integrator-w<N> --outcome no-report` and the
      restart of §11.1 (`--cause no-report`, counted); a second one blocks the wave as above, with
      `set slice <id> blocked="integration: no usable report"`.
4. **Land.** `cd "<worktree>" && git push -u origin <branch>`, then
   write the body (the slices in order, each with its PR number) with the Write tool to
   `<scratchpad>/integrate-w<N>-body.md` and run
   `cd "<home>" && gh pr create --base <trunk> --head <branch> --title "Integrate roadmap <slug> wave <N>" --body-file "<scratchpad>/integrate-w<N>-body.md"`,
   then `STATE integrate step <N> opened --pr <n>` and the bookkeeping commit.
   Text from the repository is never put inside a quoted shell argument: the shell would run the backticks and `$(...)` it can hold.
   Its checks follow the CI rule (§9, "The CI rerun" in `run-loop.md`) with the integration PR's number and its head
   (`gh pr view <n> --json headRefOid`, which must equal `git -C "<worktree>" rev-parse HEAD`);
   still red after one rerun blocks the wave as in step 3.4. Green:
   `gh pr merge <n> --merge --match-head-commit <head oid>` (never `--squash`, `--rebase`,
   `--delete-branch`), `cd "<home>" && git pull --ff-only`,
   `STATE integrate record --pr <n>`, `STATE gates ready` (§5, each
   returned line printed), and the bookkeeping commit.
5. **Close the slice PRs**, each with the number `pr-check` returned for it:
   `gh pr close <m> --comment "Merged into <trunk> via the integration PR #<n>"`. A close,
   never a merge, never `--delete-branch`. A re-entry whose `integrate steps` gives `next: close` goes to this step directly: no
   push, no `gh pr create`, no merge again. After the last one, `STATE integrate step <N> closed`
   and the bookkeeping commit. A re-entry whose `integrate steps` lists a `closed` step closes nothing again.

The integration worktree stays until worktree removal takes it off the stored list.

## 12. Compile (librarian)

After an integration PR lands (§10 step 4), or after a wave's last per-slice merge, run
`status`. When `wiki.present` is true and `wiki.raw_notes` is above 0:

1. `STATE kickoff librarian --prompt-to <runfiles>/librarian-w<N>.md`, `STATE agent start librarian-w<N> --role librarian --subject <N>`,
   then `Agent({name: "librarian-w<N>", prompt: <its prompt>})`.
   Pass `model: <roles.librarian from models show>` on this Agent call; when it is null, pass no
   `model`. The librarian works in home (`<home>`) on the trunk `<trunk>` and commits
   `Compile <author> <slug>` under the compile lock. Until it reports, nothing else commits in
   home: `set` and `log` calls still run, their bookkeeping commit waits.
2. `<reply>` is the report file its reply names (§9); run
   `STATE report <reply> --kind librarian`.
3. `status: done`: `STATE agent end librarian-w<N> --outcome done --from <reply>`,
   `cd "<home>" && STATE trunk push`, then
   `log "compiled <notes> notes"` with the count of raw notes it compiled, one
   `log --from "<scratchpad>/compile-note.txt"` per collision it lists, the file written with the Write tool to
   hold `compile note: <text>`, one
   `log --from "<scratchpad>/skipped.txt"` per entry of the report's `skipped` list, the file written with the Write tool to
   hold `raw note skipped: <note> (<reason>)` (notes
   left unfiled because they fail validation; absent or `none` means none), and the
   bookkeeping commit. Keep the `skipped` entries for the quiescence report (§15).
4. `status: blocked`: push the `Compile` commits it made, if any (`cd "<home>" && STATE trunk push`),
   `STATE agent end librarian-w<N> --outcome blocked --from <reply>` (the script writes its
   collisions, or its skipped notes, into the Log line), make the bookkeeping commit, and continue.
   A reply the script refuses, or none: `agent end librarian-w<N> --outcome no-report` and the restart
   of §11.1 (`--cause no-report`, counted); a second one is `log "librarian blocked: stopped twice"`.
   Compile is never a run stop; the raw notes wait for the next librarian.

Home dirty after its report outside `docs/roadmap/` (`git status --porcelain`): log the paths
and leave them; never commit them.

## 13. Wave boundary

When `status` says `wave_done` and `last_wave` exceeds `wave`, after §12:

1. The memory command: each wave boundary is a memory checkpoint. Run `memory show`.
   `none`: continue. `slash`: invoke that command once; if it errors, log
   `memory command failed: <why>` and continue. `shell`: run `memory run`; report a failure in
   one line and continue. The memory command never blocks the run. Give the Bash call that
   runs `memory run` a timeout of 330000 ms: the command may take up to 300 s, longer than a
   Bash call waits by default. Say what it did. Then write it at once:
   `STATE mark memory-w<N>`, whatever its result. A re-entry whose `status` shows
   `memory-w<N>` in `marks` does not run the memory command again.
2. `STATE worktrees remove`. It removes, by the stored list only, every worktree
   whose work is in `origin/<trunk>` (an other-repo slice's: in that repository's trunk,
   removed from its home) and whose tree is clean, with `git worktree remove` and
   never `--force`. First it stops the processes that still hold the worktree: listeners on
   the slice's port and the build and test tools (node, npm, vite, vitest, python, pytest, a
   headless browser) whose command line names it, never an editor, a shell, a terminal,
   `claude` or this session. When git has unregistered a folder it could not delete (a
   locked file on Windows), it deletes the folder itself, under its guards (on the stored
   list, not home or the main checkout, no `.git` directory, merged). It logs each removal
   once and each stop as `stopped <name> pid <n> in <path>`; print
   `Stopped <name> (pid <pid>) in <path>.` per entry of its `stopped` list. Log each skip
   other than `absent` as `kept worktree <path>: <reason>` (`repo missing`,
   `outside the worktree folder <root>`, `cut in progress`, `protected: ...`, `not merged`, `dirty`,
   `leftover kept: ...`, `git refused: ...`, `locked: <path>`); the quiescence report names
   them, a `locked:` one with the path that would not delete and, when named, the process
   holding it. An `outside the worktree folder` one lies outside the worktree folder set at install, and is never
   touched: the user removes that folder by hand, or sets `worktree_root` back. A kept integration worktree drops off the stored list when the next wave
   records its own (§10 step 1): name it in the report for the user to remove.
3. `STATE todo tick <id>` for each slice merged this wave.
4. `STATE set header wave=<N+1>`, `log "wave <N+1> started"`, and one bookkeeping
   commit that also adds TODOS.md:
   `git add docs/roadmap TODOS.md && git commit -m "Update roadmap <slug>" && STATE trunk push`.
5. Follow `references/planning.md` from step 3 for the new wave: step 3 re-checks the early plans first and waits for an early planner still running. A slice the user marked
   `sit_in` prints its sit-in block (planning step 4): that is the one wave-boundary stop, for
   that slice only; the others plan unattended. Planning step 6 derives and prints the
   manifest and, under `running`, does not stop unless `needs_approval` is true (a wave named a
   repository `approved-repos` lacks: the approval record, §2). Print its `approval_line` as
   the record of the worktrees this wave adds: the standing approval covers later waves in the
   repositories it already approved, so nothing waits.
6. §3 baseline for the new wave, then §9 dispatching.

The boundary is a log line and a board update, never a line for the user to type. A resume
that finds the new wave's slices still `triaged` re-enters here at step 5.

## 14. Tail

When every work slice of every wave, in every repository, is merged or parked (`wave_done`,
and `last_wave` equals `wave`), after §12:

1. `STATE worktrees remove`, stops printed and skips logged as in §13 step 2.
2. Follow `references/tail.md` steps 1 to 8: the Success criteria checks under the red-check
   rule, `todo tick` per merged slice, the changelog entry, the raw note, `rules retire`,
   `set header status=merged` and `gates ready`, the commit, and the memory command (`memory show`),
   which never blocks the run. A red
   check there is a stop (§15) whose line to type is `/roadmap:done`.
3. `STATE board stop` and the bookkeeping commit. The board stops here so no server
   outlives the run; the chat carries the release text. When `standing_go.spoken` is true, also
   run `STATE go spoken --end`.
4. Print the release stop of `references/tail.md` step 9, with its close lines and its
   `Next:` block, and end the turn. That step also prints, from `repos list`, one `Release <name>:` line per other
   repository whose trunk is not main and that received a merge this roadmap (a `merged <id>`
   Log line for one of its slices): `/roadmap:done` releases those too.

A tune round's wave lands here as well: once it is merged, the tail runs again and the
roadmap is back at `merged`, its release stop naming the tune round.
