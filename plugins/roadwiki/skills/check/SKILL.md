---
name: check
description: Query the repo wiki (docs/wiki/) for a briefing on a topic before or during work — prior findings, verdicts, decisions, lessons, infrastructure facts. Trigger ONLY on /roadwiki:check <topic>; never auto-activate. Read-only, except filing a repo-scoped answer as a raw note with the user's consent.
argument-hint: "<topic>"
disable-model-invocation: true
---

# roadwiki:check

Index-first cited briefing. Never auto-runs; never crawls — navigate by index and links.
One store: this repo's wiki.

If `python3` is not found (usual on Windows), run the same command with `python`.

## Stores
- **Repo wiki:** `git rev-parse --show-toplevel`/docs/wiki/index.md exists → present.
- Absent → say so and stop; never improvise a store. Do not fall through to a `cd` or `git`
  error. `/roadwiki:init` installs one.

## Steps
1. **Repo wiki.** Read `docs/wiki/index.md`; pick candidate pages from hooks/TLDRs; read
   them; follow `[[links]]` at most 2 hops; stop when marginal pages stop changing the answer.
2. Answer in the CURRENT session, in one section:
   - `## This repo` — citations `[[page]]` from docs/wiki only; verdicts (with confidence),
     decisions (with status), lessons, infrastructure facts kept apart.
   `trust: reviewed` outranks `auto`; otherwise the newer
   `verified:` is the headline and the other is cited beside it. State clearly what the wiki
   does not cover.
3. Uncompiled raw notes in `docs/wiki/raw/` (anything but README.md, excluding `archive/`) →
   one line: "N raw notes await /roadwiki:compile".
4. Filing — only if the synthesis produced something genuinely new (a cross-signal connection
   no single page states). Offer once; act on yes only:
   - repo-scoped answer → create the raw note with the plugin's script:
     `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki_compile.py" --wiki <toplevel>/docs/wiki newnote --author "check-<branch>" --slug "<slug>"`
     where `<toplevel>` is the absolute `git rev-parse --show-toplevel` and `<branch>` is
     `git rev-parse --abbrev-ref HEAD` as-is (the script sanitizes: on `feature/x` the author
     lands as `check-feature-x`). Fill it: the answer as narrative, each conclusion as a
     `result` block citing the pages it came from as `evidence`. Then delete the unused
     template blocks (decision, interface, any spare result), set every `as_of`, and replace
     the template's TLDR and `focus:` placeholder lines; `validate` rejects a note that keeps
     any of them. The next `/roadwiki:compile` files a `check-*` note as one `analyses/` page,
     not as component rows.
     Check never writes a page under `docs/wiki/` and never picks a raw filename by hand.
   On no or silence: skip silently.

## Guardrails
Never modify entity/source/concept pages from a check — the filing in step 4
is the ONLY write this skill may perform. Index stale or link broken → report it as a lint
matter; do not fix inline.
