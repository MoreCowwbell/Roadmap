# Run: the start, preflight, the board, the smoke and the resume

Part of `/roadmap:run`: this file holds §1, §2, §4, §8, §11.2 and Re-entry of the run skill.
The index in the run skill names the file that holds each section.
Read this file when that index or the `next:` line of `brief` sends you to one of its sections.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the run skill;
write `STATE` out in full in every command you run.

## 1. Where are we

```
STATE brief
```

`brief` prints plain text, not JSON: its first line is
`roadmap <slug> status=<status> wave=<N> trunk=<trunk> merged=<merged slices>/<all slices>`,
then, each only when it holds something, the go (`go:`), the models (`models:`), one line per slice that is not merged
(status, flags, age, PR, launcher, title), the open agents (`agents:`), the paused slices
(`paused:`), what waits for the user (`waiting:`), the watcher (`watcher:`), a return from a usage
limit (`limit:`), the marks (`marks:`), and last `next:`, what to do and the file and section to
read for it. It is the read of a start, of a resume (§11.2) and of each monitor expiry (§9), in
place of a full `status`: a start runs it plain; a resume and an expiry run it with `--live`, which
adds each row's `orphaned` and `lead-lost` flags as `status --live` does. `status` stays where a
step needs a value `brief` does not print (the tuning round's `last_wave`, the red check's `flaky`,
the board, `/roadmap:status`). A step that reads a field `brief` does not print, or prints cut
short (a row's `started`, its full `blocked` text, a cut question's text and its `Recommended:`
line, a stored cut `answer`, `concurrency`, `flaky`, a mark's full value, `last_wave`), runs
`STATE status` at that step and reads it there; no step runs it only to find its place.
Print its first line. Outside home it refuses with an error that starts
`not home`: name the home it gives and say to open the session there. Typed as `/roadmap:run tick <gate>...`:
run the ticks first, as §15 does for a `tick <gate>` reply. Typed as `/roadmap:run cut <id> <reply>`:
the reply rules of §6.1 apply once the resume (§11.2) is done.

When the user typed `/roadmap:run` themselves in this message and no other command carried a go
into it in this same turn (tune's or `/roadmap:next`'s go, as `references/rules.md` describes), a
`go: spoken` line in `brief` is the go of an earlier command: run `STATE go spoken --end`
and the bookkeeping commit before anything else. A re-entry after a compaction types no command,
so the go still holds there.

**Models.** Unless the status is `intake`, `merged` or `released`, read them once, before the
first agent of this session starts:
`STATE models show --slug <slug>`
(`<slug>` from the first line of `brief`). Keep its `roles` and `agents` for every Agent call below
(`references/models.md`). Print this one line, and ask nothing; the name of a tier is
`tier_names[<tier>]`, or `this session's model` when it is null, and the last words are
`this roadmap's choice` when `source` is `roadmap`, else `this machine's defaults`:

```
Models for this roadmap: judgement work on <name> (<tier>), building on <name> (<tier>), <this roadmap's choice | this machine's defaults>. Change them with /roadmap:models.
```

Whenever the status payload is read again, compare its `models` (`top`, `builder`, `source`)
with what you hold; `brief`'s `models:` line (`top=`, `builder=`, `source=`) is compared the same
way. When they differ, run `models show --slug <slug>` again, keep the new
`roles` and `agents` for every agent and kickoff from then on, and print the line again. A
lead already running keeps the models its kickoff named until it ends.

Then, by the header status:

- `intake`: say ``Roadmap <slug> is being scoped; finish `/roadmap:intake` first.`` and stop.
- `setup`: follow `references/planning.md` from step 1, the slice screens.
- `planning`: follow `references/planning.md` from step 3. Its `plan-check` picks up every plan
  file that already validates before anything is spawned, so a planner that finished while no
  session watched is never run twice.
- `manifest`: a first run; continue at §2.
- `running`: a resume (§11.2). Judge the `permission mode` row of §2 first, before anything is
  relaunched: when it fails, print its line and end the turn. When the Log holds an `approval asked: <names>` entry with no
  `approved <names>` entry after it, the approval record (§2) comes first.
- `tuning`: a tune round from `/roadmap:tune`. First bring home's trunk up to origin:
  `cd "<home>" && git fetch origin && git merge --ff-only origin/<trunk>`; when the merge refuses
  because the trunk `<trunk>` holds commits origin lacks, `cd "<home>" && STATE trunk push` (it
  replays them onto origin); because a local change is in the way, show git's line and go on (the
  bookkeeping commit's push replays this roadmap's commits onto origin). Then `STATE rules install`: the
  tail retired the "Roadmap sessions" section, and the round's planners and leads need it.
  Then run `STATE status`: when its `last_wave` exceeds `wave`, run
  `set header wave=<last_wave>` and `log "wave <last_wave> started"`. Then the bookkeeping
  commit with `CLAUDE.md` added (`git add CLAUDE.md docs/roadmap && ...`), §4 (`board start`),
  and `references/planning.md` from step 3. Its step 6 prints the approval line naming the
  round's new worktrees and ends the turn; the next `/roadmap:run` builds them.
