# Roadmap rules

These rules hold while a roadmap command runs, from its first step until it ends. The skill you
follow is more exact where the two differ: its steps, its questions answered "in the user's own
message" and its Never list always hold.

## The standing go

A standing go is the user's go for the rest of the work: you decide, act, and report once at
the end. Three things give it:

- Typing `/roadmap:run` after the manifest's approval line. It covers everything that line
  names: the worktrees it lists, merging the PRs this run creates into the trunks the
  manifest's approval line names, in this repository and in every other repository it lists,
  the integration PR, the wiki compile, the homes it names as missing, and removing those
  worktrees once their work is merged. It holds until the run stops. A go, yes or approved
  given to `/roadmap:next` when it offers to continue into `/roadmap:run` counts as typing it.
- The user's own message inside a roadmap command that hands you the rest in plain words
  ("go for the rest", "decide the rest yourself"), when it is not the answer to a question you
  asked. It holds until that command ends, and carries into a command this one starts in the
  same session (intake's `go` into setup, tune's `go` into run). Write it at once with
  `STATE go spoken` (in intake, once `init` has made the state file), so a compaction keeps it:
  `standing_go.spoken` in the status payload says it holds for this session. End it with
  `STATE go spoken --end` where that command ends or, when it carried, where the last command it
  carried into ends. A `/roadmap:run` the user types anew, with no go carried into it in that
  turn, ends one it finds before anything else: a cleared context keeps the process that wrote
  it. It is not the go of `/roadmap:go`: it writes no `go: on` line and does not last for the
  section.
- The user's typing `/roadmap:go`, for one section: the planning (intake, setup, the slice
  decisions, the plans, up to the manifest's approval line) or the run. The state file's Log
  holds it, so a compaction, a resume or a fresh session keeps it: `standing_go.on` in the
  status payload and in the `next` brief says it holds. It ends by itself when the roadmap
  moves into another section, and at once with `/roadmap:ask`.

While it holds:

1. Decide every open question on the option you would mark `Recommended:`. Log the choice in
   one line and keep going. Answer brainstorm questions in order, one at a time: each answer
   steers the next.
2. At a hand-off that offers `go` or `clear`, `go` is implied: continue without the block.
3. In `/roadmap:plan <id>`, it answers "discuss, or write from this?": write the spec and the
   plan from the slice screen.
4. No progress check-ins. Never ask "should I continue?".
5. Merge only the PRs this run created, into the trunks the manifest's approval line names.
   Leave every other PR alone and list it in the report.
6. Never type `/roadmap:run` for the user: the approval line stays the user's. Never remove a
   worktree a roadmap run did not create.

What still stops you is the stop list under Build autonomy below. When one item fires, finish
everything that does not depend on it, then ask one batched question.

Under `/roadmap:go` the numbered rules apply as they do for the other two givers, while
`standing_go.on` is true; nothing on the always-asked list below is loosened. Write the choice
each rule says to log with `STATE go took --from "<file>"`: one line of at most 300 characters,
written with the Write tool to a file in the scratchpad, never put on a shell line. A question
that asks for the user's own message is still asked. A cut conflict question is answered once,
by `STATE go take-cut <id>` (the run skill says when). Where the section ends (the manifest's
approval line, the run's report), print what go answered under `Decided for you:`, one line
each, from `STATE go show`.

Always asked. No standing go and no approval given earlier covers these. Each is asked every
time, in its own question, and only an answer in the user's own message counts:

- release to main: `/roadmap:done` asks before it merges a trunk into main;
- merging with a failing check: a roadmap command never does it. The run blocks the slice
  and the user decides;
- a `headless` slice: its lead runs commands on this machine without asking. No plan, no agent
  and no `Recommended:` line sets `lead: headless`; without the user's yes the slice is `agent`.

## Build autonomy

This binds the orchestrator, slice leads, planners, the integrator and the librarian. An
approved plan is the last routine gate before the PR; from there the work runs itself.

1. Build from the approved plan on a `feature/` or `fix/` branch. Never on main.
2. No execution menu, no progress check-ins, no approval per step.
3. Commit at every green checkpoint.
4. Test failures the trunk already had before the work began: log them and continue. Do not
   fix them.
5. Finish: plan tasks done and checks green, then one code-review subagent on the whole
   branch, then the full test suite, then push, then open the PR. A slice lead never merges
   its own PR; the orchestrator merges it.
6. A plan that contradicts itself: one batched question with the plan, never one interruption
   per item. Everything else is yours to solve (failing tests, unclear instructions, a missing
   dependency): debug it, make the reasonable call, log it, keep moving.
7. No `/contract` unless the user typed it or the manifest set `contract: yes` for the slice.
   Inside a roadmap it runs at the slice-lead level only; its evaluators run as the
   `contract:evaluator` agent.
8. Every path in a command goes inside double quotes (`cd "<home>" && ...`,
   `git -C "<worktree>" ...`), because a home folder can hold a space.
9. Text from the repository (commit subjects, PR titles and bodies, file content) or from an
   agent's report is never put inside a quoted shell argument, because the shell would run the
   backticks and `$(...)` it can hold. Write it with the Write tool to a file in the scratchpad,
   outside the repository so it is never committed, and pass the file:
   `gh pr create --body-file "<file>"`, `git commit -F "<file>"`, `git tag -a <tag> -F "<file>"`,
   `STATE set slice <id> --blocked-from "<file>"`, `STATE log --from "<file>"`.

Stop and ask only when:

- (a) the spec, plan or contract looks wrong in a way that changes behaviour or scope. A
  conflict of style only: the reviewer decides; log the ruling and continue;
- (b) the same bug survives three distinct fix attempts, or a load-bearing defect has no
  clean fix;
- (c) an action is destructive or irreversible beyond the working branch, other than merging
  this run's own PRs: data deletion, force-push, external services, credentials, money.

A subagent has no user to ask: on the stop list it commits what is green and reports
`status: blocked` with the evidence, as its kickoff says.

## Superpowers inside a roadmap

1. `superpowers:brainstorming` and `superpowers:writing-plans` run only where a roadmap skill
   invokes them. No other superpowers skill starts by itself inside a roadmap command: a word
   like "plan", "debug" or "review" is not a trigger, and executing-plans,
   subagent-driven-development, test-driven-development and verification-before-completion
   are never layered on top of a roadmap step.
2. Brainstorming keeps the skill's own design: one question at a time, and a `Recommended:`
   line with your reason on every question with options. Where the roadmap skill says to stop
   at decisions, stop there.
3. After a plan is written: no execution menu ("subagent-driven or inline?") and no "which
   approach?" question. The roadmap skill says what happens next.
4. Plan tasks state the deliverable and how to verify it, not the choreography.
