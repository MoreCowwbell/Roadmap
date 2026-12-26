---
name: intake
description: The scoping chat for a roadmap, run while the user is present. Finds any open roadmap first (one per repository), takes the to-do list or the conversation as input, agrees the scope, asks which branch is trunk and where home lives, with a recommendation read from the repo's deploy signals, searches the repo wiki once (read-only), drafts the cut with a triage subagent and settles it one question at a time (each gate with the slice whose merge makes it doable), writes docs/roadmap/<slug>.md at status intake and opens the board, then runs the decision part of superpowers brainstorming slice by slice until every slice is settled, and hands off to /roadmap:setup (go, or the clean-session Next block). Writes no spec and no plan. Triggers on /roadmap:intake [<slug>]. User-invoked only.
argument-hint: "[<slug>]"
disable-model-invocation: true
---

# /roadmap:intake — the scoping chat

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

You run the brainstorm for the whole round while the user is present. Scope comes first (what
is in this round), decisions second (how each piece behaves). Say when you move from one to
the other. Intake owns decisions; planners own the writing, in parallel, after setup. The
target is a Context block per slice from which a planner can write with no question left.

All scripts run through the Bash tool: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>`.
Every subcommand prints JSON; `{"error": ...}` means stop and show it, except where a step
names the error. A command you can run is run when it is safe and proposed with `yes` when it
carries a warning; it is printed for the user to type only when it needs the user's hands (a
login, a secret, a browser). The Never list bounds it. Status words, used in every line about a roadmap's state: `intake` is
`being scoped`; `setup`, `planning` and `manifest` are `being planned`; `running` is
`running`; `merged` is `merged, waiting for your look at <trunk>`; `tuning` is
`in tune round <n>`; `released` with `close_incomplete` true is `released but not closed`.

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

- `{"error": "no open roadmap in this repository"}`: continue.
- `status` is `released` and `close_incomplete` is false: that roadmap is closed. Continue.
- `status` is `intake`: this roadmap is still being scoped. Resume it (see Re-entry).
- Any other payload: refuse with this line and stop:
  `Roadmap <slug> is <status words>; finish it: /roadmap:next`
- A `several roadmaps (<names>)` error: more than one roadmap is open here and no marker names
  one. Refuse with `Roadmaps <names> are open in this repo; finish them first.` and stop.
  (Closed roadmaps never cause it: `locate` takes the marker's roadmap, else the one still
  open, and reads a folder of closed ones as no open roadmap. It also reads the state file on
  `origin/<trunk>`, so a roadmap closed on a `dev` trunk reads as closed from the main
  checkout before the next release.)

`locate` finds only this installation's roadmaps: the refusals above never fire for a
teammate's. Then read the roadmaps of other installations on origin (it fetches first):

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" teammates --fetch
```

Keep its `trunk`, `other_trunk`, `other_roadmaps`, `roadmaps` and `ids` for §4 and §5; only the
roadmaps of `roadmaps` with `open` true count. A roadmap's owner label is its `owner_label`;
when that is empty, the first 8 characters of its `owner_id`; when both are empty, `another
installation`. `<trunk>` below is the trunk `git config roadmap.trunk` names. In this order:

- `unreadable` true on an open one: stop with
  `Roadmap <slug> cannot be read by this version: update the plugin.`
- `other_trunk` set: stop with this line, its `<slug>` and `<owner label>` from the first entry
  of `other_roadmaps` (the open roadmaps on that branch):
  `Roadmap <slug> (<owner label>) is open on <other_trunk>, and this clone builds on <trunk>. One repository has one trunk: run git config roadmap.trunk <other_trunk>, then /roadmap:intake again.`
- Open ones: say this line and go on:
  `Open here: <slug> (<owner label>, <status words>)[; ...]. Yours runs beside them.`
- None: say nothing and go on.