- `merged`: print the `text` of `STATE kickoff next` word for word, with no label above it, and
  stop.
- `released`: say `Roadmap <slug> is closed.` and stop; with `close_incomplete` true in
  `STATE locate`, say `/roadmap:done finishes the close.` instead.

`references/planning.md` ends its step 6 by printing the manifest's approval line and ending
the turn. The user's next `/roadmap:run` arrives at status `manifest`: that is the approval.

## 2. Preflight, from the repo at this moment

```
STATE gates auto-tick
STATE preflight --model '<model id>'
```

`<model id>` is your own model's id, as your system prompt names it, in single quotes; every
`STATE preflight` call of this section passes it, the `--fix` ones too, until the user declines
the window (step 4).
`gates auto-tick` runs first (§5), so a `slice` gate whose env key is now in `.env` does not
fail the `gates` row. Print the checks table (name, ok, detail). Add one row yourself:
`permission mode` — ok only when your session cannot prompt per tool (bypass or auto-approve);
a mode that can prompt would stall every lead. While a slice neither merged nor parked has
`lead: headless`, it is ok only in bypass mode: that lead is a process in bypass mode, and a
session in another mode has no leave to start one. The detail then names those slices.

Rows of note:
- `gates` fails only when the open `slice` gates hold every slice of the wave that could be
  dispatched. While one is free, the row is ok and its detail names what each gate holds
  (`keys blocks api; free to dispatch: ui`, then ` (advisory open: <ids>)`): those gates stop
  only their own slices (§15) and are listed under `Waiting on you` once ready.
- `repo <name>` exists only for a repository that still has a work slice neither merged nor
  parked; a repository whose slices are all in gets no row. Its detail
  `home missing: run creates it` is not a failure.
