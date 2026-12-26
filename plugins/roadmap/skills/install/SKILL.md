---
name: install
description: Sets roadmap up on this machine, in four steps. Checks the prerequisites (Python, git, the GitHub CLI and its login, the Claude Code version, Git Bash on Windows, the four roadmap plugins at one version, the board), offers the superpowers plugin (required) and Codex (optional, recommended), asks the five settings one question at a time (worktree folder, the two model tiers, lean agents, an external memory command), warns about a synced folder and explains the permission mode a run needs, then prints the settings and ends with /roadmap:intake. Safe to run again. Triggers on /roadmap:install. User-invoked only.
disable-model-invocation: true
---

# /roadmap:install — set up roadmap on this machine

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

The install runs in four steps, in this order: checks, plugins, settings, close. Every state
command runs through the Bash tool and prints JSON; read it, never show it. The user sees
plain sentences only: no JSON key, no subcommand name. A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed for the user to type only when it needs the user's hands (a login, a secret, a browser).

## 1. Checks

Say `First the checks. The board opens in your browser for a few seconds.` Then:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" doctor
```

When neither `python3` nor `python` exists, the command cannot start: say
`Python is not installed. Fix: install Python 3.9 or newer from https://www.python.org/downloads/, then type /roadmap:install again.`
and stop.

Report in this order. A check that passed gets no line of its own; when every check passed,
say `All checks pass.` Each failure is one line, with the payload's fix after `Fix:`:

- Python too old: `Python <version> is too old; roadmap needs 3.9 or newer. Fix: <fix>.`
- git missing: `git is not installed. Fix: <fix>.`
- GitHub CLI missing: `The GitHub CLI (gh) is not installed. Fix: <fix>.`
- GitHub CLI not logged in: `The GitHub CLI is not logged in. Fix: run gh auth login in a terminal and follow it.`
- Claude Code too old: `Claude Code <version> is older than <need>, the oldest roadmap works with. Fix: <fix>.`
- Git Bash missing (Windows): `Git Bash is missing; every command roadmap runs needs it. Fix: <fix>.`
- The plugin list could not be read: `Claude Code could not list its plugins: <error>.`
- roadgit, roadwiki or contract not installed or disabled: `The <name> plugin is missing or
  disabled. Fix: <fix>.` When the fix is a `claude plugin` command, propose it with `yes`; when
  it names a page on claude.ai, only the user can do it: print the line and go on.
- The four roadmap plugins at different versions: `The roadmap plugins are at different
  versions (<name> is behind). Fix: <fix>.` Propose the update commands with `yes`.
- The board did not start, or started and did not answer: `The board did not work: <what
  failed, in plain words>. Fix: type /roadmap:install again; if it fails the same way, report
  the board's address (<url>, or "none" when it did not start) and this error.` Say what
  failed in your own words (the board did not start, or it started and did not answer), never
  the raw script message alone.
- The board answered but no browser opened: `The board works but no browser could be opened;
  open the board's address yourself when a roadmap prints it (this check used <url>).`
- A setting with a problem: its line as given. Step 3 asks that setting again.

Python, Claude Code or Git Bash failing: everything after this needs them. Say
`Fix these, then type /roadmap:install again.` and stop. Any other failure: keep going; the
close repeats what is still open.

When more than one failure has a fix that is a command to propose with `yes`, ask them one per
message, each with a `Recommended:` line and its reason (for example `Recommended: yes, because
roadmap needs that plugin.`), wait for each answer before the next, and finish them all before
step 2.

## 2. Plugins

Read the doctor's plugin facts for superpowers and Codex.

**superpowers** (required). A copy from any marketplace counts. Enabled: say `superpowers is
installed.` Installed but disabled: propose the payload's fix, `claude plugin enable <id>` with
the id it is installed under, with `yes`. Not installed:
ask, in its own message, and wait:

```
Roadmap needs the superpowers plugin: its brainstorming and plan-writing skills are what /roadmap:intake and the planners use. It does not come with roadmap on purpose, because it changes how Claude works in every session, so it waits for your go. Install it now?
Recommended: yes, because roadmap cannot plan a slice without it.
```

Only a yes in the user's own message installs it:

```
claude plugin install superpowers@claude-plugins-official
```

Report in one line whether it worked. A no: say `Roadmap cannot plan without superpowers;
type /roadmap:install again when you want it.` and continue.

