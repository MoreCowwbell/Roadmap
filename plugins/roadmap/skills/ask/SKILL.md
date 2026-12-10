---
name: ask
description: Switches the standing go off. From this reply on, every question the roadmap commands raise is asked again, in the user's own message, as before /roadmap:go. The answers go already took stay in the Log. Safe to type when go is already off. Triggers on /roadmap:ask. User-invoked only.
disable-model-invocation: true
---

# /roadmap:ask — ask me again

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Ask undoes `/roadmap:go`: the recommended answers stop being taken, and the commands ask again.
All scripts run through the Bash tool and print JSON; read it, never show it. A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed for the user to type only when it needs the user's hands (a login, a secret, a browser).

## 1. Switch it off

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" locate
```

- `{"error": "no open roadmap in this repository"}`: go is held in chat only, if at all. Say
  `Go is off. Every question is asked again.` and stop. From here on, no rule of the standing
  go given by `/roadmap:go` applies in this session.
- `home_ok` is false: say `Home (<home>) is missing; /roadmap:next says what to do.` and stop.

Otherwise:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" go off
```

`was_on` true: say `Go is off. Every question is asked again.` `was_on` false: say
`Go was already off. Every question is asked.` Then the answers go took in this section, when
there are any:

```
cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" go show
```

Print `Decided for you:` and one line per item of `took`, starting `- `. None: print nothing
more. The turn ends here. If a roadmap command was under way in this session, its next
question is asked, and waits for the user's own answer.

## Never

- Switch go on, or type a command for the user.
- Write anything but the go line: no state key, no commit.
- Print a secret value. Invoke `/roadgit`.

## Re-entry

Safe to type again. Type `/roadmap:go` to switch it on once more.
