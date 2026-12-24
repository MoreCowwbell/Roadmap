# Roadmap

**Agents finish tasks. Roadmap finishes entire projects. Stop being the bottleneck.**

Roadmap is a Claude Code plugin that turns large, complex to-do lists—even those with unrelated tasks—into reviewed, tested code integrated into your project. It guides you through a detailed design process, then a coordinated swarm of agents builds everything hands-free, in parallel wherever possible.

Getting Claude to spawn a few agents is easy. But those agents work from a one-paragraph prompt, live and die with your session, change the same files, and hand you a pile of work to check and fit together. You can't run twenty agents if you can't trust the output of one.

How it works:

1. **Plan.** You plan your entire to-do list with it once, in detail. It guides you like a mentor: one question at a time, most with a recommended answer.
2. **Build.** It runs the build for as long as it takes, hours or days. Every piece gets its own spec, plan, branch, review and pull request, and the pieces build in parallel, in the right order. Every finished branch is reviewed by an agent that did not write it.
3. **Integrate and release.** The pieces are merged and tested together, and you come back to one integrated result. Build on a separate branch such as `dev`, and nothing reaches main until you say yes.

A crash, a closed terminal or a usage limit does not end the build: its state lives in your repository, and one command picks it up where it stopped. When it needs you, for a step only you can take or a decision it should not make alone, it holds only the work that waits on your answer and carries on with the rest.

Stop babysitting your agents. Hand off the whole project, with confidence.

