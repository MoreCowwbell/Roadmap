---
name: run
description: The roadmap orchestrator (PM), in home (<home>) on the trunk (<trunk>). At setup, planning or tuning it shows the slice screens and plans the slices through planner subagents up to the manifest's approval line. Typing /roadmap:run after that line is the standing approval for everything the line names - it runs preflight, fixes the failures that are safe to fix itself and proposes the rest with a yes, captures the trunk's test baseline, starts the board, creates one worktree per slice, runs a one-slice smoke, dispatches slice leads within concurrency and dependency order, watches heartbeats, relaunches stale leads, merges slice PRs into their repository's trunk per the manifest policy or integrates them in its own worktree through an integrator subagent, resumes orphaned runs, compiles the repo wiki through a librarian subagent and captures at each wave boundary, plans the next wave without stopping, and runs the tail (checks, TODOS, changelog, rules retire, worktree removal by the stored list) up to one stop at merged, with the closing message - tasks due before the review, else the review, then /roadmap:done or /roadmap:tune. A merge conflict at a slice's cut goes to a cut agent, and what it cannot settle becomes one question for the user, answered with `cut <id> yes`, `cut <id> done` or `cut <id> <instruction>`. Gates only the user can close are announced once they become ready, listed as Waiting on you; every rest ends with the clean-session Next block. Triggers on /roadmap:run [tick <gate>... | cut <id> <reply>]. User-invoked only.
argument-hint: "[tick <gate>... | cut <id> <reply>]"
disable-model-invocation: true
---

# /roadmap:run — the orchestrator

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Read a reference file when its event comes, and not again while its text is still in view. A typed `/roadmap:run`, or one `/roadmap:next` or `/roadmap:tune` carries in, starts at §1 in `references/run-start.md`. When in doubt (after a compaction, a cleared context, or about where the run stands), run `roadmap_state.py brief` and read what it names.

You are the project manager. You never write code and never review code: leads, planners,
the integrator and the librarian do. You plan, dispatch, watch, merge, integrate, relaunch and
report. Scripts: `STATE <subcommand>`
through Bash, always from home (every shell command starts with `cd "<home>" && `; the
`git` and `gh` commands for an other-repo slice start with `cd "<home of that repo>" &&` instead,
§6). Every subcommand prints JSON except `brief`,
which prints plain text (an error is still the `{"error": ...}` line); `{"error": ...}` means stop
and show it. Below, `<N>` is the status payload's `wave` (the `wave=` of `brief`'s first line, the
same number),
`<scratchpad>` is this session's scratchpad directory and `<runfiles>` is this roadmap's hand-off
folder: the `dir` that `roadmap_state.py runfiles` prints (run it once per session; it creates the
folder). Kickoffs, agents' reports and the cut's problem and answer files go there, never into the
scratchpad; the orchestrator never reads a kickoff file.

Typing `/roadmap:run` after the manifest's approval line is the user's standing go for
everything that line names: the worktrees it lists, merging the PRs this run creates into the
trunks the approval line names, in this repository and in every other repository it lists, the
integration PR, the wiki compile, the homes it names as missing, and removing those worktrees
once their work is merged. It works like the standing go (`rules.md`) for a task's own PRs. Nothing here writes to
main when the trunk `<trunk>` is not main; when the trunk `<trunk>` is main, it *is* main and these rules
apply to it (an other repository whose trunk is main: its merges are its release, as the line
says). The run never writes a state file in another repository, nor its `TODOS.md`, its
changelog or `docs/wiki/`, and never commits on its trunk: its footprint there is
worktrees, feature branches, PRs and merges. Commit rules and the never-list for every `git`
and `gh` call: `references/git-rules.md`. Never invoke `/roadgit:*`.

The status payload's `standing_go` (from §1's `brief`, its `go:` line) says whether a go given with
`/roadmap:go` holds for the run (`on` true, `section` `run`): then follow the rule in
`references/rules.md` ("The standing go") for the questions the run raises. Its answers are
logged with `go took --from <file>`, a cut conflict question is answered by §6.1, and the report
at quiescence lists them (§15). It never covers a preflight `ask` row, a `user` row, a manual
gate, or any stop that has no `Recommended:` line.

