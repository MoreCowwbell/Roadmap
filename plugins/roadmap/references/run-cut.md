# Run: the cut

Part of `/roadmap:run`: this file holds the cut loop of §6 step 2 and §6.1 of the run skill.
The index in the run skill names the file that holds each section.
Read this file when that index or the `next:` line of `brief` sends you to one of its sections.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the run skill;
write `STATE` out in full in every command you run.

## The cut loop (step 2 of section 6)

   **The cut.** For every `existing` but `mismatch`, once the worktree exists, a slice cut from
   several dependencies has them merged in, one branch at a time, by this loop, which is safe to
   run again after any interruption. Every way back into a cut starts at step 1, never at step 3:
   a refused report, an agent that ended without one, the sweep of §9, §11.2's resume and the
   owner's answer of §6.1 all do. You resolve nothing by hand: a conflict goes to a cut agent.
   1. `STATE cut-check <id>`. A merge found in progress with `merging: stale` is
      aborted (`cd "<worktree>" && git add -A && git merge --abort`) and the loop starts over. When
      `cut-check` still shows a merge in progress after that abort, run `STATE cut <id> --stop`
      and make the bookkeeping commit: the cut stops for the owner, and no agent is started.
   2. For each branch in `remaining`: `cd "<worktree>" && git merge --no-ff --no-edit <branch>`.
      A clean merge goes on to the next branch.
   3. A conflict, or a merge found in progress for the branch that `merging` names: **record
      first, then the agent.** Run `STATE cut <id> --resolving <branch>` and make the
      bookkeeping commit; it keeps `dispatch` from handing the slice out while the agent works,
      and returns `start`, the number of agent starts for that branch since the owner's last
      answer. Only then: copy the `.env` as step 3 does (the install is the agent's, on the
      resolved tree); write the problem with the Write tool to `<runfiles>/cut-<id>-problem.md`
      (the slice and what it is cut from, the branch being merged, the conflicted paths from
      `cut-check`'s `unmerged`, what the check found after a report it refused, and the owner's
      decision when §6.1 wrote one there: keep it);
      run `STATE kickoff cut <id> --problem-from <runfiles>/cut-<id>-problem.md --prompt-to <runfiles>/cut-<id>.md`;
      then `Agent({name: "cut-<id>", prompt: <its prompt>})`. Pass
      `model: <roles.integrator from models show>` on this Agent call; when it is null, pass no
      `model`. When `start` is above 2, start no agent: run
      `STATE cut <id> --no-report <branch>` and go on as §6.1 does for a question.
      Beside `--resolving`, before the `Agent` call, run `STATE agent start cut-<id> --role cut --subject <id>`
      (§9; `--cause limit` beside `--after-limit` or when `cut` answers `counted: false`,
      `--cause dead` when the loop was entered again after a
      `dead agent cut-<id>` line, §11.1) and put it in the same bookkeeping commit. This is the cut agent's
      only start: the restart of §11.1 writes no second one.
   4. `<reply>` is the report file its reply names (§9); run
      `STATE agent end cut-<id> --outcome done|blocked --from <reply>` (a reply the script
      refuses, or none: `--outcome no-report` and no `--from`), then
      `STATE report <reply> --kind cut` and `STATE cut-check <id>`:
      - `done`, and the check agrees (no merge in progress, no marker, a clean tree):
        `STATE cut <id> --clear --report-from <reply>`, and the loop goes on at step 1
        (a dependency that moved meanwhile is simply merged again there).
      - `blocked`: §6.1.
      - A reply the script refuses, an agent that ends without one, a `done` the check disagrees
        with (a marker, a merge still in progress), or either status with a dirty tree: the
        report is refused. Go back to step 1, never straight to step 3: a merge left in progress
        reaches step 3 from there, which counts the start with `--resolving` and carries what the
        check found into the next problem file.
      - A failure that names a usage limit: the start is not counted. Close its record with
        `STATE agent end cut-<id> --outcome limit` (no `--from`), not `no-report`. The row stays
        `cut: resolving`; once 60 minutes have passed (§11.3), go back to step 1 as the sweep
        does, and step 3 starts the agent with `--resolving <branch> --after-limit`.
   5. When nothing remains: `STATE cut <id> --done`, which moves `base-sha` to the cut
      tip when the cut merged anything and, in the same save, empties the row's cut text
      (`cut: resolving` or `cut conflict:`); then the bookkeeping commit. When it declines with
      `check_ok` true (an owner's resolution that holds an ordinary commit), it has logged its
      `reason` itself: go on with the old value. When `check_ok` is false, `cut-check` is not `ok`
      for a reason no agent can fix (a dirty tree with nothing in progress, a committed marker):
      run `STATE cut <id> --stop`, which writes `cut stopped: <reason>; owner: user` from
      `cut-check`'s findings, and make the bookkeeping commit. No setup and no lease follow a stop.

   Setup and the lease follow in the same step only for a pass that began from a `dispatch` entry
   and started no agent; every other exit (an agent started, an answer taken, a sweep or a resume
   re-entering the loop, a stop) leaves the row `planned`, and the next `dispatch` hands it out with
   `existing: worktree`, once a lead slot is free.

   A `cut: resolving` row is never at rest. Like a paused slice it keeps the run awake (§15), and
   at each monitor expiry (§9) a `cut: resolving` row with no live `cut-<id>` agent of this
   session enters this loop again at step 1, so a dead agent is replaced without a watchdog of its own.
   One whose agent died on a usage limit waits there until the `wait_until` of `cut-<id>` in `status`'s
   `agents` has passed (its record ended with `--outcome limit`, step 4): do not start it again before it.
   Then `cut --resolving` reads that end from the Log and does not count the start, in a fresh session
   too. A fresh session also reads `status`'s `limit_back`: when it is not null, this roadmap's session
   came back from a usage limit `minutes` ago; treat a lead lost in that time as paused by the limit (§11.3).

### 6.1 A cut conflict that needs the owner

On a `blocked` cut report, first make sure no merge is in progress (`cut-check`;
`cd "<worktree>" && git add -A && git merge --abort` when the agent left one; when `cut-check` still
shows a merge in progress after that, run `STATE cut <id> --stop`, make the bookkeeping
commit and print no question). Then `STATE cut <id> --question-from <reply>`: the script
writes `cut conflict: <branch>: <question> Recommended: <recommended>; owner: user` and its Log
line, so what an agent wrote never passes through a shell line. Make the bookkeeping commit and
print at once, in plain words:

```
Question on <id> (<title>): it builds on <deps>, and <branch> does not fit with the others.
<question>
Recommended: <recommended>
Reply `cut <id> yes` to do that, `cut <id> <what to do instead>` for another way,
or resolve it yourself in <worktree> (`git merge <branch>`, commit) and reply `cut <id> done`.
<id> waits for your answer, and so does the merge of wave <N>: it needs every slice of the wave.
The other slices keep building meanwhile.
```

It opens no dialog: the run goes on with the other slices, and the same block is repeated in the
report at quiescence (§15) and by `/roadmap:status`.

**Under the standing go**, right after printing the block, ask the script whether go answers it:
`STATE go take-cut <id>`. `taken` true: it logged the take (`logged` true) or had logged it
already (`logged` false: a session died before the cut started); take the answer `cut <id> yes` at once,
following the `yes` path below with `<recommended>` from the JSON, and write the decision to the problem
file as `Decision (taken under /roadmap:go): <recommended>`. `taken` false: leave the question for the
owner, whose reply is the one below; `reason` says why (go is off, the row is not a question, or go
answered this conflict once already and the cut started again).

**The answer**, in this session or as `/roadmap:run cut <id> ...` in a fresh one, is read only for a
row whose `blocked` text is `cut conflict:`; for any other row, say what state the slice is in and
do nothing. The word after the id decides:

- exactly `yes`: take the `Recommended:` text stored in the row.
- exactly `done`: run `cut-check <id>`. When it agrees as in step 4 (no merge in progress, no marker,
  a clean tree), enter the loop of §6 step 2 at step 1: it merges what remains, and its
  `STATE cut <id> --done` empties the row's cut text; otherwise say what it found and keep
  the block.
- anything else, a text that begins with one of those words included, is the owner's instruction,
  taken whole.

**Store the answer first.** Write the decision with the Write tool to `<runfiles>/cut-<id>-answer.md`,
never into a shell line: the `Recommended:` text for `yes`, `done` for `done`, the instruction as given
otherwise. Run `STATE cut <id> --answer-from <runfiles>/cut-<id>-answer.md` and make the
bookkeeping commit; only then apply it. An instruction of several lines is joined into one line in
that file. When the script still refuses it (over 300 characters), apply the answer without storing
it and run `STATE log "answer to the cut question of <id> applied unstored, over 300 characters"`
with the bookkeeping commit: a fresh session then asks the question again. The script writes
`cut <id> answer: <text>` (one line, no `status=`, at most 300 characters: a longer one is refused,
never cut short) and shows it as `answer` in the row's `cut` in `status` and in
`cut-check`, until the next `--question-from`, `--no-report` or `--done`. On re-entry (a compaction,
§11.2's resume, a fresh session), a `cut conflict:` row whose `answer` is not null is answered: apply
that answer as above and do not ask again. For a `cut: resolving` row, `answer` is the owner's decision
that the problem file of §6 step 2 carries when it is written again.

For `yes` and an instruction, §6.1 runs no `--resolving` of its own: it writes the owner's decision
to `<runfiles>/cut-<id>-problem.md` with the Write tool, never into a shell line, and enters the loop
of §6 step 2 at step 1. When the merge conflicts again, step 3 records the start and starts the agent
with that problem plus the owner's decision.

