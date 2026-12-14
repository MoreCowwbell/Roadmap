---
name: takeover
description: Makes this installation the owner of a roadmap that another installation runs, at any status but released. It reads the teammates' roadmaps from origin, asks once (never under the standing go) and says what is lost - work on the old machine that was not pushed - then makes the home on this machine, writes the new owner and home into the state file, commits it and pushes the trunk. The push decides a race. A run in progress goes on here from the pushed branches and the open pull requests; the old machine stops at its next command or push. Also gives a roadmap back to the same machine after the plugin's data folder was removed. Refuses a roadmap that spans repositories. Triggers on /roadmap:takeover [<slug>]. User-invoked only.
argument-hint: "[<slug>]"
disable-model-invocation: true
---

# /roadmap:takeover — run a roadmap from this machine from now on

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Takeover moves a roadmap to this installation: a teammate's roadmap, one of your own that
ran on another machine, or your own on this machine after the plugin was installed again
(its data folder removed, so this installation has a new id). It is typed by a person only.
All scripts run through the Bash tool and print JSON; `{"error": ...}` means stop and show it,
except where a step names the error. A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed for the user to type only when it needs the user's hands (a login, a secret, a browser).

## 1. Which roadmap

Run it in this session's folder:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" teammates --fetch
```

Keep its `trunk` and its `roadmaps` (each with `slug`, `status`, `open`, `owner_label`,
`owner_id`, `unreadable`). Only the open ones count.

- The user typed a slug: that one. When it is not among the open ones, say
  `No open roadmap <slug> of another installation is on origin.` and stop.
- No slug, one open roadmap: that one.
- No slug, several: list them, one line each, `<slug> (<owner_label>, <status>)`, then
  `Type /roadmap:takeover <slug> in this folder.` and stop.
- None: say `No roadmap of another installation is open on origin. Nothing to take over.` and stop.

The owner's name is its `owner_label`; when it is empty, the first 8 characters of its
`owner_id`; when both are empty, `another installation`.

## 2. Ask once

Ask this question, in its own message, and wait:

```
Take over roadmap <slug> from <owner label>? Work on that machine that was not pushed is lost to the roadmap; pushed branches and open pull requests are kept. Go?
```

This question is never answered under the standing go: a go given earlier, `/roadmap:go`,
or a go for the rest does not count. Only a yes in the user's own message to this question
goes on. Any other answer: say `Nothing changed.` and stop.

## 3. Home

Home (`<home>` below) is made as `/roadmap:intake` makes it (its §4), on the trunk `<trunk>` from §1:

1. Read the probe:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" probe
   ```

   Keep `trunk_configured`, `main_branch`, `home_path`, `home_exists`, `trunk_checked_out_in`,
   `synced_folder` and `worktree_folder_problem`. When `worktree_folder_problem` is set, say it
   as it stands and stop.
2. When `trunk_configured` is false and `<trunk>` is not `<main_branch>`, run
   `git config roadmap.trunk <trunk>`, then run the probe again: its `home_path` is now the path
   for the trunk `<trunk>`.
3. When the trunk `<trunk>` is `<main_branch>`, home is this checkout (`<home_path>`). When
   `git branch --show-current` prints another branch there (nothing: a detached HEAD), say
   `This checkout is on <branch>. Switch it to <trunk>, then type /roadmap:takeover <slug> again.`
   and stop: a takeover commit made there would not reach the trunk. Otherwise:
   - `trunk_checked_out_in` is set: that path is home. Create nothing.
   - This checkout is on the trunk `<trunk>`: git refuses to check it out twice. Say so and stop;
     the user switches this checkout to `<main_branch>` first.
   - `home_exists` is false: when `synced_folder` is set, print
     `Pause <synced_folder> syncing until the worktree exists.`; then
     `git fetch origin && git worktree add "<home_path>" <trunk>`. Remember that you created it:
     §4 passes `--created-home`.
4. `cd "<home>" && git pull --ff-only`. A refusal: show git's line and stop; nothing is
   written yet.

From here on, every shell command of this session starts with `cd "<home>" && `.

## 4. Take it over and push

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" takeover <slug> [--created-home]
```

It writes this installation as the owner. From another machine it also moves the roadmap's
home to home (`<home>`) and empties the old machine's values (its worktrees, ports, lead ids,
board and integration worktree); on the machine that already holds home (`<home>`) it keeps
every worktree. Both ways it switches a standing go off: it was given for the old machine's run.
It neither commits nor pushes. `{"error": ...}`: show it and stop (a roadmap that spans
repositories, one already yours, a released one, one written by a newer version, a second
open roadmap of yours here, or a checkout that is not on the trunk `<trunk>`).

Then the bookkeeping commit and the push:

```
cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>"
```

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push
```

The push decides a race. An error that starts `roadmap <slug> was taken over by`: another
machine took it over first. Say
`Roadmap <slug> was taken over by <name> first. Nothing was pushed; your takeover commit stays unpushed on the trunk <trunk> in home (<home>).`
and stop: start nothing more. A payload with `pushed: false` right after the takeover commit is
not a success: nothing reached origin. Show it and stop.

The error `cannot replay onto origin/<trunk>: conflict in docs/roadmap/<slug>.md` (this
roadmap's own state file): the old machine wrote the roadmap after your pull. Undo your
takeover commit and take it over again on top of origin, once:

1. Undo only the commit this step just made: `cd "<home>" && git log -1 --format=%s` prints
   `Update roadmap <slug>` and `cd "<home>" && git rev-list --count origin/<trunk>..HEAD`
   prints `1`. Anything else: show the error and stop.
2. `cd "<home>" && git reset --keep HEAD~1`
3. `cd "<home>" && git pull --ff-only`
4. Run this section again from `takeover <slug>`, with `--created-home` when you passed it
   the first time (on a re-entry: when the state file read `home-created: yes` before step 2):
   the takeover, the commit, `trunk push`.

That error a second time: undo the commit with steps 1 and 2, so nothing unpushed stays, then say
`The old machine is still writing roadmap <slug>. Stop its run there, then type /roadmap:takeover <slug> again.`
and stop. Any other error: show it and stop.

## 5. Done

Say:

```
Roadmap <slug> is yours now. Type /roadmap:next.
```

The old machine stops at its next command or its next push.

## Never
- Answer the question of §2 under the standing go, or take over without a yes in the user's own message.
- Push the trunk any other way than with `trunk push`; force a push; rebase a slice branch.
- Take over a roadmap that spans repositories, or change a teammate's roadmap other than the one taken over.
- Print a secret value. Invoke `/roadgit`.

## Re-entry
Type `/roadmap:takeover <slug>` again. When §4's `takeover` says the roadmap is already yours,
or §3's `git pull --ff-only` refuses because your takeover commit is still unpushed, the takeover
was written before the session stopped: make the commit of §4 when `git status` in home
(`<home>`) shows `docs/roadmap` changed, run `trunk push` (it replays onto origin), then say
§5's line. When that push stops with `conflict in docs/roadmap/<slug>.md`, follow §4's undo
and take over again: pushing again fails the same way.
