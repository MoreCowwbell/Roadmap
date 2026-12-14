# Roadmap: alpha

status: setup
home: $HOME
merge-policy: per-slice
integration-branch: none
concurrency: 2
implementers-per-lead: 2
stale-after: 45m
wave: 1
env-template: 
setup-install: 
setup-env-source: 
setup-port-base: 
setup-checks: 
preview-url: 
board-url: 
board-pid: 
baseline-failures: 
codex: on
integration-worktree: 
approved-repos: 
tune-round: 0
home-created: no

## Slices

| id | title | lane | depends-on | plan-after | wave | size | contract | codex | description | model | tunes | lead | branch | worktree | port | plan | pr | base-sha | started | lead-id | relaunches | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| api | Public API | repo |  |  | 1 | M |  |  |  |  |  | agent |  |  |  |  |  |  |  |  | 0 |  |
| ui | Dashboard UI | repo | api |  | 1 | L |  |  |  |  |  | agent |  |  |  |  |  |  |  |  | 0 |  |
| docs | Docs site | parked |  |  | 1 | S |  |  |  |  |  | agent |  |  |  |  |  |  |  |  | 0 |  |

## Gates

| id | title | lane | owner | kind | blocks | handoff-blocks | done-when | ready-when | ticked | kickoff |
|---|---|---|---|---|---|---|---|---|---|---|
| keys | Second API key | manual | user | slice | api |  | key in .env |  | no |  |
| infra | Infra repo trunk | manual | user | advisory |  |  | infra on dev |  | no |  |

## Repos

## Context

## Dependency table

## Shared-file matrix

## Lanes

## Pre-flight checklist

## Success criteria

## Flaky

## Map

## Log

- 2026-12-12 15:35 setup: 3 slices, 2 gates
