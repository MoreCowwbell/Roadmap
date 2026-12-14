---
name: status
description: Any time, from any checkout of the repo — finds home through the roadmap marker, reads the roadmap state file, git and gh; redraws the map with live slice states and last-commit ages; lists the board URL, open PRs, blocked slices with the line to type, gates by kind with their state (ready or waiting, and for what), flagged leads, stranded raw notes, the other repositories and the gates waiting on the user with the instruction file, and the close lines at merged; ends with the clean-session Next block. `tick <gate>...` marks gates done. Triggers on /roadmap:status [tick <gate>...]. User-invoked only.
argument-hint: "[tick <gate>...]"
disable-model-invocation: true
---

# /roadmap:status [tick <gate>...]

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Scripts: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>` through Bash.
Every subcommand prints JSON; `{"error": ...}` means stop and show it. A command you can run
is run when it is safe and proposed with `yes` when it carries a warning; it is printed for
the user to type only when it needs the user's hands (a login, a secret, a browser). The
Never list bounds it: status writes only what it names there.

Status may be typed from any checkout of the repo. First:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

``{"error": "no open roadmap in this repository"}``: say
``No open roadmap in this repo. Start one with `/roadmap:intake`.`` and stop. `home_ok`
false: say `Home (<home>) is missing; /roadmap:next says what to do.` and stop. Otherwise
every later call runs as `cd "<home>" && ...`, with `<home>` from `locate`.

## 1. Tick first, when asked

`tick <gate>...`: `roadmap_state.py tick <gate>...` (several ids in one call; every id is
checked before any is ticked; refuses outside home; an unknown gate id is named in the error
and nothing is ticked). Then on the trunk `<trunk>` from home (`<home>`), per
`references/git-rules.md`:
`cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`.

## 2. Read

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status
```

(`--slug <slug>` when the repo holds several roadmaps; the error says so.) The `orphaned` flag
is computed only with `--live`: pass `--live <ids>` with the lead ids this session launched, or
`--live ""` when it launched none (a fresh session), so every `building` row without a lead
here reads `orphaned`. Orphaned alone is not dead: a headless lead can outlive its session,
and `stale` is what says it stopped. With `--live`, the JSON's `watcher` (`live`, `pid`,
`age_min`) says whether another session's watchdog holds a live lease on this roadmap; when
none does, an orphaned `lead: agent` row also reads `lead-lost`: an agent lead does not
outlive the session that started it.

Plain `status` writes nothing, anywhere. When `home_ok` is true and `git status --porcelain`
is empty, run it once more as `status --write-map`; if the JSON says `map_written: true`,
commit the bookkeeping on the trunk `<trunk>` from home (`<home>`) per
`references/git-rules.md`:
`cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" trunk push`.
During a run a `building` slice's age changes every minute, so this commit is expected then.
A dirty tree or a foreign checkout: report only.

## 3. Report

1. One line: `Roadmap <slug> · <status> · wave <wave> · <counts, non-zero only> · trunk <trunk>`.
   Add `gh unavailable: PR facts unknown` when `gh` is `unavailable`, and `trunk missing` when
   `trunk_missing` is true. Under it, `Board: <board_url>` when `board_url` is set. Then, when
   the payload's `standing_go.on` is true, one line:
   `Go is on for <standing_go.section>: recommended answers are taken. /roadmap:ask switches it off.`
2. The `map_ascii` block verbatim. An other-repo slice shows as `<id> [<repo>]`.
3. Open PRs: `<id> PR #<pr_number> <pr_url>` per `pr-open` slice.
4. Blocked slices: `<id> blocked: <blocked>` per `blocked` slice whose `cut` is not `resolving`. The row's `blocked` text names
   the owner and the line to type; print it as written. `/roadmap:run` re-probes the cause on
   its next resume and clears the row once the cause is gone. A `paused` slice is not blocked:
   one line per entry of `paused`, `<id> paused: usage limit, retry after <retry_after>` or
   `<id> paused: waiting for a lead slot`; its lead died on a usage limit or waits for a slot,
   and `/roadmap:run` relaunches it by itself. A slice whose `cut` is `{state: "question"}` is
   blocked on a `cut conflict:` text: print its question block with the reply lines
   (`cut <id> yes`, `cut <id> <what to do instead>`, `cut <id> done`) as `/roadmap:run` prints
   it (§6.1 there), and say that the merge of its wave waits for the answer. A question row whose
   `cut` also shows an `answer` is answered: print
   `<id> cut: answered (<answer>); the next /roadmap:run applies it` in place of its question block,
   and do not say that it waits for an answer. A slice whose
   `cut` is `{state: "resolving"}` is not blocked: list it apart, `<id> cut: resolving <branch>`,
   with the sentence `A merge conflict at the cut is with an agent; the run handles it.`
