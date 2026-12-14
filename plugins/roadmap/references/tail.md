# Tail: from the last merge to the release stop

Run follows this file when every repo slice of every wave is merged or parked, after the last
compile and the last worktree removal, and again after each tune round's wave. `/roadmap:done`
follows it for an orphaned tail. The tail ends at status `merged`: the user looks at the
result, then types `/roadmap:done` (the whole close: release, main checkout pull, prod tag
question, close) or `/roadmap:tune` (one more round).

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the
skill you follow, run through Bash
from home (`cd "<home>" &&`). Every subcommand prints JSON; `{"error": ...}` means stop and show
it. Write `STATE` out in full in every command you run. The bookkeeping commit is, on the
trunk `<trunk>` from home (`<home>`), with the trailers `git-rules.md` names:
`git add docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push`.

1. **Checks.** From home on the trunk, run `git pull --ff-only`. Then run every line of the
   Success criteria section of `docs/roadmap/<slug>.md`: `- checks:` first, then each slice's
   verify command. Save each output to a scratchpad file, with its exit status in the same
   Bash call (`<command> > <file> 2>&1; echo "exit $?"`).
   - A non-zero exit: run `STATE baseline compare --from <file> --exit <code> --record`. Only the
     `new` ids are red; `known` ones are recorded under `## Flaky` and the tail continues. A
     non-zero exit whose output yields no failing id at all counts as new.
   - An `error` that the check command could not start: run
     `STATE log "tail blocked: <command> could not start"`, make the bookkeeping commit, and
     stop with one line naming the command and the error's fix; never rewrite the command
     yourself. For the `- checks:` line the fix is the header's `setup-checks`
     (`STATE set header "setup-checks=<command>"`), which also rewrites that `- checks:` line.
     The line to type once it is fixed is `/roadmap:done`.
   - Red: write `tail blocked: <new ids>` with the Write tool to `<scratchpad>/tail-blocked.txt`, run
     `STATE log --from "<scratchpad>/tail-blocked.txt"`, make the bookkeeping commit,
     and stop with the output. The owner is the user; the line to type once it is fixed is
     `/roadmap:done`.
   - A `- manual smoke:` line is not run. Keep its items for the report after step 9.
2. **TODOS.** Run `STATE todo tick <id>` for each merged slice. A slice already
   ticked at a wave boundary prints `"ticked": false`; that is fine. Parked slices stay
   unticked.
3. **Changelog.** `changelog` in `STATE status` names the repo's changelog, when it
   keeps one. When it names one, add one entry to
   that file: the roadmap slug, the slices merged with their PR numbers, the integration PRs,
   relaunches per slice, the slices left parked, and the flaky ids from `## Flaky`. When it is
   null, the repo keeps none: write no entry and create no file. Once the entry is written, run
   `STATE mark tail-changelog --value <the changelog's path>` at once. When `marks` in `STATE status`
   already holds `tail-changelog` (a re-entry), the entry is there: do not write it again.
