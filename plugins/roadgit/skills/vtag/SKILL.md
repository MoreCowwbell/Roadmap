---
name: vtag
description: Cut a two-part version tag (V1.0, V1.1, V2.0) on main — proposes the bump with a reason, tags on confirmation, pushes the tag. Triggers on /roadgit:vtag, optionally with "major", "minor", or an explicit tag like V3.0. Explicit only; /roadgit never tags.
argument-hint: "[major | minor | V<x>.<y>]"
disable-model-invocation: true
---

# /roadgit:vtag — version tag on main

Tags mark shipped work on `main`. Format is two-part, capital V: `V1.0`, `V1.1`, `V2.0`.
No patch digit, no `v`, no semver.

## 1. Probe

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" state
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py" vtag-next [--major]
```

If `python3` is not found (usual on Windows), run the same command with `python`.

Run through the Bash tool. Refuse, with the reason in one line, unless all of these hold:

- `on_main` is true (tags go on main history only)
- `dirty` is empty
- `main_ahead_of_origin == 0` and `main_behind_origin == 0` (main synced; run `/roadgit` first otherwise)

## 2. Propose the bump

Default is a minor bump (`V1.3` → `V1.4`). First tag ever is `V1.0`.

Major (`V1.x` → `V2.0`) when any of these:

- `$ARGUMENTS` says `major`, `new version`, or names a tag with a higher major
- the `commits_since` list is clearly a new piece of work rather than an increment: a new skill or
  plugin, a rename or removal that breaks callers, a rewrite of a core module

`$ARGUMENTS` naming an explicit tag (`V3.0`) wins if it is higher than `latest`; refuse if it is not.

Print one line and **end the turn**:

```
Tag main @ <head_sha> as V1.4? (<reason>; <n> commits since V1.3)
```

Reason is your judgment in under 12 words, for example `incremental: two skill fixes` or
`major: new /roadgit plugin`.

## 3. On go / yes / y

Write the tag message with the Write tool to `<scratchpad>/tag-message.md` (the session's
scratchpad, outside the repository, so it is never committed): the one-line summary of the
release, a blank line, then the commit subjects since the previous tag, one per line. Text from the repository is never put inside a quoted shell argument: the shell would run the backticks and `$(...)` it can hold.

```
git tag -a V1.4 -F "<scratchpad>/tag-message.md"
git push origin V1.4
```

Report: `V1.4 → <head_sha>, pushed.`

Any other reply is a no. Say "Not tagging." and stop.

## Never

- Tag a non-main commit, a dirty tree, or an unsynced main.
- Move, delete, or re-point an existing V-tag. A wrong tag is fixed by cutting the next one.
- Touch the `prod` tag. That is `/roadgit:prod`.
- Tag from `/roadgit`. The ladder never reaches here.
