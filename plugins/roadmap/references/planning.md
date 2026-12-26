# Planning: from the slice screens to the derived manifest

Setup follows this file from step 1 once it has written the state file. Run follows it from
step 1 at status `setup`, from step 3 at status `planning`, and from step 3 at each wave
boundary. `/roadmap:manifest` follows step 6 alone.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the
skill you follow, run through Bash from home. Write `STATE` out in full in every command you
run; inside a quoted Monitor command, escape its double quotes (`\"`) as the rest of that
command does. Every subcommand prints JSON; `{"error": ...}` means stop and show it. The
bookkeeping commit is, from home on the trunk, with the trailers `git-rules.md`
names:
`git add docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push`.
`<runfiles>` is the roadmap's hand-off folder, the `dir` that `STATE runfiles` prints (run it once
per session): kickoffs and reports go there, and the orchestrator never reads a kickoff file.

1. **Screens.** Run `STATE screens --text`. Print its `text` verbatim: one screen
   per slice, headed `### <title> (<id>, <size>)`, reading `Settled.` with the slice's
   one-sentence description once intake answered its questions. The screens are a
   confirmation, not a questionnaire. Then print exactly this line and continue; the turn does
   not end here:

   ```
   Planning <n> slices now; sit in on one with /roadmap:plan <id> in a second terminal if you want to.
   ```

   `<n>` counts the step 3 candidates.
2. **Settle what is left.** `/roadmap:intake` stored every answer and marked every sit-in slice
   (`context answer <id> --from <file>` and `--sit-in`).
   - A screen that still lists open questions with no answers (a state file from before
     intake) takes each `Recommended:` answer. Write `<scratchpad>/answers-<id>.txt`: one answer
     per question, in question order, numbered `1.`, `2.`, and so on, then run
     `STATE context answer <id> --from <scratchpad>/answers-<id>.txt`. The planner
     reads only what the Context block holds.
   - When the header status is `setup`, run `STATE set header status=planning`, so a
     re-entry resumes at step 3, not at the screens.
   - Make one bookkeeping commit.
3. **Spawn planners.** Run `STATE status` and `STATE screens`.
   - At a wave boundary, before the candidates are spawned, in this order:
     1. A slice whose early planner still runs (an open `plan-<id>` record in the `agents` of
        `STATE status`, or `lead-id=plan-<id>` on a `triaged` row) is one of this round's planners:
        wait for its report and pick it up by step 5; never start a second planner for it, and
        leave its record open (the `agent end` bullet below is for a planner that died). It
        counts against `concurrency`.
     2. For each slice whose `early_plan` in `STATE screens` has a `verdict` of null and whose
        plan is picked up, run `STATE recheck <id>`. `stands: true` wrote
        `early plan <id>: stands`: nothing more. `stands: false` wrote nothing and lists the
        changed files: run `STATE agent start plan-<id> --role planner --subject <id>`, then
        `STATE kickoff recheck <id> --prompt-to <runfiles>/recheck-<id>.md` (where step 3
        launches this planner headless: `--out` in place of `--prompt-to`), and launch the re-check agent as
        step 3 launches a planner, with the same model and agent type. When it reports (its reply
        file as step 5.1 says, a reply that holds the block included), run
        `STATE agent end plan-<id> --outcome done|blocked --from <reply file>` and nothing else:
        never `STATE report --kind planner`, which would write `codex <id>: off` over the slice's
        real review result. Then run `STATE plan-check <id>`. `done` and `ok: true`: commit and
        push the changed spec and plan as step 5.3 does, then
        `STATE recheck <id> --verdict rechecked`. A refused report, `blocked`, or `ok: false`:
        write its `concerns` with the Write tool to `<scratchpad>/blocked-<id>.txt` and
        run `STATE set slice <id> lead-id= --blocked-from "<scratchpad>/blocked-<id>.txt"`, then
        `STATE recheck <id> --verdict blocked`, then make the bookkeeping commit, as step 5.5
        (a `handoff lead` problem is settled by step 5.4 first).
        A `recheck` refusal saying a waited-on slice is not on the trunk yet is not a stop: the
        wave has not landed; re-check after it lands.
     All of this comes before step 6.
   - The candidates are the work slices (`lane` not `parked`, so `other:<repo>` slices too)
     whose `wave` is at most the status payload's `wave`, whose status is `triaged`, and whose
     screen has `sit_in` false. An other-repo slice's planner kickoff already points it at that
     repository.
   - A candidate with an empty `settled` (no Context block, as in a triage item without context
     or an older state file) is still spawned: its planner plans from the slice row alone.
   - Run `STATE plan-check <id>` for each candidate. `ok: true` means its spec and
     plan are already on disk: go to step 5 for it and spawn nothing. When a planner record of
     it is still open (a planner that died after writing its files), close it:
     `STATE agent end plan-<id> --outcome done`.
   - Launch the rest at most `concurrency` at once, the status payload's effective value. When
     a planner reports, launch the next one waiting.
   - Record first. Run `STATE set slice <id> lead-id=plan-<id>` for each slice of
     this round, so the board shows the planner and `status --live` can name it. Then make
     one bookkeeping commit. Right before each planner's launch, not while it waits for a free
     slot, run `STATE agent start plan-<id> --role planner --subject <id>` (run §9), so a queued
     planner has no record and ages no sign of life.
   - Lead `agent`: run `STATE kickoff planner <id> --prompt-to <runfiles>/plan-<id>.md` and launch
     `Agent({name: "plan-<id>", prompt: <its prompt>})`, with the `prompt` of its JSON: one line
     that names the file.
   - Lead `headless`: only when this session itself runs in bypass mode. In any other mode,
     launch its planner as for lead `agent`: the user has not given this session leave to start
     an agent that never asks, and the planner needs none. This changes the planner's launch only, not the slice's `lead`.
     In bypass mode, run `STATE kickoff planner <id> --out <runfiles>/plan-<id>.md`,
     then Bash with `run_in_background`:
     `cd "<home>" && claude -p --model <roles.planner> --permission-mode bypassPermissions < "<runfiles>/plan-<id>.md" > "<runfiles>/plan-<id>.out"`.
     When `roles.planner` is null, leave the flag out. Its completion notification stands in
     for the Agent's, and `<runfiles>/plan-<id>.out` holds its reply.
   - Pass `model: <roles.planner from models show>` on this Agent call (`STATE models show --slug <slug>`,
     once per session; `models.md` in the references folder); when it is null, pass no `model`.
     Beside it, pass `subagent_type: <agents.planner from models show>`; when it is null, pass no
     `subagent_type`.