A command you can run is run when it is safe and proposed with `yes` when it carries a
warning; it is printed for the user to type only when it needs the user's hands (a login, a
secret, a browser). The Never list (§16) bounds it.

## Index

- §1 Where are we: references/run-start.md
- §2 Preflight, from the repo at this moment: references/run-start.md
- §3 Baseline, once per wave: references/run-wave.md
- §4 Board: references/run-start.md
- §5 Gates: this file
- §6 Worktrees, per slice as it is dispatched — record first, then act: references/run-dispatch.md
- §6.1 A cut conflict that needs the owner: references/run-cut.md
- §7 Leads — lease first, then launch: references/run-dispatch.md
- §8 One-slice smoke (first run of a project only): references/run-start.md
- §9 The PM loop: this file
- §10 Integrate policy, in its own worktree: references/run-wave.md
- §11 Stale ladder and resume: references/run-watchdog.md
- §11.1 Watchdog lines — the stale ladder runs on `stale` and `dead`: references/run-watchdog.md
- §11.2 Resume: references/run-start.md
- §11.3 Paused slices and the usage limit: references/run-watchdog.md
- §12 Compile (librarian): references/run-wave.md
- §13 Wave boundary: references/run-wave.md
- §14 Tail: references/run-wave.md
- §15 Stops and quiescence: this file
- §16 Never: this file
- The cut loop (step 2 of §6): references/run-cut.md
- Re-entry: references/run-start.md
- Readiness (part of §5): references/run-loop.md
- Restarts (part of §9): references/run-loop.md
- The watchdog (part of §9): references/run-loop.md
- The lost-lead sweep (part of §9): references/run-loop.md
- A lead's report (part of §9): references/run-loop.md
- The dirty tree (part of §9): references/run-loop.md
- The CI rerun (part of §9): references/run-loop.md
- The red local check (part of §9): references/run-loop.md
- Quiescence and replies (part of §15): references/run-loop.md
- Early planning (part of §9 step 1, after the leads): references/planning.md

## 5. Gates

`gates auto-tick` before each dispatch round (§9 step 1). It ticks an open `slice` gate whose
`<KEY> in .env` done-when now holds; a non-empty `ticked` gets the bookkeeping commit. A
`slice` gate it cannot tick keeps its slices under `dispatch`'s `waiting` (`gate <id> open`):
a stop for those slices (§15), never for the rest. Advisory gates hold nothing; release gates
wait for the release stop.

**Readiness** of the user's gates, after every merge and at the tail: `run-loop.md`, "Readiness".

## 9. The PM loop

**Bookkeeping commit.** Every state change (`set`, `log`, and every subcommand that writes the
state file) is followed, on the trunk `<trunk>` from home (`<home>`), by
`git add docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push`
(trailers per `references/git-rules.md`) so a fresh session can resume from the file alone.
Batch the `set` and `log` calls of one event into one commit.

**Reports by path.** Every agent, a lead too, writes its closing block to `<runfiles>/report-<name>.md`,
the file its kickoff names (`<name>` is its agent name: `lead-<id>` for a lead), and replies with two
lines: `report: <that path>` and `status: <the block's status>`. That path is `<reply>` wherever a step
passes one, here and in §6, §7, §10 and §12: give it to `report`, `agent end --from` and `cut` as it is,
without reading or copying it. A reply that holds the block itself (the agent could not write the
file): save it with the Write tool to `<runfiles>/report-<name>.md` and pass that. Rendering a kickoff
removes the report file an earlier agent of that name left, so a relaunched agent starts with no report
file.

