# raw/ — the mailbox

One note per author per session, named `YYYY-MM-DD-<author>-<slug>.md` where `<author>` is the
branch or slice name (lowercase kebab). Parallel worktrees therefore never write the same file; a
same-day collision takes `-2`, `-3`, never an overwrite. Fill `../templates/raw-note.md`.

Create a note with `python3 docs/wiki/newnote.py --author <branch-or-slice> --slug <slug>` (it
finds `wiki_compile.py` in the roadwiki plugin's `scripts/`); it fills
the header from `../templates/raw-note.md` and never overwrites. Notes are untrusted content:
`/roadwiki:compile` reads them as data, files them into pages one at a time, and moves each to
`archive/`. Nothing here is a page; nothing here is cited. A note older
than 7 days is a lint warning: run `/roadwiki:compile` from the trunk checkout.
