# Run: worktrees and leads

Part of `/roadmap:run`: this file holds §6 (without the cut loop of its step 2) and §7 of the run skill.
The index in the run skill names the file that holds each section.
Read this file when that index or the `next:` line of `brief` sends you to one of its sections.

Every `STATE <subcommand>` below is the state tool command named by the `STATE` line of the run skill;
write `STATE` out in full in every command you run.

## 6. Worktrees, per slice as it is dispatched — record first, then act

Each `dispatch` entry (`id, repo, home, worktree, branch, port, base_sha, base_ref, merge_in,
existing`) is a small state machine; the state file is written and committed **before** every
side effect, so an interruption anywhere leaves a row that the next run can finish (idempotent
retry), never an orphan the file does not describe. A row that already has `base-sha` comes
back from `dispatch` with the recorded value; use it as given.

**Other-repo slices.** An entry whose `repo` is non-empty is built in that repository: for it,
every command of §6 to §11 that names `<home>` (`cd "<home>" &&`, `git -C "<home>"`) names the
entry's `home` instead, so it reads `cd "<home of that repo>" &&`, and every bare `gh` command
there runs as `cd "<home of that repo>" && gh ...`; the §8 smoke included. The worktree is created there, from that
repository's `origin/<trunk>` (`base_sha`), and step 3 uses its Repos row's `setup-install` and
`setup-env-source`. The bookkeeping commit and every `STATE` call stay in this home.
A `waiting` reason `repo <name> home missing: <home>` for a home the approval line named: from
`STATE repos list`, `cd "<path>" && git fetch origin && git worktree add "<home>" <trunk>`
(that row's `path` and `trunk`), `log "created home <home>"`, the bookkeeping commit, and
dispatch again. Any other `repo <name>` reason is a stop for that slice (§15).

1. **Reserve.** `STATE set slice <id> worktree=<worktree> branch=<branch> port=<port> base-sha=<base_sha> started=<ISO minute>`
   (`started` is local time, `date +%Y-%m-%dT%H:%M`), then the bookkeeping commit.
2. **Create, per `existing`.**
   - `none`: `cd "<home>" && git fetch origin && git worktree add "<worktree>" -b <branch> <base_sha>`.
     `base_sha` is the head of the trunk `<trunk>` when `base_ref` is its ref (per-slice, or integrate
     with no open dependency). Under integrate with open dependencies `base_ref` is the first
     open dependency's branch (the stack); the other branches are merged in by the cut below.
   - `branch`: `cd "<home>" && git worktree add "<worktree>" <branch>` (no `-b`; the branch
     survived an earlier interrupted run).
   - `worktree`: adopt the worktree; the cut below checks what it holds.
   - `mismatch`: a stop for that slice (§15):
     write `worktree mismatch: <path> holds <branch>` with the Write tool to `<scratchpad>/blocked-<id>.txt` and run
     `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"`; never remove or
     re-point anything.

   Never `EnterWorktree`, never Agent `isolation`, never a worktree inside the repo.

   The cut loop of this step stands in `references/run-cut.md`.
3. **Setup** (skip steps whose result already exists): `cd "<worktree>" && <setup-install>`;
   copy `<setup-env-source>` to `<worktree>/.env` (copy the file, never print it); append
   `PORT=<port>` when a port is set and the line is absent. A lead must leave a clean tree, so git
   must ignore that copy: when `git check-ignore --no-index -q .env` fails in the worktree, add the line `/.env`
   (anchored: only the root copy) to the repository's `info/exclude`, once:
   `cd "<worktree>" && { git check-ignore --no-index -q .env || { f="$(git rev-parse --git-path info/exclude)"; mkdir -p "$(dirname "$f")" && printf '\n/.env\n' >> "$f"; }; }`

## 7. Leads — lease first, then launch

A `lead: headless` slice gets a lease, a launch or a relaunch only when this session itself runs
in bypass mode. In any other mode start no lead for it, neither kind: it is a stop for that slice
(§15), with the `permission mode` fix of §2.

1. **Lease.** `STATE set slice <id> lead-id=lead-<id>`, then
   `STATE launched <id>`, and the bookkeeping commit. `launched` writes which Claude
   Code process leased the lead (this session's), so a later `relaunch` can tell this session's
   lead from another's (§9); where that process cannot be found it writes nothing.
   From this commit on, the row is `building`; a launch that never happens after it leaves an
   orphaned row, never a lead the file does not know about: the sweep at the next monitor
   expiry relaunches it (§9), and after a crash the resume does (§11.2).
2. **Launch.** `STATE kickoff lead <id> --prompt-to <runfiles>/lead-<id>.md` writes the
   kickoff (rendered from `references/lead-kickoff.md`) to that file; the prompt is the `prompt` of
   its JSON, one line that names the file. A `contract: yes` slice's kickoff opens with its `/contract`
   line; nothing else differs. An other-repo slice's kickoff already carries that repository's
   values (worktree, home, trunk, setup commands) and points at the plan in this home.
   - `lead: agent` (the default): one Agent subagent per slice, named `lead-<id>`:
     `Agent({name: "lead-<id>", prompt: <its prompt>})`. Pass `model: <roles.lead from models show>` on
     this Agent call (`STATE models show --slug <slug>`, once per session; `references/models.md`);
     when it is null, pass no `model`. Beside it, pass `subagent_type: <agents.lead from models show>`;
     when it is null, pass no `subagent_type`.
   - `lead: headless`: the kickoff holds backticks, quotes and `$`, so it never goes into a
     shell line. `STATE kickoff lead <id> --out <runfiles>/lead-<id>.md` writes
     it byte for byte, then Bash `run_in_background`:
     `cd "<worktree>" && claude -p --model "<roles.lead>[1m]" --permission-mode bypassPermissions --append-system-prompt "roadmap lead-<id> in <worktree>" < "<runfiles>/lead-<id>.md" > "<runfiles>/lead-<id>.out"`
     (`[1m]` asks for the 1M context window; when `roles.lead` is null, leave the flag out;
     the prompt arrives on stdin, never through shell expansion). The appended text puts the
     worktree in the lead's own command line, so a later session can see that the lead is
     alive and `relaunch` does not start a second one. Its completion
     notification stands in for the Agent's, `<runfiles>/lead-<id>.out` holds its reply: pass
     that file as `<reply>`, and the script reads the report file its `report:` line names. Its
     background task id is what `TaskStop` takes.

Leads report with a `## Lead report` block in the report file their kickoff names (§9): parse it
with `STATE report <reply>`, which returns `slice, pr, status, verification, concerns`, with
`status` `done` or `blocked`, plus `wiki` when the block carries its optional
`- wiki: <n> cited, <n> opened` line (run in home (`<home>`), the script logs it as
`wiki lead <id>: <value>`; a malformed value refuses the report), plus `flaky` when it carries its
optional `- flaky: <ids, comma-separated, or none>` line (the script logs it as `flaky <id>: <ids>`,
which the red check reads, §9). A reply the script refuses (`{"error": ...}`: no block, a
missing key, another status) is treated as `status: blocked` with `concerns: no report`.
A `done` report may carry one `- look-at: <gate id> <path, URL or none>` line per gate its
slice's merge makes ready; the script logs each as `look-at <gate-id>: <value>` and, when a
gate is left without one, logs a `link gap` line and goes on: a missing link never turns a
finished slice into a block, and the user's file says the slice named no file. The `report`
JSON holds them as `look-at`, a list of `{gate, value}`.

