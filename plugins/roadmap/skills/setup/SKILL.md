---
name: setup
description: Phase 0 of a roadmap, after /roadmap:intake. Finds the roadmap intake wrote at status intake and its home, probes the repo, sets the header values, installs the rules section and, on a yes, the repo wiki, extends the env template, finds the other repositories' homes, renames colliding slice ids, auto-ticks gates and commits on the trunk (`<trunk>`) from home (`<home>`); then prints the slice screens as a confirmation, plans the slices in parallel through planner subagents, and stops at the manifest's approval line with the clean-session Next block. Intake's go runs it in the same session; typed by hand it runs in a fresh session. Triggers on /roadmap:setup [<slug>]. User-invoked only.
argument-hint: "[<slug>]"
disable-model-invocation: true
---

# /roadmap:setup — Phase 0

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

One session, from the settled slices to the manifest's approval line. `/roadmap:intake`
already agreed the scope, the cut and every slice's decisions, wrote the state file and
pinned home. Setup does the repo work, prints the slice screens as a confirmation and stays
alive as the orchestrator while planners write each slice's spec and plan. Nothing here is a
conversation: the one question is the repo wiki, asked once.

All scripts run through the Bash tool: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>`.
Every subcommand prints JSON; `{"error": ...}` means stop and show it. Name home and trunk
with their path and branch in every line you print: `home (<home>)`, `the trunk <trunk>`.
A command you can run is run when it is safe and proposed with `yes` when it carries a
warning; it is printed for the user to type only when it needs the user's hands (a login, a
secret, a browser). The Never list bounds it.

## 1. Where are we

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

- `{"error": "no open roadmap in this repository"}`: say ``Run `/roadmap:intake` first.`` and
  stop. Setup never scopes a roadmap itself.
- `status` is not `intake`: say `Roadmap <slug> is at <status>; next: <next_command>` and stop.
  A roadmap at `setup` or `planning` says `/roadmap:run continues it` instead of the next
  command.
- `status` is `intake`: continue. `home_ok` false: say `Home (<home>) is missing; /roadmap:intake
  creates it.` and stop.

From here on, every shell command starts with `cd "<home>" && `, with `<home>` from `locate`.
Then:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status --no-gh
```

Any work slice at status `discussing` (its open questions have no answers yet): refuse, one
line per such slice, and stop; planners must never start on an unsettled slice:
`Slice <title> (<id>) is still discussing; finish /roadmap:intake first.`

