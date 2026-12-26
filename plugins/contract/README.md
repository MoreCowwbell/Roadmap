# contract

Long autonomous builds drift from what was asked. Contract settles what "done" means before the first line of code: Claude writes a checklist of testable assertions, most with the exact command that proves them, and then builds until a separate evaluator finds every one passing.

- **The checklist comes first.** `contract.md` holds the assertions. Once work begins, changing it needs your yes (inside a roadmap run, the orchestrator agent decides in your place).
- **The builder never grades itself.** The evaluator is an agent with a clean context. It is given the contract and the repository, not a summary from the builder.
- **The state is on disk.** Three files (`contract.md`, `progress.md` and `log.md`) are enough for a fresh session to pick up where the last one stopped.

Type `/contract` with the build you want, or after a plan you have approved. It suits work that spans hours or several sessions. For a quick edit it is more than you need.

## Install

```
claude plugin marketplace add MoreCowwbell/Roadmap
claude plugin install contract@cowwbell
```

It needs git and Python 3.9 or newer. It works alone, and the [roadmap](https://github.com/MoreCowwbell/Roadmap#readme) plugin installs it as a part of itself.

## What it runs and sends

A local Python script runs the check commands written in `contract.md`, on your machine and as they stand, so read a contract you did not write before you run it. The output stays in `.harness/eval/` in your repository, up to about 200 KB per check. The script itself sends nothing over the network, though a check command can.

Claude commits the three files and the work at each checkpoint. If a build goes wrong, it may start again on a new branch from an earlier commit, without asking.

If the Codex plugin is installed, Claude may ask it to challenge the contract, or to diagnose a bug that survives repeated fixes. The contract, the bug's details and any repository file Codex reads then go to OpenAI through your own Codex setup.

## Licence

MIT.