![The roadmap board: ten slices of a web shop spread across five columns, Planning, Planned, Building, PR open and Merged; above them every agent running now with its last sign of life, and the wave's integration step by step; one slice paused on a usage limit and one gate waiting on you](.github/assets/board.png)

Watching agents work is not the same as getting work done. The board is one plain page that shows what is moving, what is finished and what is waiting for you.

> **Before you start.** For one feature or a quick fix, plain Claude Code is enough; roadmap is worth setting up for a list of several pieces. A run starts many agents, so it uses far more tokens than one session. It also needs Claude Code's bypass mode, in which agents run commands on your machine without asking, so use it only in a repository you trust (see [What you need](#what-you-need)).

## Install

Type the first two lines in your terminal:

1. `claude plugin marketplace add MoreCowwbell/Roadmap`
2. `claude plugin install roadmap@cowwbell` (brings `roadgit`, `roadwiki`, `contract`)

   Then start Claude Code in your project and type the third. It checks your machine, asks a few questions with a recommended answer for each, and tells you what to type next:

3. `/roadmap:install`

The second line may say that some options are not set yet. `/roadmap:install` sets them.

## How to use it

The one command to remember is `/roadmap:intake`. 

Every step ends by naming what to type next.

1. **`/roadmap:intake`** is the planning chat, and the one part that needs your full attention. Bring your to-do list or just talk. One question at a time, it agrees the scope with you, asks which branch to build on, and cuts the work into slices (pieces that can be built on their own), each with a one-line description, the slices it depends on, and any gate (a step only you can take, such as adding a live payment key). Then it settles how each slice should behave. Say `go` and it plans the first wave of slices; the run plans the later waves as it reaches them.
2. **`/roadmap:run`** builds, in a session started in bypass mode (see [What you need](#what-you-need)). The orchestrator (the one agent that runs the roadmap, and never writes code itself) dispatches the slices in waves (batches built one after the other), in dependency order, and merges the finished ones as their checks turn green, or together at the end of the wave when they touched the same files. It stops when everything is merged. Check the board when you like; the run tells you the moment a gate of yours is ready.
3. **`/roadmap:done`** asks you once, after your review and manual tasks, releases the work to main if you built on a separate trunk, and closes the roadmap.

Want one more pass first? **`/roadmap:tune`** adds a round of fixes on the same board.

Lost, or back after a crash, a closed terminal or tokens that ran out? Type `/roadmap:next`: it says where things stand and what to type.

## What's built in

**Plans first, through superpowers.** The [superpowers](https://github.com/obra/superpowers) plugin, by Jesse Vincent, already settles specs and plans well for one feature, so roadmap builds on it and carries that discipline across the whole project: intake uses its brainstorming to settle each slice with you, and a planner agent per slice writes the spec and the step-by-step plan with it before any code exists.

**A second opinion from Codex.** A wrong plan costs a whole build, so the cheapest place to catch it is before the build. With OpenAI's [Codex plugin](https://github.com/openai/codex-plugin-cc) installed, Codex reviews the plan of every large slice and every slice under a contract, and the planner folds in what holds up; Codex reviews plans, not the finished code.

**Contracts for the big slices.** Long builds drift from what was asked. The contract skill writes a checklist of testable assertions before the first line of code, then builds until a separate evaluator, starting from a clean context, finds every one passing; roadmap turns it on for large slices, and `/contract` runs it on any long build of yours.

**A team with a chain of command.** The orchestrator manages: it never writes or reviews code. Each slice gets a lead (the agent in charge of building it), which builds it, alone or with helpers, and has the finished branch reviewed by a separate agent.

**Worktrees, and a safe road to a live site.** Parallel agents in one folder trip over each other, so every slice builds in its own worktree (a separate checkout of your repository), created for you and removed when the round is merged. When main deploys your site, intake recommends a separate trunk (the branch the round is built on) such as `dev`: slices merge there, and nothing reaches main until `/roadmap:done` asks you.

**Git, handled from branch to release.** Every slice gets its own branch, pull request and checks, and the orchestrator merges it into the trunk once its checks are green and its dependencies are in. Without pull-request checks, a slice merges on its lead's own tests. Slices that touched the same files at the same time are merged together on an integration branch, where an integrator agent settles the conflicts and any new failure. No branch is ever force-pushed or deleted.

**Checks before it acts.** `/roadmap:install` checks your machine and says how to fix what is missing. Before a run builds anything, a preflight checks the repository and the trunk's test baseline is recorded, so a test that was already failing is never blamed on a slice. On a project's first run, one slice lead runs alone to prove the setup before the others start, and on a separate trunk the release to main waits for your one yes.

**A watchdog on every slice lead.** An agent can crash or lose its connection without saying so. Every lead leaves a heartbeat; a quiet one that answers or still works gets limited extra time; one that stays quiet is relaunched on the same branch, its work kept, twice at most before the run stops that slice and asks you. A lead that hits a usage limit is paused and started again later.

**A wiki inside your repository.** An agent starts each session with no memory of the last one, so setup offers a small LLM wiki under `docs/wiki/`: planners read it, every slice leaves notes on what it found and decided, and a librarian agent files them into pages after each wave, so the next round starts from what the last one learned.

**Tokens spent where they count.** Judgement work (cutting the list, planning, checking plans, resolving conflicts, grading contracts) runs on the top model tier, and building and code review one tier below; you pick both tiers at install. When a fresh session would serve you better, roadmap says so and hands you the exact lines to paste into it. Agents whose work another agent checks are told not to call an advisor tool, and the environment variable `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` turns the advisor off for every session on a machine.

**A board that stays out of your way.** You should never have to ask how it is going. A local, read-only page shows every slice as a card in one of five columns, from Planning to Merged, with its lead's heartbeat, its progress, its dependencies, and a gate of yours outlined in orange the moment it is ready. Above the columns it lists every agent running now (leads and their helpers, planners, the integrator, the librarian) with its last sign of life, and shows a merge of the wave step by step. **Save a copy** keeps it after the close.

## What you need

- Claude Code 2.1.332 or newer, git, the GitHub CLI (`gh`, logged in) and Python 3.9 or newer. `/roadmap:install` checks each one and tells you how to fix what is missing.
- The superpowers plugin. `/roadmap:install` installs it for you when you say yes.
- Codex, if you like. It is optional and needs your own OpenAI setup; roadmap uses it to review plans.
- Roadmap works with GitHub repositories only: your project needs a GitHub remote.
- Several people on one repository: each needs this version of the plugin or a newer one. An older one refuses to start beside another roadmap.
- On Windows: Git for Windows, which brings Git Bash.
- `/roadmap:run` must be typed in a session started with `claude --permission-mode bypassPermissions`, because a run starts many agents that cannot stop to ask you before each command. In that mode agents run commands on your machine without asking; use it only in a repository you trust. When you build on a separate trunk such as `dev`, roadmap asks you every time before it releases that trunk to main; when you build on main itself, each slice merges into main as it finishes.

## Long runs and the context window

A run can last hours, so the orchestrator keeps its context small: the run skill is a short core, the rest is read only when its moment comes, and where the run stands lives in the roadmap's state file, so a compaction (Claude Code summarising the session to free room) loses nothing. The run's preflight also offers a compaction window: on your yes it writes `autoCompactWindow` for the session's model into `.claude/settings.local.json` in the folder the run works from, kept out of git, and sessions started there on that model compact near 217k at the default of 250000. A window you set yourself is left alone. To change the value or switch the offer off, run `/roadmap:install` again and name the compaction window: the option `compact_window` takes a whole number of at least 100000, or `off`.

The window is per model. An agent the orchestrator starts on another model keeps its own window; one on the session's model shares the orchestrator's window: the planners by default, and the leads when both tiers are the same or the builder tier is `inherit`. A lead started in its own worktree session is not touched.

If Claude Code stops with "Autocompact is thrashing", the context filled up again right after each compaction: raise the window, or start the session with fewer tools and skills loaded, then type `/roadmap:run` again; nothing is lost. Most of a session's starting context is your own setup (tools, instruction files, skills), which roadmap does not touch.

## Commands

| Group | Command | What it does |
|---|---|---|
| Start | `/roadmap:install` | Checks your machine and sets roadmap up. Safe to run again. |
| | `/roadmap:intake` | The scoping chat that cuts your work into slices. Start here. |
| | `/roadmap:setup` | Prepares the repository and plans the first wave; intake runs it when you say go. |
| Build | `/roadmap:run` | Builds, merges and integrates every slice, and stops when all are merged. |
| | `/roadmap:status` | Shows where every slice stands, and ticks off your gates. |
| | `/roadmap:plan` | Sits you in on one slice's planning, from a second terminal. Optional. |
| | `/roadmap:go` | Takes the recommended answers until this section ends. Never starts a run. |
| | `/roadmap:ask` | Switches go off, so every question is asked again. |
| | `/roadmap:models` | Shows or changes the model tiers for this roadmap only. |
| | `/roadmap:bro` | Says the last message again in plain words. Starts and writes nothing. |
| Finish | `/roadmap:tune` | Adds a round of fixes to the same roadmap. |
| | `/roadmap:done` | Asks you once, releases the work to main, and closes the roadmap. |
| Lost | `/roadmap:next` | Says where things stand and what to type next. Answer "go" and it carries on. |
| | `/roadmap:takeover` | Moves a roadmap to this machine. |
| Also installed | `/roadgit` | Takes the next git step: commit, push, pull request, and merge when you say so. |
| | `/roadwiki:*` | Keeps the wiki inside your repository: `init`, `compile`, `check`. |
| | `/contract` | For one long build: writes the checks first, then builds until they all pass. |

## Contributing

Roadmap is young, and it will get better with other people's experience of running agents on real projects. Bug reports, ideas and pull requests are all welcome.

- Open an issue to report a problem or propose an idea. Say what you ran and what happened.
- To send a change, fork the repository and open a pull request. A change needs a test that fails without it. To run the tests, on Python 3.9 or newer: `python3 -m pip install -r requirements-dev.txt`, then `python3 -m pytest plugins -q` (on Windows, type `python` for `python3`). The full run takes about an hour; `-n auto` runs it in parallel.
- This repository receives release commits only. An accepted pull request is ported into the development repository and arrives here with the next release, so it is closed rather than merged.
- Report a security problem privately, as [SECURITY.md](.github/SECURITY.md) says.

## Licence

MIT. See [LICENSE](LICENSE).