**Codex** (optional). The doctor gives two Codex facts: the plugin (`plugins.codex`), and the
`codex` program (`codex_cli.installed`: on PATH or not; `codex_cli.logged_in`: logged in or
not). Plugin enabled: say `Codex is installed.` Otherwise ask, in
its own message, and wait:

```
Add Codex? It gives the plan of every large slice and every slice under a contract a second review, by OpenAI's Codex, before the slice is built. Roadmap runs the same without it.
With Codex on, what it reviews goes to OpenAI through your own Codex setup: each reviewed slice's spec and plan, a contract's text when a slice runs under one, and any file of the repository Codex reads to check them.
Recommended: yes, because a second reviewer catches a wrong plan before it costs a build.
```

On a yes, always run the two commands one after the other, whatever the program's facts say:

```
claude plugin marketplace add openai/codex-plugin-cc
claude plugin install codex@openai-codex
```

Either one failing: say `Codex was not added: <the last line it printed>. Roadmap runs without
it.` and continue. A no: continue.

When the plugin is enabled or was just added, say what else Codex needs, if anything. The
program is not on PATH:

```
Codex also needs the codex program, which roadmap does not install. Fix: install it from https://github.com/openai/codex, then run codex login in a terminal, with a ChatGPT plan or an OpenAI API key.
```

The program is there but not logged in (`codex_cli.logged_in` is false; when it is null, the
check could not finish, so print no login line):

```
Codex is not logged in. Fix: run codex login in a terminal, with a ChatGPT plan or an OpenAI API key.
```

After either line, also say: `Until then roadmap runs the same: the planner of each large slice
and each slice under a contract reports the Codex review as failed and carries on.`
Codex never blocks the install.

## 3. Settings

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" settings show
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" models show --machine
```

Any value whose source is `stored` means the install ran before: see Re-entry. Otherwise ask
the five questions below, one per message, each answer before the next question. Write each
answer as soon as it is given, in single quotes (a value can hold spaces):

```
MSYS_NO_PATHCONV=1 python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" settings set '<key>=<value>'
```

An `{"error": ...}` names what is wrong with the answer: say it in one line and ask the same
question again. An answer of "keep" or "the recommended one" writes the recommended value.

1. Worktree folder (`worktree_root`):

   ```
   Where should roadmap put the git worktrees it builds slices in? Each repository gets a folder there, and each slice its own folder inside that (<repo>/<slice>). Keep it apart from the folder that holds your repositories. Give an absolute path or one that starts with ~.
   Recommended: ~/worktrees, because it sits outside every repository and outside synced folders.
   ```

2. Model tier for judgement work (`top_tier`). Fill in the names from `models show`
   (`tier_names`); a tier whose name is empty runs on this session's model, so write
   `this session's model` in its place:

   ```
   Roadmap starts agents on model tiers, not model names, so the setting stays right when new models come out. The agents that judge are the planners, the plan checks, the integrator and the evaluators. Judge on top (<top name>)?
   Recommended: yes, because a wrong plan costs more than the stronger model does.
   ```

   A yes writes `top_tier=top`. A no: ask, in its own message:

   ```
   Which tier for the agents that judge? second is today <second name>, third is <third name>, inherit runs them on this session's model.
   Recommended: second, because it is the strongest tier after top.
   ```

3. Model tier for building (`builder_tier`):

   ```
   The agents that build are the slice leads, the implementers, the librarian and the code reviewer. Build on second (<second name>)?
   Recommended: yes, because it builds well from a good plan and leaves the top tier for judgement.
   ```

   A yes writes `builder_tier=second`. A no: ask, in its own message:

   ```
   Which tier for the agents that build? third is today <third name>, inherit runs them on this session's model.
   Recommended: third, because it costs less and still builds well from a good plan.
   ```

   After the second tier is written, say:

   ```
   Both tiers apply only to the agents roadmap starts; this session keeps the model you chose. Change them any time with /roadmap:install.
   ```

4. Lean agents (`lean_agents`):

   ```
   Roadmap can start its implementers with a short tool list unless their task needs more, and give slice leads and planners a one-hour prompt cache. The short list makes an implementer's first request smaller, and the longer cache makes a lead's or planner's re-reads after a wait cheaper. Off starts every agent as before. Turn lean agents on?
   Recommended: yes, because a task that needs a tool outside the short list still starts with every tool.
   ```

   A yes writes `lean_agents=on`, a no `lean_agents=off`.