5. Gates still open (`open: true`), grouped by `kind`, the ids being the union of `blocks` and
   `handoff-blocks`, each line ending with its `state`: ` · ready` (the user can act now) or
   ` · waiting for <waits_for>`:
   - `advisory`: `<id> (<owner>) — <done-when>`, listed only; nothing waits on it.
   - `slice`: `<id> (<owner>) holds <ids> — <done-when>`, plus ` Look at: <look_at>.` when the
     gate's `look_at` is not empty (an absolute path or a URL, or the sentence that the slice
     named no file).
   - `release`: `<id> (<owner>) — <done-when>`, plus ` Preview: <preview_url>.` when
     `preview_url` is set, and ` Look at: <look_at>.` when `look_at` is not empty. Once it matches: `/roadmap:status tick <id>`, then `/roadmap:done`.
6. Flagged leads (`flags` holds `stale`, `orphaned`, `lead-lost`, `gone` or `no-base-sha`):
   `<id> <flags> <age_min>m`, with the one line of what `/roadmap:run` does about it:
   - `stale` with a live lead: message it once; relaunch once its age passes twice `stale-after`, unless it is extended.
   - `lead-lost`: relaunch at once, uncounted (`--cause session-end`), without waiting for
     `stale`.
   - `orphaned` without `lead-lost`, not `stale`: wait; someone may still be working there.
     With `watcher.live` true, add one line: `Another session is running this roadmap.`
   - `orphaned` and `stale`, without `lead-lost`: relaunch; a third relaunch stops that slice.
   - `gone` or `no-base-sha`: stop that slice and report; a human decides.
7. Repo wiki, when `wiki.present`: one line, `Repo wiki: <wiki.raw_notes> raw notes; the run's
   librarian compiles them at each wave boundary`. Then, for every slice whose `wiki_notes` is
   above 0 and whose status is not `merged`: `<id>: <wiki_notes> raw notes on its branch,
   unmerged` — they reach home only if the branch merges.
8. Other repositories (`repos`), one line each: `<name> (<trunk>) home <home>`. Then each
   `waiting_on_user` item (gates that are ready now) as
   `Waiting on you: <id> — <done_when> (reply in the run session: <reply>)`, with
   ` Look at: <look_at>.` after the done-when when the item's `look_at` is not empty, then, when
   `waiting_later` is non-empty, one line naming the gates not ready yet:
   `Later: <title> (waits for <waits_for>), ...`.
   Under them, when any gate waits on the user: `Instructions: <you_path>` (the generated
   `docs/roadmap/<slug>.you.md`, which lists them under `Do now` and `Later` and walks the user
   through each step).
9. At status `merged`, the close lines, filled in:

   ```
   Look at the trunk <trunk> first (<preview-url>), then choose one of the two ways under Next.
   /roadmap:done is the whole close: the release, the main checkout's pull, the prod tag question, the close. /roadgit:release and /roadgit:prod are not needed for a roadmap.
   Instructions: docs/roadmap/<slug>.you.md
   ```

   These lines offer no choice and name no folder: the `Next:` block of step 10 is the one
   statement of the choice, tune or done, each with its folder.
   No `preview_url`: drop ` (<preview-url>)`. The trunk is main: the whole-close line reads
   `/roadmap:done is the whole close: the main checkout's pull, the prod tag question, the close. /roadgit:prod is not needed for a roadmap.`
   At `tuning`:
   `Tune round <tune_round> in progress.`
10. `Next:` and, under it, the `text` of `roadmap_state.py kickoff next`, verbatim: where to
   open a clean session, the line(s) to paste for the status at hand (at `merged`, the two
   choices, `/roadmap:tune` or `/roadmap:done`, each with its folder), and one `Yours first:`
   line per gate that is ready now. Status only prints it; it starts nothing.

## Never
- Write anything but the gate tick and the Map section, and the Map only through
  `--write-map` followed by its bookkeeping commit on a clean tree.
- Dispatch, merge, or relaunch; that is `/roadmap:run`.
- Write to main when the trunk `<trunk>` is not main. Invoke `/roadgit`.

## Re-entry
Status only reads. To move the roadmap on after a dead session or a stop, open a session in
home (`cd "<home>"`) and type `/roadmap:run`; it resumes wherever the state file says the roadmap is.