4. **Raw note.** With a repo wiki (`wiki.present` in `STATE status`), leave the
   matching raw note at the same moment. Create it only with this command:

   ```
   STATE wiki compile --wiki <home>/docs/wiki newnote --author roadmap-<slug> --slug <two-to-four-kebab-words>
   ```

   `STATE wiki compile` runs the roadwiki plugin's script, the one run's preflight `wiki` row
   printed. Fill the note with what the changelog
   entry records (step 3's items, also when the repo keeps no changelog file): relaunches,
   parked slices, lessons. Delete the blocks you did not use and set
   every `as_of`. Once it is filled, run `STATE mark tail-note --value <the note's path>` at once.
   When `marks` in `STATE status` already holds `tail-note` (a re-entry), the note is at that
   path: do not create another.
5. **Rules.** Run `STATE rules retire`. It passes this roadmap's slug, the one of its state
   file, and removes only this roadmap's line from the "Roadmap sessions" section of
   `CLAUDE.md`: a teammate's roadmap line stays. When no other roadmap's line is left, it keeps
   only the `(permanent)` lines. A lesson from this run that should outlive it (a rule a lead
   broke, a gate found late) goes into the user's own permanent sections of `CLAUDE.md` as one
   line; say which line you added.
6. **Status.** Run `STATE set header status=merged`, then `STATE log "merged"`,
   then `STATE status --write-map` for the final map. Setting `merged` regenerates
   `docs/roadmap/<slug>.you.md` with its close lines. Then `STATE gates ready`:
   gates waiting for the merge (every `release` gate by default) turn ready now; print each of
   its `lines` (`Ready for you now: <title> — <instruction file>`) once.
7. **Commit.** Run `STATE tail paths --note <raw note from step 4>`, the path the `tail-note`
   mark in `marks` holds (no `--note` when there is no such mark: step 4 wrote none). It prints `paths`, the paths of this commit that exist, and `command`, the
   `git add` of exactly those. On the trunk `<trunk>` from home (`<home>`), run that `command`
   as printed, then commit:

   ```
   <command> && git commit -m "Update roadmap <slug>" && STATE trunk push
   ```

   Never write the list by hand: one missing path makes `git add` refuse the whole list, and
   the commit never happens. Roadmap guarantees three paths here: `docs/roadmap` (the state file and
   `docs/roadmap/<slug>.you.md`), `CLAUDE.md` (step 5 writes it) and `TODOS.md` (intake's
   `todo add` wrote it). It guarantees neither the repo's changelog file, when it keeps one,
   nor the note: `paths` holds each only when it exists. `skipped` names every path left out,
   with why (`missing`, or `ignored` by `.gitignore`). When the trunk `<trunk>` is not main,
   this commit reaches main at the release `/roadmap:done` runs.
8. **Capture.** After the step 4 note exists, the memory command (`STATE memory show`,
   `STATE memory run`). Run `memory show`. `none`: continue. `slash`: invoke that command
   once; if it errors, log `memory command failed: <why>` and continue. `shell`: run
   `memory run`; report a failure in one line and continue. The memory command never blocks
   the run. Give the Bash call that runs `STATE memory run` a timeout of 330000 ms: the
   command may take up to 300 s, longer than a Bash call waits by default. It is the one
   memory step a roadmap command takes here.
   Say what it ran and its result. Then run
   `STATE log "captured <result>"` and make the bookkeeping commit, so a re-entry can
   tell the capture ran.
9. **Release stop.** Print this block, filled in:

   ```
   Roadmap <slug> is on <trunk>: <n> slices merged, integration PR #<pr>, wiki compiled (<k> notes), <w> worktrees removed, TODOS ticked.
   Release gate: <gate id> — <done-when>
   When it matches: /roadmap:status tick <gate id>, then /roadmap:done
   Look at the trunk <trunk> first (<preview-url>), then choose one of the two ways under Next.
   /roadmap:done is the whole close: the release, the main checkout's pull, the prod tag question, the close. /roadgit:release and /roadgit:prod are not needed for a roadmap.
   Instructions: docs/roadmap/<slug>.you.md
   ```

   The block offers no choice and names no folder: the `Next:` block printed after it is the
   one statement of the choice, tune or done, each with its folder.

   Fill it in from the state file:
   - `<n>` counts the merged work slices, in this repository and in the others.
   - `<pr>` is the integration PR from the Log's `integration PR #<pr> merged` line. Several
     waves give several: write them all, `#74, #81`. Drop `integration PR #<pr>, ` when the
     policy was per-slice throughout.
   - `<k>` sums the Log's `compiled <notes> notes` lines. Drop `wiki compiled (<k> notes), `
     when the repo has no wiki.
   - `<w>` counts the Log's `removed worktree` lines.
   - After a tune round, the first line ends `, tune round <n>.` with the header's `tune-round`.
   - Print one `Release gate:` line per open `release`-kind gate. When the header has a
     `preview-url`, append ` Preview: <preview-url>.` after the done-when.
   - Several open release gates: the third line ticks each in turn,
     `When it matches: /roadmap:status tick <a>, /roadmap:status tick <b>, then /roadmap:done`.
   - No open release gate: drop the `Release gate:` and `When it matches:` lines.
   - No `preview-url`: the close line reads `Look at the trunk <trunk> first, then ...`.
   - The trunk is main: the second line reads `Trunk is main; the merges above were the release.`,
     and the whole-close line reads `/roadmap:done is the whole close: the main checkout's pull, the prod tag question, the close. /roadgit:prod is not needed for a roadmap.`

   Under the block, one line per other repository from `STATE repos list` whose
   trunk is not main and that received a merge this roadmap (a `merged <id>` Log line for one
   of its slices):

   ```
   Release <name>: /roadmap:done releases its trunk <trunk> to main too (home <home>)
   ```

   An other repository whose trunk is main gets no line: its merges were its release. With
   such lines, `/roadmap:done` asks one release question for every repository and merges
   this one last, with the close. `/roadgit:release`, typed by hand in any of these homes, stays
   valid: `/roadmap:done` sees a release already made and skips it.

   After the block, list any `- manual smoke:` items from step 1 as a checklist to walk before
   `/roadmap:done`, every parked slice whose `wiki_notes` is above 0 as
   `<id>: N raw notes on its branch, unmerged`, and each entry of the last librarian report's
   `skipped` list (run §12) as `Raw notes skipped: <note> (<reason>)`. Then `Next:` and, under it, the `text` of
   `STATE kickoff next` (at `merged` it offers two separate choices, `/roadmap:tune` or
   `/roadmap:done`, each with what it does, a `Folder` line naming where to open the clean
   session and a `Type:` line, then one `Yours first:` line per ready gate). Then
   end the turn.
