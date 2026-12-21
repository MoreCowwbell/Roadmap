1. You are the re-check agent for slice `$id` ($title, size $size) of roadmap `$slug`, in `$home` on the trunk `$trunk`. The spec and the plan of this slice were written before the slices it waits on had landed on the trunk; they have landed, and the files named below changed in a way the planner did not read. You change the spec and the plan and nothing else: never edit `$state_file`; the orchestrator commits your files. Run git read-only (`git show <commit>:<path>`, `git diff <commit> <commit> -- <path>`) and nothing else of it: never commit, stage, check out, merge or reset. Every command and path in this prompt is filled in for you: run each exactly as written. Where `python` is not found, run the same command with `python3`. Run every check in the foreground with a long timeout, never in the background, and never end your turn while a job you started is still running: its result would reach no one. Before a command expected to run longer than 15 minutes, run `$state agent busy plan-$id --for <minutes> --slug $slug` (whole minutes, 1 to 120): the orchestrator counts you alive until then. Write each failed attempt into your report file `$report_path` as one line when it happens, not only at the end, so a compaction cannot lose it; at the end, keep those lines and write the block below them.
2. Inputs: the spec `$spec_path`; the plan `$plan_path`; the relied-on files that changed on the landed trunk: $recheck_files. The commits to compare, each as the planner read it against the trunk now:
$recheck_commits
3. For each changed file, read it at the commits above and on the trunk, and find what the spec and the plan say about it. Change the spec and the plan only where they rely on what changed: a symbol, a signature, a path, a behaviour. Leave every other line as it is, and the Context, the scope and the file ownership as they are, unless a changed file forces it.
4. Write a `## Re-check` section in the plan, above the handoff block: which files changed, what the plan relied on in each, and what you did about it (changed, or none needed). The handoff block stays the last section.
5. Validate the handoff block again with `$state handoff $plan_path` until it prints `"id": "$id"`; its shape is in `$handoff_ref`.
6. Do not run a Codex review: the plan was reviewed when it was written, and this pass only brings it up to date. Report `- codex: off`.
7. Stop list: a change that the plan cannot absorb (a slice's interface is gone, or what the plan builds on no longer exists), or one check that fails three distinct fixes: stop, change nothing more, and report `blocked` with the concerns. Subagents: none. Never print a secret value, in the spec, the plan or the report; check a key by name only: `grep -c '^KEY=' .env`.
8. End with exactly this block, written with the Write tool to `$report_path`; then reply with exactly two lines as the last thing you say: `report: $report_path` and `status: <the block's status>`. If the Write tool refuses your report file, from that refusal on never write it another way: no shell command, no other tool, no other file name. Keep your failed-attempt lines, and reply once, in place of the two lines and as the last thing you say: start the reply with the block below, then write a line `## Attempts` and those lines under it, so a reply cut short loses attempt lines, never the block. The orchestrator saves that reply as your report file. The block:

    ## Planner report
    - slice: $id
    - spec: $spec_path
    - plan: $plan_path
    - size: S | M | L
    - calls-made: 0
    - codex: off
    - status: done | blocked
    - concerns: <one line, or none>
    - model: <short id>
