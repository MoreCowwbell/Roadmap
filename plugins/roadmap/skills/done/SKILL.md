---
name: done
description: The release and the close of a roadmap, in one command, from any checkout of the repo; /roadgit:release and /roadgit:prod are not needed. At merged it prepares each trunk that is not main by /roadgit:release's own procedure (the probe, whose sync refusals it fixes itself through release-fixes or proposes with a yes, the project's checks, the trunk (<trunk>) to main PR, one wait on GitHub's checks), skips a release already made by hand, and asks one release question for every repository; nothing reads released before that go, and a no leaves the roadmap at merged. An open task due before the review holds it, so it prints the first closing message and stops (later <id> moves an advisory task after the release). Before the question it syncs TODOS.md and commits it with docs/roadmap; the question lists each open release check, and its go ticks them. On go it merges the other repositories first, then closes the owning one - the final map, status released, the board frozen on the final view, the instruction file deleted, the Close roadmap <slug> commit on the trunk (<trunk>) - verifies that commit adds only docs/roadmap, waits once on its checks and merges the release PR pinned to it, so main holds the closed roadmap; then it fast-forwards the main checkout, removes home when intake created it, clears the roadmap marker, prints the closing message with the tasks left for after the release, names what it kept (worktrees, a main checkout not pulled), and last asks /roadgit:prod's own question to move each released repository's prod tag. Every step checks before acting, so typed again it resumes, the release merge included. When /roadmap:run died after the last merge it first finishes the orphaned tail. Triggers on /roadmap:done. User-invoked only.
disable-model-invocation: true
---

# /roadmap:done — release and close

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

The user looked at the merged result and is satisfied. This command releases what the roadmap
merged and closes the roadmap: the work and the closed state file on main, the main checkout
pulled, the board frozen on the final view until its tab closes, no marker, and the tasks left
for after the release in `TODOS.md`. It names what it leaves: a worktree it could not remove,
a main checkout it did not pull. Last, it offers to move the `prod` tag. It also finishes an orphaned tail:
a `/roadmap:run` that died after the last merge. It is the whole close: `/roadgit:release` and
`/roadgit:prod` are not needed for a roadmap. Typed by hand they stay valid; §3 step 1 sees a
release already made and skips it.

It may be typed from any checkout of the repo: `locate` finds home through the marker. Every
script and git call then runs as `cd "<home>" && ...`. Scripts:
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>` through Bash.
Every subcommand prints JSON; `{"error": ...}` means stop and show it. Name home and trunk
with their path and branch in every line you print: `home (<home>)`, `the trunk <trunk>`.
The bookkeeping commit is, on the trunk `<trunk>` from home (`<home>`), per
`references/git-rules.md`:
`cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`.

A command you can run is run when it is safe and proposed with `yes` when it carries a
warning; it is printed for the user to type only when it needs the user's hands (a login, a
secret, a browser). The Never list below bounds it.

## 1. Where are we

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

- `{"error": "no open roadmap in this repository"}`: say
  ``No open roadmap in this repo. Start one with `/roadmap:intake`.`` and stop.
- `status` is `released` and `close_incomplete` is false: say `Roadmap <slug> is closed.` and
  stop. `locate` also reads the state file on `origin/<trunk>`, so a roadmap closed on a
  `dev` trunk reads as closed from the main checkout. The prod tag question is not asked
  again: the user types `/roadgit:prod` in the main checkout.
- `status` is `released`, `close_incomplete` is true and `release_pending` is true: the close
  commit is pushed and the release merge is not. Read the state file's Log
  (`<home>/docs/roadmap/<slug>.md`): its last
  `released <trunk> to <main> PR #<n> approved at <sha>` line names the release PR and the
  approved sha. After the home check below, run §4 step 3 (the status is `released`, so only
  its board and `kickoff next` parts act, each with its own check), then go to §4 step 6 with
  them, then the steps after it. No such line (the release was made by hand and only the close commit is
  ahead of main): treat it as the next case.