**The standing go.** It holds when the user typed `/roadmap:go` in this session, or when, on a
resume (Re-entry), `STATE status` returns `standing_go.on` true. Under it, follow the rule in
`references/rules.md` ("The standing go"): each question below that carries a `Recommended:`
line is answered with it, one line is logged with `go took --from <file>` for each answer
taken, and every other question is asked. A question that offers `lead: headless` is always asked. Before `init` there is no state file: keep the go
and the answers in chat, and §5 step 4 writes them. `/roadmap:ask` ends it.

Then check that this is a GitHub repository, before any other work:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" probe
```

`github_remote` false: say this line and stop.

```
Roadmap works with GitHub repositories only. This one has no GitHub remote. Fix: `gh repo create`, or add the remote, then type `/roadmap:intake` again.
```

Then read `registry_elsewhere` (roadmaps open in other repositories on this machine). When it
is not empty, print one line:
`<n> roadmap(s) open elsewhere: <repo> (<status words>), ...`
When it holds two or more, ask and wait for the answer:
`Start another anyway? Recommended: no, finish one of them first; yes is fine when the user has time for three.`
A no stops here.

## 2. Two doors

- **Cold start** (`/roadmap:intake` is the first thing in this session). Do not read the to-do
  file. When `TODOS.md` exists, ask:
  `There is a TODOS.md here. Do you want a one-line summary of its items, or do you have your own list for this round?`
  Add its line: `Recommended: the summary, because it is the quickest way to see what is open.`
  - A yes: read the file and give one plain line per item. Then ask which items belong in this
    round: all, some, or none. This question has no recommended answer, so the standing go
    does not answer it: only the user knows which items belong.
  - "My own list": the user describes the tasks; write them down as a numbered list and show
    it.
- **Mid-discussion** (`/roadmap:intake` typed after a free conversation in this session). Take
  the conversation as the input. Condense it into tasks and show them under
  `These are the tasks from what we just discussed:`. Then ask, one per message:
  1. `Should the existing to-do list join this round? I can give you a one-line summary of it first.`
     Add its line: `Recommended: no, because the discussion is this round's input.`
  2. `Is anything else on your mind for this round?`
     Add its line: `Recommended: no, because the list above is complete as it stands.`

## 3. Scope

Say `Scope first: what is in this round.` Agree the list item by item: in, out, or later.
Write down each exclusion the user states. Ask nothing about how a task behaves yet; note any
decision the user volunteers, for §6. Each item's question ends with `Recommended: in, because
the user listed it.` Under the standing go every task on the list is in: log it as one answer,
`all <n> listed tasks are in`.

When the list stands, propose the slug in one question:
`Name for this round: <slug>? Recommended: <slug>, <reason>.` A slug is lowercase words with
dashes. A slug given as the argument stands without the question.

Say `Scope is agreed. Next: where the work builds (trunk and home), then the cut.`

## 4. Home

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" probe [--todo <path>]
```

Read `trunk_configured`, `trunk`, `main_branch`, `trunk_recommendation` (`trunk`, `reason`),
`deploy_signals`, `dev_branch_exists`, `home_path`, `home_exists`, `trunk_checked_out_in` and
`worktree_folder_problem`. When `worktree_folder_problem` is set, say it as it stands and stop
before any question: run `/roadmap:install` and choose another worktree folder, or move or
rename the folder it names. Then by case.

First, a teammate's trunk: `trunk_configured` is false and §1's `teammates` gave a `trunk`.
No question: run `git config roadmap.trunk <teammates.trunk>`, run the probe again (its
`home_path` is now the path for that trunk), say
`Trunk is <trunk>, where roadmap <slug> (<owner label>) is open; home is <home_path>.`
with an open roadmap of `roadmaps`. Skip the cases and their answers below; go on at "When the
trunk `<trunk>` is not `<main>`".

1. `trunk_configured` is true: no question. Say
   `Trunk is <trunk>; home is <home_path>.`
