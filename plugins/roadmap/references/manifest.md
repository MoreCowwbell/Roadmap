# The manifest sections of the state file

`STATE manifest` reads every planned slice's handoff block and rewrites these
sections of `docs/roadmap/<slug>.md`. The orchestrator runs it when the wave's planners are done
(`planning.md` step 6); `/roadmap:manifest` runs it again after a hand edit to a
plan. Nothing here is typed by hand and nothing is asked. A re-run after a new wave regenerates
the sections and keeps every existing row and value.

- **Dependency table** — `| id | depends-on | order |`, every slice the run builds, in this
  repository and in the others (`other:<repo>` lanes). `depends-on` is the union of the triage
  row and the handoff block. `order` is the dispatch rank (dependencies first across
  repositories, table order breaks ties). A cycle stops the manifest with the cycle spelled out.
  An other-repo slice whose repository has no `## Repos` row stops it too, naming the fix
  (`repos add <name> --path <p>`), before anything is written.
- **Shared-file matrix** — `| path | slices | overlap |`, one row per path or glob any handoff
  owns, bookkeeping files excluded. A path with two or more slices is an overlap, marked `!`.
  An other-repo slice's paths are keyed with the `<repo>:` prefix (`oth:src/api/**`) and
  compared only with paths of that same repository. Two slices of one other repository that
  share a path stop the manifest (`<repo>: <a> and <b> share <path>; serialise them with
  depends-on`) unless one already depends on the other.
- **merge-policy** (header) — `integrate` when two of this repository's slices own an
  overlapping path and neither depends on the other, directly or through a chain (A before B
  before C orders A and C): the two could build at the same time. Then `integration-branch:
  feature/integrate-<slug>` (suffix `-w<N>` from wave 2). Otherwise `per-slice`, also when every
  overlap is ordered by `depends-on`: a dependent slice is dispatched only once the slices it
  depends on are merged, and is cut from the trunk that holds them, so the shared edits are
  serial. Only `depends-on` orders a pair, never the wave. `<repo>:` rows never count: other-repo
  slices are always per-slice and never enter the integration branch. `run` never improvises it.
- **Wave split** — under `integrate`, a wave holding this repository's slice A, an other-repo
  slice B that depends on A, and this repository's slice C that depends on B would deadlock (C
  merges with A through the one integration PR; B needs A merged first). The manifest moves C
  and everything in the wave downstream of it to the next wave, repeats until no wave holds such
  a chain, and logs each move (`wave split: <ids> moved to wave <N>: cross-repo edge through
  <B>`). The payload's `wave_moves` lists them as `{ids, to, through}`; under `per-slice` it is
  empty.
- **Lanes** — `repo: <this repository's ids in dispatch order>`, then one
  `other:<repo>: <ids>` line per other repository, then one line per gate lane (`manual: ...`).
- **Pre-flight checklist** — one line per gate: `- [ ] <id> (<owner>) blocks: <ids|done only>
  — done when: <text>`; a gate after the release reads `blocks: none, after the release`.
- **Success criteria** — `- checks:` with the project checks (`setup-checks`), then every
  slice's `verify` command, an other-repo slice's prefixed `<repo>:` (`- oth:reader: ...`). No
  manual smoke question is asked. A `- manual smoke:` line the user wrote by hand survives a
  re-run; nothing derives one.
- **Contract** — default yes for size L or a handoff `external` other than `none`, else no. The
  rule fills only an empty `contract` cell, so a per-slice override
  (`set slice <id> contract=yes|no`, from the slice-screen answers) stays.
- **Concurrency** — derived (`concurrency: auto` in the header): the wave's slices, in any
  repository, that depend on nothing in the same wave, clamped to 1..4. A number in the header
  is the user's and is never overwritten. The payload's `concurrency` is the effective value.
- **Gate kinds** — the run never waits on an `advisory` gate, and the close asks once: an open
  one due before the review holds `/roadmap:done`, and "later" moves it after the release.
  `slice` gates are enforced at dispatch: a slice an open `slice` gate blocks is not
  dispatched. `release` gates are the review's checks: the closing message lists each open
  one, and the go of `/roadmap:done`'s question confirms them. A `ready-when` of
  `status:released` marks an `advisory` gate as a task done after the release: it turns ready
  only at `released`, and a `slice` or `release` gate refuses it.
- Slice rows gain `size` from the handoff; `lead` stays the row's own. Gates named by handoff
  blocks are written to each gate's `handoff-blocks` column, recomputed from scratch every run (the triage `blocks`
  column is the user's and is never touched); an unknown gate id stops the manifest.
  Enforcement uses the union of both columns. A gate of kind `advisory` that a handoff names
  becomes kind `slice` (a gate that names a slice holds it), logged as `gate <id> kind -> slice
  (named by <ids>)`.
- The payload also carries:
  - `worktree_counts` — the worktrees this wave creates per repository: key `""` is this
    repository (its slices plus one integration worktree under `integrate`), each other key a
    `## Repos` name. `worktree_count` is their sum.
  - `headless` — the open slices with `lead: headless`; the approval line names them and says
    what their leads may do.
  - `repos_named` — the other repositories with slices in this wave, the ones the approval line
    names.
  - `wave_moves` — the wave split's moves (above).
  - `needs_approval` — true when the status is not `running` (the first run approves), or when
    `repos_named` holds a repository the header's `approved-repos` does not list. Run records
    the approved set in `approved-repos` when the user's `/roadmap:run` arrives; under
    `running`, a manifest that names a new repository prints the new line and ends the turn.
    A wave that adds slices only in approved repositories does not stop.
  - `approval_line` — the one line that says what typing `/roadmap:run` approves. With other
    repositories it names every repository's worktree count and trunk (`` `dev` of web, `main`
    of docs ``), a missing other-repo home the run will create (`(and its home ...)`), and a
    repository whose trunk is its main branch
    (`` its main branch: these merges land on `<main>` and may deploy a live site ``). With
    none it is the single-repository line, with the same note when the trunk is main. Print it
    verbatim.
