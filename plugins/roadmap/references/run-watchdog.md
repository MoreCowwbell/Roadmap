# Run: the watchdog lines and the usage limit

Part of `/roadmap:run`: this file holds §11 with §11.1 and §11.3 of the run skill.
The index in the run skill names the file that holds each section.
Read this file when that index or the `next:` line of `brief` sends you to one of its sections.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the run skill;
write `STATE` out in full in every command you run.

## 11. Stale ladder and resume

### 11.1 Watchdog lines — the stale ladder runs on `stale` and `dead`

A lead that runs a command expected to take longer than 15 minutes writes
`busy-until: <ISO minute>` into its checklist first (its kickoff says so), which holds the
age at 0 until that minute, for at most 120 minutes after that checklist write. The end of
the hold counts as a sign of life, so a command that overruns it gets a `stale` nudge before
any `dead`.

- **`stale`** is the nudge, sent once per stage: on the first `stale` line for a slice since
  its launch or its last `heartbeat` line, `SendMessage({to: "lead-<id>", message: "Roadmap PM:
  no commit, checklist change or file edit for <age>m. Reply with your current task, whether
  you are blocked, and how many more minutes you need; commit what is green."})`. A repeated `stale` line inside the same
  stage (one every 30 minutes) needs no second nudge. The first `stale` line after an extension ended
  is nudged like a first one.
- **The reply to a nudge**, a lead's or another agent's. Not blocked: run
  `STATE agent extend <name> --for <minutes>` with the minutes it asked for (30 when it names no number).
  An extension is at most 60 minutes, and an agent gets at most two until its next sign of life; the script
  counts them. Its age keeps counting, but the watcher says nothing about it until the extension ends.
  `granted: false` needs no action. Blocked: no extension; a lead's block is handled by its report.