2. Not configured, `deploy_signals` empty, `dev_branch_exists` false: building on `<main>`
   is still a question, because a hosting service can deploy `<main>` from GitHub with no file
   in the repository. Ask this question, with `<main>` the probe's `main_branch` (the probe's
   `trunk_recommendation` is `dev` here, for the same reason):

   ```
   No deploy file was found, but <main> may still deploy: a hosting service can deploy from GitHub without any file in the repository. Build this round on a `dev` trunk and release to <main> once at the end, or build on <main> itself? Recommended: the `dev` trunk, because nothing reaches <main> until `/roadmap:done` asks. Say `<main>` if nothing deploys from it or the round is meant to land slice by slice.
   ```

3. Not configured, `deploy_signals` not empty: ask this question, with `<main>` the probe's
   `main_branch`:

   ```
   <main> deploys the live site. Build this round on a `dev` trunk, with its own preview, and release to <main> once at the end? Recommended: yes — the work reaches the site the same way, one `/roadmap:done` later, and nothing lands on the live site by accident. Say `<main>` if this round is meant to go live slice by slice.
   ```

4. Not configured, `deploy_signals` empty, `dev_branch_exists` true: ask the same question,
   with `Recommended: <trunk_recommendation.trunk>, <trunk_recommendation.reason>.` in place
   of its `Recommended:` part (the probe recommends `dev` only when `dev` is ahead of
   `<main>`).

The answer, in the user's own message:
- `dev` (a yes to case 3, the `dev` trunk in case 2): run `git config roadmap.trunk dev`. When
  `dev_branch_exists` is false, create the branch from `<main>`:
  `git fetch origin && git branch dev origin/<main> && git push origin dev:dev`.
  Run the probe again: its `home_path` is now the path for the trunk `dev`.
- `<main>`: the work builds on `<main>`, and home is this checkout (`<home_path>`). In cases 3
  and 4, set nothing. In case 2, run `git config roadmap.trunk <main>`: the next round finds
  the trunk `<main>` configured (case 1) and does not ask again.

When the trunk `<trunk>` is not `<main>`, home must exist; create it when it does not:
1. `trunk_checked_out_in` is set: that path is home. Create nothing.
2. This checkout is on the trunk (`<trunk>`): git refuses to check it out twice. Say so and
   stop; the user switches this checkout to `<main>` first.
3. `home_exists` is false: when the probe's `synced_folder` is set (Dropbox, iCloud, OneDrive),
   print `Pause <synced_folder> syncing until the worktree exists.`; then
   `git fetch origin && git worktree add "<home_path>" <trunk>`. Remember that you created it:
   §5 records `set header home-created=yes` right after `init`.

From here on, every shell command of this session starts with `cd "<home>" && `.

**Beside teammates' roadmaps.** When §1's `teammates` gave at least one open roadmap, bring
home's trunk up to origin now, before anything of the new roadmap is written into home
(`init` in §5, `todo add` in §7). §1's `teammates --fetch` already fetched:
`cd "<home>" && git merge --ff-only origin/<trunk>`
A home already up to date (a worktree just made from origin) prints so and changes nothing. A
refusal: show git's line, say
`Bring the trunk <trunk> in home (<home>) up to origin first, then type /roadmap:intake again.`
and stop; nothing of the new roadmap is written yet. With no open teammate's roadmap, skip
this paragraph.

**Models for this roadmap.** The last question of this step, asked once, before the triage
subagent (§5) starts. There is no state file yet, so read the machine's models, never a
roadmap's:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" models show --machine
```

Fill in the names from `tier_names` for `tiers.top.tier` and `tiers.builder.tier`; a tier whose
name is empty runs on this session's model, so write `this session's model` in its place:

```
Models for this roadmap: judgement work on <top name>, building on <builder name> (this machine's defaults). Keep them? Recommended: yes, because /roadmap:install chose them for this machine.
```

