---
name: bro
description: Says the last message again for a reader who has not followed the work. In plain words it gives what happened, what it means for the reader, and what the reader has to do or type next, with commands, paths and numbers kept exact and every slice or gate named by its title. It runs no state command, starts nothing and writes nothing. Triggers on /roadmap:bro. User-invoked only.
disable-model-invocation: true
---

# /roadmap:bro — say the last message again, in plain words

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Bro is for a reader who was away or lost the thread. It works from your last message and nothing else. A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed for the user to type only when it needs the user's hands (a login, a secret, a browser). Bro has no command of its own to run.

## 1. Say it again

Take your last message in this session. If there is none, say `Nothing to say again yet.` and stop. Say it again in three parts, in this order:

1. **What happened.** The result first, in short plain sentences.
2. **What it means for you.** What changed for the reader, and what did not.
3. **What you do next.** The steps the reader has to do or type, as a numbered list, one action per step. When nothing is needed, say `Nothing is needed from you.`

Keep these exact: every command, every path and every number, as the last message gave them. Name a slice or a gate by its title. Add its id in parentheses only where the user types it. Use the words of `references/wording.md`. Say what the last message said and no more: add no new fact, and guess nothing the last message did not state. The result is shorter than the message it restates.

The turn ends here. Do not read a file, check a state, or carry on the work. If the reader wants more, they ask.

## Never

- Run a command, read the state of the roadmap, or start an agent.
- Save a file, change the repository or keep anything.
- Type a command for the user, or carry on the work the last message described.
- Print a secret value. Invoke `/roadgit`.

## Re-entry

Safe to type again at any time. It restates whatever your last message was.