The status payload's `standing_go` says whether the standing go holds (`on` true, from
`/roadmap:go`, or carried from intake): then follow the rule in `references/rules.md` ("The
standing go"). Each question below that carries a `Recommended:` line is answered with it and
logged with `go took --from <file>`; the questions that do not are asked. It ends at the
manifest's approval line.

## 2. Probe, from the repo not from prose

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" probe [--todo <path>]
```

`github_remote` false: say this line and stop; nothing is written.

```
Roadmap works with GitHub repositories only. This one has no GitHub remote. Fix: `gh repo create`, or add the remote, then type `/roadmap:intake` again.
```

Report in six lines: trunk (`trunk`, `trunk_configured`, `trunk_ahead_of_main` /
`main_ahead_of_trunk`), rules section (`rules.present`, `rules.permanent_ok`), worktrees and
feature branches present (`worktrees`, `feature_branches`), env template and keys
(`env_template.path`, `env_template.keys`), install/check commands (`commands`), repo wiki
(`wiki.present`, `wiki.raw_notes`). Then the as-is map: draw it by hand from the probe (main,
the trunk `<trunk>`, existing worktrees as children) in the ASCII shape `roadmap_state.py map`
uses.

Permission mode: you know yours from the session; the probe's `settings_default_mode` is the
configured default. If the mode can prompt per tool, say so now; `run` will refuse later.

## 3. Fix, ask once, write

In this order, every command from home (`cd "<home>" &&`):
1. Set what the probe found, quoting any value with a space:
   `roadmap_state.py set header status=setup "setup-install=<cmd>" "setup-checks=<cmd>" env-template=<path> setup-env-source=<abs path of the main checkout's .env> setup-port-base=<n>`
   (port base: the project's dev port + 100, or empty when the project has no server).
   Before it, `command -v <first word of the checks>`: when it finds nothing and the word is
   `python` with `python3` found (or the reverse), record the one found and say
   `setup-checks: <word> is not installed here; recorded <other> instead.`
   Intake already set `preview-url` when there is one.
2. First bring home's trunk up to origin, so the rules section is written over a teammate's
   setup commit and not beside it:
   `cd "<home>" && git fetch origin && git merge --ff-only origin/<trunk>`.
   When the merge refuses because the trunk `<trunk>` holds commits origin lacks, run
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`
   (it replays them onto origin), then go on. A refusal because a local change is in the way:
   show git's line and go on (step 9's push replays this roadmap's commits onto origin). Then
   `roadmap_state.py rules install` (replaces or appends the "Roadmap sessions" section of
   the `CLAUDE.md` in home (`<home>/CLAUDE.md`); `rules check` first and say if the live
   section had drifted — the permanent lines are rewritten, the user's other sections are
   untouched).
3. Env template: create or extend `<env-template>` with every key a gate's done-when names
   (`<KEY> in .env`), values empty; never write a value. Check key names only
   (`grep -c '^KEY=' .env`); never print a value.
4. Other repositories: for each `other:<name>` lane, `roadmap_state.py repos find <name>`;
   one candidate: `repos add <name> --path <candidate>`; none or several: ask
   `Where is <name>? Recommended: <first candidate>` once, then `repos add`; with no candidate
   there is nothing to recommend, so the standing go does not answer it. Report the row's
   `trunk` (say `trunk main: its merges will be its release` when so) and, from the `repos add`
   payload's `probe` key (they are not on the row), `live_roadmaps` (a non-empty list is a
   triage stop for that repository's slices: park them with `set slice <id> lane=parked` or
   finish that roadmap; ask which, and wait for the user's answer: the standing go does not
   answer it) and `rules_permanent_ok`. A repository
   with a dev server gets its port base the way step 1 sets this one's:
   `roadmap_state.py set repo <name> setup-port-base=<n>`. Create nothing in that repository:
   a missing home there is the run's to create, named in the manifest's approval line.
5. TODOS.md: intake wrote the lines with `roadmap_state.py todo add --from <triage.json>` (a
   `todo_new` slice got a line under `## Roadmap <slug>`, a `todo_match` slice a marker on its
   item). Report the Log's `todo:` line.
6. `roadmap_state.py collisions`: a slice whose `feature/<id>` branch
   already exists is renamed with a `-r<N>` suffix, in the state file and its TODOS.md marker.
   Report every rename by title, with the new id, and use the new ids from here on.
7. `roadmap_state.py gates auto-tick`: ticks each `slice` gate whose env key is already set.
   Report the ticked gates by title.
8. Repo wiki, when `wiki.present` is false: ask `Install the repo wiki? Recommended: yes`.
   On yes, run
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" wiki init <home> --branch <trunk> --trailer "<the session's commit trailers>"`.
   It commits `Add repo wiki scaffold` in place on the trunk `<trunk>` and prints JSON. A
   `claude_md` of `held: dirty` is expected here: step 9 commits CLAUDE.md with the pointer
   block. A `held: marker problem` result: show its `pointer_block` and say where it goes. A
   JSON error: show it, and continue without a wiki.
9. Commit on the trunk `<trunk>` from home (`<home>`), per `references/git-rules.md`:
   `git add CLAUDE.md docs/roadmap TODOS.md <env-template> [docs/wiki] && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`
   (`docs/wiki` only when step 8 installed it; leave out a path the repo does not have).
   `docs/roadmap` carries the state file and `docs/roadmap/<slug>.you.md`.

Then print the user-only gates as a checklist with owners, kind, done-when and state (the
manual gates only: keys, production env; a `waiting` gate with what it waits for), one line per Repos row
(`<name>: <path>, trunk <trunk>, home <home>`), and one line:
`Roadmap <slug>: <n> slices, <m> gates, trunk <trunk>, home <home>.`

## 4. Plan the slices

Follow `references/planning.md` from step 1: the slice screens as a confirmation, the
planners, the sit-in kickoffs, the pickups, and the derived manifest. This session stays
alive as the orchestrator until it prints the manifest's approval line and, under `Next:`, the
`text` of `roadmap_state.py kickoff next` (the clean session and `/roadmap:run`), and ends the
turn. Under the standing go, `references/planning.md` prints what go answered under
`Decided for you:` just above the approval line.

## Never
- Plan or design a slice here. Ask how a feature behaves; intake settled that.
- Write to main when the trunk `<trunk>` is not main. Commit anywhere but the trunk `<trunk>`
  in home (`<home>`). Invoke `/roadgit`.
- `EnterWorktree`, Agent `isolation`, `git worktree prune`, `git branch -d`.
- Write or print a secret value anywhere.
- Write under `docs/wiki/` yourself; only `wiki init` writes there, on a yes.
- End with any hand-off but the `kickoff next` text.

## Re-entry
A setup session that died after `init`: open a session in home and type `/roadmap:run`. It
reads the state file and resumes from the slice screens or the planners; `/roadmap:setup`
refuses a roadmap past `intake`. A setup that died before §3 step 1 (status still `intake`):
type `/roadmap:setup <slug>` again in home (`cd "<home>"`).
