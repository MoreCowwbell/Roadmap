---
name: tune
description: A tuning round inside a merged roadmap, on the same board. Tests each request against what the merged slices built (by title); a match becomes a tune slice (id t<round>-<name>, size S or M, one wave past the last), new work goes to TODOS.md under the roadmap's later section and waits for the close. Runs the decision part of superpowers brainstorming on the tweaks one question at a time, writes them with tune add (with any gate the user must do, each with the slice whose merge makes it doable), and hands off to /roadmap:run (go, or the clean-session Next block), which plans, builds, merges and lands back at the close. From the third round it asks first whether to close instead. Triggers on /roadmap:tune. User-invoked only.
disable-model-invocation: true
---

# /roadmap:tune — one more round on the same board

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

The user looked at the merged result and wants changes. Tune is intake again, smaller, in
this session: the user is present and looking at the result. Every round lands back at the
same close (`/roadmap:done`), with a counter.

All scripts run through the Bash tool: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>`,
from any checkout first, then as `cd "<home>" && ...`. Every subcommand prints JSON;
`{"error": ...}` means stop and show it. A command you can run is run when it is safe and
proposed with `yes` when it carries a warning; it is printed for the user to type only when it
needs the user's hands (a login, a secret, a browser). The Never list bounds it.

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
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

- `{"error": "no open roadmap in this repository"}`: say
  `No open roadmap in this repo. Start one with /roadmap:intake.` and stop.
- `status` is `released`: say `Roadmap <slug> is closed; new work starts with /roadmap:intake.`
  and stop. A closed roadmap gets no tune round.
- `status` is neither `merged` nor `tuning`: say
  `Roadmap <slug> is not merged yet (<status>); tune rounds start at merged. /roadmap:next says what is next.`
  and stop.
- `home_ok` is false: say `Home (<home>) is missing; /roadmap:next says what to do.` and stop.

From here on, every shell command starts with `cd "<home>" && `. Then:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status
```

`<round>` is the round this session works on: `tune_round` + 1 at `merged`, `tune_round` at
`tuning` (a round already open: new slices join it).

The status payload's `standing_go` says whether the standing go holds (`on` true, from
`/roadmap:go`): then follow the rule in `references/rules.md` ("The standing go"); each
question below that carries a `Recommended:` line is answered with it, and the answers are
logged with `go took --from <file>`. At `merged` there is nothing to write it into (`go on`
refuses a merged roadmap): a go typed now is held in chat, and §4 writes it once the round's
slices are added and the status is `tuning`.

At `merged`, when `<round>` is 3 or more, ask first and wait for the answer:
`Round <round>. Close, or one more? Recommended: close — /roadmap:done releases what is merged; new ideas go to a new intake.`
A "close": say `Type /roadmap:done: it is the whole close (manual tasks due before the review come first; then it asks once, lists the release checks its go confirms, releases, pulls the main checkout, closes, then offers the prod tag move).`
and stop.

## 2. The test

For each change the user asks for, apply one test: *does this change what a slice of this
roadmap built?* Match the request against the merged slices by title (the status payload's
slices with status `merged`). Say the match in one line: `This tunes <title> (<id>).`

- A match is in. It joins the round in §3.
- No match, or a change that needs size L: it is new work. Add one line under
  `## Roadmap <slug>: later` in `TODOS.md` (create the heading at the end of the file when
  it is absent): `- [ ] <the request in one sentence>`. It is not a roadmap line and gets no
  marker. Say: `New work: close first (/roadmap:done), then /roadmap:intake.` Create no slice
  for it.

A request that is unclear: ask which slice it changes, with the merged titles as the options
and `Recommended:` the closest one.

## 3. Brainstorm the tweaks

Say `Now the decisions, one tweak at a time.` For each tweak that passed the test, run the
decision part of `superpowers:brainstorming` on it alone, as that skill designs it: one
question at a time, open questions before menus, `Recommended:` on every question with
options. Stop at decisions. Draw no design sections and write no document.

Group the settled tweaks into tune slices. Each slice:
- tunes one merged slice (its `tunes` parent);
- has the id `t<round>-<name>` (`<name>` lowercase words with dashes) and a plain title;
- has one plain sentence as its `description`;
- is size `S` or `M`. A group that wants `L` is new work (§2).

## 4. Write

Write `<scratchpad>/tune-<round>.json`:

