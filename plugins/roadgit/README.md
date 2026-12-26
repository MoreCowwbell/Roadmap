# roadgit

Roadgit takes the next git step for you. Type `/roadgit` and it reads the state of your repository, does the one step that comes next (commit and push, open the pull request, merge it once you say yes, or bring the trunk up to date), and reports the new state in one line.

| Command | What it does |
|---|---|
| `/roadgit` | Takes the single next step, and asks before it merges. |
| `/roadgit:go` | Runs the steps until all is done or something needs you. Typing it is your yes to merging the one pull request that is ready, including one from another branch. |
| `/roadgit:release` | Merges a separate trunk, such as `dev`, into main. Always asks before it merges. |
| `/roadgit:integrate` | Merges finished branches from parallel worktrees onto one integration branch, with your project's checks after each merge, then offers to remove the merged worktrees. |
| `/roadgit:vtag` | Proposes a two-part version tag, such as V1.1, and pushes it on your yes. |
| `/roadgit:prod` | Creates a `prod` tag on main or moves it, after you confirm. |

The trunk is main, unless you name another branch once per clone with `git config roadmap.trunk dev`.

## Install

```
claude plugin marketplace add MoreCowwbell/Roadmap
claude plugin install roadgit@cowwbell
```

It needs git, Python 3.9 or newer, and the GitHub CLI (`gh`), logged in, for pull requests. It works alone, and the [roadmap](https://github.com/MoreCowwbell/Roadmap#readme) plugin installs it as a part of itself.

## What it runs and sends

A local Python script reads the state of the repository: it runs `git fetch` and asks GitHub about pull requests through your own `gh` login. Claude then runs the git and `gh` commands, and commits, pushes and merges go to your repository's own remote.

- `/roadgit:integrate` and `/roadgit:release` also run your project's own checks (tests, lint, build). Before it opens a pull request, roadgit runs the repository's wiki linter, `docs/wiki/lint.py`, if there is one.
- After you confirm, `/roadgit:integrate` removes merged worktrees, and `/roadgit:prod` deletes a tag spelled `Prod` or `PROD`, on GitHub too.
- It is told never to delete a branch, squash, or force-push a branch. The only ref it moves by force is the `prod` tag, after you confirm.

## Licence

MIT.