A yes stores nothing: the roadmap follows the machine's settings. A no: ask the two questions
below, each in its own message, worded as `/roadmap:install` words them, and take one of `top`,
`second`, `third`, `inherit` for the first and one of `second`, `third`, `inherit` for the
second:

```
Which tier for the agents that judge on this roadmap? top is today <top name>, second is today <second name>, third is today <third name>, inherit runs them on this session's model.
Recommended: <the machine's top tier>, because it is this machine's default.
```

```
Which tier for the agents that build on this roadmap? second is today <second name>, third is today <third name>, inherit runs them on this session's model.
Recommended: <the machine's builder tier>, because it is this machine's default.
```

Check the two answers with
`roadmap_state.py models show --top <tier> --builder <tier>` (it stores nothing; an
`{"error": ...}` names the values allowed: say it in one line and ask the question again).
Keep the two tiers for §5 step 4: they go into `init`'s `models` object. Under the standing go
this question is answered with its recommendation, a yes, like any other.

## 5. Project-wide pass

Say `Next: the cut. How many slices, what groups together, what depends on what.`

**Repo wiki, once, before the cut.** When `docs/wiki/index.md` exists in home, search the
repo wiki now, at most three times (never read the whole index), with the agreed scope's
components and behaviours as terms:
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" wiki find <terms>`
It searches `<home>/docs/wiki` and prints one `[[page]] — <TLDR>` line per hit, or
`no page matches`. `trust: reviewed` outranks `auto`; otherwise the newer `verified:` leads.
Read only: no note, no page write. `/roadwiki:check` is typed by the user only; never invoke
it. No wiki: skip this paragraph without a word.

Keep each finding that bears on the scope with its page name: a prior verdict, a decision, a
lesson, an infrastructure fact. They go to the triage subagent below, which records each in
the Context of the slices it bears on as a `Settled:` line citing the wiki page, inside the
context's line cap.