```json
{"slices": [{"id": "t1-card-colors", "title": "Card colours", "description": "Cards use the status colours from the legend.",
             "tunes": "ui", "size": "S",
             "context": "Settled: the card border takes the status colour; the legend is unchanged.\nOut: new statuses.",
             "open_questions": []}],
 "gates": [{"id": "t1-look", "title": "Check the card colours on the preview", "lane": "manual", "owner": "user",
            "kind": "release", "blocks": [], "done_when": "every status colour matches the legend",
            "kickoff": "Open the preview; Compare each card with the legend", "ready_when": "merged:t1-card-colors"}]}
```

`gates` is optional: add one only for a step the user must do by hand for a tweak (a look, a
key, a setting outside the repo). Each gate is built as in `/roadmap:intake` §5 step 1 and
may name this round's new slices: `kind` `slice` when `blocks` names a slice, `ready_when` the
slice whose merge makes the step possible (`merged:<id>`, never a slice the gate blocks),
empty when the user can do it at once; a `release` gate's empty value means the merge. A task
that needs the release to be live (a deploy, a backfill, a data repair) and that neither a slice
nor the review needs is `advisory` with `ready_when` `status:released`: say to the user that it is
done after the release. A `release` gate never takes that value, and its `done_when` names what
the preview of the trunk `<trunk>` shows at the review, with the data the preview holds; a check
that needs a day, a record or an event the preview does not hold is reworded to one it holds, or
it becomes a task after the release. A `title` holds at most 60 characters and names the task
only; its date, time window or condition is the first step of `kickoff`, `When: ...`, before the
task's own steps, separated by `;`. `kickoff` is optional: the task's steps in order, separated by
`;`, a `When: ...` step first when the task has a date, a window or a condition.

Then:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" tune add --from <scratchpad>/tune-<round>.json
```

It returns `{added, round, wave}`, plus `gates` when the file gave some, and logs
`tune add: <slice ids>, <gate ids> (wave <n>)`. At `merged` it opens the round: status `tuning`,
`tune-round` + 1, the Log line `tune round <n>`. Each slice lands in its parent's lane, depends
on its parent, and sits one wave past the last. The `you render` step runs inside it.

When the standing go was given before this point, write it now that the status is `tuning`
(`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" go on`),
then log each answer taken so far, one `go took --from <file>` each.

Start the board so the new cards show at once:
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" board start`
(it reuses a board that still answers). Print `Board: <url>`.

Then, for each slice, write the decisions from §3 to `<scratchpad>/answers-<id>.txt` (numbered
`1.`, `2.`, one decision per number, `<the question>: <the answer>`) and run:
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" context answer <id> --from <scratchpad>/answers-<id>.txt`

Commit on the trunk `<trunk>` from home (`<home>`), with the trailers `references/git-rules.md`
names:
`cd "<home>" && git add docs/roadmap TODOS.md && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`
(leave `TODOS.md` out when §2 added nothing).

## 5. Hand-off

Print this block, filled in (`<n>` is `round`, `<k>` the number of slices added), then `Next:`
and, under it, the `text` of
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" kickoff next`
(at `tuning` it names `/roadmap:run`), and end the turn:

```
Tune round <n>: <k> slices added to the board. Next, from home (<home path>):
  go            — I run /roadmap:run here: it plans them and stops once at the approval line (new worktrees)
  clear         — a clean session instead: the Next block below
After the approval line, /roadmap:run again builds them and brings you back to the close.
```

A reply `go`: follow `/roadmap:run` (its SKILL.md at
`"${CLAUDE_PLUGIN_ROOT}/skills/run/SKILL.md"`) in this session from its §1, every
command as `cd "<home>" && ...`. That file is the run skill's core, an index and the loop's
standing rules: its §1 is in `references/run-start.md` (the core's index names the file of every
section), and a reference file's state commands are run as `STATE <subcommand>`. Open that file with Read: its plugin paths stay unfilled
there, so run each of its state commands as `STATE <subcommand>` and open the reference files
it names in the references folder named at the top of this skill. Under the standing go
(`rules.md`), `go` is implied. A new tweak instead: back
to §2.

## Never
- Tune a roadmap that is not `merged` or `tuning`. Reopen a released one.
- Make a slice for new work, or a tune slice of size L.
- Write a spec or a plan. Planners write; tune decides.
- Name a slice by its id alone. Batch questions: one per message.
- Write to main when the trunk `<trunk>` is not main. Invoke `/roadgit`.
- `EnterWorktree`, Agent `isolation`, `git worktree prune`, `git branch -d`.
- Print or write a secret value anywhere. Check a key by name only: `grep -c '^KEY=' .env`.

## Re-entry
A tune session that died before `tune add`: type `/roadmap:tune` again; nothing was written.
After `tune add` (status `tuning`): `/roadmap:tune` adds more slices to the same round, and
`/roadmap:run` in home (`cd "<home>"`) plans the round.
