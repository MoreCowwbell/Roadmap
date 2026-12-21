# Run: the loop's events

Part of `/roadmap:run`: this file holds parts of §5, §9 and §15 of the run skill, each under a heading that
names it. The index in the run skill names the file that holds each section and each part.
Read a part when its event comes, as that section of the run skill says, and not again while its text is still in view.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the run skill;
write `STATE` out in full in every command you run.

## Readiness (part of section 5)

**Readiness.** A gate's `ready-when` says when the user can do it: at once (empty), once named
slices merge (`merged:<id>,...`), at the roadmap's merge (`status:merged`, the default for
a `release` gate), or after the release (`status:released`, an `advisory` gate only, never ready
during the run). The status payload gives each gate a `state`: `waiting`, `ready` or `done`.
After every merge (§9 step 2, §10 step 4) and at the tail (`references/tail.md` step 6), run
`STATE gates ready`. It returns the user's gates that just turned ready, logs
`gate <id> ready` once for each and rewrites the instruction file: print each of its `lines`
(`Ready for you now: <title> — <instruction file>`) once, as it comes (not at the tail: its
closing message counts the tasks), and make the bookkeeping commit with the merge's. A second call returns nothing new.

## Restarts (part of section 9)

A restart is another `agent start` with `--cause dead`
(the watcher's `dead agent` line, §11.1), `--cause no-report` (no usable report; counted like `dead`) or
`--cause limit` (it died on a usage limit, §11.3; not counted). The count is `restarts` in the agent's
entry of `status`'s `agents`, read from the Log, so a fresh session or a compaction cannot lose it.
An agent that died on a usage limit ends with `agent end <name> --outcome limit`, no `--from`: its entry
in `agents` then carries `wait_until` (its end plus 60 minutes) and runs nowhere; start it again no
earlier, with `--cause limit` (§11.3). Until then it keeps the run awake (§15).

## The watchdog (part of section 9)

**Watchdog.** Arm it once per run (`--reset` on a first run, not on a resume; `--gh` on a
resume, §11.2) and re-arm on every expiry notice, never while one is still running (one monitor
at a time; `TaskStop` the old one first if you must replace it):

```
Monitor({
  command: 'cd "<home>" && STATE watch --interval 60 [--reset] [--gh]',
  description: "roadmap <slug> heartbeats",
  timeout_ms: 1800000
})
```

It prints a line only when something changes, and never writes the state file:
`stale id=<id> age=<n>m` when a slice's age first passes `stale-after`,
`dead id=<id> age=<n>m` when it first passes twice that, `heartbeat id=<id> age=<n>m` when a
slice with a `stale` or `dead` line outstanding shows a sign of life again,
`done id=<id> status=merged|pr-open`, `gone id=<id>`, and `error <text>` for a failed poll.
The watcher also walks every other open agent of the run (the planners, the integrator, the
librarian, the cut agent and merge-forward: the `agents` list of `status`, built from their `agent`
lines): `stale agent <name> age=<n>m`, `dead agent <name> age=<n>m` and `heartbeat agent <name> age=<n>m`,
with the same stages, thresholds and 30-minute repeat as a lead's. Its age counts only what that agent
owns, changed since its attempt began, and the hold of `agent busy` (§11.1); a new attempt's record
starts clean.
A paused slice (§11.3) draws no line, however old its heartbeat.
An extended agent (§11.1) draws no line until its extension ends, except `heartbeat` at a sign of
life; then its age alone decides, at once.
The age counts the last commit, the checklist write, every edited or untracked file of the
worktree, and the checklist's `busy-until` hold and its end (§11.1). While a slice stays `stale` or
`dead`, its line is repeated once every 30 minutes, so a line lost to a compaction or a
waiting dialog comes back. A slice that is working prints nothing. The watcher re-reads the
state file every poll, so new leads need no re-arm, and each slice's stage and the time of its
last line survive re-arms (persisted under the system temp dir). Without `--gh`, `done` fires
only for merged slices. Liveness (`--live`) is `status`'s business, not the watcher's. At the
start of every poll the watcher rewrites its lease, a file beside its watch file holding its
process id and the time; `status --live` reads it to tell whether a session is watching this
roadmap (§11.2).
A second watcher of a roadmap never starts: while the process of the lease's watcher still runs,
`watch` prints `error a watcher for <slug> already runs (pid <n>)` and exits. That line is no
failed poll (§11.1): arm nothing. Run `STATE brief --live ""` and read its `watcher:` line.
`runs mine`: when this session did not just see its monitor end (a start, a resume, a re-entry
after a compaction or a cleared context), its own monitor still runs: keep it and arm no second.
When the refusal follows this session's own monitor's expiry notice or its own `TaskStop` of it,
the watcher's process outlived its monitor and its lines reach no one: tell the user
`The watcher of roadmap <slug> (pid <n>) is still running after its monitor ended. End that process, then type /roadmap:run again.`
and stop as §15's second-watcher paragraph says (start no lead, arm nothing, end the turn).
`runs other` or `runs unknown`: another session runs this roadmap, which is a stop (§15).
At each monitor expiry, read the task list with `ListAgents`, then make one read, in place of a
full `status`: `STATE brief --live <this session's lead ids>` (the ids as the sweep below
defines them). Its `paused:` line is what the probe reads (`due=true`; the probe itself is §11.3's),
its slice lines carry the `orphaned` flags the sweep reads, its `agents:` line shows each
`wait_until`, a slice line with `cut=resolving` is a row for the cut sweep below, and its
`waiting:` line names each cut answer to apply (`cut answered`).
At each monitor expiry, before you re-arm, probe the paused slices (§11.3).
Sweep the cuts there too: a `cut: resolving` row with no live `cut-<id>` agent of this session
enters the loop of §6 step 2 again, at step 1.

## The lost-lead sweep (part of section 9)

**Sweep for lost leads.** At each monitor expiry, before you re-arm, read the slice lines of that
expiry's `brief --live <this session's lead ids>` (above); the sweep runs no `status --live` of its
own. This session's lead ids are the
`lead-<id>` names, comma-separated, of the leads this session launched that its task list
shows as running, read at that moment with `ListAgents`, never from memory and also right
after a compaction (an agent lead whose task has ended or failed without a report is not
one of them; a lead you sent a message and wait on is, while its task runs), plus every
headless lead the resume chose to wait for (§11.2): this session cannot see its process, so it
stays in the list until its `dead` line or its PR; a headless lead this session launched
itself counts while its background task runs; `--live ""` when there are none. A `building` row that comes back
`orphaned` lost its lead without a notification (a lead that died on a usage limit can end
that way, and so does a launch that never happened after its lease commit, §7). Relaunch it
at once: `STATE relaunch <id> --cause session-end` (uncounted; nothing to
`TaskStop`; add `--ended` when that `ListAgents` list shows its `lead-<id>` task ended, or no
longer holds it), then `STATE launched <id>`, the bookkeeping commit, and a fresh
`lead-<id>` with the "you replace a stalled lead" paragraph (§11.1 step 4); the watchdog you
re-arm now takes `--forget <id>` (several relaunched: one comma-separated value,
`--forget <id>,<id>`). The relaunch refuses, and changes nothing, when this session launched
the lead and `--ended` is absent (read `ListAgents` again, and pass `--ended` only when it
shows the task ended), when another session that still runs started it, or when a Claude Code
process whose command line names the worktree still runs (a headless lead that is alive;
`--cause limit` refuses on this one too). On each, leave the lead to the watchdog's ladder
(§11.1) and never start a second lead. A lead that dies at launch is
not relaunched uncounted for ever: when the state file's Log shows that this slice's last
relaunch was already an uncounted one (`relaunch <id> cause=session-end` or `cause=limit`)
and the row shows no sign of life since (its age in `status` equals the minutes since its
`started`), do not relaunch it uncounted again. Ask `STATE relaunch <id> --cause stalled`
instead (§11.1 step 1): it answers `done_already` until `stale-after` has passed since
`started`, then counts, and the third is a stop. When you
yourself have just come back from a usage limit, pause it instead with
`STATE relaunch <id> --pause limit` (§11.3). Run `STATE limit back` once,
at that moment, before anything else (§11.3). A row flagged `gone` or `no-base-sha`
is a stop whatever else it says (§15).

## A lead's report (part of section 9)

2. **On a lead's completion notification:** the notification names the agent (`lead-<id>`);
   that `<id>` is the slice, whatever the report says. Parse the report; a `slice` value that
   differs from `<id>` is treated as `blocked` with `concerns: report names another slice`.
   - No lead report but a failed idle notification that names a usage limit → §11.3, a pause,
     never a block or a relaunch.
   - `status: blocked` → write its `concerns` with the Write tool to `<scratchpad>/blocked-<id>.txt` and run
     `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"` (rule 9 of `rules.md`; `set` logs it), go on with other slices.
   - `status: done` → `STATE pr-check <id>`. It fetches and returns
     `ok, number, url, head_oid, problems, dirty_paths` (a fetch that failed is itself a
     problem); the only PR this run may ever merge for `<id>` is the one it approves: OPEN,
     head `feature/<id>`, base `<trunk>`, from this repository (not a fork), its head commit
     equal to `origin/feature/<id>` as just fetched, and the slice worktree clean; its branch changes neither the
     roadmap's state file `docs/roadmap/<slug>.md` nor `docs/roadmap/<slug>.you.md`.
   - A non-empty `dirty_paths`: "The dirty tree (part of section 9)" below.
   - Any other `ok: false` → treat as blocked with the `problems` list; never fall back to the
     URL in the report. `ok: true` → `gh pr view <number> --json mergeStateStatus,statusCheckRollup`
     (the number from `pr-check`, never from the report), then the CI rule, then per
     `merge-policy`. An other-repo slice takes the `per-slice` path whatever the policy (§10);
     `pr-check` already judges it against that repository's trunk, and its CI rule and merge
     run in that repository's home.
   - `per-slice`:
     - `BEHIND` or `DIRTY` → dispatch a merge-forward lead: first
       `STATE agent start mf-<id> --role merge-forward --subject <id>`, then
       (`STATE kickoff merge-forward <id> --prompt-to <runfiles>/mf-<id>.md`, then
       `Agent({name: "mf-<id>", prompt: <its prompt>})`; pass
       `model: <roles.merge-forward from models show>` on this Agent call, none when it is null),
       wait for its report, parse it the same way, then
       `STATE agent end mf-<id> --outcome done|blocked|no-report [--from <reply>]` (§9), re-check.
     - Checks green and every `depends-on` slice `merged` → run `pr-check <id>` once more and
       merge only on `ok: true`: `gh pr merge <number> --merge --match-head-commit <head_oid>`,
       with the `number` and `head_oid` that `pr-check` just returned (GitHub refuses the merge
       if the head moved since; treat that as blocked and re-check). Never `--squash`, `--rebase`,
       `--delete-branch`. Then `cd "<home>" && git pull --ff-only`, log `merged <id> PR #<n>`,
       and `STATE gates ready` (§5), printing each returned line.
       A merged slice's raw wiki notes are now in home's `docs/wiki/raw/`; leave them: the
       librarian compiles them once the wave is merged (§12).
     - Dependencies not merged yet → leave the PR open and come back after they merge.
   - `integrate`: leave every owning-repo slice PR open (never merge one; the matrix says
     they conflict). Once the wave's last owning-repo lead has reported and every owning-repo
     slice PR of the wave passes `pr-check` and the CI rule, integrate (§10); the wave's
     other-repo slices are not waited for (§10). Dependencies under this policy: a dependent
     is dispatched once every dependency's PR is open, cut from the first open dependency's
     head (`base_ref`), so the stack merges in order without re-resolving. A cross-repository
     dependency counts only when merged (no open-PR relaxation): its dependent is cut from the
     trunk after that merge, never stacked on a branch of another repository. A slice counts as
     `merged` by the git rule once the integration PR lands — its branch becomes an ancestor
     of the trunk `<trunk>` with its head past `base-sha` — so `status` sees the wave merged without
     any PR state. Once the slice's PR passes `pr-check` and the CI rule, run `cd "<home>" && STATE built <id>`;
     run it again after each later clean `pr-check` (after "The dirty tree" fix and after
     "The CI rerun"). A refusal is not a stop: the slice is simply not built yet for early
     planning.

**A repeated report.** This holds for every agent: a lead, a planner and every other. A notification from an agent
whose report of the same launch was already parsed, that carries nothing new (the same report again, or a note that
nothing changed), gets no action and no chat line. A report that differs from the parsed one (a concern added, a
tree made clean) is new: parse it as the first one was, unless the agent's `agent end` has run or it is a lead
whose slice is merged. Such a report gets no `agent end` and no `pr-check` (the first is refused, the second fails
on a merged PR): write `late report <name>: <what changed>` with the Write tool to `<scratchpad>/late-<name>.txt`
and run `STATE log --from "<scratchpad>/late-<name>.txt"`, and nothing else. The reply to a message the
orchestrator sent that agent (the dirty tree, a nudge) is never a repeat, even when it reads the same.

**Slice counts in chat.** Every number of slices written in chat (merged, building, planned, left) is read from
`STATE brief`, run at that moment: `merged=<merged slices>/<all slices>` on its first line, and one line per slice
that is not merged, with its status. Never take a count from memory or from the notifications.

## The dirty tree (part of section 9)

   - **Clean tree.** A non-empty `dirty_paths` means the lead left work outside its commits, so
     the PR is not what it tested. Send it once:
     `SendMessage({to: "lead-<id>", message: "Roadmap PM: your worktree is dirty: <paths>. Commit tasks/roadmap/<id>.md and anything that belongs to a finished task, revert the rest, then reply."})`.
     Its reply arrives as a new completion notification: parse it and run `pr-check` again.
     When no clean `pr-check` follows within `stale_after`, relaunch the slice by the §11.1
     relaunch steps (`relaunch <id> --cause stalled`, which counts it). A headless lead has
     exited and cannot read a message: relaunch it at once the same way; when the script
     answers `done_already` (the lead ran less than `stale-after`), ask again once
     `stale-after` has passed since its `started`. When it answers `extended: true`, run `pr-check`
     again once its `until` has passed, and ask again if the tree is still dirty: the watcher prints no
     line for a slice whose PR is open.

## The CI rerun (part of section 9)

   - **CI rule: a red rollup always blocks a merge**, a known flake or not. Local test ids and
     CI job names are different namespaces, so "known" cannot be checked here.
     - Checks pending → Bash `run_in_background`: `cd "<home>" && gh pr checks <number> --watch --interval 30`;
       its completion notification ends the wait.
     - An empty `statusCheckRollup` can mean the checks have not registered yet. Wait once: Bash
       `run_in_background`: `sleep 60`, never in the foreground; its completion notification ends the wait. Then read
       `cd "<home>" && gh pr view <number> --json statusCheckRollup` once more. Not empty now: the branch above or
       below applies. Still empty: the repository runs no checks on this pull request, so the CI rule passes and counts
       the checks green; the lead's verify stands. Log it in the bookkeeping commit:
       `STATE log "no checks <id>: PR #<number> had none after one wait"` (the integration PR: `wave <N>` for `<id>`).
       A later empty read of a PR the Log already names in that line passes at once: no second wait, no second line.
     - Failing → find the failed run of the PR's head and re-run its failed jobs once:

       ```
       cd "<home>" && gh run list --branch <branch> --json databaseId,conclusion,headSha --limit 10
       cd "<home>" && gh run rerun <databaseId> --failed
       ```

       `<databaseId>` is the failed run whose `headSha` is the PR's `head_oid`. Log
       `CI rerun <id> run <databaseId>` and watch again. Still red:
       write `CI red after rerun: <job names>` with the Write tool to `<scratchpad>/blocked-<id>.txt`, run
       `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"` (`set` logs it), and continue with
       the others.

## The red local check (part of section 9)

**Red local check.** Wherever the run itself runs `setup-checks` or a Success criteria line
(integration, §10; the tail), save the output to a scratchpad file, and its exit status in the
same Bash call (`... 2>&1; echo "exit $?"`). On a non-zero exit run
`STATE baseline compare --from <file> --exit <code> --record`. It returns `new`, the failing ids
the wave's baseline does not hold, and `known`, which `--record` lists under `## Flaky` (make
the bookkeeping commit). Only the `new` ids, minus any the slice's lead report named flaky, are
red: they stop that slice or that merge (§15). Read those from `flaky` in `status` (the slice's
ids, which `report` stored from the report's `- flaky:` line); a report without that line names
them in its `verification` or `concerns`. Known
ones are logged and the run continues. A non-zero exit whose output yields no failing id at
all (a collection or import error) counts as new. An `error` that the check command
could not start is no failure and never goes to the integrator: it stops that slice or that
merge (§15) with the §3 line, naming that command.

The integration's one run at the tip is judged by `STATE integrate tip` (it subtracts the flaky ids of every slice of
the wave together and records the known ones), and a probe of the search by `STATE integrate probe`, in place of
`baseline compare` (§10).

## Quiescence and replies (part of section 15)

1. `TaskStop` the watchdog. A sit-in Monitor for a slice still waiting on its plan stays
   armed: its `planned <id>` line resumes this session. Background agents are never left
   running unwatched.
2. `STATE status --write-map` and the bookkeeping commit.
3. `waiting_on_user` holds only the gates that are `ready` now. When it is non-empty, print
   one block per item:

   ```
   Waiting on you: <id> — <done_when>
   Look at: <look_at>
   When done, reply: <reply>
   ```

   The `Look at:` line is printed only when the item's `look_at` is not empty: it holds the
   absolute path or the URL the slice's lead named, or the sentence that the slice named no file or
   that the link's path is not there yet.

   When `waiting_later` is non-empty, one line after them names the gates not ready yet, each
   with what it waits for: `Later: <title> (waits for <waits_for>), <title> (waits for <waits_for>)`.
   Then, when either list is non-empty, one line, `Instructions: <you_path>` (the status
   payload's `you_path`): the generated `docs/roadmap/<slug>.you.md` lists them under
   `Do now` and `Later` and walks the user through each step.

4. One chat report: the slices merged with their PR numbers and the integration PR; the slices
   blocked, each with its owner and the line to type (a paused slice is never one of them); a
   `cut: resolving` row is none either, and a `cut conflict:` row is listed with the block of §6.1, reply lines included;
   relaunches per slice; worktrees kept,
   with their reason, and the processes stopped to remove them; gates by kind (advisory
   listed, slice with the slices it holds, release with its done-when) and state; flaky ids
   recorded this run; one `Raw notes skipped: <note> (<reason>)` line per `skipped` entry of
   this session's librarian reports (§12); and `Board: <board_url>`. A blocked slice whose
   `wiki_notes` is above 0 adds `N raw notes on its branch, unmerged`. When `STATE go show`
   lists answers taken (`took`, after the last `go: on`) and its `section_of_took` is `run`, print
   them last, under `Decided for you:`, one line each starting `- `; when it is `planning`, those
   answers were printed at the manifest's approval line: print nothing.
5. Close with the `text` of `STATE kickoff next` under `Next:`. The run is at rest
   here, so its first line offers a clean session; while a lead is live the turn does not end,
   and nothing suggests one.

A reply in this session that starts with `done <gate>` or `tick <gate>` (several ids allowed)
runs `STATE tick <gate>...`, the bookkeeping commit, and re-enters §9 step 1. A
reply `go` re-enters §9 step 1 (for `<KEY> in .env` gates, which auto-tick).
`/roadmap:run tick <gate>...` in a fresh session does the same. A reply that starts with
`cut <id>` follows §6.1, here and as `/roadmap:run cut <id> ...` in a fresh session.

**An answer for a live agent.** Whenever the user's answer, approval or instruction is meant for a live agent, first
write it to `<runfiles>/answers-<name>.md` (`<name>` is the agent's name: `lead-<id>` for a lead), and only then send it
with `SendMessage`. Write that file with the Write tool, never through a shell line: read it first when it is there,
then write it whole with the answer added as a new last line, `<YYYY-MM-DD HH:MM> <the answer>`, since the Write
tool replaces the file. Never put a secret value in it. A lead reads that file before it reports `blocked`, and a
relaunched lead finds it there.

A go the user gave in plain words for this run (`rules.md`, "The standing go"; tune's, carried into the
run, included) is written at once with `STATE go spoken`, so a compaction keeps it:
`standing_go.spoken` in `status` is true while it holds for this session. It ends where the run's
command ends, not where a turn ends: when `standing_go.spoken` is true, run
`STATE go spoken --end` at §14 step 3, and before §1 or §2 ends the turn
on an approval line for the next `/roadmap:run`. At the quiescence it still holds: the run goes on in
this session when the user answers. The stop of a second watcher writes nothing for it: the line is
this process's alone and ends with this session. It is not the go of `/roadmap:go` and never turns it on.
