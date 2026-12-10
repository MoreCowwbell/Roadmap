---
name: init
description: Install a repo-local mini-wiki at <repo>/docs/wiki/ from the plugin's bundled templates/wiki/, write the marked pointer block into the repo's CLAUDE.md, and commit both on a feature branch. Trigger ONLY on /roadwiki:init [<repo>]. Refuses when docs/wiki/ exists and is not empty; installs via a temp sibling and a rename; branches off the trunk when on the trunk or the default branch; never pushes, never opens a PR, never installs hooks.
argument-hint: "[<repo>]"
disable-model-invocation: true
---

# roadwiki:init

Install the wiki template, point the repo's `CLAUDE.md` at it, and commit the two. The
user's only follow-up is `/roadgit` to open the PR.

If `python3` is not found (usual on Windows), run the same command with `python`.

Every git command below runs as `git -C "<repo>" …`, never in the current directory: the argument
may name another repo than the one the session sits in.

## Run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki_init.py" <repo> --trailer "<the session's attribution trailer>"`
(`<repo>` = the argument, else the current directory). It performs steps 1–8 below and prints
JSON. Exit 1 prints `{"error": …}`: report it and stop. `--branch <name>` commits on that branch
instead of the step-4 choice; `/roadmap:setup` passes `--branch <trunk>`.

## Steps (what the script does)
1. **Target.** `<repo>` = `git -C "<arg>" rev-parse --show-toplevel` when an argument is given,
   else `git rev-parse --show-toplevel` of the current directory. Not a git repo → say so and
   stop. Repo name = the basename of the resolved parent of `git rev-parse --git-common-dir`,
   which is what lint's `expected_repo` checks: in a linked worktree `~/worktrees/<repo>/<slice>`
   it still names the main checkout `<repo>`, where the toplevel basename would not.
   - Default branch = the branch `git symbolic-ref --short refs/remotes/origin/HEAD` names (strip
     `origin/`), else `main`.
   - Trunk = `git config roadmap.trunk`, else the default branch.
2. **Refuse over anything.** If `<repo>/docs/wiki/` exists and is not empty, stop and list what
   is there: "docs/wiki/ already exists (N files, e.g. …); nothing changed. Move it aside or
   delete it yourself if you want a fresh install." An existing wiki, a half install and an
   unrelated folder are all refused the same way; init never merges into a tree. An EMPTY
   `docs/wiki/` is allowed and replaced in step 6.
3. **Template source**: the plugin's bundled copy `"${CLAUDE_PLUGIN_ROOT}/templates/wiki"`, the
   only source. Announce it.
