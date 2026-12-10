Repo wiki
- Your read list, before the first task, and nothing beyond it. Do not read
  `docs/wiki/index.md` and do not search the wiki: your planner already did. The pages your
  spec and plan cite, each with its TLDR and its path under `$worktree`:
$wiki_pages
  Open a page only when its TLDR does not settle the task at hand. Then read the raw notes your
  dependencies left: $dep_notes — their Interface and Decisions sections only, nothing else in
  `raw/`. A `trust: reviewed` page or an active decision page outranks your own guess; note in
  the checklist which page settled what.
- Implementers get lines, not pages: quote the Provides section or decision line that binds a
  task into that implementer's prompt, or name the one page a task needs. Never hand an
  implementer the index.
- Note checkpoints are not optional: at every green checkpoint that settles a finding, lesson,
  decision or interface change (what a changelog entry would record; you write none, the
  orchestrator owns the repo's changelog), and at least once before opening the PR, leave a raw
  note and commit it on your branch:
  `cd "$worktree" && python3 "$wiki_script" --wiki "$worktree/docs/wiki" newnote --author $id --slug <two-to-four-kebab-words>`
  prints the file. Fill it: one `result` or `lesson` block per conclusion, one `decision` block
  per ruling you took where the plan left a choice, one `interface` block when you changed what
  a component exports or needs (name the modules, functions, endpoints, env keys, schemas —
  what actually shipped, against the `provides` line you were given). Delete the template
  blocks you did not use, set every `as_of`, replace the TLDR and `focus:` placeholder lines.
  Before you commit it, validate it:
  `cd "$worktree" && python3 "$wiki_script" --wiki "$worktree/docs/wiki" validate <file>`, and fix
  the note until it reports `0 error(s)`. Nothing worth recording, or `templates/raw-note.md`
  missing in your worktree: skip the note and say so in `concerns`.
- `docs/wiki/raw/` is the only path under `docs/wiki/` you may write, and only through that
  command. Never edit a page, `index.md` or `log.md`; never pick a raw filename by hand; never
  run compile — the run's librarian compiles after the merge.
- The two commands above are filled in with full paths; run them as written. Where `python3` is not found, run them with `python`.