- `compact window` offers the compaction window for your model. Its `ask` fix writes
  `modelSettings.<model id>.autoCompactWindow`, the plugin option `compact_window`'s value
  (250000 by default), into the home's `.claude/settings.local.json`, every other key kept, and
  adds that file to the repository's `info/exclude`, so git sees nothing. The script drops a
  `[...]` suffix from the id (`[1m]`): the key is the base id, which Claude Code matches for the
  id with or without it. What it changes: every
  session started in that folder on that model compacts near the value less 33k (217k at the
  default); a session started in a lead's worktree is not touched; a model whose own window is
  not larger than the value is not affected (at the default, a model with a 200k window); the
  value holds from the next start of a session there (a running session keeps its window:
  observed), so this session keeps its own. An agent the session starts on another model keeps
  its own window; one on the session's model shares the window (the planners by default; the
  leads when both tiers are alike or pass no model). A value the user already set, in either
  settings file or by the environment variable `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, is left alone
  and reported: the row is ok. The plugin option `compact_window` changes the value or switches
  the offer off (`off`, and the row is gone):
  `STATE settings set 'compact_window=<a whole number of at least 100000, or off>'`, and
  `/roadmap:install` shows it. A file that cannot take the value safely (not a
  JSON object, tracked by git, a folder or a link) makes it a `user` row: its note is the fix.

Every failing row carries a `fix`: `kind` (`auto`, `ask` or `user`), `commands` (shell lines
to run from `cwd`, empty for `user`), `cwd` and `note` (the one-line safety fact or warning).
None of the shell commands of a fix ever stashes, resets, cleans, rebases or forces; the script
refuses such a command when it builds the fix and again when it runs it. One fix is the script's
own `trunk push`: the auto fix of a trunk ahead of or diverged from `origin/<trunk>` whose
unpushed commits are all this roadmap's bookkeeping. Inside the script it replays those commits
onto `origin/<trunk>` (a rebase that puts uncommitted work back), then pushes; it never forces.
Then, in this order:

1. **Auto.** Any failing row of kind `auto`:
   `STATE preflight --fix auto --model '<model id>'`. It runs
   those fixes (a row stops at its first failing command) and returns the re-checked payload
   plus `fixed` and `failed`. Print `Fixed: <row> — <note>` per `fixed` entry and
   `Not fixed: <row> — <command>: <error>` per `failed` entry. The script logs one
   `preflight fixed: <row> — <note>` line per fix: make the bookkeeping commit once the
   re-checked `on_trunk` row passes (on another branch it would land there; it then waits for
   the commit after the yes below). The fixes: a home on another branch with a clean tree is
   switched to its trunk (the branch keeps its commits), a home behind origin is
   fast-forwarded, unpushed `Update roadmap <slug>` and librarian `Compile <author> <slug>`
   commits (touching only `docs/wiki/`) are pushed, and a
   wave with unplanned slices is set to `status=planning`.
2. **Ask.** For each row still failing with kind `ask` (a dirty tree to carry along, unpushed
   work commits, a diverged trunk): print its `commands`, each as `cd "<cwd>" && <command>`, then
   its `note`, then `Reply yes to run it.` The `compact window` row is proposed on its own line,
   after the others, so it can be declined alone.
3. **User.** For each row still failing with kind `user`: print `<row>: <note>` and the fix
   from this table:

   | check | fix to print |
   |---|---|
   | `trunk` | `git config roadmap.trunk <branch>`, or finish `/roadmap:setup` |
   | `home` | open the session in home (`<home>`), on the trunk `<trunk>` |
   | `clean` | commit or move the listed paths; the run itself only edits `docs/roadmap/` |
   | `trunk_synced` | diverged while home is off the trunk `<trunk>`, or no `origin/<trunk>`: the note says which; settle it by hand in home (`<home>`) |
   | `gates` | do each gate the detail names, then `/roadmap:status tick <gate>` (only `slice`-kind gates fail this row) |
   | `gh` | `gh auth login` |
   | `policy` | `/roadmap:manifest` |
   | `wiki` | update the roadwiki plugin, by the fix its note names: the wiki exists but `wiki_compile.py` is not reachable, or has no `find` subcommand, so every planner's search and lead's note command would fail |
   | `repo <name>` | the fix its note names, typed in that repository: configure `roadmap.trunk` there, commit or move its dirty paths, push or move commits ahead of origin, finish the roadmap live there or park its slices, `gh auth login` there; `home missing and <path> has <trunk> checked out`: check out another branch in `<path>` (`git switch main`), so the run can create the home |
   | `permission mode` | A run starts agents that cannot stop to ask you before each command. Close this session and start it again with `claude --permission-mode bypassPermissions` in `<home>`, then type `/roadmap:run`. In an auto-approve session that only a `headless` slice holds back, say so and name the other way too: on the user's word, change the slice to `lead: agent` (`references/handoff-block.md`, its `lead` rule), then this check again. |

4. **Stop or go on.** Every row passes: go on below. An `ask` row printed: end the turn. A
   reply `yes` in the user's own message runs
   `STATE preflight --fix ask --model '<model id>'`,
   prints its `Fixed:` and `Not fixed:` lines as in 1, makes the bookkeeping commit once
   `on_trunk` passes (as in 1), and runs §2 again from the top. One exception to the stop below:
   a reply that says no to the window, alone or beside a yes to the rest (`yes, but not the
   window`), is not a stop for that row. Every remaining preflight call of this run, the rerun of
   §2 included, goes without `--model` (`STATE preflight`, and after that yes
   `STATE preflight --fix ask`), so the row is absent and the other rows go as above; the window
   is offered again at the next run's preflight, and the option set to `off` ends the offer. Any
   other reply runs nothing, and the run stops here. With no `ask` row, any row still failing
   stops here, before the first worktree; end with `Next:` and the `text` of `STATE kickoff next`. One
   exception: `wave_planned` still fails after its fix (the plans are not written yet); when
   it is the only failing row, make the bookkeeping commit and follow
   `references/planning.md` from step 3 in this session, as §1 does at status `planning`.

There is no worktree question: typing `/roadmap:run` after the approval line was the approval.
When `STATE probe` reports a `synced_folder` (a folder Dropbox, iCloud or OneDrive syncs),
print this line once:

```
Pause <synced_folder> syncing while the run creates worktrees.
```

Then `set header status=running`, `log "run started"`, and the bookkeeping commit.

**Approval record.** Planning step 6 logs `approval asked: <names>` (its `repos_named`, joined
by `, `) when it ends the turn on an approval line that names other repositories. At `running`
that happens only when the manifest payload's `needs_approval` is true (a wave added a
repository): it prints `approval_line` and ends the turn. The next `/roadmap:run` finds that
entry with no `approved <names>` entry after it, and that typed command is the approval:
`set header approved-repos=<approved-repos and those names, joined by ', '>`,
`log "approved <names>"`, and the bookkeeping commit. At `running` this comes before anything
else; the run then continues by the normal resume path (§11.2, its §4 board restart
included), with the §3 baseline first when the Log has none for wave `<N>`. The first run at `manifest` makes the same `set` and
`log` in the commit that sets `status=running` above, before §3; no such entry means no other
repository and nothing to set.

## 4. Board

```
STATE board start
```

Print its `url` once, as `Board: <url>`. A fresh start (`reused: false`) wrote `board-url` and
`board-pid` to the header: make the bookkeeping commit. A refusal (an error that starts
`roadmap_board.py not found`, or a board that did not start) is logged with
`log "board: <error>"` and the bookkeeping commit; the run continues without a board.

## 8. One-slice smoke (first run of a project only)

The smoke runs once per project: look for a `smoke passed` line in the state file's Log; when
it is there, skip this section. Otherwise the first lead runs alone, whatever `concurrency`
says, and the watchdog (§9) is armed before that lead launches. Note the head of the trunk `<trunk>` before
the lease and write it at once: `STATE mark smoke-start --value <that head>`. A re-entry whose
`status` shows `smoke-start` in `marks` notes no new head: that value is the noted head. The smoke passes when all of:

- its commits are on `feature/<id>` only: `git -C "<home>" log <noted head>..<trunk> --format=%s`
  shows nothing but your own `Update roadmap <slug>` commits;
- home is untouched: `git -C "<home>" status --porcelain` empty and home still on the trunk `<trunk>`;
- a PR against the trunk `<trunk>` exists: `gh pr view feature/<id> --json baseRefName` names it;
- the watchdog printed no `dead id=<id>`, `gone id=<id>` or `error` line while the slice
  built (a healthy slice prints no line at all until its `done`);
- the report parsed.

Any miss: stop the run with the evidence and the state as it is (the worktree and branch
stay), ending with `Next:` and the `text` of `STATE kickoff next`. Pass: `STATE log "smoke passed"` plus the bookkeeping commit, continue with
full concurrency.

### 11.2 Resume

When the Log holds no `baseline:` line for wave `<N>` (a §3 stop), §3 comes first.
First §4: `board start` reuses a board that still answers and starts one that does not.

A fresh session with status `running`: before the watchdog is armed, run
`STATE brief --live ""`. It marks every `building` row `orphaned` — no lead of
*this* session owns it — and reads the watcher's lease (§9) into its `watcher:` line:
`watcher: none` when no lease is live, else `watcher: runs mine|other|unknown gh=<true|false|unknown> pid=<pid>`.
A lease is live while its process runs, however old; a lease whose process is gone, or
cannot be checked, still counts as live until it is 10 minutes old (a watcher flickers between one
monitor's expiry and the next), and no lease at all is gone.
This `brief --live ""` is the resume's read, in place of a full `status`: beside the lines of §1's
`brief` (the paused slices, the open agents and their `wait_until`, what waits, `limit:`) it carries
each row's `orphaned` and `lead-lost` flags.

- `watcher: runs mine`: the watcher is this session's own; it outlived a cleared context
  or a compaction inside the same Claude Code process. No other session runs this roadmap: keep
  that monitor, arm no second one (`watch` would refuse it, §9), and go on with the resume below
  as when no session watches. A resume did not just see that monitor end; a re-arm refused right
  after this session's own monitor's expiry notice or its own `TaskStop` of it is §9's other case
  (the watcher outlived its monitor).
- `watcher: runs other` or `runs unknown` (whose lease cannot be told: it is read as another's, as
  the released skill reads every live lease): another session is running this roadmap. Say so:
  `Another session is running roadmap <slug> (its watcher is pid <pid>). Close that session, or wait until it ends, then type /roadmap:run here again.`
  Start no lead, arm no watchdog (`watch` refuses a second watcher while that one's process
  runs, §9), relaunch and commit nothing, and end the turn. When the user says no such session is open, the watcher
  outlived its session: they end process `<pid>` themselves, then type `/roadmap:run` again.

Otherwise (`watcher: none`, no live lease) no session watches this roadmap. What a live run showed: an agent lead does not
outlive the session that started it (in one run of 17 slices, 4 of 13 lead relaunches were
agent leads that died when the orchestrator's session was closed); a headless lead can. So
`status` adds `lead-lost` to every orphaned `lead: agent` row, never to a headless one.
Not to a lead whose `started` is under 10 minutes old while no lease has been written since: it may
be waiting for its watcher's first poll. Per row and its `flags`:

- `lead-lost` (an agent lead): it died with its session. Relaunch it at once, without waiting
  out `stale-after`: `STATE relaunch <id> --cause session-end` (uncounted; nothing
  to `TaskStop`; `--ended` as in the sweep (§9), from `ListAgents` read at that moment), then
  `STATE launched <id>`, the bookkeeping commit and a fresh `lead-<id>` as in
  §11.1 step 4 (the "you replace a stalled lead" paragraph); the watchdog armed below takes
  `--forget <id>`. A refusal is one of the sweep's three (§9): leave the lead to the
  watchdog's ladder, never start a second lead. The sweep's limit holds here too (§9): when
  the Log shows this slice's last relaunch was already uncounted (`relaunch <id> cause=session-end` or `cause=limit`) and the row shows no
  sign of life since, the lead dies at launch: ask `relaunch <id> --cause stalled` instead.
  When this session has just come back from a usage limit, pause it with
  `relaunch <id> --pause limit` instead (§11.3). Run `STATE limit back` once, at
  that moment, before anything else (§11.3). In a fresh session, a `limit_back` in `status`
  that is not null says the same.
- `orphaned` without `lead-lost` (a headless lead) and **not** `stale` (heartbeat younger than
  `stale-after`): someone may still be working in that worktree. Do not relaunch. Arm the
  watchdog **with `--gh`** (a resume's watcher asks GitHub each poll, so an orphaned lead that
  finishes after this session started still produces `done id=<id> status=pr-open`) and
  wait, counting its `lead-<id>` among this session's lead ids (§9). No line, or a `heartbeat` line,
  means it is alive — leave it alone until its PR appears, then merge as usual (`pr-check` first, like any PR).
  Also run `STATE pr-check <id>` for every orphaned slice at every monitor expiry
  (30 min) as a belt to the watcher's braces. The §11.1 ladder applies: an orphaned lead
  cannot receive the message, so its `dead` line means it died: fall through.
- A headless lead's row `orphaned` and `stale`: the previous execution is gone. Relaunch by the §11.1 relaunch steps
  (`relaunch <id> --cause stalled`, which counts it; the "you replace a stalled lead"
  paragraph). The script refuses a third relaunch: a stop (§15). When this session has just
  come back from a usage limit, pause the row instead (§11.3). Run `STATE limit back`
  once, at that moment, before anything else (§11.3). In a fresh session, a `limit_back` in
  `status` that is not null says the same.
- `paused` rows (status `paused`, listed in `status`'s `paused`): their lead is gone and
  waits for its relaunch. Probe them at once by §11.3, and again at each monitor expiry.
- `gone` or `no-base-sha`, whatever other flags the row carries (`lead-lost` included): a stop
  for that slice (§15); a human decides.
- `pr-open` rows go straight to the merge step (§9 step 2 from `pr-check`).
- `blocked` rows: re-probe the cause the row's `blocked` text names: `pr-check <id>` for a
  dirty tree or the PR's state, the CI rollup through `gh pr checks <number>`, the worktree's
  presence for `gone` or `mismatch`, `plan-check <id>` for a failed planner, this session's mode for a `headless` slice that needs bypass mode. When the cause is
  gone, `set slice <id> blocked=` (the empty value clears it), make the bookkeeping commit,
  and continue with the slice where its status now says. Otherwise keep it blocked and list
  it in the report with its owner and the line to type. A `blocked` text that only looks
  like a pause (anything but the two texts §11.3 names) is an ordinary block: never relaunch it.
- `cut: resolving` rows: a fresh session has no live `cut-<id>` agent. Enter the loop of §6 step 2
  again at step 1 for each; it is safe to repeat.
- `cut stopped:` rows are ordinary blocked rows, the owner's: re-probe each with `cut-check <id>` as the
  probe. Once it is `ok`, run `STATE cut <id> --clear`, make the bookkeeping commit, and the
  next `dispatch` hands the slice out. Otherwise keep it and list it with its owner.
- `cut conflict:` rows belong to the owner: list each with its reply lines (§6.1), never retry one and
  never clear one by the re-probe rule of the `blocked` rows above. A row whose `cut` shows an
  `answer` is answered: apply it by §6.1 and do not list it.
- A header `integration-worktree` already set under `integrate`: §10 resumes at step 2, adopting
  the worktree; a slice branch already merged into it is not merged again.
- An open agent record (an entry of `status`'s `agents` that is no lead, with `lost` true: no agent of this
  session runs it; `status` shows its `restarts`): its agent died with the previous session, or its
  completion was never seen. Treat it as a `dead` line of §11.1 with that role's steps, restart included
  (`agent start ... --cause dead`, counted, so an agent that dies at launch cannot loop; the second is
  the role's cap). Run no `agent check` here: the agent is gone, not silent. A planner's open record: `plan-check <id>` first; `ok: true` adopts the files as step 5
  of `planning.md` does, and the record is closed with `agent end plan-<id> --outcome done`.

Then arm the watchdog (§9: `--gh`, and `--forget <id>,<id>` naming every slice relaunched above) and
continue the loop (§9). A resume's relaunch counts only when a stale heartbeat caused it
(`--cause stalled`); a `session-end` relaunch never counts.

## Re-entry
A dead session, a stop, or a fresh terminal: open a session in home and type `/roadmap:run`.
It reads the state file and resumes wherever the roadmap is: planning, the manifest, building,
or the tail.
