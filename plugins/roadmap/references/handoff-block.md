# The roadmap handoff block

`/roadmap:plan` appends this block, in exactly this shape, as the last section of every slice
plan. `/roadmap:manifest` parses it with `STATE handoff <plan>` (a planner validates it with
the full command its kickoff gives); a plan without a
parseable block is not `planned`. Keys are fixed, order is fixed, every key is present (`none`
for an empty list) except the two optional keys, `external` and `repo`.

    ## Roadmap handoff
    - id: api
    - depends-on: none
    - files-owned: src/api/**, tests/api/**
    - gates: keys
    - out-of-scope: rate limiting (slice `limits`), admin UI (slice `ui`)
    - provides: GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN
    - external: none
    - repo: .
    - size: M
    - verify: `python -m pytest tests/api -q`
    - lead: agent

Rules
- `id` is the slice id from the roadmap row; the manifest refuses a mismatch.
- `depends-on` lists slice ids whose merged code this slice builds on. A code dependency is a
  run-order fact; it never defers planning (that is `plan-after`, set in `setup`).
- `files-owned` lists the paths or globs this slice creates or changes, relative to the repo
  root. It feeds the shared-file matrix; bookkeeping files (`tasks/**`, `TODOS.md`, the repo's
  changelog, `docs/roadmap/**`, `docs/wiki/**`) are
  excluded automatically.
- `gates` lists the gate ids this slice waits on, or `none`.
- `out-of-scope` names what a reader might expect here and which slice (or `later`) owns it.
- `provides` names what this slice will export that another slice may build on — modules,
  functions, endpoints, env keys, schemas — or `none`. A dependent slice is planned before this
  one is built, so this line is the interface it plans against; the lead's wiki `interface`
  note later records what actually shipped.
- `external` is optional: `- external: <deployed API, webhook, migration, or none>`, the line
  after `provides`. It names what this slice changes outside the repo. A missing line reads as
  `none`; a value other than `none` turns `/contract` on for the slice.
- `repo` is optional: `- repo: <name>`, the line after `external`. It names the repository the
  slice's files live in; absent or `.` for this repository; the manifest refuses a mismatch with
  the slice's lane (`other:<name>` needs `- repo: <name>`). `files-owned` are then paths in that
  repository.
- `size` is S, M or L. L is the `/contract` recommendation in `manifest`.
- `verify` is one shell-neutral command in backticks that proves the slice works; the lead
  runs it before opening the PR and the success criteria run it again after the merge.
- `lead` is `agent` (an Agent subagent, the default) or `headless` (`claude -p`, the escape
  hatch for a slice too big for one worktree session). It repeats the slice's row, which holds
  the user's answer: a `headless` lead runs commands without asking, so no plan chooses it.
  `plan-check` refuses a block that differs, and the manifest never copies it to the row.
  When the user changes their answer, the orchestrator runs `STATE set slice <id> lead=<value>`,
  writes the same value in the plan if there is one, and commits both.