1. **Triage draft (subagent).** Dispatch one subagent (pass `model: <roles.triage from models show>`
   on this Agent call, from `roadmap_state.py models show --machine`, or from `models show --top <tier>
   --builder <tier>` with the tiers the user chose in §4; `references/models.md`; when it is
   null, pass no `model`) with: the agreed scope as a list, the text of each to-do item in scope, the
   decisions the user already stated, the probe JSON, and, when `docs/wiki/index.md` exists,
   the wiki findings with their page names (the hits of the searches above, never the whole
   index) plus the last 30 lines of `docs/wiki/log.md`, and, when §1's `teammates` gave a
   non-empty `ids`, the line `Slice ids already in use: <ids>` (teammates' open roadmaps hold
   them; no slice of this one takes one). Its
   instruction:

   > Propose slices from the agreed scope, matched to the to-do items where they exist. For
   > each: `id` (lowercase, dashes), `title`, `description` (one plain sentence: what the slice
   > is), `lane` (`repo` for work in this repository; `other:<repo>` for work in another
   > repository, the run builds it there; `manual` for things only a person can do; `parked`
   > for items to leave out), `size` S/M/L, `depends_on` (ids whose merged code it needs),
   > `plan_after` (an id whose *built* code the spec needs to exist before this can be
   > designed; rare), the files it will obviously touch (grep the repo, or that repository for
   > an `other:<repo>` slice), and one line of why. Group clearly related items into one
   > slice. Per slice also write:
   > - `context`: 3–8 lines. A `Settled:` line says what it is, why now, and what is already
   >   decided, citing wiki pages by name where one is relevant. Each wiki finding that bears
   >   on the slice is one more `Settled:` line citing its wiki page, inside the 8 lines. An
   >   `Out:` line says what is explicitly not in it.
   > - `open_questions`: the questions only the user can answer, each ending
   >   `Recommended: <answer>, <reason>`. None is a fine answer.
   > - `todo_new: true` when the item is not in the to-do file, or `todo_match` with the exact
   >   text of the to-do item it comes from.
   > Gates get a `kind`: `slice` whenever `blocks` names a slice; `advisory` only when it names
   > none; `release` only when the user said so. Write an env-key gate's `done_when` as
   > `<KEY> in .env`. Gates get a `ready_when`: `merged:<id>` naming the slice whose merge
   > makes the step possible, when there is one (it writes the runbook, the migration or the
   > page the user acts on), never a slice the gate blocks; empty when the user can do it at
   > once. A `release` gate's empty value means the roadmap's merge. A manual task that needs
   > the release to be live (a deploy, a backfill, a data repair) and that neither a slice nor
   > the review needs is kind `advisory` with `ready_when` `status:released`; a task the user
   > must do before the review stays `advisory` with one of the values above. A `release` gate never takes `status:released`: a check that needs the
   > live release is such a task instead. A `release` gate's `done_when` names what the preview
   > of the trunk `<trunk>` shows at the review, with the data the preview holds; a check that
   > needs a day, a record or an event the preview does not hold is reworded to one it holds,
   > or it becomes a task after the release. A gate's `title` holds at most 60 characters and
   > names the task only; its date, time window or condition is the first step of its
   > `kickoff`, `When: ...`, and the task's own steps follow it, separated by `;`. Give
   > `concurrency` only when the user named a number. Output JSON in the triage.json shape
   > below.

   `triage.json` shape (what `init` and `todo add` consume):

   ```json
   {"slices": [{"id": "api", "title": "Public API", "description": "A read-only JSON API over the orders table.",
                "lane": "repo", "depends_on": [], "plan_after": "", "size": "M", "lead": "agent",
                "context": "Settled: read-only JSON API over the orders table; agreed in chat to ship before the UI.\nOut: rate limiting (its own slice).",
                "open_questions": ["Paginate by cursor or by page? Recommended: cursor, matches the export job."],
                "todo_match": "Public API for the orders table"}],
    "gates":  [{"id": "keys", "title": "Second API key", "lane": "manual", "owner": "user", "kind": "slice", "blocks": ["api"], "done_when": "API_KEY_2 in .env", "ready_when": ""},
               {"id": "look", "title": "Try the API on the preview", "lane": "manual", "owner": "user", "kind": "release", "blocks": [], "done_when": "the preview's /orders lists its sample orders", "ready_when": "merged:api"},
               {"id": "dns", "title": "Point the API host at the server", "lane": "manual", "owner": "user", "kind": "advisory", "blocks": [], "done_when": "api.example.com answers 200", "kickoff": "When: a weekday evening, outside office hours; Add the A record at the DNS host", "ready_when": "status:released"}]}
   ```

   `ready_when` is `""`, `merged:<id>[,<id>...]`, `status:merged` or `status:released` (a task
   after the release, an `advisory` gate only); `init` and `slices add` refuse any other value,
   an unknown slice, a slice the gate blocks, and a gate `title` over 60 characters. `kickoff`
   is optional: the task's steps in order, separated by `;`, a `When: ...` step first when the
   task has a date, a window or a condition.

   When the user chose other tiers in §4, add `"models": {"top": "<tier>", "builder": "<tier>"}`
   to the file; `init` logs it in the same save. A yes to the machine's defaults leaves the key
   out.

   `manual` items are gates; `other:<repo>` items are slices with that lane. Items from the
   probe's `todo.other_repos` are candidates for such slices. Every key in the env template
   that no `.env` has yet becomes a gate. Check key names only, for example
   `grep -c '^KEY=' .env`; never print a value.
   A gate's kind is `slice` whenever it names a slice in `blocks`; `init` refuses an
   `advisory` gate that blocks one.
