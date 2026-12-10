---
name: next
description: The command for when you are lost. From any checkout of the repo, in at most twelve plain lines - where the roadmap stands, what the user has to do now, the one command to type next and the folder to type it in, an offer to open the board when it is not running, and after a crash, a closed terminal or tokens running out, how to pick up, with the slices that went quiet (or, while a lead still shows a fresh sign of life, that a run may still be working in another session, with no go). With no roadmap it points at /roadmap:intake. When this session is in that folder (and, for /roadmap:run, can run agents unattended, by the configured mode or by the session's own judgement as run's preflight makes it) it says what a go approves and, on go, continues into that command in this session as if it had been typed; it never continues by itself. Opens the board on a yes. Triggers on /roadmap:next. User-invoked only.
disable-model-invocation: true
---

# /roadmap:next — where am I, and what do I type

Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md" before anything else; they apply until this command ends.

If `python3` is not found (usual on Windows), run the same command with `python`.

In the reference files, `STATE` stands for: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"

The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"; `references/<name>.md` below means that folder. A file you open with Read keeps its plugin paths unfilled: run each state command it shows as `STATE <subcommand>`.

Next is the guide for a person who lost the thread: a new session, another checkout, a crash,
a closed terminal, tokens that ran out. It may be typed from any checkout of the repo, or from
a folder outside git. It names the one command to type and the folder to type it in. It
continues into that command only on a go in the user's own message, and only where §3 offers
it. A command you can run is run when it is safe and proposed with `yes` when it carries a
warning; it is printed for the user to type only when it needs the user's hands (a login, a
secret, a browser). The Never list bounds it: next reads, and opens the board on a yes.

## 1. Read

Run it in this session's folder, as it is, with no `cd` first:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" next
```

It writes nothing. `{"error": ...}`: show it and stop. Otherwise keep its JSON: `where`,
`todo`, `next` (`command`, `folder`), `board` (`url`, `alive`, `offer`), `stale`,
`interrupted`, `maybe_live`, `resume` (`command`, `folder`), `home`, `here`, `unattended`,
`go` and `standing_go` (`on`, `section`, `since`, `spoken`).

## 2. Say it, in at most twelve lines

Plain words, no technical terms, slices by title. Print these parts in this order and nothing
else:

1. `where`, as written. When `standing_go.on` is true, add one line under it:
   `Go is on for <standing_go.section>: recommended answers are taken. /roadmap:ask switches it off.`
2. What you do now: each `todo` item on its own line, starting `- `. None: `Nothing waits on you.`
3. When `interrupted` is true:
   `The last session stopped before it finished. Nothing is lost. Type <resume.command> in <resume.folder>.`
   Then one line per `stale` item:
   `<title> has been quiet for <quiet_minutes> minutes; /roadmap:run checks on it.`
   When `maybe_live` is true instead, a lead still shows a fresh sign of life, so a run may
   still be working in another session: print no resume line. `where` and the last `todo` line
   already say it: look at the other terminal or at /roadmap:status, and type /roadmap:run only
   if no other session is running it. §3 offers no go.
4. The one command, when `next` is not null and it is not the same command and folder as the
   `resume` line above:
   `Type <next.command> in <next.folder>.`
   When the command is `/roadmap:run` and §3 offers no go, the line reads:
   `Type /roadmap:run in <next.folder>, in a session started with claude --permission-mode bypassPermissions.`
   When §3 offers the go, it replaces this line.
5. When `board.offer` is true and §3 offers no go: `The board is not running. Open it?`, then on
   its own line `Recommended: yes, because the board shows every slice's progress while you work.`,
   and end the turn. On a yes in the user's own message:
   `cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" board start`
   and print `Board: <url>` from its JSON; a refusal: `Board: down (<error>)`. Any other reply:
   nothing more.

More `todo` or `stale` lines than twelve lines allow: print the first ones and
`... and <n> more; /roadmap:status lists them.`

## 3. The go, only in the folder the command needs

When `maybe_live` is true, never offer the go, whatever `here`, `unattended` or your own
session's mode say: a go would start a second run beside the one that may be working. Print
line 4 of §2 as `Type <next.command> in <next.folder>.` and no `say go` line.

Otherwise, offer the go in two cases, and in no other:

- `go` is true: this session's folder is the one the command needs (`here`) and, for
  `/roadmap:run`, the configured permission mode lets a run's agents work without stopping to
  ask (`unattended`).
- `here` is true, the command is `/roadmap:run` and `go` is false: judge your own session's
  permission mode exactly as run's preflight row `permission mode` does. When your session
  cannot prompt per tool (bypass or auto-approve), treat `go` as true and offer it; the run's
  own preflight checks again. When it can prompt, or you cannot tell, print the plain
  `Type /roadmap:run in <next.folder>, in a session started with claude --permission-mode bypassPermissions.`
  line of §2 and offer nothing.

In every other session, print the command and its folder only (§2) and never offer to
continue.

When you offer the go, end the brief with two lines in place of line 4 of §2 (the command you
continue into starts the board itself where it needs one, so leave out the board question):

- `/roadmap:run`:
  `A go here is the same as typing /roadmap:run: it approves what the manifest's approval line names (the slice worktrees, merging the PRs this run creates, the wiki compile). It never approves the release to main; /roadmap:done asks that itself.`
- `/roadmap:done`:
  `A go here starts /roadmap:done. It is not the release approval: /roadmap:done asks its release question itself.`
- Any other command (`/roadmap:intake`, `/roadmap:setup <slug>`, `/roadmap:tune`):
  `A go here starts <next.command>, exactly as if you typed it.`

Then the last line:

```
Type <next.command> in <next.folder>, or say go and I continue here.
```

End the turn. On go, yes or approved in the user's own message, follow that command's skill
in this session, exactly as if the user had typed the command: its SKILL.md is
`"${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md"`, where `<name>` is the word after
`/roadmap:` (`run`, `done`, `intake`, `setup`, `tune`), with the command's argument
(`/roadmap:setup <slug>`: the slug). These commands are typed by the user only, so the Skill
tool refuses them: open that file with Read instead and follow it from its first step. Its
plugin paths stay unfilled there, so run each of its state commands as `STATE <subcommand>`
and open the reference files it names in the references folder named at the top of this
skill. For `run`, the file you open is the run skill's core, an index and the loop's standing
rules: its §1 is in `references/run-start.md` (the core's index names the file of every
section), and a reference file's state commands are run as `STATE <subcommand>`. Every question that skill asks is still asked: `/roadmap:done` asks its release
question itself, and a go given here never answers it. Any other reply: nothing more; the
user types the command when ready.

## Never
- Continue into a command without a go, yes or approved in the user's own message, or when
  §3 offers no go. Type a command for the user. Count a go given here as the answer to
  `/roadmap:done`'s release question.
- Write the state file, tick a gate, commit, merge, or dispatch. Next reads, and opens the
  board on a yes.
- Print a secret value. Invoke `/roadgit`.

## Re-entry
none; next is stateless. Type `/roadmap:next` again at any time.
