# Models

Every agent a roadmap command starts is started on the model its role's tier names. One
command prints them: `STATE models show --slug <slug>`, with the slug from the command's
opening probe. Run it once per session, before the first agent starts, and keep its `roles` and
`agents`; each `roles` value is a model alias, or `null`, and each `agents` value is an agent
type, or `null` (see Agent definitions below). `source` says where the tiers came from:
`roadmap` or `machine` (see A roadmap's own tiers below).

| Role | Started by | Tier setting |
|---|---|---|
| `triage` | `/roadmap:intake`, its triage draft | `top_tier` |
| `planner` | the orchestrator, one per slice (`planning.md`) | `top_tier` |
| `plan-check` | a planner, its one builder-check subagent | `top_tier` |
| `integrator` | the orchestrator, on a merge conflict or a new failure; also the cut agent, on a conflict while a slice is cut from its dependencies | `top_tier` |
| `merge-forward` | the orchestrator, for a slice PR that is behind or dirty | `top_tier` |
| `evaluator` | `/contract` inside a slice lead, its checkpoint evaluators | `top_tier` |
| `lead` | the orchestrator, one per slice | `builder_tier` |
| `implementer` | a slice lead, its implementation subagents | `builder_tier` |
| `librarian` | the orchestrator, `/roadmap:done` on an orphaned tail | `builder_tier` |
| `reviewer` | a slice lead, its one code-review subagent | `builder_tier` |

Each tier setting holds `top`, `second`, `third` or `inherit`. The defaults are `top` for
`top_tier` and `second` for `builder_tier`: judgement roles on the newest model, builders one
tier below. `inherit` is `null` in `models show`: that role's agents run on the model of the
session that starts them. `/roadmap:install` sets the two tiers.

## Passing the model

- An Agent call: pass `model: <roles.ROLE>`. When it is `null`, pass no `model`.
- A headless line (`claude -p`): a planner's carries `--model <roles.planner>`, a lead's
  `--model "<roles.lead>[1m]"`, which also asks for the 1M context window a long lead needs.
  When the alias is `null`, leave the flag out.
- A kickoff: the lead's and the planner's own subagents (`implementer`, `reviewer`,
  `evaluator`, `plan-check`) get their model from the kickoff, which the state tool renders
  with it filled in. Nothing to add by hand.
- The session you type in is never changed: roadmap passes a model only to the agents it
  starts. `session_note` in `models show` says which model it recommends for the orchestrating
  session.

## Agent definitions

Three roles have an agent definition in this plugin's `agents` folder: `lead`, `planner` and
`implementer`. `models show` gives each one's agent type in `agents` (`roadmap:lead`,
`roadmap:planner`, `roadmap:implementer`); every other role is `null` there. The install setting
`lean_agents` switches them: `on` names the type, `off` makes every value `null`, so every agent
starts as before.

- An Agent call for a lead or a planner: pass `subagent_type: <agents.ROLE>` beside the model.
  When it is `null`, pass no `subagent_type`. Leads and planners keep every tool; their
  definition gives them a one-hour prompt cache.
- An implementer: the lead kickoff says when. A plan task marked `tools: standard` gets the
  implementer type, which starts with a short tool list; a task marked `tools: full`, or with no
  `tools:` line, starts as before. The planner kickoff prints the short list, read from
  `agents/implementer.md`, the one place it lives.
- A headless line (`claude -p`) never takes an agent type.
- The type names live in one place: `AGENT_TYPES` in `scripts/settings.py`.

## A roadmap's own tiers

The two tier settings belong to the machine (`/roadmap:install`). A roadmap may carry its own
two tiers, so one round can judge on a stronger tier or build on a cheaper one without touching
the machine. They are one dated line in the roadmap's Log, `models: top=<tier> builder=<tier>`,
or `models: machine` to follow the machine again. The last such line in the file wins. The
roadmap stores tier names only, never a model name.

- Intake asks once, with "keep this machine's defaults" recommended. A yes stores nothing; a
  no puts the two tiers into `init`.
- `/roadmap:models` shows them, sets them (`models set --top <tier> --builder <tier>`) or goes
  back to the machine's (`models machine`). `top` is for judgement work and takes `top`,
  `second`, `third` or `inherit`; `builder` takes `second`, `third` or `inherit`, the values
  `/roadmap:install` offers. Both write from home and commit the way `/roadmap:status tick` does.
- `models show` finds the roadmap by `--slug`, else through the repository's roadmap marker,
  from any checkout of the owning repository, and reads home's copy of the state file. Outside
  a repository, or with no open roadmap, it shows the machine's settings. With two open
  roadmaps and no `--slug` it is an error that asks for one. `--machine` gives the machine's
  settings whatever the folder. `--top <tier> --builder <tier>` shows what a choice would give
  and stores nothing; intake uses it before the state file exists.
- A change reaches every agent the orchestrator starts after it and every kickoff rendered
  after it: the status payload carries `models`, and `/roadmap:run` runs `models show` again
  when it differs from what the run holds. A lead that is already running keeps the models its
  kickoff named, for itself and for the implementers, reviewer and evaluators it still starts,
  until it ends.

## One place for model names

Model names live in one place: `TIER_ALIASES` in `scripts/settings.py` of this plugin. When the
tiers move to new models, edit only there. Documents and kickoffs name roles and tiers, never
a model.

## A model the account does not have

If an agent cannot start because the model is not available on this account, stop and say:
`Your plan does not include <alias>. Type /roadmap:install and pick another tier, or "inherit"
to use this session's model.`
