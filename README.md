# Roadmap

**Hand Claude Code a long list of work. Get it back planned, built, reviewed and merged, and released when you say so.**

You have a list: a checkout flow, an admin page, a bug in the importer, three small fixes. Each item is an afternoon with Claude Code: plan it, build it, review it, open the pull request, wait for the checks, merge it, clean up, then remember where you left the other five. None of it is hard. The juggling is what eats the week.

Roadmap does the juggling, so you can one-shot the whole list, related or not. You talk the work through once, from a list you already have or in a live conversation. Then one orchestrator takes over: it cuts the work into slices (pieces that can be built on their own), has every slice planned and its plan checked, and sends a swarm of agents to build them side by side: each slice gets a lead (the agent in charge of building it) and its own worktree (a separate checkout of your repository, so nothing collides). It merges each finished slice, keeps a live board of where everything stands, and stops just for the things only you can do. When everything is in, it asks you one question and releases the work.

![The roadmap board: ten slices of a web shop spread across five columns, Planning, Planned, Building, PR open and Merged; above them every agent running now with its last sign of life, and the wave's integration step by step; one slice paused on a usage limit and one gate waiting on you](.github/assets/board.png)

## Install

1. `claude plugin marketplace add MoreCowwbell/Roadmap`
2. `claude plugin install roadmap@cowwbell` (brings `roadgit`, `roadwiki`, `contract`)
3. `/roadmap:install`

Type the first two lines in your terminal. Then start Claude Code in your project and type the third: it checks your machine, asks a few questions with a recommended answer for each, and tells you what to type next.

The second line may say that some options are not set yet. `/roadmap:install` sets them, so there is nothing to do there.

## How to use it

The one command to remember is `/roadmap:intake`. Every step ends by naming what to type next, so you never need to come back here.

1. **`/roadmap:intake`** is a chat, one question at a time. Bring your to-do list or just talk. Roadmap agrees the scope with you, asks which branch to build on, and cuts the work into slices, each with a one-line description, the slices it depends on, and any gate (a step only you can take, such as adding a live payment key). Say `go` and it plans every slice.
2. **`/roadmap:run`** builds, in a session started in bypass mode (see [What you need](#what-you-need)). The orchestrator dispatches the slices in waves (batches built one after the other), in dependency order, merges the finished ones as their checks turn green, and stops when everything is merged. Watch it on the board; it tells you the moment a gate of yours is ready.
3. **`/roadmap:done`** asks you once, after your review and manual tasks, releases the work to main and closes the roadmap. Want one more pass first? `/roadmap:tune` adds a round of fixes on the same board.

Lost, or back after a crash, a closed terminal or tokens that ran out? Type `/roadmap:next`: it says where things stand and what to type.

## What's built in

**A live board.** You should never have to ask how it is going. A local, read-only page shows every slice as a card in one of five columns, from Planning to Merged, with its lead's heartbeat, its progress, its dependencies, and a gate of yours outlined in orange the moment it is ready. Above the columns, every agent running now (leads and their helpers, planners, the integrator, the librarian) with its last sign of life, and a merge of the wave step by step. **Save a copy** keeps it after the close.

**Plans first, through superpowers.** A build is only as good as its plan, and the superpowers plugin already settles specs and plans well, so roadmap builds on it rather than reinventing it. Intake uses its brainstorming to settle each slice with you, and a planner agent per slice writes the spec and the step-by-step plan with it before any code exists.

**A second opinion from Codex.** A wrong plan costs a whole build, so the cheapest place to catch it is before the build. With Codex installed, it reviews the plan of every large slice and every slice under a contract, and the planner folds in what holds up; Codex reviews plans, not the finished code.

**Contracts for the big slices.** Long builds drift from what was asked. The contract skill writes a checklist of testable assertions before the first line of code, then builds until a separate evaluator, starting from a clean context, finds every one passing; roadmap turns it on for large slices, and `/contract` runs it on any long build of yours.

**A wiki inside your repository.** Agents forget between sessions; your repository does not. Setup offers a small LLM wiki under `docs/wiki/`: planners read it, every slice leaves notes on what it found and decided, and a librarian agent files them into pages after each wave, so the next round starts from what the last one learned.

**Git, handled from branch to release.** Every slice gets its own branch, pull request and checks, and the orchestrator merges it into the trunk (the branch the round is built on) once its checks are green and its dependencies are in. Without pull-request checks, a slice merges on its lead's own tests. Slices that touched the same files at the same time are merged together by an integrator agent, and no branch is ever force-pushed or deleted.

**Worktrees, and a safe road to a live site.** Parallel agents in one folder trip over each other, so every slice builds in its own worktree, created for you and removed when the round is merged. When main deploys your site, intake recommends a separate trunk such as `dev`: slices merge there, and nothing reaches main until `/roadmap:done` asks you.

**A watchdog on every slice lead.** Agents stall: a crash, a lost connection, silence. Every lead leaves a heartbeat; a quiet one that answers or still works gets limited extra time; one that stays quiet is relaunched on the same branch, its work kept.

**Tokens spent where they count.** Judgement work (cutting the list, planning, checking plans, resolving conflicts, grading contracts) runs on the top model tier, and building and code review one tier below; you pick both tiers at install. When a fresh session would serve you better, roadmap says so and hands you the exact lines to paste into it. Agents whose work another agent checks are told not to call an advisor tool, and the environment variable `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` turns the advisor off for every session on a machine.

**Checks before it acts.** `/roadmap:install` checks your machine and says how to fix what is missing. Before a run builds anything, a preflight checks the repository and the trunk's test baseline is recorded, so a test that was already failing is never blamed on a slice. On a project's first run, one slice lead runs alone to prove the setup before the others start, and on a separate trunk the release to main waits for your one yes.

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
| | `/roadmap:setup` | Prepares the repository and plans every slice; intake runs it when you say go. |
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

## Licence

MIT. See [LICENSE](LICENSE).
