---
name: plan
description: The sit-in session for one roadmap slice, run in a second terminal in home while the setup or run session keeps orchestrating. Opens with the slice screen, asks whether to discuss or write from it, runs superpowers brainstorming (one question at a time) or writes the spec straight from the Context block, then writing-plans, Codex on the plan when the slice has it, and the handoff block appended last and validated. Writes the spec and the plan only; the orchestrator commits them. Triggers on /roadmap:plan <id>. User-invoked only.
argument-hint: "<slice id>"
disable-model-invocation: true
---

# /roadmap:plan <id> — sit in on one slice

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

One slice, in a second terminal in home, while the orchestrator session keeps running its
planners. Design for this slice happens here. You write two files, the spec and the plan, and
nothing else: never git, never the state file. The orchestrator watches for the plan, commits
both files, and sets the slice row.

Scripts: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>` through
Bash, from home. Every subcommand prints JSON; `{"error": ...}` means stop and show it. A
command you can run is run when it is safe and proposed with `yes` when it carries a warning;
it is printed for the user to type only when it needs the user's hands (a login, a secret, a
browser). The Never list bounds it: here that leaves the state tool's read-only calls, the
wiki search and the Codex run.

## 1. Where are we

First check that superpowers is there, before anything is read or written:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" plugins
```

`plugin_list.ok` false: the plugin list could not be read, so nothing is known; continue.
Otherwise, `plugins.superpowers.enabled` false: say this line and stop.

```
Roadmap needs the superpowers plugin, and it is not installed or not enabled. Fix: type /roadmap:install, or run <plugins.superpowers.fix> and restart Claude Code.
```

Then:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" plan-check <id>
```

The payload's `standing_go` says whether the standing go holds (`on` true, given with
`/roadmap:go`): then follow the rule in `references/rules.md` ("The standing go"). This
session never writes the state file, so it logs no `go took` line; it records each answer go
took under `## Calls made` in the spec.

Say one line: `Roadmap <slug> · <status> · <counts> · slice <id> <slice status>`. Refuse, each
with its reason, when:
- `home_ok` is false: "Run this from <home>."
- the slice is not in the payload;
- its status is neither `triaged` nor `blocked` (a slice whose planner failed is `blocked`
  with no plan, and this session is how the user takes it over);
- any slice in its `plan-after` list (comma-separated) is not `merged`.

`plan-check` `ok: true` means the slice is planned: say `Already planned: <plan>.` and stop.
Otherwise a non-null `spec` or `plan` in that payload is an earlier sit-in's work: reuse it
(§3 is done when the spec exists; a plan without a valid handoff block resumes at §5, or at §6
when it already has a `## Codex review` section). Planners write
other slices' files in the same tree, so a dirty tree is expected here: do not refuse it.

## 2. Opener

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" screens --text --id <id>
```

Print its `text` verbatim, then exactly these two lines, and end the turn:

```
Do you want to discuss, or shall I write the spec from this?
Recommended: write, because the screen already holds the decisions.
```

## 3. Spec

Seed either path with:
- the slice row (id, title, size, depends-on, plan-after) and its Context block (the screen's
  Settled, Out, open questions and any answers already stored);
- the files other slices own, which this slice must not claim: run `roadmap_state.py
  plan-check <other>` for every other repo slice; an `ok` payload carries its `files_owned`;
- the `provides` line of every slice in this slice's `depends-on` (the same `plan-check`
  payload): the interfaces this slice plans against, or "not planned yet";
- when a repo wiki exists in home (`docs/wiki/`): do not read `docs/wiki/index.md`. Before
  the first question, search it at most three times with the components and behaviours this
  slice touches:
  `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" wiki find <terms>`, which searches
  `<home>/docs/wiki`. Each hit is one
  `[[page]] — <TLDR>` line (`no page matches` when none). Open at most six pages, only ones a
  hit names (the user may type `/roadwiki:check <topic>` for a cited briefing; you cannot
  invoke it). Cite `[[page]]` in the spec or plan wherever a page settled a question, and
  only there. Those citations become the lead's read list (`kickoff lead` extracts them from
  both files, each with its TLDR), so a page you cite is a page every lead sees.
  `trust: reviewed` and active decision pages outrank the brainstorm. Read only; this session
  writes no raw note, the spec is the record. When `wiki.raw_notes` is above 0, say once: "N
  raw notes await compile; the librarian compiles them during `/roadmap:run`, and pages are
  current only after it."