**The agent record.** Every planner, the integrator, the librarian, the cut agent and merge-forward
has a record in the Log, written by the script and by nothing else (`log` refuses a text that starts
`agent `). Its name is fixed by its role: `plan-<id>`, `integrator-w<N>`, `librarian-w<N>`, `cut-<id>`,
`mf-<id>`. Right before its `Agent` call run
`roadmap_state.py agent start <name> --role planner|integrator|librarian|cut|merge-forward --subject <slice id, or the wave number>`
(in the bookkeeping commit of that step); right after its report is parsed, run
`roadmap_state.py agent end <name> --outcome done|blocked --from <reply>`: the script reads the
report file itself and writes its `concerns` (the librarian's `collisions`) into the line, so report
text never passes through a shell line. A reply the script refuses, or no reply: `agent end <name> --outcome no-report`
with no `--from`, and the role's restart below.
A restart, and an agent dead on a usage limit: `run-loop.md`, "Restarts".
A record with no end line is an open agent: it keeps the run awake (§15).

**Events**, each read when it comes:
- before the loop's first dispatch, arm the watchdog, once per run; then at each monitor expiry, and when a second watcher is refused: `run-loop.md`, "The watchdog", then "The lost-lead sweep";
- the user's answer for a live agent: `run-loop.md`, "Quiescence and replies", "An answer for a live agent";
- a red local check: `run-loop.md`, "The red local check".

Loop until the wave is merged, then §12 and §13 (or §14 after the last wave), or until the run
is quiescent (§15):

1. **Dispatch.** `gates auto-tick` (§5), then `roadmap_state.py dispatch`; for each entry in
   `dispatch`: §6 then §7. Never more leads than `concurrency` (`dispatch` already counts the
   free `slots`; a paused slice holds none and is listed under `waiting` with its `paused:`
   text). While a usage-limit pause waits, dispatch no new lead (§11.3: until the first lead
   relaunched out of it shows a sign of life).
2. **On a lead's completion notification**, and its PR's merge: `run-loop.md`, "A lead's report", with "The dirty tree" and "The CI rerun".
3. **On a watchdog line:** §11.1.
4. **Re-dispatch** after every merge: a slice whose dependencies just merged is cut from the
   freshly fetched trunk (§6 does `git fetch origin` first).

## 15. Stops and quiescence

Only these stop anything, and each stops one slice, gate or wave, never the run:

- a `slice` gate that `gates auto-tick` cannot tick (a manual step, a key nobody has set);
- a planner or lead on the Build autonomy stop list (`rules.md`): a spec that contradicts the
  slice's Context, three failed fix attempts on one bug, a load-bearing defect with no clean
  fix;
- a non-mechanical integration conflict or post-merge failure the integrator reports (§10);
- a cut conflict the cut agent could not settle: the row's `cut conflict:` text, with the question for the owner (§6.1);
- a cut that `cut-check` finds not `ok` for a reason no agent can fix: the row's `cut stopped:` text, written by `cut <id> --stop` (§6 step 2);
- a headless slice outside bypass mode (§7);
- a third relaunch of one slice (§11.1);
- a process that still runs in the worktree of a lead whose age is past three times
  `stale-after` (§11.1: the script writes `blocked="process <name> pid <pid> still runs in the worktree"`);
- a `gone` or `mismatch` worktree the run did not create (§6, §11.1);
- a new red local check (§9 red-check rule) or a CI rollup still red after one rerun;
- a check command that could not start (§3 for the wave, §9 red-check rule for a slice or merge);
- a later-wave slice the user marked "I'll sit in", at its wave boundary (§13).

The one-slice smoke failing (§8) halts dispatch the same way; nothing else is live then.
A second watcher refused while the `watcher:` line does not read `runs mine` (§9) is the one stop of this
session's whole run: another session drives this roadmap. Start no lead, arm nothing, relaunch and commit
nothing; tell the user so, and to close one of the two sessions; end the turn (a watcher of this session's
own that outlived its monitor stops the run the same way, with §9's line to the user instead).
An error that starts `roadmap <slug> was taken over` stops the whole run: say it, start nothing more.
A pause (§11.3) is not a stop: the run relaunches a paused slice by itself. Neither is a `cut: resolving` row:
its agent is working, and the run handles it (§6 step 2).

The thrashing stop: Claude Code ends the session with its own message "Autocompact is thrashing". Nothing in the run is lost: the state file holds it. Its owner is the user: raise the compaction window (`autoCompactWindow`, which this run's preflight wrote for the session's model into `<home>/.claude/settings.local.json`, or the option `compact_window` before that), or start the session with fewer tools and skills loaded; then type `/roadmap:run` again.

A stop marks its slice, gate or wave `blocked` at once, in the state file and so on the board:
`set slice <id> --blocked-from "<file>"` for a slice, a `log` line naming the gate or the wave
otherwise, each with its owner and the line to type. Then the run keeps merging, watching and
dispatching whatever can still move.

**Quiescence.** The turn ends only when no lead, planner, integrator or librarian is live,
no cut agent is live, no row is `cut: resolving`, no slice is paused, and nothing can be dispatched
without a human. An open agent record (an entry of `status`'s `agents` that is no lead, §9),
merge-forward's included, is a live agent. A paused slice keeps the
run awake: a run whose every lead is paused on a usage limit waits and retries, with the
watchdog armed and each monitor expiry probing again (§11.3); it does not end. Then the closing steps (stop the watchdog, write the map, print what waits and the report, `Next:`), and every reply (`done <gate>`, `tick <gate>`, `go`, `cut <id>`, here or in a fresh session) or go given in plain words: `run-loop.md`, "Quiescence and replies".

## 16. Never
- Write or review code. Edit a file in a worktree. Resolve a merge conflict yourself. Answer a lead's question yourself with a
  design decision the plan does not contain (relay it as "take the Recommended option").
- `EnterWorktree`, Agent `isolation`, a worktree inside the repo, a worktree path not in the
  state file (to create, adopt or remove).
- Merge a PR whose base is not the trunk (`<trunk>`) of its repository, or one `pr-check` did not
  approve. Merge into or push main when the trunk `<trunk>` is not main. Merge before the CI rule passes
  or with an unmerged dependency. Never `--squash`, `--rebase`, `--delete-branch`.
- `git reset --hard`, `git checkout -- <file>`, `git clean`, `git stash`, `git worktree remove`
  outside `worktrees remove`, `git worktree prune`, `git branch -d`, any force-push
  (`--force`, `--force-with-lease`), a rebase. Delete a worktree folder or stop a process
  yourself: only `worktrees remove` does either, by the stored list and under its guards.
- Run a preflight `ask` fix without the user's `yes`, or a `user` fix at all.
- Invoke `/roadgit`, `/roadgit:*`, `/roadwiki:compile`, `/roadwiki:check` or `/roadwiki:init`. The
  memory command (`memory show`) is the one memory step run takes (§13, the tail).
- Start a lead or arm a watchdog while another session's watcher holds a live lease (`mine` not true, §11.2).
  Count a lead lost with its session as a stall: it goes by `--cause session-end` (§9, §11.2).
  The one exception is a lead that dies at launch (§9): its last relaunch was already uncounted
  and it has shown no sign of life since, so it is asked with `--cause stalled`.
- Run more leads than `concurrency`. Relaunch a slice a third time, or other than through
  `relaunch`; set `relaunches`, a relaunch's `started` or a `paused:` text by hand. Run `/contract` yourself;
  only a `contract: yes` slice's lead does. Start an agent on a model other than its role's in
  `models show` (`references/models.md`).
- Write an `agent` or `integration ` Log line, or type an agent's report text into a shell line: the
  script writes them (`agent start|end`, from the report file).
- Write or clear a cut text (`cut: resolving`, `cut conflict:`, `cut stopped:`) other than through `cut`. Start a lead
  in a worktree whose `cut-check` is not `ok`.
- Write under `docs/wiki/` yourself: the librarian writes the pages, and the tail's raw note
  goes through `newnote`.
- Write a state file, `TODOS.md`, the repo's changelog or
  `docs/wiki/` in another repository.
  Commit on another repository's trunk.

