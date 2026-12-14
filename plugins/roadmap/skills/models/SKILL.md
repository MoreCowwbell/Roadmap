---
name: models
description: Shows or changes the model tiers of one roadmap, from any checkout of the repository. With no argument it prints the models the roadmap's agents start on and where they come from (this roadmap's choice, or this machine's defaults). With two tier words (the tier for judgement work, then the tier for building) it stores them for this roadmap only; `machine` goes back to the machine's defaults. The change is one dated line in the roadmap's state file, committed to the trunk the way /roadmap:status tick commits. It reaches every agent started after it; leads already running keep their models until they end. Never touches the machine's settings (that is /roadmap:install). Triggers on /roadmap:models [<top tier> <builder tier> | machine]. User-invoked only.
argument-hint: "[<top tier> <builder tier> | machine]"
disable-model-invocation: true
---

# /roadmap:models — show or change this roadmap's models

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Every agent a roadmap starts runs on the model its tier names (`references/models.md`). The
machine's two tiers come from `/roadmap:install`; this command gives one roadmap its own, or
takes them away again. It may be typed from any checkout of the repository. All scripts run through the Bash tool and print JSON; read it, never show it. A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed for the user to type only when it needs the user's hands (a login, a secret, a browser).

## 1. Find the roadmap

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

- `{"error": "no open roadmap in this repository"}`: say
  `No open roadmap in this repo. Start one with /roadmap:intake.` and stop. The machine's
  models are `/roadmap:install`'s.
- A `several roadmaps (<names>)` error: ask which one, and pass `--slug <slug>` on every
  command below.
- `home_ok` is false: say `Home (<home>) is missing; /roadmap:next says what to do.` and stop.

Keep `slug`, `status` and `home`. Every later call runs as `cd "<home>" && ...`.

## 2. Read what is in force

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" models show --slug <slug>
```

The tier names are in `tiers.top.tier` and `tiers.builder.tier`; the model behind each is in
`tier_names` (null: `this session's model`); `source` is `roadmap` or `machine`. Print:

```
Models for this roadmap: judgement work on <name> (<tier>), building on <name> (<tier>), <this roadmap's choice | this machine's defaults>.
```

## 3. By the argument

- **No argument**: print the line above, then `Change them with /roadmap:models <top tier>
  <builder tier>, or go back to the machine's with /roadmap:models machine.` and the tier
  words: `top`, `second`, `third` or `inherit` for judgement work; `second`, `third` or
  `inherit` for building. Stop; nothing is written.
- **Two tier words**, the first for judgement work, the second for building:
  `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" models set --slug <slug> --top <first> --builder <second>`.
- **`machine`**:
  `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" models machine --slug <slug>`.
- **Anything else**: say `Type /roadmap:models, /roadmap:models <top tier> <builder tier> or /roadmap:models machine.`
  and stop.

An `{"error": ...}` from `models set` names the values allowed: say it in one line and stop;
nothing was written.

## 4. Commit it, from any checkout

The command wrote one line in home's state file. Commit it on the trunk `<trunk>` from home
(`<home>`), as `/roadmap:status tick` does, per `references/git-rules.md` (`<trunk>` is the
`trunk` of `roadmap_state.py status --no-gh`, run from home):
`cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push --slug <slug>`.
A home with other changes staged is not touched: `git add docs/roadmap` takes only the state
files.

Read `models show --slug <slug>` again, print the line of step 2 with the new values, and add:

- `status` is `running`: `A run in progress starts every new agent on these models. Leads already running keep the models they started with until they end.`
- Any other status: `Planners, leads and every other agent start on these models.`

## Never

- Change the machine's settings: that is `/roadmap:install`.
- Write the line by hand, or put a model name anywhere: the roadmap stores tier names only.
- Type `/roadmap:run` or any other command for the user. Start an agent. Stop a lead.
- Write anything but the one models line and its commit. Invoke `/roadgit`.

## Re-entry

Safe to type again: the last models line in the state file wins. A fresh session reads it
with `/roadmap:models`; `/roadmap:run` prints the models it will use before its first agent.
