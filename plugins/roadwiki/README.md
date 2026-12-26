# roadwiki

Roadwiki keeps a small wiki inside your repository, so that an agent starting a new session can read what earlier sessions found and decided. Sessions leave raw notes, and a compile step files them into linked pages that travel with git like any other file.

| Command | What it does |
|---|---|
| `/roadwiki:init` | Installs the wiki under `docs/wiki/`, adds a short block to the repository's `CLAUDE.md`, and commits them on a branch. |
| `/roadwiki:compile` | Files the raw notes into pages, rebuilds the index and archives each note, one commit per note. |
| `/roadwiki:check` | Answers a question from the wiki: earlier findings, decisions and lessons on a topic. |

The pages are plain Markdown, so you can read, edit and review them without the plugin. Two small Python files beside them, `lint.py` and `newnote.py`, call this plugin's scripts.

## Install

```
claude plugin marketplace add MoreCowwbell/Roadmap
claude plugin install roadwiki@cowwbell
```

It needs git and Python 3.9 or newer. It works alone, and the [roadmap](https://github.com/MoreCowwbell/Roadmap#readme) plugin installs it as a part of itself.

## What it runs and writes

The commands run local Python scripts, standard library only, which send nothing over the network. They never push, never open a pull request and install no git hooks.

- They write under `docs/wiki/` and commit what they write there.
- The marked block in `CLAUDE.md` asks later sessions to leave a raw note with each changelog entry. If `CLAUDE.md` already holds uncommitted changes of yours, the block is written but left for you to commit.
- `/roadwiki:compile` commits on the trunk named by `git config roadmap.trunk`. When none is set and you are on main, it creates a `feature/wiki-compile-<date>` branch. It keeps a lock file inside `.git/` while it works.

## Licence

MIT.