2. **The cut, one question per message.** Ask only the questions whose answer changes the cut:
   in or out, lane, which repository, depends-on, plan-after, too big for one worktree
   (`lead: headless`), and which items are gates (things only a person can do). Each question
   names the slices by title, ends with `Recommended:` and the reason, and is in plain
   language. The question that settles the gates says of each gate whose `ready_when` is
   `status:released` that it is done after the release, and why; a no gives it another
   `ready_when`. Never ask about concurrency; it is derived. A question about how a slice behaves
   waits for §6: say `That is a decision for <title>; we settle it in a moment.` A question that
   offers `lead: headless` says what a yes means: that slice's lead runs as a separate `claude -p`
   process in bypass mode, so it runs commands on this machine without asking. Then ask once:
   `Gates that hold the release? Recommended: none`
   Recommend a release gate only when a slice's done-when names a visual or production check.
   Its check names what the preview of the trunk `<trunk>` shows at the review, with the data
   the preview holds; a check that needs a day, a record or an event the preview does not hold
   is reworded to one it holds, or it becomes a task after the release.
   When `deploy_signals` is not empty, ask for the preview URL in its own message, with
   `Recommended: none, because the address can be set later with set header preview-url.`, and
   record the answer as `preview-url` in step 5. Stop when the draft has no open cut question.
3. **To-be map.** Draw it once, by hand, in the ASCII shape `roadmap_state.py map` uses:
   main, the trunk `<trunk>`, one child per work slice (an other-repo slice as
   `<title> (<id>) [<repo>]`), and the gates line.
4. **Write.** Save the agreed draft as `<scratchpad>/triage.json`, then:
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" init <slug> --home <home> --from <scratchpad>/triage.json --status intake`
   It writes the state file, the roadmap marker, the registry entry and
   `docs/roadmap/<slug>.you.md`. An error that starts `slice id <id> is used by roadmap`: a
   teammate's open roadmap holds that id. Without asking, give the slice another id in
   `triage.json` (and in every `depends_on`, `plan_after`, `blocks` and `merged:<id>` that
   names it), then run `init` again, once. A second refusal: show it and stop.
   When §4 created home, run
   `roadmap_state.py set header home-created=yes`.
   When the standing go was given before this point, write it now, then log each answer taken
   so far, one `go took --from <file>` each:
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" go on`
5. **Header values.** When the user gave a preview URL:
   `roadmap_state.py set header preview-url=<url>`.
6. **Board.**
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" board start`
   On a fresh start it opens a browser tab. Print `Board: <url>`. A refusal: say it in one line
   and continue without a board.

Nothing is committed during intake. Setup's first commit carries the state file.

## 6. Slice by slice

Say `The cut is on the board. Now the decisions, one slice at a time.` Take the work slices in
the order `roadmap_state.py screens` lists them (wave, then dependencies first). For each:

1. Introduce it in one line: `<title> (<id>): <description>`. Its card reads *discussing*.
2. Run the decision part of `superpowers:brainstorming` on this slice alone, as that skill
   designs it: one question at a time, open questions before menus, `Recommended:` on every
   question with options. Start with the slice's open questions
   (`roadmap_state.py context get <id>`), then ask what a planner would otherwise decide alone:
   behaviour, edge cases, what done looks like. Stop at decisions. Draw no design sections and
   write no document.
3. When the slice is settled, write `<scratchpad>/answers-<id>.txt`: one answer per open
   question, in question order, numbered `1.`, `2.`, and so on; then each further decision as
   the next number, `<n>. <the question>: <the answer>`. A line without a number continues the
   answer above it. Then run:
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" context answer <id> --from <scratchpad>/answers-<id>.txt`
   The card moves to *settled*.
4. A slice the user wants to discuss with its planner: run the same command with `--sit-in`.
   Its file holds only what the user already said; an empty file is fine.
5. Overrides the user states go in at once:
   - `roadmap_state.py set slice <id> codex=yes|no contract=yes|no`;
   - "no Codex at all": `roadmap_state.py set header codex=off`;
   - a better one-sentence description: `roadmap_state.py set slice <id> "description=<sentence>"`.
