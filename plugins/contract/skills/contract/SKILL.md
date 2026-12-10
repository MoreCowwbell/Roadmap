---
name: contract
description: Contract-first harness for long autonomous builds. Use whenever a Claude Code run is expected to span multiple hours, multiple sessions, or significant autonomous iteration — new apps, large refactors, multi-stage pipelines. Trigger ONLY on an explicit /contract command (or the user naming the skill directly) — never automatically on superpowers plan approval, long-build heuristics, or session resume. Do NOT trigger for quick edits, single-file fixes, research-only tasks, or anything about legal, financial or API contracts.
---

# Contract-First Loop

Minimal harness for runs that outlive a context window. Encodes what done looks like, not how to think.

**Model.** This skill pins no model: agents it starts inherit the session's default unless the caller passes one.

If `python3` is not found (usual on Windows), run the same command with `python`.

## 1. Negotiate the contract before writing code

Before the first line of implementation, produce `contract.md`: a checklist of testable assertions defining "done."

- Derive, don't re-negotiate. An approved plan already states most of the checklist: lift its global constraints and every verification step (`Run:` / `Expected:`) into draft assertions, copying the command into the contract — the evaluator reads the contract, never the plan or spec. Spend reasoning only on what the plan cannot give: rewriting mechanism assertions into outcome form, the unobserved-belief probe, properties that span tasks, and rubrics.
- Format, so the runner (§3) can execute it: `- [ ] A7 — <outcome>` (id = letters then digits) with an indented `check: `<command>`` line beneath — one command in one pair of backticks, plus `expect-exit: N` when non-zero is the pass. Commands are frozen with the contract and run from the repo root under `cmd.exe` on Windows and `/bin/sh` elsewhere, so write them shell-neutral (`python -m pytest …`), and never leave a background process behind. `verify.py --list` proves the contract parses before you commit it. An assertion no command can settle — a rubric, a live external surface — carries no `check:` and is graded by hand. Group assertions under one heading per slice (§3).
- Draft the checklist, then have it adversarially challenged with two questions — by Codex when available (`codex:codex-rescue` subagent, prompt opening `Read-only, no edits:`, with the contract text pasted inline so the challenge needs no shell), otherwise from the evaluator's seat yourself; log which. Codex is a second opinion, never a dependency: if it errors or returns nothing usable, take the fallback and move on. *What could pass this checklist and still be broken?* — tighten until that's hard. *Which assertions rest on something I have not observed in this run* — an external system's behavior, live data, the repo's current baseline (branch point, test count, stage list)? — observe it now (a probe costs seconds) or rewrite the assertion so it fails when the belief is wrong.
- Assert outcomes about the world, not mechanisms you assumed. For anything outside the contract's control, name what must be true (*an order the payment provider never confirms is marked `unpaid` and the run continues*), not the mechanism you guessed (*a 404 from the provider marks the order `unpaid`*). The mechanism form is true by construction — implementation, fake and test all encode the same belief; the outcome form fails the first time the evaluator touches the real thing. Pinning exact values and mechanisms is fine for behavior the contract itself specifies.
- Size: ~10 assertions minimum (fewer invites rubber-stamping); ~27 is reasonable for a small app.
- Each assertion must be checkable by command, test, or observable behavior, against the state the evaluator will actually find at grading time — if the property only shows under conditions that won't exist then, the assertion says how to produce them (fixture, seeded state, replay). No vibes ("looks good", "works well" are invalid). Subjective requirements enter only as rubric assertions (§6).
- The approved plan/spec is the boundary; the contract is what gets graded. Derived from an approved plan, the contract needs no separate sign-off — commit it, report it, start building. Contract edits after work begins require explicit human sign-off.

## 2. State lives on disk, not in context

Maintain exactly three files at repo root (or `.harness/`):

- `contract.md` — the assertions, checked off only with evidence (command + output reference)
- `progress.md` — current state: what works, what's broken, what's next. Overwrite, keep short.
- `log.md` — append-only: `## [YYYY-MM-DD] op | title` entries. Never edit past entries. A lesson left for the next run states the observation and its sample size, not a rule generalized from it; the next run records whether it held.

Commit the three files with the work — git history is part of the state. Test: a fresh session reading only these three files can resume the run. If it can't, the files are wrong — fix them before continuing. If state doesn't fit in three files, the state is too complicated; simplify the state, don't add files. (Runner evidence under `.harness/eval/` is output, not state — gitignore it.)

One bookkeeping system per run: while a contract is live, `progress.md` and `log.md` stand in for any plan checklist or mid-run changelog entries the project keeps — don't maintain both; write one changelog summary when the run ends. And because the three files can resume the run, every passed-and-committed checkpoint is a safe place to `/clear`: say so in the `evaluate` log entry.

## 3. Separate generator from evaluator

Never grade your own diff in the same context that wrote it.