- the rule "a file the user must open (a runbook, an instruction) is referred to by its home
  path, never a worktree path";
- the open gates whose `blocks` or `handoff-blocks` names this slice, with their done-when;
- the rule "this spec says *the trunk*, never a branch name".

**Discuss:** invoke `superpowers:brainstorming` and run it as the skill designs it, by the
question rules of `wording.md` and `rules.md`.

**Write from this:** run the brainstorm as if the user opted out of questions (the skill's own
exception). Take each open question's stored answer, or its `Recommended:` when none is
stored, and record every call you made under a `## Calls made` heading in the spec.

Both paths save the spec to `docs/specs/<YYYY-MM-DD>-<id>-design.md` (today's date), the name
`plan-check` looks for. Where the skill would commit the spec, do not.

## 4. Plan

Invoke `superpowers:writing-plans` on the spec and save the plan to
`docs/plans/<YYYY-MM-DD>-<id>.md`. Delete the header's `REQUIRED SUB-SKILL` line and the
execution-method menu at the end. The plan says "the trunk", never a branch name; its tasks
specify deliverable and verification, not choreography. Where the skill would commit, do not.

Do not append the handoff block yet. `plan-check` stays failing until the handoff block exists,
and the orchestrator's Monitor commits the plan the moment `plan-check` passes, so every edit to
the plan (§5 included) lands before §6 writes the block.

## 5. Codex

When the §2 `screens` payload shows `codex: true` for the slice, run the review the way
planners do. The state tool builds the prompt from the spec and the plan on disk and sends it
by file, so nothing is pasted:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" codex run <id> --out <scratchpad>/codex-<id>.md
```

Run it through Bash with `run_in_background: true`: the review takes up to 15 minutes,
longer than one Bash call may wait. Wait for its completion notice, then read the JSON it
printed and `<scratchpad>/codex-<id>.md`. When no completion notice has come 5 minutes past the
limit, stop the background task (`TaskStop` with its task id) and report `codex: failed: no result`.
The review is run once per slice and the findings are folded in once. It is never asked for a
second time.
- `status` is `completed`: fold in the subset it recommends; log each rejected item with one
  reason under `## Codex review` in the plan. The user is present and may veto an item; nobody
  approves the list.
- `repeat` is `true`: the review already ran for this slice, and its findings are returned again.
  Fold them in as above, and reject, with a reason, any that no longer apply to the plan.
- Any other `status` (`failed`, `timeout`): say `codex: failed: <reason>` in one line, with the
  payload's `reason`, and write the same line under `## Codex review` in the plan. A section
  that still reads `(pending)` fails `plan-check`. A `failed` payload whose reason names an
  earlier attempt or a Log line is reported the same way.
- Only when the user is present and asks for another review, add `--again` to the command: it
  starts a new attempt. Never add it on your own.

## 6. Handoff and close

Write the handoff block last, with the Codex review already done (or skipped), because writing
it is what makes `plan-check` pass. Append the block from `references/handoff-block.md` as the
plan's last section, every key filled (`none` for empty lists; `provides` names what this slice
exports for others, or `none`; `external` names what it changes outside the repo, or `none`; `lead`
repeats the slice's row, whatever you think of it).
When the slice looks too big for one worktree session, say so in one line, with what the other
value means: `To build it headless (a separate claude -p process in bypass mode, which runs
commands on this machine without asking), tell the session that keeps orchestrating.`
`files-owned` is the union of the plan's Create/Modify paths as globs. Validate:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" handoff <plan path>
```

Fix the block until it prints JSON with `"id": "<id>"`. Then `roadmap_state.py plan-check <id>`
must print `ok: true`; fix what its `problems` name until it does. After that, edit nothing: the
orchestrator may already be committing. End with exactly this line:

```
Plan written; the orchestrator will pick it up.
```

## Never
- Run git: no branch, no add, no commit, no push, no PR. Edit the state file. Invoke `/roadgit`.
- Break a question rule of `wording.md`. Design two slices in one session.
- Name a branch in the spec or plan where "the trunk" is meant.
- Write any file but this slice's spec and plan.
- End with a kickoff to paste into a cleared session.
- `EnterWorktree`, Agent `isolation`, `reset --hard`.

## Re-entry
A sit-in session that died: open a session in home and type `/roadmap:plan <id>` again. It
resumes the same slice; a spec or plan this slice already has on disk is reused, not rewritten.