- `status` is `released` and `close_incomplete` is true: a close stopped part way. After the
  home check below, go straight to §4, without the header-status branch; each step there
  checks before it acts. When `home_ok` is false, §4 step 8 already removed home and only §4
  step 9 is left: run it from this checkout, then the end of the close and §5.
- `home_ok` is false at any other status: say `Home (<home>) is missing.` and stop.

**Not from inside home.** When `home_ok` is true, read `home_created` from
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status --no-gh`
(read-only). When it is true and this session's working folder (`pwd -W` in Git Bash, `pwd`
elsewhere) is home (`<home>`) or a folder inside it, stop before anything else acts, with:
`Type /roadmap:done from the main checkout, <main checkout path>: the close removes this folder.`
`<main checkout path>` is the status payload's `main_checkout`, the parent folder of
`git -C "<home>" rev-parse --path-format=absolute --git-common-dir`. Windows cannot delete a
folder a process sits in: §4 step 8 would leave an empty folder that is no checkout.

Then:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status
```

One line: `Roadmap <slug> · <status> · <counts> · next <next_command>`. Then by the header
status:

- `running` and every work slice of every wave, in every repository, is `merged` or
  `parked`: an orphaned tail, §2.
- `merged`: §3, then §4 and §5.
- `intake`: refuse with ``Finish `/roadmap:intake` first.``
- `tuning`: refuse with ``Tune round <tune_round> is in progress: `/roadmap:run` builds it, then `/roadmap:done`.``
- Anything else: refuse with ``/roadmap:run is not finished: <slices and statuses>``, naming
  every work slice that is not `merged` or `parked` by title, with its status. Nothing below
  runs.

## 2. The orphaned tail

The same steps as run §14, in the same order:

1. **Compile (librarian)**, exactly as run §12, when `wiki.present` is true and
   `wiki.raw_notes` is above 0:
   `roadmap_state.py kickoff librarian --prompt-to <runfiles>/librarian-w<N>.md`, where `<runfiles>` is the
   `dir` of `roadmap_state.py runfiles`, `roadmap_state.py agent start librarian-w<N> --role librarian --subject <N>`,
   then `Agent({name: "librarian-w<N>", prompt: <its prompt>})`
   with `<N>` the status payload's `wave`. Pass `model: <roles.librarian from models show>` on
   this Agent call (`roadmap_state.py models show --slug <slug>`; `references/models.md`); when it is null,
   pass no `model`. Until it reports, nothing
   else commits in home (`<home>`). `<reply>` is the report file its reply names, as run §9 says
   (a reply that holds the block itself: save it with the Write tool to
   `<runfiles>/report-librarian-w<N>.md`); run `roadmap_state.py report <reply> --kind librarian`. `status: done`:
   `roadmap_state.py agent end librarian-w<N> --outcome done --from <reply>`,
   `roadmap_state.py trunk push`, `log "compiled <notes> notes"`, one
   `log --from "<scratchpad>/compile-note.txt"` per collision it lists, the file holding
   `compile note: <text>`, one
   `log --from "<scratchpad>/skipped.txt"` per entry of its `skipped` list, the file written with the Write tool to hold
   `raw note skipped: <note> (<reason>)` (never a quoted argument: rule 9 of `rules.md`), and the
   bookkeeping commit. Name each skipped note in the release stop as
   `Raw notes skipped: <note> (<reason>)`.
   `status: blocked`: push the `Compile` commits it made, if any (`roadmap_state.py trunk push`),
   `roadmap_state.py agent end librarian-w<N> --outcome blocked --from <reply>` (the script writes its
   collisions into the Log line), make the bookkeeping commit, and continue. A reply the script refuses,
   or none: `agent end librarian-w<N> --outcome no-report`, and one more `agent start` with
   `--cause no-report` for a second try; a second failure is `log "librarian blocked: stopped twice"`.
   Compile never stops the tail.
2. `roadmap_state.py worktrees remove`. It removes, by the stored list only, every worktree
   whose work is in `origin/<trunk>` and whose tree is clean, first stopping the build and
   test processes that still hold it, and deletes a folder git no longer lists under its
   guards; it logs each removal and each stop. Print `Stopped <name> (pid <pid>) in <path>.`
   per `stopped` entry. Log each skip other than `absent` as `kept worktree <path>: <reason>`
   and name it in the report; a `locked:` reason names the path that would not delete and,
   when named, the process holding it. An `outside the worktree folder <root>` one is never touched:
   the user removes that folder by hand, or sets `worktree_root` back.