- **`dead`** (the age passed twice `stale-after`) is the relaunch, on its first line. A `stale`
  or `dead` line that comes just after you yourself came back from a usage limit is no
  stall: pause the slice instead (§11.3). Run `STATE limit back` once, at that
  moment, before anything else (§11.3). The relaunch, which the script counts, caps and
  guards (you never set `relaunches`, or a relaunch's `started`, yourself):
  1. `STATE relaunch <id> --cause stalled`. It comes before any `TaskStop`, so a
     refusal leaves a lead that may still be alive untouched. Only `stalled` counts toward
     `relaunches`, two at most. Its answers:
     - `relaunched: true`: go on with step 2.
     - `done_already: true`: the row's `started` is younger than `stale-after`, so this is a
       repeated `dead` line for a slice already relaunched. Nothing to do.
     - `extended: true`: the lead has more time, because an extension runs or because the lead or
       one of its helpers put something out in the last 15 minutes. Nothing changed: no `TaskStop`,
       no message, no commit. The watcher speaks when the extension ends.
     - an error naming a process that still runs in the worktree (a build, test or tool
       command naming it): its lead may be alive inside a long command. Leave the slice as
       it is (no `TaskStop`, no message, no commit) until its next `dead` line, which asks
       again. The guard sees command lines, not working folders: a command the lead started
       inside the worktree with relative paths (`cd "<worktree>" && pytest`) names no
       worktree and is not seen. What covers such a command is the heartbeat (the files it
       edits) and the checklist's `busy-until` line, not the guard; the accepted answer's
       `process_check` says the same.
     - an error that names a running process and says it is a stop: the row's age is past
       three times `stale-after`, so the refusal has ended. The script has written
       `blocked="process <name> pid <pid> still runs in the worktree"` and logged it; it
       stopped nothing. It is a stop (§15) with an owner, who ends that process or clears
       the block: `TaskStop` the lead, make the bookkeeping commit, launch nothing.
     - an error for a third relaunch: the script has written `blocked="third relaunch due"`.
       It is a stop (§15): `TaskStop` the lead, make the bookkeeping commit, launch nothing.
     - an error because the row is blocked or paused: nothing to do.
  2. `TaskStop` the lead (`task_id: "lead-<id>"`, or the background task id of a headless
     lead); keep the branch and the working tree exactly as they are. Then
     `STATE launched <id>` and the bookkeeping commit (the new `started` restarts
     the heartbeat clock: the replacement gets a full `stale-after` before its first `stale`
     line, and its ladder starts over).
  3. `TaskStop` the running watcher and re-arm it with `--forget <id>` (drops the dead
     lead's stage, the time of its last line and its signature; keep `--gh` if this is a
     resume).
  4. Launch a fresh `lead-<id>` (§7 step 2) whose prompt is this paragraph, a blank line,
     then the `prompt` line of its kickoff (a headless lead gets the paragraph inserted at the
     top of its kickoff, after the `/contract` line when the kickoff opens with one, written to
     its `--out` file with the Write tool): "You replace a stalled lead. First `cd "<worktree>" && git status &&
     git log --oneline -5` and read `tasks/roadmap/<id>.md`. Per task state, commit the
     uncommitted work that belongs to a finished task or deliberately drop it by
     reverting the files to the last commit's content with a normal edit — never
     `git reset`, never `git checkout --`, never `git clean`."
- `heartbeat` → the lead is alive again; its next `stale` line is a new stage and starts the
  ladder over (a new nudge).
- `stale agent <name>` / `dead agent <name>` / `heartbeat agent <name>` → an agent that is not a lead
  (§9, the agent record). `stale` is a nudge on its first line since its attempt began or its last
  `heartbeat agent` line: `SendMessage({to: "<name>", message: "Roadmap PM: no commit, file edit or
  hold for <age>m. Reply with your current task, whether you are blocked, and how many more minutes you need."})`;
  its reply is handled as above. On `dead`, before anything of the table below, run `STATE agent check <name>`.
  Only `stop` goes on to the `TaskStop`; `extended` and `alive` do nothing: no message, no commit, and the
  watcher speaks again when it is due. The check is for a `dead agent` line the watcher printed, never for a
  record a resume found `lost` (§11.2). An error that the name has no open record means that no recorded
  agent runs: nothing to stop. After a `stop`, `dead` is the
  role's restart on its first line, by the table below, once: read the agent's `restarts` in `status`'s
  `agents` first; `0` is the restart, `1` or more is the cap (the second `dead`). A `stale` or `dead`
  line that comes just after you came back from a usage limit is no stall: §11.3. Run
  `STATE limit back` once, at that moment, before anything else (§11.3). A restart is
  `TaskStop` (`task_id: "<name>"`), the role's steps, then
  `STATE agent start <name> --role <role> --subject <subject> --cause dead` (the new
  attempt's watch record starts clean), the bookkeeping commit, and the same kickoff and `Agent` call as
  at its first start. The cut agent is the exception: its restart enters the cut loop (§6 step 2), whose
  step 3 writes the start, with `--cause dead`; write no other. A long command with no file change (a full check run): the agent runs
  `agent busy <name> --for <minutes> --slug <slug>` itself (its kickoff says how), at most 120
  minutes, which holds its age at 0 until then; the end of the hold counts as a sign of life.

  | Role | `stale` | `dead` | Cap (second `dead`) |
  |---|---|---|---|
  | planner | nudge | stop it; `plan-check <id>` first, and adopt valid files as a resume does (§11.2; close its record with `agent end plan-<id> --outcome done`); otherwise move its two files to the scratchpad, never delete them, and start it again | the row is blocked `planner stopped twice` for the owner |
  | integrator | nudge | stop it; `git add -A && git merge --abort` in the integration worktree when a merge is in progress; enter §10 again; `STATE integrate steps` says where it stands: check the worktree back out to its branch when `detached`, then follow `next` (§10 step 3) | the wave's integration is blocked for the owner, as a failed integration is today (§10 step 3.4) |
  | librarian | nudge | stop it; reclaim the compile lock only once no compile process for this wiki still runs, else wait for its 3600 s; start it again | `librarian blocked: stopped twice`, as today (§12; the run goes on) |
  | cut | nudge | stop it, enter the cut loop again (§6 step 2; a counted start: after the third, step 2's no-report question) | the existing `--no-report` question (§6 step 2) |
  | merge-forward | nudge | stop it; if the branch on the remote already holds the merge of the trunk `<trunk>`, close it as done (`pr-check`); else abort an unfinished merge and start it again | the row is blocked for the owner |

  An agent that ends with no usable report gets `agent end --outcome no-report` and the same restart
  (`--cause no-report`, counted with `dead`), so it cannot loop. A cap ends the record:
  `agent end <name> --outcome blocked`, and the cap's action.
- `gone` → a stop for that slice (§15): `set slice <id> blocked="worktree gone"` (the branch
  is intact; the directory is not). The line repeats every poll; act on the first.
- `done` → nothing; the completion notification carries the report (on a resume, §11.2).
- `error <text>` → run `STATE status` yourself; if it errors too, stop and
  report the error.

### 11.3 Paused slices and the usage limit

A slice whose lead is known dead and cannot be replaced yet is paused, by
`STATE relaunch <id> --pause limit` (a usage limit) or `--pause slot` (no lead
slot free). The script writes the row's `blocked` text, `paused: usage limit, retry after
<ISO minute>` (60 minutes from now) or `paused: waiting for a lead slot`. Only those two
texts are a pause; any other `blocked` text, one a person wrote that starts with `paused:`
included, is an ordinary block. A cut agent that dies on a usage limit is no lead: §6 step 2 restarts it uncounted once the same 60 minutes have passed.
The same holds for every agent with an `agent` record (§9): one that ends on a usage limit is no stall, and
after the 60 minutes it restarts with `agent start <name> --role <role> --subject <subject> --cause limit`,
which keeps its attempt number and is not counted toward the cap of §11.1.
When it dies, close its record with `agent end <name> --outcome limit` (no `--from`); its entry in
`status`'s `agents` then carries `wait_until`: do not start it again before that minute. That entry
keeps the run awake (§15); at each monitor expiry (§9) and on a resume (§11.2), one whose
`wait_until` has passed restarts as above (a cut agent through §6 step 2).
A pause never counts toward `relaunches`. A paused slice has
status `paused`: it draws no watchdog line, holds no lead slot, is no stop (§15), and is never
listed as blocked.

**A usage-limit death is not a stall.** Pause the slice with `--pause limit`, never count it
as a relaunch, when either leg holds:

1. The lead's completion notification is no lead report but an idle notification from
   `lead-<id>` whose `idleReason` is `failed` and whose `failureReason` names a usage limit
   (for example `You've hit your weekly limit · resets <text> · out of usage credits`).
2. A `stale` or `dead` line, or an `orphaned` row, comes for a lead just after you yourself
   came back from a usage limit (your own requests failed on it, or a question dialog held
   you through it, so no notification reached you): the lead hit the same limit.
   Run `STATE limit back` once, at that moment, before anything else, and make the bookkeeping
   commit: `status` then shows `limit_back` (`at`, `minutes`) for 60 minutes, so a fresh session or
   one after a compaction knows it too. A `limit_back` that is not null is this leg: this roadmap's
   session came back from a usage limit `minutes` ago, so treat a lead lost in that time as paused
   by the limit.

Before you pause a lead, run `STATE pr-check <id>`. When its PR is open, the lead
had finished before it died: do not pause it; go to the merge step instead (§9 step 2, from
that `pr-check`). `status` shows such a row as `pr-open`, paused or not.

Then `TaskStop` the lead (harmless when it is already gone: a lead that only looked dead must
never work beside its replacement) and make the bookkeeping commit. The pause is a fixed 60
minutes. The reset time the message names is never parsed: it is free text, sometimes with no
date, sometimes days off while requests already work again.

**Probe.** At each monitor expiry (§9) and on a resume (§11.2), read the `paused:` line of the
`brief` just read there (§9's `brief --live <this session's lead ids>`, §11.2's `brief --live ""`);
the probe runs no `status` of its own. An entry with `due=true` (its retry minute has come and a lead
slot is free) is relaunched with `relaunch <id> --cause <cause>`, its `cause` (`limit` or
`slot`); then `STATE launched <id>`, the bookkeeping commit, the watchdog armed
with `--forget <id>` (§11.1 step 3; at an expiry or on a resume none is running, so there is
nothing to stop) and a fresh `lead-<id>` (§11.1 step 4). A relaunch the script refuses
(`stays paused`) leaves the row as it is; the next expiry probes again. `--cause limit` also
refuses while a Claude Code process whose command line names the worktree still runs (a
headless lead that is alive): leave it to the watchdog's ladder (§11.1). Usage-limit pauses go one at a time: relaunch one such slice
first; the others wait until it shows a sign of life (its age in `status` below the minutes
since its new `started`: a commit, a checklist write or an edit since). After a compaction,
the state file's Log line `relaunch <id> cause=limit` is the record of which slice came out of
the limit first. Until then, dispatch no
new lead either: the limit is the account's. A lead that fails on the limit again is paused
again for another 60 minutes, still uncounted.

**Slot pause.** `relaunch` checks for a free lead slot only for a row that is already paused
(a building row holds its own slot). Write `relaunch <id> --pause slot` when:

- a relaunch out of a usage-limit pause is refused with `stays paused: no lead slot is free`
  (its retry minute has come, but other slices took every lead slot meanwhile): the limit is
  over, and the row now waits for a slot only;
- a lead is found dead or lost (a `dead` line, the sweep, a resume) while `status` counts more
  `building` slices than `concurrency` (it was lowered): pause it instead of relaunching it. On a `dead` line, run
  `STATE agent check lead-<id>` first and pause only on `stop`.

The probe at each monitor expiry relaunches it with `--cause slot` once a slot frees.

