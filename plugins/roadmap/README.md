# roadmap

Roadmap takes a large to-do list through one planning chat, then runs a team of Claude Code agents that builds, reviews, merges and tests it, in parallel git worktrees wherever the pieces allow it.

1. `/roadmap:intake` agrees the scope with you, one question at a time, and cuts the work into slices.
2. `/roadmap:run` builds every slice on its own branch, has each one reviewed by an agent that did not write it, and merges them in dependency order.
3. `/roadmap:done` closes the roadmap. If you built on a separate branch, it asks before it releases that branch to main.

`/roadmap:next` says where things stand and what to type, at any point. The [full guide](https://github.com/MoreCowwbell/Roadmap#readme) covers every command, the board and long runs.

## Install

```
claude plugin marketplace add MoreCowwbell/Roadmap
claude plugin install roadmap@cowwbell
```

Then start Claude Code in your project and type `/roadmap:install`, which checks your machine and asks for the settings. The plugin needs `roadgit`, `roadwiki` and `contract`, which come with it, and the superpowers plugin, which `/roadmap:install` offers to install. It also needs Claude Code 2.1.332 or newer, git, the GitHub CLI logged in, Python 3.9 or newer, a project with a GitHub remote, and on Windows Git for Windows.

## What it runs, writes and sends

**Agents without permission prompts.** `/roadmap:run` refuses to start in a session that stops to ask for permission: you open one in Claude Code's bypass mode, and the agents of the run then execute commands on your machine without asking. Use it only in a repository you trust. Roadmap never changes the mode of your own session. For a slice marked `headless`, which intake may propose for a very large piece, the run starts a separate `claude -p` process in bypass mode that builds it. Only your own yes makes a slice `headless`, and the question says what it means; a plan cannot choose it, and the line you approve before the run names such slices. That process, and the one that plans the slice, start only from a session that is itself in bypass mode.

**On your machine**

- The commands and two hooks run Python scripts from this plugin, standard library only. One hook runs at every session start, in any project: it tells you and Claude about open roadmaps on this machine, and after a compaction it tells a running orchestrator how to go on. The other tells a compaction what to keep.
- A run executes your project's own install, check and verify commands, as the roadmap's state file records them.
- It copies your `.env` into each worktree, on this machine only, and makes git ignore the copy.
- It removes the worktrees it created once their work is merged. Before that, it stops build and test processes still running in them and whatever listens on the slice's port, never an editor, a shell or Claude Code.
- The board is a page on 127.0.0.1 that opens in your browser. It has no password, so another user of the same machine can read it.
- `/roadmap:install` offers to install the superpowers plugin and OpenAI's Codex plugin, and installs each only on your yes. Its own settings are saved in your Claude Code user settings.
- If you set a memory command, roadmap runs it after each wave and at the close.

**In your repository**

- The state file, specs, plans and notes go under `docs/` and `tasks/`. It also writes a "Roadmap sessions" section into `CLAUDE.md`, which later sessions follow, entries in `TODOS.md` and the changelog, and empty keys in your env template.
- It sets `roadmap.*` keys in the repository's git config. It offers to write a compaction setting into `.claude/settings.local.json`, and does so only on your yes.

**On GitHub and beyond**

- With your own git and `gh` logins, it creates branches, commits, pushes, opens pull requests and merges them. It is told never to force-push or delete a branch; the only ref it moves by force is a `prod` tag, if you use one and agree to the move. When you build on a separate branch, it asks before that branch goes to main. When you build on main, finished slices merge into main during the run.
- If the Codex plugin is installed, the spec and plan of each large slice and each slice under a contract, the contract's text, and any repository file Codex reads go to OpenAI through your own Codex setup. Say "no Codex" during intake to turn that off.
- Roadmap has no telemetry and no remote server of its own.

## Licence

MIT.