5. External memory (`memory_command`). First find the skills on this machine that could be
   one:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" memory skills
   ```

   Then ask. Add the `Skills here that look like one:` line only when `candidates` is not
   empty, with the candidates comma-separated:

   ```
   Roadmap already generates its own LLM wiki inside each repo. It is always on for the agents and needs nothing from you. Do you also keep a memory system outside the repo, such as your own notes or an Obsidian vault? If so, type the command you would normally run, for example a skill such as `/notes:save` or a shell command, and roadmap's agents will run it for you after each wave and at the close. A shell command runs in the same shell roadmap uses (Git Bash on Windows).
   Skills here that look like one: <candidates>.
   Recommended: none, if you keep no such system, because the repo wiki already holds what a run learns.
   ```

   This answer is written only after the checks below, not as soon as it is given. "None"
   writes `memory_command=` (empty); say nothing about it and go on to the two statements.

   A command that starts with `/` and is listed in `user_only`: the run invokes a slash
   command through the Skill tool, and Claude Code refuses that for a user-only skill. Warn,
   in its own message, and wait:

   ```
   <command> is a user-only command: its skill says disable-model-invocation: true, so Claude Code starts it only when you type it. Roadmap's agents could not run it, and every checkpoint would report it as failed. If it is your own skill, deleting that line from its SKILL.md lets the agents run it. Give another command, or keep this one?
   Recommended: another command, a shell command or a skill without that line, because this one would fail after every wave.
   ```

   Another command: check it the same way. "Keep": write it and skip the run-once question
   below, which would fail the same way. Any other command: write it, then ask in its own
   message:

   ```
   Run <command> once now, so a broken command shows today and not in the middle of a run?
   Recommended: yes, because a failing memory command is only reported during a run, never fixed there.
   ```

   On a yes: a command that starts with `/` is a slash command; invoke it once yourself. Any
   other command is a shell command; run it through the state tool, which stops it after a
   minute:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" memory run --timeout 60
   ```

   Then say plainly whether it worked: `<command> worked.`, or `<command> did not work:
   <reason>. Roadmap reports it and carries on during a run; change it with /roadmap:install.`

Then two statements, not questions. When the doctor named a synced folder:

```
This folder is inside <synced folder>, which copies every file to your other machines while roadmap works. Pause <synced folder> syncing while a worktree is being created, or keep your repositories and the worktree folder outside it.
```

Always:

```
A run starts many agents that cannot stop to ask you before each command. So `/roadmap:run` must be typed in a session started with `claude --permission-mode bypassPermissions`. In that mode agents run commands in this repository without asking; use it only in a repository you trust. When you build on a separate trunk such as dev, roadmap asks you every time before it releases that trunk to main; when you build on main itself, each slice merges into main as it finishes.
```

## 4. Close

Run `settings show` once more. Print the block below exactly as written, once, with the five
values filled in. Nothing comes before it: no summary of the answers, no line of your own about
the memory command or the wiki. Each value is printed as `settings show` gives it: a worktree
folder of `~/worktrees` stays `~/worktrees`, never the expanded path.

```
Roadmap is set up.
  Worktree folder:  <worktree_root>
  Judgement agents: <top_tier> (<its name today>)
  Building agents:  <builder_tier> (<its name today>)
  Lean agents:      <lean_agents>
  Memory command:   <memory_command, or "none">
```

Under it, one line per check from step 1 that is still open, with its fix. When anything was
written or a plugin was installed: `Restart Claude Code so every part of roadmap sees this:
close this session and start claude again in this folder.` Last line, always:

```
Type /roadmap:intake in the repository you want to build in.
```

## Never

- Install superpowers or Codex without a yes in the user's own message.
- Block on Codex, or on a memory command that fails.
- Ask two questions in one message.
- Set an environment variable or edit a settings file by hand: every setting goes through
  `settings set`.
- Invoke `/roadgit`, or start `/roadmap:intake` for the user.

## Re-entry

Safe to run again; shows current values and asks only what you want to change. When
`settings show` reports a value from `stored`, print the five current values under the line
`Current settings:` (never `Roadmap is set up.`, which only the close prints), then ask `Change any of these? Name the ones to change, or say none. Recommended: none,
because they are set already.` and ask only the questions for the ones named. The checks and
the plugin offers run every time.

One more value is listed there and never asked at a first install: `Compaction window:
<compact_window>`. When it is named, ask for the new value and write it with
`settings set 'compact_window=<a whole number of at least 100000, or off>'`.