4. **Branch.** Current branch = `git symbolic-ref --short -q HEAD`.
   - Empty (detached HEAD) → stop: "detached HEAD; check out a branch first. Nothing changed."
   - The trunk or the default branch → start point = `<trunk>` if that local branch exists, else
     `origin/<trunk>`. Run `git switch --no-track -c feature/repo-wiki <start>`, and remember the
     original branch and the start commit (`git rev-parse <start>`). The switch fails (the branch
     already exists, no such start point, local changes block it) → report git's message and
     stop; nothing changed.
   - Any other branch → stay on it; the scaffold is committed there.

   After a switch, **repeat step 2** (the trunk may already hold `docs/wiki/`).

   **Rollback:** from here until the commit, any refusal or failure in steps 4–6 undoes the
   branch when init created it. That means `git switch <original>`, then `git branch -D
   feature/repo-wiki`, but only while `git rev-parse feature/repo-wiki` still equals the start
   commit (it holds nothing of anyone's). Report "nothing changed".

   Then decide whether `CLAUDE.md` may be committed. It is **held** when either holds:
   - `git status --porcelain -- CLAUDE.md` is non-empty (modified, staged or untracked: work
     init must not commit);
   - `git check-ignore -q CLAUDE.md` succeeds (git refuses to add it).
5. **Copy into a temp sibling.** Run steps 5–6 as ONE Python process; `<pid>` is that
   process's `os.getpid()`. `os.makedirs("<repo>/docs", exist_ok=True)` first. The temp sibling
   is `<repo>/docs/.wiki-install-<pid>/`; if that path already exists, refuse and stop — never
   delete a folder you did not create. Copy the whole tree there, rename `CLAUDE-wiki.md` →
   `CLAUDE.md`, replace every `{{repo}}` in every `.md` with the repo name. Keep the `.gitkeep`
   files.
6. **Verify there:** `python3 <repo>/docs/.wiki-install-<pid>/lint.py` → `0 error(s)` (the
   script sets `ROADWIKI_SCRIPTS` to its own `scripts/` unless it is already set, so the
   template's `lint.py` finds this plugin's `wiki_lint.py`). Anything
   else → delete the temp folder, report, stop; do not patch the template in place.
   Then **rename** the temp folder to `<repo>/docs/wiki/`:
   - if `docs/wiki/` exists and is empty, `os.rmdir` it immediately before the rename (rmdir
     refuses a non-empty folder, so it cannot destroy anything);
   - if it exists and is not empty (it appeared meanwhile), delete the temp folder and refuse
     as in step 2;
   - rename with Python `os.rename(temp, wiki)`, never `mv`: `mv` into an existing folder nests
     the temp folder inside it instead of failing.
   A failed install leaves nothing behind (the rollback in step 4 covers the branch).
7. **Pointer.** Write this block, exactly, into `<repo>/CLAUDE.md` with one Python process
   (UTF-8). Count the markers first:
   - The file is missing → create it with the block alone.
   - No marker at all → ensure the text ends with a newline, add one blank line, append the
     block.
   - Exactly one `<!-- roadwiki -->` and one `<!-- /roadwiki -->`, opening first → replace
     everything from the opening marker through the closing one with the block.
   - Anything else (a lone marker, two blocks, the closing marker first) → leave `CLAUDE.md`
     untouched, mark it held, and report the marker problem with the block to paste by hand.

   Never touch text outside the markers.

   ```
   <!-- roadwiki -->
   Repo wiki at `docs/wiki/`; its `CLAUDE.md` governs it. When the repo keeps a changelog,
   each of its entries gets a matching raw note at the same moment, created only with
   `python3 docs/wiki/newnote.py --author <branch-or-slice> --slug <slug>`; opening the PR is the
   second checkpoint. Worktree and feature-branch sessions write raw notes only;
   `/roadwiki:compile` runs from the trunk checkout.
   If `python3` is not found (usual on Windows), run the same command with `python`.
   <!-- /roadwiki -->
   ```

   This line has to live in the root `CLAUDE.md`: it is the file Claude Code loads on its own
   (other notes files at the repo root are never auto-loaded, and `docs/wiki/CLAUDE.md` loads only when a session
   reads files under `docs/wiki/`).
8. **Commit** only init's own paths, so anything the user had staged stays staged and out:
   `git add -- docs/wiki CLAUDE.md`, then
   `git commit -m "Add repo wiki scaffold" -m "<the session's attribution trailer>" -- docs/wiki CLAUDE.md`.
   - `CLAUDE.md` held (step 4 or 7) → drop it from both commands, commit `docs/wiki` only, and
     say why: dirty, gitignored, or marker problem.
   - The commit fails (e.g. the project's own hook) → run `git reset -q -- docs/wiki CLAUDE.md`
     so init's paths are unstaged again, report the output, and stop; never `--no-verify`.
9. **Report** from the JSON: template source (`template_source`), path installed, file count
   (the length of `installed_paths`), `branch`, commit SHA (`commit`), whether the `CLAUDE.md`
   block was committed (`claude_md`: `committed`, or held with its reason), and for a marker
   problem the `pointer_block` to paste by hand; then exactly one follow-up: "Type `/roadgit` to open the PR."

## Guardrails
Writes only `docs/wiki/` (and its temp sibling during install) and the marked block in
`CLAUDE.md`. May create `feature/repo-wiki` and make one commit of those paths. Deletes that
branch only in the step 4 rollback, while it still points at its start commit. Never pushes,
never opens a PR, never installs or suggests a git hook (`/roadgit` lints the wiki when it opens
a PR). Reads nothing outside the repo beyond the plugin's template. The project's `.gitignore`
needs nothing: the compile lock lives under `.git/`.