4. **Sit-in slices.** For each sit-in slice of the current wave, print this block once:

   ```
   Sit in on <id> in a second terminal; this session keeps orchestrating:
     cd "<home>"
     /roadmap:plan <id>
   ```

   A later wave's sit-in slice waits for its wave boundary. Then arm one Monitor for every
   sit-in slice of the wave, one poll loop per slice:

   ```
   Monitor({
     command: "cd \"<home>\" && ( until STATE plan-check <id> | grep -q '\"ok\": true'; do sleep 60; done; echo \"planned <id>\" ) & <one more group per sit-in slice> wait",
     description: "roadmap <slug> sit-in plans",
     timeout_ms: 1800000
   })
   ```

   Re-arm it on expiry for the slices still waiting. Treat each `planned <id>` line like a
   planner's report: go to step 5 for that slice, with no reply to parse. The sit-in session
   writes the handoff block last, after its Codex review, so `plan-check` passes only on the
   final plan and the Monitor never fires on a plan still being edited. It writes the spec and
   the plan and nothing else: never git, never the state file. It ends with
   this line, never with a kickoff to paste into a cleared session:

   ```
   Plan written; the orchestrator will pick it up.
   ```

5. **Pick up** each slice when its planner notifies or its Monitor line arrives.
   1. The planner's reply names its report file, `<runfiles>/report-plan-<id>.md`, the reply file
      below (a reply that holds the block itself: save it there with the Write tool; a headless
      planner's reply is `<runfiles>/plan-<id>.out`, which the script follows to that file). Run
      `STATE report --kind planner <reply file>`, then
      `STATE agent end plan-<id> --outcome done|blocked --from <reply file>` (a refused report, or
      none: `--outcome no-report`, no `--from`). Its optional
      `- wiki: <n> searches, <n> cited` line comes back as `wiki` and is logged from home as
      `wiki planner <id>: <value>`. A sit-in slice has no reply: skip to the next step.
   2. Run `STATE plan-check <id>`.
   3. Report `status: done` and `ok: true`: run
      `STATE set slice <id> plan=<plan> size=<size> lead-id= blocked=`
      with `plan` and `size` from the `plan-check` payload. The empty `lead-id` ends the
      planner's lease; run sets the lead's own at dispatch. Then, from home on the trunk:
      `git add <spec> <plan> docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push`,
      with `<spec>` and `<plan>` from the same payload. After the commit, when `STATE screens`
      gives the slice an `early_plan` whose `verdict` is null, re-check it as step 3 does at the
      boundary (a `recheck` refusal saying the slice's wave has not come, or that a waited-on
      slice is not on the trunk yet, is not a stop: step 3 re-checks it at the boundary). When its `verdict` is `blocked`, the plan was
      made again after the block: run `STATE recheck <id> --verdict rechecked`.
   4. `ok: false` with a `handoff lead` problem: the row decides, so write its value on the plan's
      `- lead:` line and run `plan-check` again. When the plan or the planner's `concerns` asks for
      `headless`, show the user that in one line, with what it means (`references/handoff-block.md`);
      without their yes the slice goes on as `agent`.
   5. A refused report, `status: blocked`, or `ok: false` otherwise: write the concerns or problems with
      the Write tool to `<scratchpad>/blocked-<id>.txt`, then run
      `STATE set slice <id> lead-id= --blocked-from "<scratchpad>/blocked-<id>.txt"`, which writes
      its own Log line, then make the bookkeeping commit. The slice stays unplanned, and the
      user may sit in on it.
   6. Launch the next waiting planner from step 3, if any.

   A repeated report, and every count of slices in chat: `run-loop.md` in this folder, part "A lead's report",
   paragraphs "A repeated report" and "Slice counts in chat".
6. **Manifest.** Wait until every work slice of the wave is picked up, parked, or blocked. Then
   run `STATE manifest` and print, from its payload and `STATE status`:
   - the slices with size, `contract` (the payload's `contract` map) and codex (the `codex`
     field of `STATE screens`);
   - the policy and why: `overlaps` path by path with its slices, plus `integration_branch`
     under `integrate`; under `per-slice`, "no overlap", or, when `overlaps` is not empty, that
     `depends-on` orders every slice pair sharing a path, so each slice merges on its own;
   - the dispatch order (`order`) and `concurrency`;
   - the worktree paths and ports from `STATE dispatch`; a slice under `waiting`
     gets `<worktree root>/<repo>/<id>` when its turn comes (`<other repo>/<id>` for an other-repo
     slice), `<worktree root>` being the worktree location from the settings, the folder the
     other paths sit in; a path the state file already holds, or a worktree where git already
     has the branch, is kept as it is;
   - the repositories (`repos_named`) with their trunks and `worktree_counts`, and each
     `wave_moves` entry as `moved <ids> to wave <to>: cross-repo edge through <through>`;
   - the gates grouped by kind: `advisory`, `slice` with the slices each holds, `release` with
     its done-when;
   - the `/contract` slices (the slices with `contract: yes`) and the dispatch order.

   When the payload's `needs_approval` is true and `repos_named` is non-empty, first
   `STATE log "approval asked: <repos_named joined by ', '>"`. Make one bookkeeping
   commit. Print `approval_line` verbatim and end the turn when `needs_approval` is true:
   always at header status `planning` or `manifest`, and at `running` when a later wave
   names a repository `approved-repos` lacks (the next `/roadmap:run` records the approval,
   run §2). At `running` with `needs_approval` false, continue without stopping. Before
   ending the turn at any status but `running`, print `Next:` and, under it, the `text` of
   `STATE kickoff next` (it names `/roadmap:run`, the command that is the
   approval). At `running` print nothing more: a run in progress never suggests a clean
   session. When `STATE go show` lists answers taken (`took`) and its `section_of_took` is `planning`, print them just above the
   approval line, under `Decided for you:`, one line each starting `- `: this is where a
   go given with `/roadmap:go` for the planning ends.
7. **Never:**
   - answer a slice's open question yourself beyond its `Recommended:`;
   - spawn a planner for a sit-in slice;
   - edit a spec or a plan a planner or a sit-in session wrote, its `- lead:` line apart (step 5.4);
   - commit anything but the state file and the files step 5 names;
   - start a planner on a model other than `roles.planner` from `STATE models show --slug <slug>`.

## Early planning (part of section 9)

Run §9 step 1 reads this section after it has launched the leads of `dispatch`. For each entry of
the `plan_now` list of `STATE dispatch` (empty unless the run may start one: start none then),
in the same loop turn, start its planner exactly as step 3 does: `STATE set slice <id> lead-id=plan-<id>`,
the bookkeeping commit, `STATE agent start plan-<id> --role planner --subject <id>`,
`STATE kickoff planner <id> --prompt-to <runfiles>/plan-<id>.md` (`--out` where step 3 launches it headless), and the
`Agent` call with the planner's model and agent type. For a later-wave slice the kickoff writes
the `early plan <id>: trunk ...` read line itself and adds the lines naming the worktrees of the
slices it waits on: make a bookkeeping commit after it. Never stop a running planner for a lead.

Pick the planner up by step 5 when it reports. The slice is then planned and waits for its wave;
nothing dispatches it before its wave and its re-check (`dispatch` lists it under `waiting` as
`re-check due` or `re-check blocked`). At the wave boundary, step 3 re-checks it first.