3. Follow `references/tail.md` steps 1 to 8: the Success criteria checks under the red-check
   rule and `close facts`, `todo tick` per merged slice, the changelog entry, the raw note, `rules retire`,
   `set header status=merged` and `gates ready`, the commit, and step 8, the memory
   command: Run `memory show`. `none`: continue. `slash`: invoke that command once; if it
   errors, log `memory command failed: <why>` and continue. `shell`: run `memory run`; report
   a failure in one line and continue. The memory command never blocks the run. Give the Bash
   call that runs `memory run` a timeout of 330000 ms: the command may take up to 300 s, longer
   than a Bash call waits by default. A red check
   there stops the tail; the line to type
   once it is fixed is `/roadmap:done`.
4. Print the release stop of `references/tail.md` step 9: the lines about raw notes, then the
   `text` of `roadmap_state.py kickoff next` word for word, and end the turn. The user looks at
   the result first; `/roadmap:done` typed again releases and closes.

## 3. Release, per repository

First finish the tail steps a dying session may have skipped (the header status is still
`merged` here, so nothing is released in this repository yet):
- `git status --porcelain docs/roadmap/<slug>.md` prints a line: the state file is
  uncommitted (a dying tail, or the release checks §3 step 6 ticked and the Log lines of other
  repositories it merged before a stop). Make the commit of `references/tail.md` step 7 (`Update roadmap <slug>`).
- The Log has no `captured` line: follow `references/tail.md` step 8, which runs
  the memory command (`memory show`, as in §2 step 3) and logs `captured <result>`.

**The hold.** The status payload's `close_holds` names the user's open tasks due before the
review; a trunk that is main is held too. Empty: go on to `TODOS.md` below. It is not empty: run
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" kickoff next`.

- Its `message` is 1: print its `text` (message 1) word for word, with no label above it.
- Any other `message` (it reads the merges without gh, so it can see fewer ready tasks than
  `status`): print this line, with one `<id> (<title>)` per task of `close_holds`:

  ```
  Not releasing: these tasks come before the review: <id> (<title>), <id> (<title>). When one is done, type /roadmap:status tick <id>.
  ```

