---
name: go
description: Switches the standing go on for the section the roadmap is in, and writes it into the state file so a compaction, a resume or a fresh session keeps it. It covers planning (intake, setup, the slice decisions, the plans) or the run. At every question that has a recommended answer it takes that answer, logs it, and ends by itself where the section ends (the manifest's approval line, or the roadmap's merge). It never types the next command, never approves the build, and still asks the release, the prod move, manual gates and every question that wants the user's own message. With no roadmap it says so and names /roadmap:intake; typed during intake it holds in chat until intake has made the roadmap. /roadmap:ask switches it off. Triggers on /roadmap:go. User-invoked only.
disable-model-invocation: true
---

# /roadmap:go — take the recommended answers until this section ends

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Go is the user's standing go for one section of the work, switched on by typing this command
(the third giver in `references/rules.md`, "The standing go"). It covers the section the
roadmap is in now: planning (intake, setup, the slice decisions, the plans, up to the manifest's
approval line) or the run (until the roadmap is merged). It ends by itself where the section
ends. All scripts run through the Bash tool and print JSON; read it, never show it. A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed for the user to type only when it needs the user's hands (a login, a secret, a browser).

## 1. Find the roadmap

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

- `{"error": "no open roadmap in this repository"}` while `/roadmap:intake` is under way in this
  session and has not made the roadmap yet (no `init` so far): there is no state file to
  write. Say `Go is on for this intake. It is written into the roadmap as soon as intake has made it.`
  Intake holds the go in chat until then and writes it after `init`. Then go on with intake at
  once: the question it was waiting on is answered by the rule, and so is every one after it.
- `locate` finds a roadmap whose `status` is `released` while `/roadmap:intake` is under way in this
  session and has not run `init` (a repository that holds one released roadmap): that one is not
  the roadmap this go is for. Treat it as the case above: say the same sentence, hold the go in
  chat, and go on with intake, which writes the go after `init`.
- The same error with no intake under way: say
  `No open roadmap in this repo. Start one with /roadmap:intake.` and stop.
- `home_ok` is false: say `Home (<home>) is missing; /roadmap:next says what to do.` and stop.

## 2. Switch it on

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" go on
```

`{"error": ...}`: the roadmap is merged or released, so there is nothing for go to answer.
Print the error's sentence as it is and stop; the user looks at the result and decides on the
release.

The one exception: while `/roadmap:tune` is under way in this session (the status is `merged`),
the go is held in chat instead. Print nothing of the error; say
`Go is on for this tuning round. It is written into the roadmap as soon as the round is open.`
and go on with tune, which writes the go once its status is `tuning` and answers by the rule
from then on.

Otherwise the JSON holds `section` (`planning` or `run`). Print:

```
Go is on for <section>: recommended answers are taken. /roadmap:ask switches it off.
```

Then say in plain words what it covers, in at most four lines:

1. At every question that has a recommended answer, it takes that answer and keeps going. Each
   answer is logged, and printed under "Decided for you" where the section ends.
2. It ends by itself where the section ends: the manifest's approval line for planning, the
   roadmap's merge for the run.
3. It never types the next command for the user. In planning it is not the build approval:
   typing `/roadmap:run` stays the user's.
4. It still asks: the release, the prod move, manual gates, the trunk, a `headless` slice, and
   every question that has no recommended answer.

When `/roadmap:intake`, `/roadmap:setup`, `/roadmap:plan`, `/roadmap:tune` or `/roadmap:run` was
under way in this session when go was typed, go on with that command: its next question is
answered by the rule. Otherwise the turn ends here, with no next command: a run under way in
another session reads go from the state file.

## Never

- Type `/roadmap:run`, `/roadmap:done` or any other command for the user. Count go as the
  build approval or the release answer.
- Write anything but the go line: no state key, no commit.
- Print a secret value. Invoke `/roadgit`.

## Re-entry

Safe to type again: a go that is already on stays as it is, with the answers it took. A fresh
session reads it from the state file (`standing_go`); type `/roadmap:next` to see where the
roadmap stands.