6. A new task the user mentions mid-slice: write it down and keep the current slice in focus.
   When the slice is settled, ask whether the task joins this round
   (`Recommended: yes, because the user raised it.` and the reason). A yes adds a slice (below)
   that gets its own turn.

**Adding a slice after `init`.**
1. Ask the cut questions the new task raises (lane, depends-on, size, a gate it needs), one per
   message, each with `Recommended:`.
2. Write `<scratchpad>/new-slices.json` in the triage shape of §5 step 1: `{"slices": [...]}`
   with the new slice's `id`, `title`, `description`, `lane`, `depends_on`, `plan_after`,
   `size`, `lead` (`agent`, unless the user said yes to `headless` when asked as in §5 step 2),
   `context` and `open_questions`, plus `"gates": [...]` when it needs one
   (each with its `ready_when`, as in §5 step 1).
   Add the same items to `<scratchpad>/triage.json`, so §7's `todo add` covers them.
3. Run:
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" slices add --from <scratchpad>/new-slices.json`
   It returns `{added, gates}` and refuses an id already taken. The board shows the new card
   at once, its pill *discussing*; settle it in turn with steps 1 to 5 above.

## 7. Before closing

Always ask, as its own message:
`Is there another task that comes to mind that we should add?`
Add its line: `Recommended: no, because the list is settled.`

A task: add it with "Adding a slice after `init`" (§6, one `slices add` call), then settle
it there. Then ask the question again. A no: check the
material. It is complete when every work slice is *settled* (`roadmap_state.py screens`: each
slice has answers or no open questions) and every gate has a done-when. Something missing:
say what, and settle it first.

Then write the TODOS.md lines, once the slice list is final:
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" todo add --from <scratchpad>/triage.json`
A `todo_new` slice gets a line under `## Roadmap <slug>`, a `todo_match` slice a marker on
its item. Report any `unmatched` ids by slice title. Then print this block, filled in, then
`Next:` and, under it, the `text` of
`cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" kickoff next`
(with every slice settled it names `/roadmap:setup <slug>` as the line to paste), and end the
turn:

```
Material complete: <n> slices, <m> gates. Setup is next: it pins the repo, installs the rules and launches the planners; nothing to discuss there.
  go     — I start setup here, now
  clear  — a clean session instead: the Next block below
Recommended: <go | clear>, because <the conversation was short | ran long>.
```

Recommend `clear` when the conversation ran long (a clean session starts light), `go`
otherwise. A reply `go` (or `no, go`): follow `/roadmap:setup` (its SKILL.md at
`"${CLAUDE_PLUGIN_ROOT}/skills/setup/SKILL.md"`) in this session from its §1; setup runs
in this turn, so nothing is pasted. Open that file with Read: its plugin paths stay unfilled
there, so run each of its state commands as `STATE <subcommand>` and open the reference files
it names in the references folder named at the top of this skill. A new task continues the
brainstorm at §6. Under the standing go (`rules.md`), `go` is implied: continue into setup
without the block.

## Never
- Write a spec or a plan, or draw design sections. Planners write; intake decides.
- Read the whole to-do file before the user asks for its summary.
- Ask about anything the user already decided in this conversation.
- Name a slice by its id alone. Batch questions: one per message.
- Start a roadmap while one is open in this repository.
- Commit, push, or write to `<main>` when the trunk `<trunk>` is not `<main>`. Invoke `/roadgit`.
- `EnterWorktree`, Agent `isolation`, `git worktree prune`, `git branch -d`.
- Print or write a secret value anywhere. Check a key by name only: `grep -c '^KEY=' .env`.

## Re-entry
`/roadmap:intake` on a roadmap at `intake` resumes at the first slice still discussing: open a
session in home (`cd "<home>"`) and type `/roadmap:intake`. It reads the state file
(`roadmap_state.py screens`), names the slices already settled, and continues §6 with the
first slice without answers. A session that died before `init` starts over at §2.