- Evaluation happens in a subagent (or fresh session) that receives the contract path and the repo — never a summary or handoff notes from the generator, and never the plan or spec.
- Checkpoint evaluators run as the `contract:evaluator` agent (clean context, no Edit/Write tool). The final evaluator is a general-purpose subagent. Either way the guarantee is a clean context, not a particular model.
- The runner is the evaluator's entry point: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/verify.py" …` executes the frozen `check:` commands, prints one compact table, and writes full output to `.harness/eval/`. A green table is where grading starts, not where it ends.
- Use this evaluator prompt verbatim, filling only {path}, {runner} — the absolute path that `"${CLAUDE_PLUGIN_ROOT}/scripts/verify.py"` expands to, without its quotes — and {scope} — a slice heading copied exactly at a checkpoint, `the whole contract` at the end:

> You are the evaluator. Assume the implementation is broken; your job is to prove it. Read {path}/contract.md. Your scope is {scope}. First run `python3 "{runner}" {path}/contract.md` (`python` if `python3` is not found) — adding `--section "<heading>"` when the scope is a slice — and, for a slice, once more with `--checked` instead to catch regressions in assertions already passed; assertions outside the scope and not yet checked off are not graded. Exit 2 means the runner could not read the contract: report that and stop, do not grade around it. Repeat any WARNING it prints in your verdict; a SKIPPED row is ungraded, never passed. Then, for each assertion in scope, give a PASS/FAIL verdict: a passing check counts only if you have read what it executes and it would fail were the assertion false — a check that cannot fail is a FAIL. Grade assertions with no `check:` by hand. Where an assertion is about the behavior of anything outside this repo — an external service, live data — evidence from a fake or fixture does not pass it; test against the real thing or report it untested. For rubric assertions, score each axis and explain the gap. You may not write or edit implementation code. Reply with a verdict table (id, verdict, evidence file or command), details for failures only, and the three biggest risks you could not test — the full output stays on disk.

- The evaluator never writes implementation code. The generator never marks its own assertions passed — checkoffs in `contract.md` record the evaluator's evidence (the eval file path), and each evaluator verdict gets a `log.md` entry in which the orchestrator records the subagent's token usage, so the loop's cost is measured rather than guessed.
- Evaluate at checkpoints, never only at the end. A checkpoint is the point where a coherent slice of the contract first becomes claimable — a Part, a milestone, the first integration with an external surface — not every task: three or four on a typical build, the first one early, then one final pass over the whole contract. These passes are what invoking this skill opts into, over a single completion gate. The loop is act → verify → repeat; "done" recedes, so a build that reaches its last task with no `evaluate` entry in `log.md` has skipped the loop, however honestly it reports the work as unverified.
- Report progress only against evaluator-verified assertions. Unverified work is reported as unverified.

## 4. Let the loop restart

If a run has gone sideways, a clean restart against the existing `contract.md` beats archaeology-by-patching. Restarts are git-native: commit at every evaluator checkpoint, so a restart is a new branch from the last sane commit — never deletion of unversioned work. Restart without asking, and log it. A bug that survives repeated fixes gets one Codex diagnosis (`codex:codex-rescue`), where Codex is working, before it goes to the human. Escalate to the human only when the *contract* seems wrong, not the build.

## 5. On failure, read the trace

When output diverges from intent, find the moment in the transcript/log where judgment diverged and fix the instruction for that exact moment. Don't add general-purpose rules to compensate for one bad turn.

## 6. Score the subjective

Taste enters the contract only as a rubric, never as a feeling. A subjective assertion must name its axes and weights (e.g. design/originality/craft/functionality), 2–3 calibration references ("this is good", "this is slop"), and a pass threshold. The evaluator returns a score per axis plus a paragraph explaining the gap. "Looks good" is invalid in either direction.

## 7. Inside a roadmap slice

When a roadmap slice lead runs this skill in its worktree, three rules replace the ones above.

- **State under `.harness/`, never committed.** The three files live in `<worktree>/.harness/`.
  Before writing them, append `.harness/` to the file
  `git -C <worktree> rev-parse --git-path info/exclude` names, so they never reach the slice
  branch and two contract slices never collide at merge. This replaces "commit the three files with the work": the worktree outlives the
  session, so the files still resume the run.
- **The orchestrator stands in for the human.** Wherever this skill says to ask or escalate to the
  human (a contract edit after work begins, a contract that seems wrong, a bug past its Codex
  diagnosis), send the concern to the orchestrator with SendMessage and continue on the parts that
  do not depend on it.
- **Both bookkeeping systems.** `tasks/roadmap/<id>.md` stays the checklist, because it is the
  orchestrator's heartbeat; `progress.md` and `log.md` stay the contract's log. Keep both,
  overriding "don't maintain both" in §2.

## Anti-scope

This skill defines done, roles, and state. It deliberately does not prescribe TDD cadence, phase ordering, commit style, or implementation process — the model decides those. Do not add process steps to this file.

*Maintenance: re-read this skill against each new model release; delete anything the model now does for free.*
