---
name: manifest
description: Manual re-derive of a roadmap's manifest after a hand edit to a slice plan, in home on the trunk at status planning or manifest. Checks every repo slice of the wave has a valid plan, re-runs the derivation (dependency table, shared-file matrix, merge policy, contract per slice, gates by kind), prints it, commits the state file, and prints the approval line. Asks no questions; typing /roadmap:run is the approval. Triggers on /roadmap:manifest. User-invoked only.
disable-model-invocation: true
---

# /roadmap:manifest — re-derive by hand

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

The orchestrator derives the manifest itself when the wave's plans land. This command is for
the one case it cannot see: you edited a plan by hand after the derivation. It re-derives,
prints, commits, and prints the approval line. It asks nothing; typing `/roadmap:run` after the
approval line is the approval.

Scripts: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" <subcommand>` through
Bash, from home. Every subcommand prints JSON; `{"error": ...}` means stop and show it. A
command you can run is run when it is safe and proposed with `yes` when it carries a warning;
it is printed for the user to type only when it needs the user's hands (a login, a secret, a
browser). The Never list bounds it.

## 1. Where are we

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" status
git status --porcelain
git branch --show-current
```

One line: `Roadmap <slug> · <status> · <counts> · next <next_command>`. Refuse, each with its
reason, when:
- `home_ok` is false: "Run this from <home>."
- the current branch is not the payload's `trunk`;
- the tree is dirty (`git status --porcelain` prints anything): commit or revert the hand
  edit first;
- the status is `running`: say exactly
  ``run re-derives the manifest at each wave boundary; nothing to do`` and stop;
- the status is anything else but `planning` or `manifest`: say `nothing to derive at
  <status>; next: <next_command>` and stop.

## 2. Every plan valid

For every `repo` slice of the wave (its `wave` at most the payload's `wave`), run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" plan-check <id>
```

Refuse when any is not `ok`, naming each with its `problems`. The fix is the plan's handoff
block, or `/roadmap:plan <id>` for a slice with no plan yet.

## 3. Derive, print, commit

Follow step 6 of `references/planning.md`: run `manifest`, print the slices, policy, dispatch
order, concurrency, worktree paths and ports, gates by kind and the `/contract`
slices, make the bookkeeping commit, then print what go answered under `Decided for you:` (when
`roadmap_state.py go show` lists any with `section_of_took` `planning`, as `references/planning.md` says), the payload's
`approval_line` verbatim and,
under `Next:`, the `text` of `roadmap_state.py kickoff next`, and end the turn. An error from `manifest` (cycle, unknown dependency, unknown gate, handoff id
mismatch, missing plan) names the slice and leaves the state file untouched: say which plan to
fix and stop.

## Never
- Ask a question. Gate on approve, codex or an edit.
- Improvise a merge policy; it is what the script wrote. Edit the Dependency table or the
  matrix by hand (fix the handoff block and re-run instead).
- Run `/contract` here.
- Commit anywhere but the trunk in home. Write to main when the trunk is not main. Invoke `/roadgit`.

## Re-entry
A session that died before or after the manifest: open a session in home and type
`/roadmap:run`. It re-derives the manifest when planning is finished and prints the approval
line again; typing `/roadmap:run` after that line is the approval.