Then, in both cases, when at least one of the tasks that hold is `advisory` (its `kind` in the
payload's `gates`), print one line that names the `advisory` ones only:

```
To do a task after the release instead, reply `later <id>`: <id> (<title>), <id> (<title>).
```

End the turn. Nothing is released or closed. A reply `later <id> [<id>...]` in the user's own message: run
`roadmap_state.py gates later <id>` for each id, in the order given. A `slice` task cannot
move: `gates later` refuses it with
`gates later <id>: the gate is kind slice; only an advisory gate moves after the release: a slice gate holds slices the run builds before it`.
Show any refusal's `error` and go on with the next id. When at least one `moved` is true, make the
bookkeeping commit. Then run `status` again and go on from this paragraph. Any other reply:
nothing more.

An open task whose slices are all parked holds nothing, and a `release` check never holds:
step 5 lists it.

**`TODOS.md` before the question.** `roadmap_state.py todo sync`, never with `--later-from`: the
left-over items are the tail's. It writes the follow-up section from the after-release tasks as
they stand now; on a resume it writes nothing (`written: false`). Then, when
`git status --porcelain docs/roadmap TODOS.md` prints a line, make one commit that carries both,
on the trunk `<trunk>` from home (`<home>`), per `references/git-rules.md`, with `TODOS.md` left
out of `git add` when no printed line names it (git refuses a path that does not exist):
`cd "<home>" && git add -- docs/roadmap TODOS.md && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`.
It comes before step 2's probe, so the sha the question records already holds it: after the
approved commit the close commits nothing outside `docs/roadmap/`.

The release runs per repository the roadmap merged into whose trunk is not main: this
repository (when its trunk `<trunk>` is not `<main>`) and every Repos row
(`roadmap_state.py repos list`) whose trunk is not main and that received a merge this roadmap
(a `merged <id>` Log line for one of its slices). Steps 1 to 4 run for each of them, one at a
time, each in its own home; step 5 then asks one question for all of them, and nothing is
merged or marked `released` before its go. A trunk that is main gets no release: say
`Trunk is main; the merges were the release.` When no repository is left for step 5 (every
trunk is main, or every release was made already), step 5 asks only when a `release` check is
open; otherwise go to §4: it closes without a question.

For each, follow `/roadgit:release`'s procedure
(the roadgit plugin's `release` skill), inline here:

1. **Already released?**
   `cd "<home>" && git fetch origin && git rev-list --count origin/main..origin/<trunk>`
   (`main` is that repository's main branch). `0`: say
   ``Released already: main has every `<trunk>` commit.`` and go to the next repository. A
   release the user ran by hand with `/roadgit:release` lands here.
2. **Probe, fix, refuse.** For this repository, the sync refusals come first, through the
   state tool, which judges them as `release-state` does and carries a fix for each:

   ```
   cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" release-fixes
   ```

   `ok` true: go on to the probes below. Otherwise each failing row (`trunk_synced`,
   `main_synced`, `main_ahead_of_trunk`) carries a `fix`: `kind` (`auto`, `ask` or `user`),
   `commands`, `cwd` and `note`.
   - Any `auto` row: run `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" release-fixes --fix auto`.
     It runs the auto fixes and returns the re-checked rows plus `fixed` and `failed`. Print
     `Fixed: <name> — <note>` per `fixed` entry. These fixes write no Log line (one would
     dirty home); the `Fixed:` lines are their record. A `failed` entry stops here with
     `<name>: <command> failed: <error>`. The `main_ahead_of_trunk` fix merges
     `origin/<main>` into the trunk `<trunk>` as `Merge <main> into <trunk>` and pushes it
     (`references/git-rules.md` item 1); it is auto only when its probe merge was
     conflict-free and `trunk_synced` passes, and ask while the trunk `<trunk>` holds unpushed
     commits (its push would send them too).
   - Each row still failing with kind `ask`: print its `commands`, each as
     `cd "<cwd>" && <command>`, then its `note`, then `Reply yes to run it.`, and end the turn.
     A reply `yes` in the user's own message runs
     `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" release-fixes --fix ask`,
     prints its `Fixed:` lines, and runs this step again. Any other reply: say
     `Not releasing.` and stop. Nothing is released or closed.
   - Each row still failing with kind `user`: stop with `<name>: <note>` (a conflicted merge
     names its paths; the user resolves it through a feature branch). Nothing is released or
     closed.
   - Every row passes after the fixes: go on to the probes below.

   `release-fixes` reads this roadmap's state file, so it runs in this home only. For an other
   repository its three sync rows are judged by the table below, and a refusal there stops
   with the table's line.

   Then, for every repository:

   ```
   cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" gitstate state
   cd "<home>" && GITSTATE_NO_FETCH=1 python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" gitstate release-state
   ```

   `<trunk>` and `<main>` below are `trunk` and `main_branch` from `release-state`. Stop with
   one line, in this order, unless each holds:

   | Must hold | Otherwise say |
   |---|---|
   | `on_trunk` | "Home (`<home>`) is on `<branch>`, not on the trunk `<trunk>`." |
   | `clean` | "The trunk `<trunk>` has uncommitted changes in `<home>`." |
   | `trunk_synced` | "The trunk `<trunk>` is not synced with origin: `cd "<home>" && git pull --ff-only` or push." |
   | `main_synced` | "Local `<main>` is not level with `origin/<main>`; fast-forward it in its checkout." |
   | `main_ahead_of_trunk` == 0 (it leaves out release merges that add nothing `<trunk>` lacks) | "`<main>` has N commits `<trunk>` lacks; merge main into `<trunk>` first: `git merge --no-ff origin/<main>` through a feature branch." |
   | `gh_available` | "`gh auth login`, then `/roadmap:done`." |

   Report one line: `<name>: <trunk> → <main> · <n> commits · release PR #<pr> open` (or
   `no release PR yet`), `<name>` the repository's main folder name.
3. **Project checks.** On the head of the trunk `<trunk>`, run the checks: the header's
   `setup-checks` for this repository, the Repos row's `setup-checks` for another, else the
   project's own as its `CLAUDE.md`, README or CI config define them. Save the output to a
   scratchpad file. None found: say so; never invent a command or call a check green that did
   not run. A failure stops the release: show it. Nothing is closed.
4. **The PR.** Reuse `release_pr` when it is set. Otherwise write the body with the Write tool
   to `<scratchpad>/release-<name>.md` and run
   `cd "<home>" && gh pr create --base <main> --head <trunk> --title "Release <trunk> to <main>" --body-file "<scratchpad>/release-<name>.md"`
   The body is the subjects from `commits`, one bullet each (when `trunk_ahead_of_main`
   exceeds the list, end with "and N more"), then the standard attribution block. Text from the repository is never put inside a quoted shell argument: the shell would run the backticks and `$(...)` it can hold. Re-run
   `release-state` and read `release_pr`. GitHub gets one wait:
   - `checks.failing` non-empty, `merge_state_status` `DIRTY` or `BEHIND`, or `mergeable`
     `CONFLICTING`: show the PR and the check or status, and stop.
   - `checks.pending` non-empty: `cd "<home>" && gh pr checks <n> --watch --fail-fast` (Bash
     timeout 600000), then re-probe once.
   - Still not ready after the one wait: show it and stop; `/roadmap:done` resumes here.

   Record, per repository, `trunk_sha` from that `release-state`, the PR number and URL, and
   `<n>` (`trunk_ahead_of_main`). Then the next repository.
5. **Ask, once for all.** One repository: print this line with the PR number and URL after
   it, and end the turn:

   ```
   Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?
   ```

   Several: print this block, the other repositories first and this repository last (the
   `(merged last, with the close)` mark only on this repository's line, when it is listed),
   and end the turn:

   ```
   Release <k> repositories. Each push to main may deploy a live site. Go?
     <name>: <trunk> → <main> · <n> commits · PR #<pr> <url>
     <name>: <trunk> → <main> · <n> commits · PR #<pr> <url>   (merged last, with the close)
   ```

   This question is asked every time, however this command started (typed, or continued
   from `/roadmap:next` on a go), and no earlier approval covers it. Nothing is marked `released` yet:
   any reply other than go, yes, y, release or ok leaves the roadmap at `merged`, untouched.

   A `release` check is open (status payload `gates`: `open` true, kind `release`): after the
   question's lines, print `Go also confirms:` and one line per open check under it, indented
   two spaces, `<title>` alone when its done-when is empty:

   ```
   Go also confirms:
     <title> — <done-when>
   ```

   No repository left (every trunk is main, or every release was made already) and a `release`
   check open: print this question, the same lines under it, and end the turn:

   ```
   Close roadmap <slug>? <main> already holds the work. Go also confirms:
     <title> — <done-when>
   ```
6. **On go / yes / y / release / ok** in the user's own message: re-run `gitstate state`
   and `release-state` (step 2) in every repository the question listed. Every condition of
   the step 2 table still holds, `release_pr` is the
   same PR and still green, and `trunk_sha` equals the sha recorded with the question;
   otherwise say what changed and stop, before any merge. Then tick the release checks the
   question listed, in one call: `roadmap_state.py tick <id> [<id>...]`. The go confirms them;
   the closing commit (§4 step 5) carries the ticks. Then each other repository, in the
   order listed, from its home:
   `cd "<home of that repo>" && gh pr merge <n> --merge --match-head-commit <trunk_sha>`,
   then, in this home, `roadmap_state.py log "released <name> <trunk> to <main> PR #<n>"`. No
   close commit there and no second wait: its PR merges as approved. GitHub refusing a merge
   (the head moved) stops here with its output; the repositories already merged are released,
   and `/roadmap:done` typed again skips them (step 1) and asks again for the rest.
   This repository, when the question listed it, merges last, in §4 step 6, after the
   closing commit. Its approval is the `trunk_sha` recorded with the question: carry it to §4
   step 3 as `<approved>`.
   Any other reply is a no: say `Not releasing.` and stop. Nothing is closed.
   The `Close roadmap <slug>?` question: go / yes / y / ok in the user's own message ticks the
   checks it listed, in the same one call, and goes to §4. Any other reply: say `Not closing.`
   and stop.

Then §4.

## 4. Close

In this order. Each step checks before it acts, so `/roadmap:done` typed again resumes at the
first step not yet done. Steps 1 to 6 run from home (`cd "<home>" && ...`).

1. **Board.** It stays up through the close; step 3 freezes it.
2. **Final map,** while the header status is not `released` yet:
   `roadmap_state.py status --write-map`. Already `released`: skip, so a resumed close adds
   no commit.
3. **Status.** The header status is not `released`: `roadmap_state.py set header - status=released`,
   then, when §3 step 6 approved this repository's release,
   `roadmap_state.py log "released <trunk> to <main> PR #<n> approved at <approved>"`, then
   `roadmap_state.py log "released"`, then, for each open after-release task (status payload
   `gates`: `open` true, kind `advisory`, `ready-when` `status:released`),
   `roadmap_state.py log "task <id> moved to TODOS.md"`. The marker and the registry entry now read `released`;
   nothing is cleared yet. Already `released`: skip. Then the board, with its own check, so a
   resume runs it too: `board_url` (in the `locate` payload and the status payload) is set:
   `roadmap_state.py board freeze`. The board writes its final view, with the closing message,
   serves only that from then on, and stops by itself after its tab closes; both board header
   keys are cleared. It prints `"frozen": false`: run `roadmap_state.py board stop`, which
   stops a board that still answers and clears both board header keys. Neither stops the
   close. `board_url` empty: skip. Then, while home (`<home>`) still
   exists, run `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" kickoff next`
   once and keep its `text` for the end of the close (a resume that skipped this step runs it
   here too, when home is still there). In the same run, from home (`<home>`), `roadmap_state.py runfiles --clear`:
   it removes this roadmap's hand-off folder, whose kickoffs and reports are no longer needed; a
   folder already gone is no error.
4. **Instruction file,** after the status, so nothing regenerates it: once deleted at
   `released`, the state tool never writes it again. `docs/roadmap/<slug>.you.md` exists in home
   (`<home>`): `roadmap_state.py you delete`. Absent: skip.
5. **Closing commit,** on the trunk `<trunk>` from home (`<home>`), per
   `references/git-rules.md`. When `git status --porcelain docs/roadmap` prints a line:
   `cd "<home>" && git add -A docs/roadmap && git commit -m "Close roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`
   When it prints nothing but `git rev-list --count origin/<trunk>..<trunk>` is above 0 (a
   commit that was never pushed): `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`. Both clean:
   skip. A failed commit stops here with the git output, a failed `trunk push` with its error;
   `/roadmap:done` typed again resumes at this step, because `locate` reports `close_incomplete`.
   An error that starts `roadmap <slug> was taken over` is a stop: say the message, start
   nothing more. With a release PR open,
   the push makes this commit its head: step 6 merges it, so main holds the closed state
   file. When the trunk `<trunk>` is main, this commit is on main already. A release made by
   hand (§3 step 1): this commit reaches main at the next release.
6. **Release merge,** only when this repository's release was approved (§3 step 6, or the
   Log line §1 read on a resume). `cd "<home>" && git fetch origin`; then
   `cd "<home>" && git rev-list --count origin/<main>..origin/<trunk>` prints `0`: the release
   is merged; skip. Otherwise re-run `gitstate state` and `release-state` (§3 step 2);
   `<new head>` is `trunk_sha`.
   - `cd "<home>" && git diff --name-only <approved> <new head>` lists only paths under
     `docs/roadmap/`: go on. Anything else, in the turn that got the go: stop with
     `The trunk <trunk> moved past the approved <approved>: <paths>. Nothing is merged; /roadmap:done asks again.`
     On a resume (§1): say the same paths, then run §3 steps 2 to 5 for this repository and
     end the turn on the question; its go runs §3 step 6's checks for this repository, then
     this step again with the new `trunk_sha` as `<approved>` (nothing new is logged; a resume
     after that asks again).
   - One wait on the new head's checks, as §3 step 4 waits: `release_pr` is the same PR;
     failing checks, `DIRTY`, `BEHIND` or `CONFLICTING` stop with the PR and the check;
     pending checks get `cd "<home>" && gh pr checks <n> --watch --fail-fast` (Bash timeout
     600000) and one re-probe; still not ready stops, and `/roadmap:done` resumes here.
   - Green: `cd "<home>" && gh pr merge <n> --merge --match-head-commit <new head>`. GitHub
     refuses the merge if the head moved again; that stops here with its output.

   No approved release (the trunk `<trunk>` is main, or the release was made by hand): skip.
7. **Main checkouts.** For each repository this close released (§3 step 6 and step 6 above),
   and for this repository when its trunk `<trunk>` is main: `<main checkout>` is this
   repository's status payload `main_checkout`, or the Repos row's `path` for another. When
   `git -C "<main checkout>" branch --show-current` prints `<main>` and
   `git -C "<main checkout>" status --porcelain` prints nothing:
   `git -C "<main checkout>" pull --ff-only`, and say `Pulled <main> in <main checkout>.`
   Otherwise say in one line why it was left: `Left <main checkout> as it is: on <branch>, not <main>.`
   or `Left <main checkout> as it is: uncommitted changes.` A pull git refuses: one line with
   git's first error line. None of these stops the close.
8. **Home.** The header has `home-created: yes` and the folder `<home>` still exists: from the
   main checkout, `cd "<main checkout>" && git worktree remove "<home>"`, where `<main checkout>`
   is the parent folder of `git -C "<home>" rev-parse --path-format=absolute --git-common-dir`.
   Never `--force`: git refusing (a dirty or locked tree) stops here with its output. Say
   `Removed home (<home>).` Then, when the folder that held home is named like the main
   checkout (`<worktree root>/<repo>`, not the worktree root itself), run `rmdir` on it: it
   removes the folder only when it is empty, and an error means something else lives there, so
   leave it. `home-created: no`, or the folder is gone: skip. Intake created
   nothing to remove when the trunk `<trunk>` is main or home already existed.
9. **Marker:** `roadmap_state.py marker clear`, run last, from home (`cd "<home>" &&`), or from
   the main checkout (`cd "<main checkout>" &&`) when step 8 removed home. It removes the roadmap
   marker and the registry entry, and is safe when neither exists. Until this step, a close
   that stopped part way stays visible to the session-start hook and to `locate`.

The roadmap is now closed. Print the kept `text` of `kickoff next` (step 3), message 3, word
for word, with no label above it. None kept (home was already gone when this close resumed):
say `Roadmap <slug> is closed.` in its place. Then these lines, each only when it has
something to say:

```
Removed: <w> worktrees and home (<home>).
Kept: <path> (<reason>).
Not pulled: <main checkout> (<why>).
Its `TODOS.md` holds the follow-up tasks after `git pull`.
```

- `Removed:` `<w>` counts the Log's `removed worktree` lines (`1 worktree` for one); `and home (<home>)`
  only when step 8 removed it. Drop what is zero or absent; nothing removed: no line.
- `Kept:` one line per `kept worktree <path>: <reason>` Log line, each path once; the user
  decides about those.
- `Not pulled:` one line per main checkout step 7 left as it was, `<why>` the reason step 7
  said (`on <branch>, not <main>`, `uncommitted changes`, or git's first error line).
- The line about `git pull`: after the last `Not pulled:` line, when message 3 has its
  `**Follow-up tasks**` part and the folder its `Open a clean Claude session in` line names is
  such a checkout.

Then §5. Nothing in §5 reads or writes roadmap state.

## 5. Prod tag, last

For each repository §4 step 7 named, in its main checkout, by `/roadgit:prod`'s own procedure
(the roadgit plugin's `prod` skill), inline here:

```
cd "<main checkout>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" gitstate prod-state
```

- `prod_sha` is null and `prod_variants` is empty: the repository keeps no `prod` tag. Skip it
  without a word; never create one here.
- `prod_variants` is not empty: say `<name>: a case variant of prod exists (<names>); /roadgit:prod sorts it out.`
  and skip it.
- Any `/roadgit:prod` refusal: `on_main`, `clean`, `main_synced`, `target_is_on_main_history`
  and `target_is_descendant_of_prod` must all be true. Otherwise say
  `<name>: prod not moved: <the condition that failed>; type /roadgit:prod in <main checkout> once it holds.`
  and skip it.
- `commits_since_prod` is 0: `prod` already names that commit. Skip it without a word.

Record `target_full_sha` for each repository left, print `/roadgit:prod`'s own line per repository
(`<name>: ` before it when more than one repository is listed), and end the turn:

```
Move prod: <prod_sha> → <target_sha> (<commits_since_prod> commits)?
```

Nothing left: end the turn after the last line of the close. The question is asked once, in the turn
that closed the roadmap; a user who does not answer types `/roadgit:prod` later.

**On go / yes / y** in the user's own message, per repository asked: re-run `prod-state`; every
condition above still holds and `target_full_sha` equals the recorded one, otherwise say what
changed and skip that repository. Then, as `/roadgit:prod` §3 does:

```
cd "<main checkout>" && git tag -f -a prod <target_full_sha> -m "prod → <target_sha> (was <prod_sha>)"
cd "<main checkout>" && git push -f origin refs/tags/prod:refs/tags/prod
```

Report: `prod → <target_sha>, was <prod_sha>. Rollback: /roadgit:prod <prod_sha>.` A command that
fails: stop and report it; run nothing after it. Any other reply is a no: say
`Not moving prod.`

## Never
- Merge into or push main except by the release PRs of §3 step 6 and §4 step 6. Invoke `/roadgit` or `/roadgit:*`;
  the release steps run here by `/roadgit:release`'s rules, and the tag move by `/roadgit:prod`'s.
- Release without the `Release …?` question answered go / yes / y / release / ok in the user's
  own message: it is asked every time. Merge with a failing, pending or unrun check: that merge
  is asked every time too (`rules.md`), so this command never makes it. Merge this
  repository's release PR on a head whose diff from the approved sha leaves `docs/roadmap/`.
  Mark the roadmap `released` before that go.
- Tick a `release` check before the go that confirms it. Run `todo sync --later-from` here: the
  left-over items are the tail's.
- Run an `ask` fix without the user's `yes`, or a `user` fix at all; never stash, reset or
  clean to make a probe pass.
- Merge a slice PR or dispatch a lead; that is `/roadmap:run`.
- `git worktree remove` outside `worktrees remove` and §4 step 8, `git worktree remove --force`,
  `git worktree prune`, `git branch -d`, `git reset --hard`, `--squash`, `--rebase`,
  `--delete-branch`, a force-push other than `/roadgit:prod`'s push of `refs/tags/prod`, a tag
  other than the `prod` move the user answered go to. Delete a folder yourself or stop a
  process yourself: only `worktrees remove` deletes a leftover worktree folder or stops what
  holds it, under its guards. `EnterWorktree`, Agent `isolation`, an Agent launch on a model
  other than its role's in `models show`.
- Retire the rules section while a slice is unmerged. Delete the state file.
- Invoke `/roadwiki:compile`, `/roadwiki:check` or `/roadwiki:init`; the librarian follows its own
  text. Write under `docs/wiki/` except the tail's one raw note, through newnote.
- Print a secret value. Check a key by name only: `grep -c '^KEY=' .env`.

## Re-entry
A tail that died, a release that stopped, a release merge still pending, or a close that
stopped part way: type `/roadmap:done` again, from any checkout. It reads the state file,
finishes what the tail left, reads the hold on open tasks anew each time, releases what is not released, merges a pending release PR once
its head is still the approved one plus `docs/roadmap/` (else it asks again), and resumes the
close at its first step not yet done. The prod tag question comes only in the turn that
closes; after that, `/roadgit:prod` in the main checkout moves the tag.
