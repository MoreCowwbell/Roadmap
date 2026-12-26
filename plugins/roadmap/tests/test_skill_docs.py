"""Invariants every /roadmap SKILL.md and reference file must keep."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from string import Template
from typing import Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import roadmap_state as rs  # noqa: E402

COMMANDS = ("intake", "setup", "plan", "manifest", "run", "status", "done", "tune")
# skills that are not roadmap phases: no status or locate probe, no Re-entry command
ADDED = ("install", "next", "go", "ask", "models", "bro", "takeover")
# every skill that opens with the pinned lines and the fix rule
OPENED = COMMANDS + ADDED
# The command each skill names under `## Re-entry`: what to type when its session died.
REENTRY = {
    "intake": "/roadmap:intake", "setup": "/roadmap:run", "plan": "/roadmap:plan <id>", "manifest": "/roadmap:run",
    "run": "/roadmap:run", "status": "/roadmap:run", "done": "/roadmap:done", "tune": "/roadmap:tune",
}
FULL_STATE = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}"'
SHARED_RULES = ('Read "${CLAUDE_PLUGIN_ROOT}/references/wording.md" and "${CLAUDE_PLUGIN_ROOT}/references/rules.md"'
                " before anything else; they apply until this command ends.")
INTERPRETER = "If `python3` is not found (usual on Windows), run the same command with `python`."
STATE_LINE = "In the reference files, `STATE` stands for: " + FULL_STATE
KICKOFFS = ("lead-kickoff.md", "plan-kickoff.md", "integrator-kickoff.md", "librarian-kickoff.md",
            "merge-forward-kickoff.md", "lead-wiki.md", "cut-kickoff.md", "recheck-kickoff.md")


def placeholder_names(template: Template) -> set:
    """The template's placeholder names (Template.get_identifiers needs Python 3.11)."""
    return {m.group("named") or m.group("braced") for m in template.pattern.finditer(template.template)
            if m.group("named") or m.group("braced")}


SUBSECTION_RX = re.compile(r"^### (\d+)\.\d+ ")


def section(text: str, heading: str) -> str:
    """From the `heading` line up to the next `## ` line (exclusive); empty when absent. Pass the text of
    the file that holds the heading: in a run reference file a section can stand before a `### N.M` of
    another section (§8 before §11.2), and that line ends it too."""
    lines = text.splitlines()
    if heading not in lines:
        return ""
    start = lines.index(heading)
    number = re.match(r"^## (\d+)\. ", heading)

    def ends(line: str) -> bool:
        sub = SUBSECTION_RX.match(line)
        return line.startswith("## ") or bool(sub and (number is None or sub.group(1) != number.group(1)))

    end = next((i for i in range(start + 1, len(lines)) if ends(lines[i])), len(lines))
    return "\n".join(lines[start:end])


def frontmatter(text: str) -> Dict[str, str]:
    assert text.startswith("---\n"), "no frontmatter"
    block = text.split("---\n", 2)[1]
    return {k.strip(): v.strip() for k, v in (line.split(":", 1) for line in block.splitlines() if ":" in line)}


def skill_text(name: str) -> str:
    """The command's SKILL.md. A command whose file is not written yet skips; the plugin
    manifest test below still names every one."""
    path = ROOT / "skills" / name / "SKILL.md"
    if not path.exists():
        pytest.skip(f"{path.relative_to(ROOT).as_posix()} not written yet")
    assert path.is_file(), path
    return path.read_text(encoding="utf-8")


# the reference files that hold the run skill's sections beside its core, in the order run_text() joins them
RUN_REFERENCES = ("run-start.md", "run-dispatch.md", "run-cut.md", "run-watchdog.md", "run-wave.md", "run-loop.md")
RUN_CORE = "skills/run/SKILL.md"
RUN_FILES = (RUN_CORE, *(f"references/{name}" for name in RUN_REFERENCES))


def run_file(name: str) -> str:
    """One run reference file's text, by its name under references/."""
    return (ROOT / "references" / name).read_text(encoding="utf-8")


def loop_part(words: str) -> str:
    """One part of references/run-loop.md, by the words of its heading (what left the core's §5, §9 and §15)."""
    return section(run_file("run-loop.md"), f"## {words}")


def run_text() -> str:
    """The run skill whole: the core, then every run reference file."""
    return "\n".join([skill_text("run"), *(run_file(name) for name in RUN_REFERENCES)])


def doc_text(path: str) -> str:
    """A file named from the plugin's root; for any of the run files, the run skill whole."""
    return run_text() if path in RUN_FILES else (ROOT / path).read_text(encoding="utf-8")


def command_text(name: str) -> str:
    """A command's whole text: its SKILL.md, and for run the run skill whole."""
    return run_text() if name == "run" else skill_text(name)


def skill_files() -> List[Path]:
    """Every SKILL.md under skills/."""
    return sorted((ROOT / "skills").glob("*/SKILL.md"))


def reference_files() -> List[Path]:
    return sorted((ROOT / "references").glob("*.md"))


@pytest.mark.parametrize("name", COMMANDS)
def test_skill_frontmatter_and_opening(name: str) -> None:
    text = skill_text(name)
    fm = frontmatter(text)
    assert fm["name"] == name
    assert fm["disable-model-invocation"] == "true"
    assert len(fm["description"]) > 40
    if name == "run":  # its probe and its Re-entry stand in references/run-start.md, which writes `STATE`
        text = run_file("run-start.md")
    assert f"{FULL_STATE} status" in text or f"{FULL_STATE} locate" in text or f"{FULL_STATE} brief" in text \
        or (name == "run" and "\nSTATE brief\n" in text), "every command opens with the status, locate or brief probe"
    assert REENTRY[name] in section(text, "## Re-entry"), "every command names its re-entry command"


def test_plugin_manifest_lists_every_command() -> None:
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "roadmap"
    # the manifest names every skill folder, and every folder is named
    assert sorted(manifest["skills"]) == sorted(f"./skills/{name}" for name in COMMANDS + ADDED)
    assert sorted(p.name for p in (ROOT / "skills").iterdir() if p.is_dir()) == sorted(COMMANDS + ADDED)
    for entry in manifest["skills"]:
        assert (ROOT / entry / "SKILL.md").is_file(), entry
    assert manifest["dependencies"] == ["roadgit", "roadwiki", "contract"]
    assert "version" not in manifest


@pytest.mark.parametrize("name", OPENED)
def test_referenced_files_exist(name: str) -> None:
    text = command_text(name)
    for ref in set(re.findall(r"references/([\w-]+\.md)", text)):
        assert (ROOT / "references" / ref).is_file(), ref


@pytest.mark.parametrize("name", [
    "lead-kickoff.md", "merge-forward-kickoff.md", "claude-md-section.md", "plan-kickoff.md",
    "integrator-kickoff.md", "librarian-kickoff.md", "cut-kickoff.md",
])
def test_template_placeholders_are_known(name: str) -> None:
    template = Template((ROOT / "references" / name).read_text(encoding="utf-8"))
    identifiers = placeholder_names(template)
    if name == "claude-md-section.md":
        assert identifiers == {"slug", "home", "worktrees"}
    else:
        allowed = {
            "id", "title", "size", "worktree", "branch", "trunk", "plan", "verify", "port", "implementers",
            "home", "slug", "state_file", "files_owned", "gates", "out_of_scope", "env_source", "install",
            "checks", "contract_line", "git_rules", "rules_section", "repo_name", "gate_id", "gate_title",
            "done_when", "next_command", "wiki_block", "wiki_script", "wiki_pages", "dep_notes", "provides",
            "context", "owned_elsewhere", "dep_provides", "wiki_rule", "blocking_gates", "codex_line",
            "spec_path", "plan_path", "handoff_ref", "wave", "integration_branch", "integration_worktree",
            "order", "slice_notes", "problem", "compile_skill", "raw_notes",
            "repo_block", "repo_line", "repo_path", "repo_trunk", "state",
            "implementer_model", "reviewer_model", "evaluator_model", "plan_check_model",
            "implementer_agent", "implementer_tools_clause", "tools_line", "owning_home", "look_at", "report_path", "early_reads",
            "recheck_files", "recheck_commits", "answers_path", "lead",
        }
        assert allowed == set(rs.KICKOFF_KEYS), "kickoff_vars and this list drifted apart"
        assert identifiers <= allowed, identifiers - allowed
    if name == "plan-kickoff.md":
        planner = {
            "context", "owned_elsewhere", "dep_provides", "wiki_rule", "blocking_gates", "codex_line",
            "spec_path", "plan_path", "handoff_ref", "id", "title", "size", "slug", "home", "trunk",
            "state_file", "git_rules", "repo_line", "repo_path", "repo_trunk", "repo_name", "state",
            "plan_check_model", "tools_line", "report_path", "early_reads", "lead",
        }
        assert identifiers <= planner, identifiers - planner


SECRETS_CHECK = "grep -c '^KEY=' .env"


def test_rules_section_has_three_permanent_lines_one_for_secrets() -> None:
    section = (ROOT / "references" / "claude-md-section.md").read_text(encoding="utf-8")
    permanent = [line for line in section.splitlines() if "(permanent)" in line]
    assert len(permanent) == 3, permanent
    assert any(SECRETS_CHECK in line and "secret" in line for line in permanent)
    assert "`/roadmap:done` by its rules" in permanent[0], "the release path names the one-command close"


@pytest.mark.parametrize("name", ("lead-kickoff.md", "plan-kickoff.md", "integrator-kickoff.md", "librarian-kickoff.md", "cut-kickoff.md"))
def test_every_kickoff_carries_the_secrets_line(name: str) -> None:
    text = (ROOT / "references" / name).read_text(encoding="utf-8")
    assert "grep -c '^KEY='" in text and "secret" in text.lower(), name


def test_planner_kickoff_codex_line_and_report() -> None:
    text = (ROOT / "references" / "plan-kickoff.md").read_text(encoding="utf-8")
    assert "\n6. $codex_line\n" in text, "the codex line carries its own backticks; never wrap it"
    assert "- codex: <folded N, rejected M> | off | failed: <reason>" in text
    assert "rescue" not in text.lower(), "the planner's Codex review goes only through codex run"
    for name in ("lead-kickoff.md", "plan-kickoff.md"):
        kickoff = (ROOT / "references" / name).read_text(encoding="utf-8")
        assert "- model:" in kickoff and "model: <" in kickoff, name


def test_recheck_kickoff_rules() -> None:
    """The re-check agent runs no Codex review, writes a `## Re-check` section, validates the handoff block again
    and ends with the planner's report block (which `report --kind planner` and `agent end` read)."""
    text = reference("recheck-kickoff.md")
    flat = " ".join(text.split())
    assert placeholder_names(Template(text)) == {
        "id", "title", "size", "slug", "home", "trunk", "state", "state_file", "report_path", "spec_path",
        "plan_path", "handoff_ref", "recheck_files", "recheck_commits",
    } and {"recheck_files", "recheck_commits"} <= set(rs.KICKOFF_KEYS)
    assert "grep -c '^KEY=' .env" in text and "secret" in text.lower() and "filled in" in text and "STATE" not in text
    assert "Do not run a Codex review" in flat and "- codex: off" in text
    assert "$codex_line" not in text and "codex run" not in text and "codex-companion" not in text.lower()
    assert "Write a `## Re-check` section in the plan" in flat and "above the handoff block" in flat
    assert "Validate the handoff block again with `$state handoff $plan_path` until it prints `\"id\": \"$id\"`" in flat
    assert "never edit `$state_file`" in flat and "never commit, stage, check out, merge or reset" in flat
    assert "Change the spec and the plan only where they rely on what changed" in flat
    assert "report `blocked` with the concerns" in flat
    block = text[text.index("    ## Planner report"):]
    filled = (block.replace("$id", "api").replace("$spec_path", "docs/specs/s.md").replace("$plan_path", "docs/plans/p.md")
              .replace("S | M | L", "M").replace("done | blocked", "done").replace("<one line, or none>", "none")
              .replace("<short id>", "x"))
    parsed = rs.parse_report(filled, "planner")
    assert parsed["codex"] == "off" and parsed["status"] == "done" and parsed["slice"] == "api"
    assert [line.strip() for line in block.splitlines() if line.strip().startswith("- ")][:8] == [
        "- slice: $id", "- spec: $spec_path", "- plan: $plan_path", "- size: S | M | L", "- calls-made: 0",
        "- codex: off", "- status: done | blocked", "- concerns: <one line, or none>",
    ]


def test_lead_wiki_template_uses_only_lead_keys() -> None:
    template = Template((ROOT / "references" / "lead-wiki.md").read_text(encoding="utf-8"))
    assert placeholder_names(template) == {"worktree", "id", "wiki_script", "wiki_pages", "dep_notes"}
    lead = (ROOT / "references" / "lead-kickoff.md").read_text(encoding="utf-8")
    assert "$wiki_block" in lead and "$provides" in lead


@pytest.mark.parametrize("name", ("run", "done"))
def test_never_list_forbids_the_dangerous_commands(name: str) -> None:
    # the words appear because the skill text forbids them
    text = command_text(name)
    for phrase in ("EnterWorktree", "isolation", "--squash", "reset --hard", "force"):
        assert phrase in text, f"{name} must name {phrase} in its never-list"


def reference(name: str) -> str:
    return (ROOT / "references" / name).read_text(encoding="utf-8")


def test_integrator_kickoff_proves_a_fix_with_the_failing_tests() -> None:
    kickoff = " ".join(reference("integrator-kickoff.md").split())
    assert "Prove a fix with the failing tests the problem names: run those tests, not the project's full checks." in kickoff
    assert "The orchestrator's run at the branch's tip is the full check." in kickoff
    assert "Run the project checks `$checks` after each fix." not in kickoff and "after each fix" not in kickoff


def test_lead_references() -> None:
    lead, wiki = reference("lead-kickoff.md"), reference("lead-wiki.md")
    assert "Commit `$worktree/tasks/roadmap/$id.md` and leave the tree clean before opening the PR." in lead
    assert "`/roadwiki:compile` is the user's" not in wiki
    assert "the run's librarian compiles after the merge" in wiki


def test_git_rules_roadmap_exceptions() -> None:
    rules = reference("git-rules.md")
    for phrase in (
        "docs/specs/*-<id>-design.md", "docs/plans/*-<id>.md", "Add repo wiki scaffold",
        "STATE wiki init <home> --branch <trunk>", "Compile <author> <slug>", "--match-head-commit",
        "gh run rerun <id> --failed", "never git worktree prune",
        "Never switch to, commit in, or follow the trunk into home while home is dirty; the `/roadgit` fold into"
        " a dirty home is the user's, typed, never a roadmap session's.",
        "Never `git worktree add` outside the paths a roadmap manifest's approval line names.",
        "exception is home (`<worktree root>/<repo>/<trunk>`), which `/roadmap:intake` §4 creates with",
        "Never `git worktree prune`, with no exception.",
        "`Merge <main> into <trunk>` commit", "`STATE worktrees remove` alone may",
        "No session deletes a worktree folder or stops a process by hand.",
        "the one\n  exception is the `prod` move `/roadmap:done` makes",
    ):
        assert phrase in rules, phrase


def test_manifest_reference_is_derived() -> None:
    manifest = reference("manifest.md")
    assert "the manifest session fills in" not in manifest
    assert "default yes for size L" in manifest


def test_setup_text() -> None:
    setup = skill_text("setup")
    for phrase in (
        "references/planning.md", "wiki init", "Install the repo wiki? Recommended: yes",
        "wiki init <home> --branch <trunk>", "todo add --from", "collisions", "gates auto-tick",
        "Run `/roadmap:intake` first",
    ):
        assert phrase in setup, phrase
    where = section(setup, "## 1. Where are we")
    assert "status --no-gh" in where and "is still discussing; finish /roadmap:intake first." in where
    for gone in ("scope.md", "Triage conversation"):
        assert gone not in setup, f"intake owns the scoping: {gone}"
    assert "waves derive" not in setup, "init derives the waves"
    assert "/clear" not in setup
    assert "kickoff next" in setup and "End with a kickoff to paste into a cleared session." not in setup
    assert "type /roadwiki:init" not in setup.lower()


def test_intake_text() -> None:
    intake = skill_text("intake")
    for phrase in (
        "## 1. Where are we", "## 2. Two doors", "## 3. Scope", "## 4. Home", "## 5. Project-wide pass",
        "## 6. Slice by slice", "## 7. Before closing", "## Never", "## Re-entry",
        "locate", "Do you want a one-line summary", "trunk_recommendation", "--status intake", "board start",
        "superpowers:brainstorming", "Is there another task that comes to mind", "Material complete:",
        "context answer", "Start another anyway?", "/roadmap:next", "home-created=yes", "slices add --from",
        "kickoff next", '"ready_when": "merged:api"', "Gates get a `ready_when`", "find <terms>",
        "/roadwiki:check", "never invoke", "`Settled:` line citing the wiki page",
    ):
        assert phrase in intake, phrase
    assert "that index plus the last 30 lines" not in intake, "the triage gets find hits, never the whole index"
    project = section(intake, "## 5. Project-wide pass")
    assert project.index("**Repo wiki, once, before the cut.**") < project.index("1. **Triage draft"), "wiki first"
    assert "write the spec" not in intake, "intake owns decisions; planners write"
    assert "docs/roadmap/*.md" not in intake, "the .you.md lives there too; locate finds the roadmap"
    for gone in ("mv docs/roadmap", "--slug <slug>"):
        assert gone not in intake, f"slices add and the marker-first lookup replace: {gone}"
    lines = [line.strip() for line in intake.splitlines()]
    for verbatim in (
        "Material complete: <n> slices, <m> gates. Setup is next: it pins the repo, installs the rules and"
        " launches the planners; nothing to discuss there.",
        "go     — I start setup here, now",
        "clear  — a clean session instead: the Next block below",
        "Recommended: <go | clear>, because <the conversation was short | ran long>.",
    ):
        assert verbatim in lines, verbatim
    order = [intake.index(f"## {n}. ") for n in range(1, 8)]
    assert order == sorted(order), "intake sections in order"


def test_intake_asks_before_building_on_main_without_a_deploy_file() -> None:
    """Case 2 (no trunk, no deploy file, no dev branch) is a question: a hosting service can deploy
    main from GitHub with no file in the repository. The answer is stored, so it is asked once."""
    home = section(skill_text("intake"), "## 4. Home")
    assert "This repo is local" not in home
    lines = [line.strip() for line in home.splitlines()]
    question = ("No deploy file was found, but <main> may still deploy: a hosting service can deploy from GitHub"
                " without any file in the repository. Build this round on a `dev` trunk and release to <main> once at"
                " the end, or build on <main> itself? Recommended: the `dev` trunk, because nothing reaches <main>"
                " until `/roadmap:done` asks. Say `<main>` if nothing deploys from it or the round is meant to land"
                " slice by slice.")
    assert question in lines
    flat = " ".join(home.split())
    case2 = flat[flat.index("2. Not configured, `deploy_signals` empty, `dev_branch_exists` false"):flat.index("3. Not configured")]
    assert "no question" not in case2 and "Ask this question" in case2
    assert "1. `trunk_configured` is true: no question." in flat, "case 1 unchanged"
    assert ("In case 2, run `git config roadmap.trunk <main>`: the next round finds the trunk `<main>` configured"
            " (case 1) and does not ask again.") in flat
    assert "run `git config roadmap.trunk dev`" in flat


def test_manifest_reference_quotes_the_trunk_is_main_note() -> None:
    """The reference quotes the note the code prints: the merges land on main and may deploy."""
    quoted = rs.TRUNK_IS_MAIN_NOTE.strip()[1:-1].replace("{main}", "<main>")
    assert quoted in " ".join(reference("manifest.md").split())
    assert "those merges are its release" not in reference("manifest.md")


def test_planning_reference() -> None:
    planning = reference("planning.md")
    for phrase in (
        "screens --text", "context answer", "--sit-in", "kickoff planner", "report --kind planner",
        "plan-check", 'Agent({name: "plan-<id>"', "approval_line", "kickoff next",
        "a run in progress never suggests a clean\n   session",
    ):
        assert phrase in planning, phrase
    assert "is still spawned: its planner plans from the slice row alone" in planning
    lines = [line.strip() for line in planning.splitlines()]
    for verbatim in (
        "Sit in on <id> in a second terminal; this session keeps orchestrating:",
        "Plan written; the orchestrator will pick it up.",
        "Planning <n> slices now; sit in on one with /roadmap:plan <id> in a second terminal if you want to.",
    ):
        assert verbatim in lines, verbatim
    assert "Answer per slice" not in planning, "intake answered the questions; the screens only confirm"


def test_plan_text() -> None:
    plan = skill_text("plan")
    for phrase in (
        "screens --text --id", "Do you want to discuss, or shall I write the spec from this?",
        "Plan written; the orchestrator will pick it up.", "lead's read list",
        "do not read `docs/wiki/index.md`", "find <terms>", "at most three times", "Open at most six pages",
        "by its home\n  path, never a worktree path", "provides", "handoff",
    ):
        assert phrase in plan, phrase
    assert "two link hops at most" not in plan, "planners search with find; the index read is gone"
    assert "the librarian compiles them during `/roadmap:run`" in plan
    assert "Write the handoff block last, with the Codex review already done" in plan
    assert plan.index("## 5. Codex") < plan.index("## 6. Handoff and close"), "handoff after Codex"
    codex = section(plan, "## 5. Codex")
    for phrase in ("codex run <id> --out <scratchpad>/codex-<id>.md", "run_in_background: true", "completion notice",
                   "## Codex review", "codex: failed: <reason>"):
        assert phrase in codex, phrase
    assert "rescue" not in plan.lower() and "inline" not in codex, "the sit-in's review goes only through codex run"
    assert "/roadwiki:compile" not in plan, "the librarian compiles; the user never types /roadwiki:compile"
    for phrase in ("/clear", "gh pr create", "git checkout -b", "git commit", "set slice"):
        assert phrase not in plan, f"the sit-in session writes two files only: {phrase}"


def test_manifest_text() -> None:
    manifest = skill_text("manifest")
    for phrase in (
        "approval_line", "references/planning.md",
        "run re-derives the manifest at each wave boundary; nothing to do",
    ):
        assert phrase in manifest, phrase
    for phrase in ("Which slices get /contract?", "Manual smoke list", "approve — commit", "/clear"):
        assert phrase not in manifest, f"the manifest is derived without questions: {phrase}"


def test_manifest_reference_states_the_chained_overlap_rule() -> None:
    manifest = " ".join(reference("manifest.md").split())
    policy = manifest[manifest.index("**merge-policy**"):manifest.index("**Wave split**")]
    assert "neither depends on the other, directly or through a chain" in policy
    assert "also when every overlap is ordered by `depends-on`" in policy
    assert "Only `depends-on` orders a pair, never the wave." in policy
    assert "`per-slice` unless the matrix has an overlap" not in manifest, "the old rule is gone"
    planning = " ".join(reference("planning.md").split())
    assert "`depends-on` orders every slice pair sharing a path, so each slice merges on its own" in planning


def test_run_passes_the_check_exit_status() -> None:
    run = skill_text("run")
    baseline = section(run_file("run-wave.md"), "## 3. Baseline, once per wave")
    assert "2>&1; code=$?;" in baseline and 'baseline capture --from <scratchpad>/baseline-w<N>.txt --exit "$code"' in baseline
    assert "could not start" in baseline and "then type /roadmap:run again." in baseline
    assert "never rewrite" in baseline, "the orchestrator does not fix the command itself"
    red = section(run_file("run-loop.md"), "## The red local check (part of section 9)")
    assert "baseline compare --from <file> --exit <code> --record" in red and "could not start" in red
    assert '2>&1; echo "exit $?"' in section(run_file("run-wave.md"), "## 10. Integrate policy, in its own worktree")
    assert "could not start" in section(run, "## 15. Stops and quiescence")
    tail = reference("tail.md")
    assert 'echo "exit $?"' in tail and "baseline compare --from <file> --exit <code> --record" in tail
    assert "could not start" in tail
    flat = " ".join(tail.split())
    assert "both places" not in flat, "set header rewrites the Success criteria copy itself"
    assert 'set header "setup-checks=<command>"`), which also rewrites that `- checks:` line' in flat
    assert "exit 126, 127 or 9009" in baseline and "`Python was not found` line" in " ".join(baseline.split())


def test_run_text() -> None:
    run = run_text()
    for phrase in (
        "references/planning.md", "baseline capture", "baseline compare", "board start", "gates auto-tick",
        "gh run rerun", "--failed", "integrate order", "integrate carried", "kickoff integrator --problem-from",
        'Agent({name: "integrator-w<N>"', "integrate record --pr",
        "Merged into <trunk> via the integration PR #<n>", "dirty_paths", "| `wiki` |",
        "kickoff librarian", 'Agent({name: "librarian-w<N>"', "report <reply> --kind librarian",
        "memory show", "worktrees remove", "set header wave=", "references/tail.md",
        "quiescence", "`set slice <id> blocked=`", "Instructions:", "tuning", "rules install",
        "finish `/roadmap:intake` first",
        "preflight --fix auto", "preflight --fix ask", "Fixed: <row> — <note>", "Reply yes to run it.",
        "gates ready", "Ready for you now:", "waiting_later", "Raw notes skipped: <note> (<reason>)",
        "raw note skipped: <note> (<reason>)", "kickoff next", "`stopped`", "locked:", "- wiki: <n> cited, <n> opened",
    ):
        assert phrase in run, phrase
    assert "never run those fixes yourself" not in run, "safe fixes run; warnings are proposed with a yes"
    preflight = section(run_file("run-start.md"), "## 2. Preflight, from the repo at this moment")
    assert preflight.index("preflight --fix auto") < preflight.index("Reply yes to run it.") < preflight.index(
        "preflight --fix ask"
    )
    for row in ("| `on_trunk` |", "| `wave_planned` |"):
        assert row not in preflight, f"{row} is fixed by the script now"
    assert "status=done" not in run, "merged replaced done"
    lowered = run.lower()
    for phrase in ("type /roadgit:integrate", "create these worktrees", "/clear", "type /roadwiki:compile"):
        assert phrase not in lowered, f"run asks no worktree question and hands nothing off: {phrase}"


def test_tail_reference() -> None:
    tail = reference("tail.md")
    for phrase in (
        "todo tick", "rules retire", "status=merged", 'log "merged"', "memory show",
        "newnote --author roadmap-<slug>", 'STATE log "captured',
        "gates ready", "kickoff next", "Raw notes skipped: <note> (<reason>)",
    ):
        assert phrase in tail, phrase
    assert "status=done" not in tail, "merged replaced done"
    assert "/clear" not in tail


def test_tail_writes_the_follow_up_and_later_sections() -> None:
    """Task 2.2: tail step 2 writes the left-over items with the Write tool, one `<source>: <text>` line each, then
    runs `todo sync` after `todo tick`; step 7's commit names `todo sync` as a writer of TODOS.md, and run-wave
    §14, which restates the step, names it too."""
    tail = " ".join(reference("tail.md").split())
    step = tail[tail.index("2. **TODOS.**"):tail.index("3. **Changelog.**")]
    for phrase in (
        "write what leads reported as left over (each lead report's `concerns` other than `none`, and what the run"
        " left undone) with the Write tool to `<scratchpad>/later.txt`",
        "one item per line: `<slice id>: <text>`, or `run: <text>` for the run's own.",
        'Run `STATE todo sync --later-from "<scratchpad>/later.txt"` (with nothing left over, `STATE todo sync`).',
        "`## Roadmap <slug>: follow-up`, the tasks done after the release, and `## Roadmap <slug>: later`",
        "The file holds only what this tail's run or round left over, in the same order on a re-entry, never the"
        " items of an earlier tail again: they would get new ids and stand twice.",
        "A tune round's tail runs it again and adds its own items after the earlier ones.",
    ):
        assert phrase in step, phrase
    assert step.index("todo tick <id>") < step.index("todo sync --later-from")
    assert "`TODOS.md` (intake's `todo add` wrote it, step 2's `todo sync` writes to it)" in tail
    wave = " ".join(section(run_file("run-wave.md"), "## 14. Tail").split())
    assert "`todo tick` per merged slice and `todo sync`" in wave

def test_no_document_adds_a_fixed_changelog_name() -> None:
    """A repo may keep CHANGELOG.md, AGENT_CHANGELOG.md or neither: no `git add` names one, the
    tail's closing commit stages what `STATE tail paths` prints, and step 3 reads `changelog`."""
    for path in [*reference_files(), *skill_files()]:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "git add" in line:
                assert "CHANGELOG" not in line, f"{path.name}: {line.strip()}"
    flat = " ".join(reference("tail.md").split())
    assert "Run `STATE tail paths --note <raw note from step 4>`" in flat
    assert "<command> && git commit -m \"Update roadmap <slug>\"" in flat
    assert "`changelog` in `STATE status` names the repo's changelog, when it keeps one" in flat
    assert "create no file" in flat


def test_status_text() -> None:
    status = skill_text("status")
    for phrase in ("wiki_notes", "board_url", "kind", "locate", "Instructions:"):
        assert phrase in status, phrase
    for phrase in ("waiting_later", "kickoff next", "waiting for <waits_for>"):
        assert phrase in status, phrase
    for phrase in ("/clear", "compile before planning", "Nothing to kick off"):
        assert phrase not in status, f"status prints the kickoff next text, never its own: {phrase}"


# task 3.2: `kickoff next` is the one writer of the closing messages; every surface that prints one prints it word
# for word, with no label above it, and none restates the choice or the old release block
CLOSING_SURFACES = ("references/tail.md", "references/run-start.md", "references/run-wave.md", "skills/status/SKILL.md",
                    "skills/done/SKILL.md")
CLOSING_GONE = ("Yours first", "two choices", "Release gate:", "When it matches", "choose one of the two ways",
                "two separate choices", "close lines", "close_choices")


def test_every_surface_prints_the_closing_message_word_for_word() -> None:
    """Each surface that prints the closing message says "word for word"; no skill, reference or string of the state
    script holds a line of the old release block, the "Yours first" lines or "two choices". The board keeps its own
    words until the next PR."""
    for name in CLOSING_SURFACES:
        flat = flat_text((ROOT / name).read_text(encoding="utf-8"))
        assert "kickoff next" in flat and "word for word" in flat, name
    for path in [*reference_files(), *skill_files(), ROOT / "scripts" / "roadmap_state.py"]:
        text = path.read_text(encoding="utf-8")
        for gone in CLOSING_GONE:
            assert gone not in text, f"{path.name}: {gone}"
    start = flat_text(section(run_file("run-start.md"), "## 1. Where are we"))
    assert "- `merged`: print the `text` of `STATE kickoff next` word for word, with no label above it, and stop." in start
    wave = flat_text(section(run_file("run-wave.md"), "## 14. Tail"))
    assert ("4. Print the release stop of `references/tail.md` step 9: the lines about raw notes, then the `text` of"
            " `STATE kickoff next` word for word, and end the turn.") in wave
    done = flat_text(section(skill_text("done"), "## 2. The orphaned tail"))
    assert ("4. Print the release stop of `references/tail.md` step 9: the lines about raw notes, then the `text` of"
            " `roadmap_state.py kickoff next` word for word, and end the turn.") in done


def test_tail_release_stop_prints_the_closing_message() -> None:
    """Tail step 9 keeps its number and title: the raw-note lines when there are any, then the message of
    `kickoff next`, word for word and last; which message it is, where the smoke items come from, nothing added."""
    tail = reference("tail.md")
    stop = flat_text(tail[tail.index("9. **Release stop.**"):])
    for sentence in (
        "First, only when there is one, the lines about raw notes: every parked slice whose `wiki_notes` is above 0 as"
        " `<id>: N raw notes on its branch, unmerged`, and each entry of the last librarian report's `skipped` list"
        " (run §12) as `Raw notes skipped: <note> (<reason>)`.",
        "Then run `STATE kickoff next` and print its `text` word for word, with no label above it, as the last thing"
        " of the turn.",
        "It is message 1 while a task due before the review is open (its `message` is 1), else message 2.",
        "The manual smoke items are in it through `close facts` (step 1).",
        "Nothing is added to it by hand.",
    ):
        assert sentence in stop, sentence
    for gone in ("Satisfied:", "Not satisfied:", "Type /roadmap:done", "Release <name>:", "```", "Instructions:"):
        assert gone not in stop, gone
    numbers = [line.split(".", 1)[0] for line in tail.splitlines() if re.match(r"\d\. \*\*", line)]
    assert numbers == [str(n) for n in range(1, 10)], "steps 1 to 9 stay"
    step6 = flat_text(tail[tail.index("6. **Status.**"):tail.index("7. **Commit.**")])
    assert "`STATE gates ready`" in step6 and "Do not print its `lines` here" in step6


def test_tail_writes_the_close_facts_on_green() -> None:
    """Tail step 1 ends, on green only, with `close facts`: the file's three keys and the limits
    `parse_close_facts` holds them to."""
    tail = reference("tail.md")
    step = flat_text(tail[tail.index("1. **Checks.**"):tail.index("2. **TODOS.**")])
    for sentence in (
        "Green, as the last act of this step: write the closing facts with the Write tool to"
        " `<scratchpad>/close-facts.txt`, then run `STATE close facts --from \"<scratchpad>/close-facts.txt\"`.",
        "`tests: <text>`: one line, each check's name and its counts, separated by `; `",
        "`review: <text>`: 5 lines at most, the `- manual smoke:` items first, then what lead reports name as worth"
        " a look.",
        "`reason: <text>`: only when the state file or a lead report names a date or an event the work is needed"
        " for, written without \"because\". Never invent one: no such fact, no line.",
        "Any other line, a second `tests` or `reason` line, or a sixth `review` line refuses the whole file.",
        "Nothing to write: skip the call. A tune round's tail writes the facts again; the last set replaces the"
        " earlier ones.",
    ):
        assert sentence in step, sentence
    assert step.index("- Red:") < step.index("Green, as the last act")
    assert rs.CLOSE_REVIEW_MAX == 5 and rs.CLOSE_FACTS_KEYS == ("tests", "review", "reason")


def test_status_prints_the_closing_message_and_no_close_lines() -> None:
    """Status at merged and released prints the message word for word with no label; at any other status under
    `Next:`. Its `release` line leaves the check to `/roadmap:done`'s question; the tick stays valid for every kind."""
    status = skill_text("status")
    step10 = flat_text(status[status.index("10. The `text`"):status.index("## Never")])
    assert ("At `merged` and `released` it is the closing message: print it word for word, with no label above it."
            in step10)
    assert "At any other status print `Next:` and, under it, the `text` word for word" in step10
    assert "the line that counts the tasks under \"Do now\" and the task file's prompt to paste" in step10
    step9 = flat_text(status[status.index("9. At `tuning`"):status.index("10. The `text`")])
    assert step9 == "9. At `tuning`: `Tune round <tune_round> in progress.`", step9
    release = flat_text(status[status.index("   - `release`:"):status.index("6. Flagged leads")])
    assert release.endswith("`/roadmap:done` asks about it.") and "/roadmap:status tick" not in release, release
    assert "`tick <gate>...`: `roadmap_state.py tick <gate>...`" in flat_text(section(status, "## 1. Tick or later first, when asked"))
    assert "ends with the closing message at merged and released, else the clean-session Next block." in (
        frontmatter(status)["description"])


def test_done_removes_an_emptied_repo_folder_only() -> None:
    flat = flat_text(skill_text("done"))
    # the per-repository folder home sat in goes only when empty: plain `rmdir`, never a forced delete
    assert "run `rmdir` on it: it removes the folder only when it is empty" in flat
    assert "not the worktree root itself" in flat
    assert "rm -rf" not in flat and "rmdir /s" not in flat


def test_done_text() -> None:
    done = skill_text("done")
    for phrase in (
        "references/tail.md", "origin/main..origin/<trunk>", "kickoff librarian", "worktrees remove", "board stop",
        "memory show", "`git status --porcelain docs/roadmap/<slug>.md` prints a line",
        "The Log has no `captured` line",
        "locate", "release-state", "--match-head-commit", "may deploy your live site", "home-created", "you delete",
        "status=released", "Close roadmap <slug>", "close_incomplete", "marker clear", "worktree remove",
        "close_holds", "the release steps run here by `/roadgit:release`'s rules",
    ):
        assert phrase in done, phrase
    for phrase in ("Type /roadwiki:compile", "Type /roadgit:integrate", "/clear", "Remove these", "status=done"):
        assert phrase not in done, f"done finishes an orphaned tail without handing off: {phrase}"
    flat = " ".join(done.split())
    for phrase in (
        "release-fixes --fix auto", "release-fixes --fix ask", "Fixed: <name> — <note>", "Reply yes to run it.",
        "Release <k> repositories. Each push to main may deploy a live site. Go?", "(merged last, with the close)",
        "release_pending", "approved at <approved>", "git diff --name-only <approved> <new head>",
        "gh pr merge <n> --merge --match-head-commit <new head>", "pull --ff-only", "prod-state",
        "Move prod: <prod_sha> → <target_sha> (<commits_since_prod> commits)?", "Not moving prod.",
        "a tag other than the `prod` move the user answered go to", "the kept `text` of `kickoff next`",
        "`/roadgit:release` and `/roadgit:prod` are not needed for a roadmap", "Merge <main> into <trunk>",
    ):
        assert phrase in flat, phrase
    close_steps = section(done, "## 4. Close")
    order = [close_steps.index(p) for p in (
        "**Status.**", "**Closing commit,**", "**Release merge,**", "**Main checkouts.**", "**Home.**", "**Marker:**",
    )]
    assert order == sorted(order), "the close commit lands before the release merge; the marker stays last"
    assert done.index("## 4. Close") < done.index("## 5. Prod tag, last"), "the prod tag question comes after the close"
    release = section(done, "## 3. Release, per repository")
    assert "status=released" not in release, "nothing reads released before the go"
    assert done.index("marker clear") > done.index("worktree remove"), "the marker is cleared last"
    where = section(done, "## 1. Where are we")
    assert "the close removes this folder." in where and "home_created" in where, "refuse from inside home first"
    assert "Type /roadmap:done from the main checkout, <main checkout path>: the close removes this folder." in where
    assert where.index("the close removes this folder.") < where.index("Then by the header"), "before anything acts"
    assert "board-pid" not in done and "`board_url`" in section(done, "## 4. Close"), "no payload exposes board-pid"
    close = section(done, "## 4. Close")
    steps = re.findall(r"^(\d+)\. (.*)$", close, re.M)
    assert steps and "marker clear" in steps[-1][1], "marker clear is the last numbered close step"
    assert [int(n) for n, _ in steps] == list(range(1, len(steps) + 1))
    lines = [line.strip() for line in done.splitlines()]
    assert "Removed: <w> worktrees and home (<home>)." in lines, "the close names what it removed and what it kept"


# ---------------------------------------------------------------- /roadmap:done: the hold, the checks, the end (task 3.3)

DONE_HOLD = (
    "**The hold.** The status payload's `close_holds` names the user's open tasks due before the review; a trunk that"
    " is main is held too. Empty: go on to `TODOS.md` below. It is not empty: run `cd \"<home>\" && " + FULL_STATE
    + " kickoff next`."
)
DONE_HOLD_ONE = "- Its `message` is 1: print its `text` (message 1) word for word, with no label above it."
DONE_HOLD_ADVISORY = (
    "Then, in both cases, when at least one of the tasks that hold is `advisory` (its `kind` in the payload's"
    " `gates`), print one line that names the `advisory` ones only:"
)
DONE_HOLD_LATER_LINE = "To do a task after the release instead, reply `later <id>`: <id> (<title>), <id> (<title>)."
DONE_HOLD_REPLY = (
    "End the turn. Nothing is released or closed. A reply `later <id> [<id>...]` in the user's own message: run `roadmap_state.py"
    " gates later <id>` for each id, in the order given."
)
DONE_HOLD_SLICE_REFUSAL = ("gates later <id>: the gate is kind slice; only an advisory gate moves after the release:"
                           " a slice gate holds slices the run builds before it")
DONE_HOLD_AGAIN = (
    "Show any refusal's `error` and go on with the next id. When at least one `moved` is true, make the bookkeeping commit. Then run `status` again and go on from this"
    " paragraph. Any other reply: nothing more."
)
DONE_HOLD_OTHER = (
    "- Any other `message` (it reads the merges without gh, so it can see fewer ready tasks than `status`): print this"
    " line, with one `<id> (<title>)` per task of `close_holds`:"
)
DONE_HOLD_OPEN_LINE = ("Not releasing: these tasks come before the review: <id> (<title>), <id> (<title>). When one is"
                       " done, type /roadmap:status tick <id>.")
DONE_HOLD_PARKED = ("An open task whose slices are all parked holds nothing, and a `release` check never holds: step 5"
                    " lists it.")
DONE_TODO_SYNC = (
    "**`TODOS.md` before the question.** `roadmap_state.py todo sync`, never with `--later-from`: the left-over items"
    " are the tail's. It writes the follow-up section from the after-release tasks as they stand now; on a resume it"
    " writes nothing (`written: false`). Then, when `git status --porcelain docs/roadmap TODOS.md` prints a line, make"
    " one commit that carries both, on the trunk `<trunk>` from home (`<home>`), per `references/git-rules.md`, with"
    " `TODOS.md` left out of `git add` when no printed line names it (git refuses a path that does not exist):"
)
DONE_TODO_COMMIT = ('`cd "<home>" && git add -- docs/roadmap TODOS.md && git commit -m "Update roadmap <slug>" && '
                    + FULL_STATE + " trunk push`.")
DONE_TODO_WHY = ("It comes before step 2's probe, so the sha the question records already holds it: after the approved"
                 " commit the close commits nothing outside `docs/roadmap/`.")
DONE_GO_ALSO = ("A `release` check is open (status payload `gates`: `open` true, kind `release`): after the question's"
                " lines, print `Go also confirms:` and one line per open check under it, indented two spaces, `<title>`"
                " alone when its done-when is empty:")
DONE_CLOSE_QUESTION = "Close roadmap <slug>? <main> already holds the work. Go also confirms:"
DONE_NO_REPOSITORY = ("No repository left (every trunk is main, or every release was made already) and a `release`"
                      " check open: print this question, the same lines under it, and end the turn:")
DONE_LEFTOVER = ("uncommitted (a dying tail, or the release checks §3 step 6 ticked and the Log lines of other"
                 " repositories it merged before a stop).")
DONE_OPENING = (
    "This command releases what the roadmap merged and closes the roadmap: the work and the closed state file on main,"
    " the main checkout pulled, the board frozen on the final view until its tab closes, no marker, and the tasks"
    " left for after the release in `TODOS.md`."
    " It names what it leaves: a worktree it could not remove, a main checkout it did not pull. Last, it offers to"
    " move the `prod` tag."
)
DONE_DESCRIPTION = (
    "An open task due before the review holds it, so it prints the first closing message and stops (later <id> moves"
    " an advisory task after the release). Before the question it syncs TODOS.md and commits it with docs/roadmap;"
    " the question lists each open release check, and its go ticks them.",
    "prints the closing message with the tasks left for after the release, names what it kept (worktrees, a main"
    " checkout not pulled), and last asks",
)
DONE_END_RULES = (
    "- `Removed:` `<w>` counts the Log's `removed worktree` lines (`1 worktree` for one); `and home (<home>)` only when"
    " step 8 removed it. Drop what is zero or absent; nothing removed: no line.",
    "- `Kept:` one line per `kept worktree <path>: <reason>` Log line, each path once; the user decides about those.",
    "- `Not pulled:` one line per main checkout step 7 left as it was, `<why>` the reason step 7 said (`on <branch>,"
    " not <main>`, `uncommitted changes`, or git's first error line).",
    "- The line about `git pull`: after the last `Not pulled:` line, when message 3 has its `**Follow-up tasks**` part"
    " and the folder its `Open a clean Claude session in` line names is such a checkout.",
)
DONE_TICK = ("Then tick the release checks the question listed, in one call: `roadmap_state.py tick <id> [<id>...]`."
             " The go confirms them; the closing commit (§4 step 5) carries the ticks.")
DONE_CLOSE_ANSWER = ("The `Close roadmap <slug>?` question: go / yes / y / ok in the user's own message ticks the checks"
                     " it listed, in the same one call, and goes to §4. Any other reply: say `Not closing.` and stop.")
DONE_MOVED_LOG = ("`roadmap_state.py log \"released\"`, then, for each open after-release task (status payload `gates`:"
                  " `open` true, kind `advisory`, `ready-when` `status:released`), `roadmap_state.py log \"task <id>"
                  " moved to TODOS.md\"`.")
DONE_END = ("The roadmap is now closed. Print the kept `text` of `kickoff next` (step 3), message 3, word for word, with"
            " no label above it. None kept (home was already gone when this close resumed): say `Roadmap <slug> is"
            " closed.` in its place.")
DONE_END_LINES = ("Removed: <w> worktrees and home (<home>).", "Kept: <path> (<reason>).",
                  "Not pulled: <main checkout> (<why>).", "Its `TODOS.md` holds the follow-up tasks after `git pull`.")
DONE_NEVER_ADDED = ("Tick a `release` check before the go that confirms it. Run `todo sync --later-from` here: the"
                    " left-over items are the tail's.")
DONE_REENTRY_HOLD = "finishes what the tail left, reads the hold on open tasks anew each time, releases what is not released"


def test_done_holds_on_open_tasks_then_syncs_todos_then_asks() -> None:
    """§3 in its order: the two tail leftovers, (a) the hold, (b) `todo sync` and its commit, (c) steps 1 to 4,
    (d) the question with the release checks, (e) on go the ticks, then the merges."""
    done = skill_text("done")
    release = section(done, "## 3. Release, per repository")
    flat = flat_text(release)
    for sentence in (DONE_HOLD, DONE_HOLD_ONE, DONE_HOLD_ADVISORY, DONE_HOLD_REPLY, DONE_HOLD_AGAIN, DONE_HOLD_OTHER, DONE_HOLD_PARKED,
                     DONE_TODO_SYNC, DONE_TODO_COMMIT, DONE_TODO_WHY,
                     DONE_GO_ALSO, DONE_NO_REPOSITORY, DONE_TICK, DONE_CLOSE_ANSWER, DONE_LEFTOVER,
                     f"`{DONE_HOLD_SLICE_REFUSAL}`."):
        assert sentence in flat, sentence
    lines = [line.strip() for line in release.splitlines()]
    for line in (DONE_HOLD_LATER_LINE, DONE_HOLD_OPEN_LINE, DONE_CLOSE_QUESTION, "Go also confirms:",
                 "<title> — <done-when>"):
        assert line in lines, line
    hold = [flat.index(part) for part in (
        DONE_HOLD, DONE_HOLD_ONE, DONE_HOLD_OTHER, DONE_HOLD_OPEN_LINE, DONE_HOLD_ADVISORY, DONE_HOLD_LATER_LINE,
        DONE_HOLD_REPLY, DONE_HOLD_AGAIN, DONE_HOLD_PARKED, "**`TODOS.md` before the question.**")]
    assert hold == sorted(hold), "both messages first, then the `later` line and the turn's end, once, for both"
    assert flat.count("End the turn. Nothing is released or closed.") == 1 and "nothing holds" not in flat
    held = flat[flat.index(DONE_HOLD):flat.index("**`TODOS.md` before the question.**")]
    assert held.count("kickoff next") == 1 and "/roadmap:next" not in held, "one `kickoff next`, no way round"
    assert "Triggers on /roadmap:status [tick <gate>... | later <gate>]." in skill_text("status"), "the command it names"
    order = [flat.index(marker) for marker in (
        "The Log has no `captured` line", "**The hold.**", "**`TODOS.md` before the question.**",
        "1. **Already released?**", "4. **The PR.**", "5. **Ask, once for all.**", "Go also confirms:",
        "6. **On go / yes / y / release / ok**", "Then tick the release checks", "Then each other repository",
    )]
    assert order == sorted(order), order
    assert "step 5 asks only when a `release` check is open; otherwise go to §4: it closes without a question." in flat


def test_done_resume_of_the_release_merge_keeps_message_three() -> None:
    """A resume through `release_pending` goes to §4 step 6, past step 3: it runs step 3 first, where only the board
    and `kickoff next` act (each checks for itself), so the close still ends with message 3 while home exists."""
    done = skill_text("done")
    where = flat_text(section(done, "## 1. Where are we"))
    assert ("After the home check below, run §4 step 3 (the status is `released`, so only its board and `kickoff next`"
            " parts act, each with its own check), then go to §4 step 6 with them, then the steps after it.") in where
    assert "go straight to §4 step 6" not in where
    step3 = flat_text(section(done, "## 4. Close"))
    step3 = step3[step3.index("3. **Status.**"):step3.index("4. **Instruction file,**")]
    assert "Already `released`: skip. Then the board, with its own check, so a resume runs it too:" in step3
    assert step3.index("Then the board") < step3.index("kickoff next` once and keep its `text`")


def test_done_hold_quotes_what_gates_later_prints_for_a_slice_task(tmp_path: Path) -> None:
    triage = {"concurrency": 1, "slices": [
        {"id": "api", "title": "Public API", "lane": "repo", "depends_on": [], "plan_after": "", "size": "M",
         "lead": "agent"}],
        "gates": [{"id": "keys", "title": "Second API key", "owner": "user", "blocks": ["api"], "kind": "slice",
                   "done_when": "key in .env"}]}
    state = rs.init_state("demo", tmp_path, triage)
    with pytest.raises(rs.RoadmapError) as raised:
        rs.gate_later(state, "keys")
    assert str(raised.value) == DONE_HOLD_SLICE_REFUSAL.replace("<id>", "keys")


def test_done_ends_with_message_three_and_what_it_kept() -> None:
    done = skill_text("done")
    close = section(done, "## 4. Close")
    flat = flat_text(close)
    for sentence in (DONE_MOVED_LOG, DONE_END, *DONE_END_RULES):
        assert sentence in flat, sentence
    whole = flat_text(done)
    assert DONE_OPENING in whole and "then the end of the close and §5." in flat_text(section(done, "## 1. Where are we"))
    assert all(part in frontmatter(done)["description"] for part in DONE_DESCRIPTION)
    lines = [line.strip() for line in close.splitlines()]
    assert [line for line in lines if line in DONE_END_LINES] == list(DONE_END_LINES)
    assert flat.index(DONE_END) < flat.index("Removed: <w>") < flat.index("Then §5."), "message 3 first, §5 last"
    assert "Nothing left: end the turn after the last line of the close." in flat_text(section(done, "## 5. Prod tag, last"))
    assert DONE_NEVER_ADDED in flat_text(never_section(done))
    assert DONE_REENTRY_HOLD in flat_text(section(done, "## Re-entry"))
    gone = ("back to its starting state", "back where it started", "Release gate:", "no Next block",
            "When it matches: /roadmap:status tick")
    for phrase in gone:
        assert phrase not in done, phrase
    git_rules = flat_text(reference("git-rules.md"))
    assert ("`/roadmap:done` makes one more `Update roadmap <slug>` commit before its release question, when"
            " `docs/roadmap/` or `TODOS.md` holds a change after `STATE todo sync`; it carries both. It comes before"
            " the question because after the approved commit the close commits nothing outside `docs/roadmap/`.") in git_rules


def test_tune_text() -> None:
    tune = skill_text("tune")
    for phrase in (
        "locate", "tune add --from", "Round", "Close, or one more", "Tune round <n>:",
        "superpowers:brainstorming", "context answer", "/roadmap:intake",
    ):
        assert phrase in tune, phrase
    # new work goes to the section `todo sync` calls later, never to the follow-up tasks after the release
    test = flat_text(section(tune, "## 2. The test"))
    assert f"`{rs.todo_heading('<slug>', 'later')}` in `TODOS.md` (create the heading at the end of the file" in test
    assert "follow-ups" not in tune, "the follow-up section holds the tasks done after the release"
    lines = [line.strip() for line in tune.splitlines()]
    for verbatim in (
        "Tune round <n>: <k> slices added to the board. Next, from home (<home path>):",
        "go            — I run /roadmap:run here: it plans them and stops once at the approval line (new worktrees)",
        "clear         — a clean session instead: the Next block below",
        "After the approval line, /roadmap:run again builds them and brings you back to the close.",
    ):
        assert verbatim in lines, verbatim
    assert "write the spec" not in tune
    for phrase in ("kickoff next", '"ready_when": "merged:t1-card-colors"', '"gates": [', "plus `gates` when"):
        assert phrase in tune, phrase


@pytest.mark.parametrize("name", ("intake", "tune", "done", "run", "status", "setup"))
def test_home_and_trunk_are_never_bare(name: str) -> None:
    # a bare "home" or "the trunk" is ambiguous: the line carries the path or the branch
    for number, line in enumerate(command_text(name).splitlines(), 1):
        if re.search(r"\bfrom home\b", line):
            assert "<home" in line or "home (" in line or "home `" in line, f"{name}:{number}: {line}"
        if re.search(r"\bthe trunk\b", line):
            assert "<trunk" in line or "trunk `" in line or "trunk (" in line, f"{name}:{number}: {line}"


def test_bookkeeping_commits_stage_the_whole_roadmap_folder() -> None:
    # tick, set gate, auto-tick, manifest and every status change rewrite docs/roadmap/<slug>.you.md too
    files = sorted((ROOT / "skills").glob("*/SKILL.md")) + sorted((ROOT / "references").glob("*.md"))
    alone = [
        f"{path.relative_to(ROOT).as_posix()}: {line.strip()[:80]}"
        for path in files for line in path.read_text(encoding="utf-8").splitlines()
        if re.search(r"git add [^&]*docs/roadmap/<slug>\.md", line)
    ]
    assert not alone, alone


def test_capture_invokers() -> None:
    # the memory command runs after each wave and at the close: run and done, and the tail
    for name in ("run", "done"):
        assert "memory show" in command_text(name), f"{name} runs the memory command"
    assert "memory show" in reference("tail.md"), "the tail runs the memory command"
    for name in ("intake", "setup", "plan", "manifest", "status", "tune"):
        assert "memory show" not in skill_text(name), f"only run and done run the memory command, not {name}"


GENERAL_RULE = (
    "A command you can run is run when it is safe and proposed with `yes` when it carries a warning; it is printed"
    " for the user to type only when it needs the user's hands (a login, a secret, a browser)."
)


@pytest.mark.parametrize("name", OPENED)
def test_every_command_states_the_fix_rule_once(name: str) -> None:
    flat = " ".join(command_text(name).split())  # for run: the core, then every run reference file
    assert flat.count(GENERAL_RULE) == 1, name
    # the run's `## 1. ` stands in run-start.md, after the whole core: its preamble ends at `## Index`
    first = " ".join(skill_text("run").split()) if name == "run" else flat
    end = "## Index" if name == "run" else "## 1. "
    assert first.count(GENERAL_RULE) == 1, f"{name}: the rule stands in the file the command opens"
    assert first.index(GENERAL_RULE) < first.index(end), f"{name}: the rule sits in the preamble"


def test_plugin_description_names_the_three_commands() -> None:
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    for phrase in ("/roadmap:intake", "/roadmap:run", "/roadmap:done", "dashboard"):
        assert phrase in manifest["description"], phrase


# the retired kickoff kind for other repositories must not come back: those items are slices now
RETIRED_KICKOFF = "kickoff other-repo"
RETIRED_KICKOFF_DIR = "docs/roadmap/kickoffs"


def test_run_text_covers_cross_repo() -> None:
    text = run_text()
    for needle in ("repos_named", "approved-repos", "Waiting on you", "done <gate>", 'cd "<home of that repo>" &&', "never writes a state file in another repository"):
        assert needle in text, needle
    assert RETIRED_KICKOFF not in text and RETIRED_KICKOFF_DIR not in text


def test_setup_text_triages_other_repo_items_as_slices() -> None:
    text = skill_text("setup")
    assert "repos add" in text
    assert RETIRED_KICKOFF not in text
    intake = skill_text("intake")  # the triage moved to intake
    assert "`other:<repo>` items are slices" in intake
    assert "kind is `slice` whenever it names a slice" in intake
    assert RETIRED_KICKOFF not in intake


def test_status_and_done_know_repos() -> None:
    assert "repo" in section(skill_text("status"), "## 3. Report")
    assert "per repository" in skill_text("done")


# ---------------------------------------------------------------- repository-wide wording rules

# Shapes, not words: an address, a drive or user path, a path into one user's Claude config.
FORBIDDEN_RX = [re.compile(p) for p in (
    r"[\w.+-]+@[\w-]+\.[\w.-]+", r"(?<![\w\\])[A-Za-z]:(?:\\{1,2}|/)(?=\w)", r"/Users/[A-Za-z]", r"/home/[a-z]",
)]
FORBIDDEN = ["$HOME/.claude", "~/.claude/skills"]
EMAIL_OK = ("git@github.com",)
# a slash command: `/<plugin>:<skill>` anywhere, `/<name>` inside a code span
NAMESPACED_RX = re.compile(r"(?<![\w./~-])/([a-z][a-z0-9-]*):([a-z][a-z0-9-]*)?")
BARE_COMMAND_RX = re.compile(r"`/([a-z][a-z0-9-]*)(?=[` ])")
# the namespace of the example memory command the install skill offers
EXAMPLE_NAMESPACES = {"notes"}
# `git config <key>` with a key outside roadmap's own and git's
FOREIGN_CONFIG_RX = re.compile(r"git config (?:--[\w-]+ )*`?(?!roadmap\.|user\.|core\.)[a-z][\w-]*\.[a-z]")


def shipped_docs() -> List[Path]:
    return skill_files() + reference_files() + [ROOT / ".claude-plugin" / "plugin.json"]


def marketplace_skills() -> Dict[str, set]:
    """Each plugin of this marketplace and the skills it ships."""
    return {p.name: {s.name for s in (p / "skills").iterdir() if s.is_dir()}
            for p in sorted((REPO / "plugins").iterdir()) if (p / "skills").is_dir()}


def unknown_commands(line: str, skills: Dict[str, set]) -> List[str]:
    """Slash commands on the line that are not a skill of this marketplace."""
    bad = [f"/{ns}:{name}" for ns, name in NAMESPACED_RX.findall(line)
           if (ns not in skills and ns not in EXAMPLE_NAMESPACES) or (ns in skills and name and name not in skills[ns])]
    bad += [f"/{cmd}" for cmd in BARE_COMMAND_RX.findall(line) if cmd not in skills.get(cmd, set()) | {"clear"}]
    return bad


def test_no_forbidden_strings() -> None:
    skills = marketplace_skills()
    hits: List[str] = []
    for path in shipped_docs():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            where = f"{path.relative_to(ROOT).as_posix()}:{number}"
            scrubbed = line
            for ok in EMAIL_OK:
                scrubbed = scrubbed.replace(ok, "")
            hits += [f"{where}: {rx.pattern}" for rx in FORBIDDEN_RX if rx.search(scrubbed)]
            hits += [f"{where}: {lit}" for lit in FORBIDDEN if lit in line]
            hits += [f"{where}: no such command {cmd}" for cmd in unknown_commands(line, skills)]
            if FOREIGN_CONFIG_RX.search(line):
                hits.append(f"{where}: a git config key outside roadmap.")
    assert not hits, hits


@pytest.mark.parametrize("name", OPENED)
def test_every_skill_loads_shared_rules(name: str) -> None:
    lines = skill_text(name).splitlines()
    assert lines.count(SHARED_RULES) == 1, "the shared-rules line, exactly once"
    assert lines.count(INTERPRETER) == 1, "the interpreter line, exactly once"
    body = lines[lines.index("---", 1) + 1:]
    opening = [line for line in body if line.strip()][:4]
    assert opening[0].startswith("# /roadmap:"), "the one-line purpose comes first"
    assert opening[1:] == [SHARED_RULES, INTERPRETER, STATE_LINE], "the pinned lines open the skill"


INVOCATION = re.compile(r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/roadmap_state\.py" --data "\$\{CLAUDE_PLUGIN_DATA\}" ')
RUNS_STATE = re.compile(r"python\S*\s+\S*roadmap_state\.py")
SIBLING_SCRIPT = re.compile(r"python\S*\s+\S*(gitstate|wiki_compile|wiki_init|wiki_lint|newnote)\.py")


def test_state_tool_invocation_form() -> None:
    bad: List[str] = []
    for path in skill_files() + [ROOT / f for f in RUN_FILES if f != RUN_CORE]:  # the run's moved text too
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            where = f"{path.parent.name}:{number}: {line.strip()[:90]}"
            if line == STATE_LINE:
                continue
            if RUNS_STATE.search(line) and not INVOCATION.search(line):
                bad.append(where)
            if SIBLING_SCRIPT.search(line) or "$HOME" in line:
                bad.append(where + " (a sibling plugin's script goes through the passthrough)")
    assert not bad, bad


def test_references_use_state_alias() -> None:
    bad: List[str] = []
    for path in reference_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "${CLAUDE_PLUGIN" in line or "roadmap_state.py" in line:
                bad.append(f"{path.name}:{number}: {line.strip()[:90]}")
    assert not bad, bad
    for path in skill_files():
        assert path.read_text(encoding="utf-8").splitlines().count(STATE_LINE) == 1, path.parent.name


def fenced_lines(text: str) -> List[str]:
    out: List[str] = []
    fenced = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            out.append(line)
    return out


def test_posix_shell_only() -> None:
    bad: List[str] = []
    for path in skill_files() + reference_files():
        for line in fenced_lines(path.read_text(encoding="utf-8")):
            lowered = line.lower()
            if "powershell" in lowered or "$env:" in lowered or "cmd /c" in lowered or line.rstrip().endswith(" `"):
                bad.append(f"{path.relative_to(ROOT).as_posix()}: {line.strip()[:90]}")
    assert not bad, bad


@pytest.mark.parametrize("name", OPENED)
def test_frontmatter_kept(name: str) -> None:
    assert frontmatter(skill_text(name))["disable-model-invocation"] == "true"


def never_section(text: str) -> str:
    heading = next(line for line in text.splitlines() if re.match(r"^## (\d+\. )?Never$", line))
    return section(text, heading)


@pytest.mark.parametrize("name", COMMANDS)
def test_never_lists_name_new_commands(name: str) -> None:
    never = never_section(skill_text(name))
    assert "Invoke `/roadgit`" in never, name
    skills = marketplace_skills()
    named = [cmd for line in never.splitlines() for cmd in unknown_commands(line, skills)]
    assert not named, f"{name}: the Never list names a command no plugin ships: {named}"


def sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.:;])\s+(?=[A-Z`])", " ".join(text.split())) if s.strip()]


def test_always_asked_questions_survive() -> None:
    done = skill_text("done")
    release = section(done, "## 3. Release, per repository")
    asked = [s for s in sentences(release) if "asked every time" in s]
    assert asked and "may deploy your live site" in release[:release.index("asked every time")], \
        "the release question is asked every time"
    never = never_section(done)
    never_asked = [s for s in sentences(never) if "asked every time" in s]
    assert any("Release" in s or "release" in s for s in never_asked) or "Release without" in never
    assert any("failing" in s for s in never_asked), "the failing-check merge is asked every time"
    for sentence in asked + never_asked:
        assert "standing go" not in sentence and "even under" not in sentence, sentence


# ---------------------------------------------------------------- paths an agent cannot know

PYTHON_ON_A_PATH = re.compile(r"\bpython3?\s+(\"?[$<~/\\\w][^\s`]*\.py\b|\"<script>\")")


def test_reference_commands_never_need_another_file() -> None:
    """A reference file never tells its reader to run a script by a path it has to find elsewhere:
    the state tool is `STATE` (or `$state` in a kickoff the tool renders), a sibling plugin's
    script goes through the passthroughs, and the only script path a kickoff names is one the
    state tool fills in."""
    bad: List[str] = []
    for path in reference_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in PYTHON_ON_A_PATH.finditer(line):
                if match.group(1) != '"$wiki_script"':
                    bad.append(f"{path.name}:{number}: {match.group(0)}")
            if re.search(r"skills/[\w-]+/(skills/[\w-]+/)?SKILL\.md", line):
                bad.append(f"{path.name}:{number}: names another skill's file by path")
    assert not bad, bad


@pytest.mark.parametrize("name", KICKOFFS)
def test_every_kickoff_says_how_its_recipient_gets_the_command(name: str) -> None:
    """A subagent never saw a skill body, so `STATE` means nothing to it: the kickoff the state
    tool renders carries every command in full, and says so."""
    text = reference(name)
    assert "STATE" not in text, f"{name}: a subagent cannot resolve STATE; the template writes $state"
    assert "filled in" in text, f"{name}: say that its commands come filled in"


def test_librarian_runs_the_compile_skill_through_the_passthrough() -> None:
    text = reference("librarian-kickoff.md")
    assert "$compile_skill" in text and "stays unfilled" in text
    assert "$state wiki compile" in text, "commands shown in another plugin's file run in the passthrough form"
    assert "$state handoff $plan_path" in reference("plan-kickoff.md")
    assert "the full command its kickoff gives" in reference("handoff-block.md")


def test_no_plugin_variable_under_references() -> None:
    hits = [p.name for p in reference_files() if "${CLAUDE_PLUGIN" in p.read_text(encoding="utf-8")]
    assert not hits, hits


@pytest.mark.parametrize("name", ("intake", "tune"))
def test_a_skill_that_reads_another_says_how_to_run_its_commands(name: str) -> None:
    text = " ".join(skill_text(name).split())
    target = "setup" if name == "intake" else "run"
    assert f'`"${{CLAUDE_PLUGIN_ROOT}}/skills/{target}/SKILL.md"`' in text
    assert "its plugin paths stay unfilled" in text and "as `STATE <subcommand>`" in text


@pytest.mark.parametrize("name", OPENED)
def test_every_skill_names_the_references_folder(name: str) -> None:
    assert 'The reference files are in "${CLAUDE_PLUGIN_ROOT}/references"' in skill_text(name)


# ---------------------------------------------------------------- model tiers

MODEL_ROLES = ("triage", "planner", "plan-check", "integrator", "merge-forward", "evaluator",
               "lead", "implementer", "librarian", "reviewer")
# every place a roadmap session starts an Agent itself, and the role whose model it passes there
AGENT_MODEL_SITES = {
    "references/run-loop.md": ("merge-forward",),
    "references/run-dispatch.md": ("lead",),
    "references/run-cut.md": ("integrator",),
    "references/run-wave.md": ("integrator", "librarian"),
    "skills/done/SKILL.md": ("librarian",),
    "skills/intake/SKILL.md": ("triage",),
    "references/planning.md": ("planner",),
}
UNAVAILABLE_MODEL = (
    "If an agent cannot start because the model is not available on this account, stop and say:"
    " `Your plan does not include <alias>. Type /roadmap:install and pick another tier, or \"inherit\" to use"
    " this session's model.`"
)
# a model alias as a word; the short ids a lead writes in its checklist (`opus-5-5`) are not aliases
MODEL_ALIAS_RX = re.compile(r"\b(fable|opus|sonnet|haiku)\b(?!-\d)", re.IGNORECASE)


def doc_files() -> List[Path]:
    return skill_files() + reference_files()


def test_never_pass_a_model_sentences_are_gone() -> None:
    hits = [
        f"{path.relative_to(ROOT).as_posix()}: {phrase}"
        for path in doc_files() for phrase in (
            "Never pass a", "default subagent model", "No `model` argument", "no `model` argument",
            "Pass a `model` argument to an Agent launch", "pass a `model` argument to an Agent launch",
            "a `model` argument on an", "on the default subagent",
        )
        if phrase in " ".join(path.read_text(encoding="utf-8").split())
    ]
    assert not hits, hits


@pytest.mark.parametrize("path, flag", [
    ("references/planning.md", "--model <roles.planner>"),
    ("skills/run/SKILL.md", '--model "<roles.lead>[1m]"'),
])
def test_headless_lines_pass_the_model_flag(path: str, flag: str) -> None:
    lines = doc_text(path).splitlines()
    headless = [i for i, line in enumerate(lines) if "claude -p " in line]
    assert headless, f"{path}: no headless command line"
    for i in headless:
        assert flag in lines[i], f"{path}:{i + 1}: {lines[i].strip()}"
        assert "leave the flag out" in " ".join(lines[i:i + 4]), f"{path}:{i + 1}: says what a null alias does"


@pytest.mark.parametrize("path", ("references/planning.md", "skills/run/SKILL.md", "skills/done/SKILL.md",
                                  "skills/intake/SKILL.md"))
def test_models_show_named_where_agents_start(path: str) -> None:
    assert "models show" in (ROOT / path).read_text(encoding="utf-8"), path


def test_every_agent_launch_names_its_role_model() -> None:
    for path, roles in AGENT_MODEL_SITES.items():
        own = " ".join((ROOT / path).read_text(encoding="utf-8").split()).lower()
        flat = " ".join(doc_text(path).split()).lower()  # a run file: the run skill whole
        for role in roles:
            assert f"pass `model: <roles.{role} from models show>` on this agent call" in own, (path, role)
        assert "pass no `model`" in flat, f"{path}: what a null alias means"


def test_models_reference_lists_every_role_and_the_unavailable_model_sentence() -> None:
    models = reference("models.md")
    rows = {line.split("|")[1].strip().strip("`") for line in models.splitlines() if line.startswith("| `")}
    assert rows == set(MODEL_ROLES), rows ^ set(MODEL_ROLES)
    assert UNAVAILABLE_MODEL in " ".join(models.split())
    assert "Your plan does not include" in models
    for phrase in ("STATE models show", "top_tier", "builder_tier", "inherit", "pass no `model`",
                   "leave the flag out", "[1m]"):
        assert phrase in models, phrase


def test_model_names_live_in_one_place() -> None:
    """`TIER_ALIASES` in settings.py is the one place a model name lives; models.md says so."""
    models = " ".join(reference("models.md").split())
    assert "`TIER_ALIASES` in `scripts/settings.py`" in models and "edit only" in models
    hits = [
        f"{path.relative_to(ROOT).as_posix()}:{number}: {line.strip()[:80]}"
        for path in doc_files() + [ROOT / ".claude-plugin" / "plugin.json"]
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if MODEL_ALIAS_RX.search(line)
    ]
    assert not hits, hits
    for script in sorted((ROOT / "scripts").glob("*.py")):
        text = script.read_text(encoding="utf-8")
        quoted = re.findall(r"[\"'](fable|opus|sonnet|haiku)[\"']", text)
        if script.name == "settings.py":
            assert sorted(quoted) == ["fable", "opus", "sonnet"], quoted
        else:
            assert not quoted, f"{script.name} names a model: {quoted}"


def test_kickoffs_pass_the_subagent_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lead and the planner start subagents: the state tool writes each one's model into
    their kickoff, so neither has to run `models show` itself."""
    lead, planner = reference("lead-kickoff.md"), reference("plan-kickoff.md")
    for placeholder, line_has in (("$implementer_model", "Subagents for implementation"),
                                  ("$reviewer_model", "code-review subagent")):
        assert any(placeholder in line and line_has in line for line in lead.splitlines()), placeholder
    assert lead.splitlines()[0] == "$contract_line", "the evaluators' model rides on the /contract line"
    assert any("$plan_check_model" in line and "builder-check subagent" in line for line in planner.splitlines())
    triage = {"concurrency": 1, "slices": [{"id": "api", "title": "API", "lane": "repo", "depends_on": [],
                                            "plan_after": "", "size": "M", "lead": "agent"}], "gates": []}
    state = rs.init_state("demo", tmp_path, triage)
    values = rs.kickoff_vars(state, tmp_path, "api", None, "main")
    assert values["implementer_model"] == values["reviewer_model"] == 'pass `model: "opus"`'
    assert values["evaluator_model"] == values["plan_check_model"] == 'pass `model: "fable"`'
    assert values["contract_line"] == "", "no /contract line, so no evaluator line"
    rs.apply_set(state, "slice", "api", ["contract=yes"])
    values = rs.kickoff_vars(state, tmp_path, "api", None, "main")
    assert values["contract_line"].endswith('on each evaluator Agent call, pass `model: "fable"`.')
    store = tmp_path / "settings.json"
    store.write_text(json.dumps({"builder_tier": "inherit", "top_tier": "third"}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(store))
    values = rs.kickoff_vars(state, tmp_path, "", None, "main")
    assert values["implementer_model"] == "pass no `model`"
    assert values["evaluator_model"] == 'pass `model: "sonnet"`'


# ---------------------------------------------------------------- agent definitions

AGENTS = ROOT / "agents"
AGENT_FILES = ("implementer.md", "lead.md", "planner.md")
# keys this plugin's definitions may carry, per file; nested keys are checked on their own
AGENT_KEYS = {"implementer.md": {"name", "description", "tools"},
              "lead.md": {"name", "description", "experimental"},
              "planner.md": {"name", "description", "experimental"}}
AGENT_LAUNCH_SITES = {"references/run-dispatch.md": "lead", "references/planning.md": "planner"}


def agent_frontmatter(name: str) -> tuple:
    """(top-level keys -> value, indented lines under each key, body) of one agent definition.
    An indented line belongs to the key above it, so `experimental:` / `cacheTtl:` stay nested."""
    text = (AGENTS / name).read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{name}: no frontmatter"
    _, head, body = text.split("---\n", 2)
    top: Dict[str, str] = {}
    nested: Dict[str, List[str]] = {}
    key = ""
    for line in head.splitlines():
        if not line.strip():
            continue
        if line[0] in " \t":
            assert key, f"{name}: an indented line with no key above it: {line!r}"
            nested.setdefault(key, []).append(line.strip())
            continue
        assert ":" in line, f"{name}: not a key line: {line!r}"
        key, value = (part.strip() for part in line.split(":", 1))
        assert key not in top, f"{name}: {key} twice"
        top[key] = value
    return top, nested, body


def test_agent_folder_holds_the_three_definitions() -> None:
    assert sorted(p.name for p in AGENTS.iterdir()) == sorted(AGENT_FILES)


@pytest.mark.parametrize("name", AGENT_FILES)
def test_agent_definition_frontmatter(name: str) -> None:
    top, nested, body = agent_frontmatter(name)
    assert set(top) == AGENT_KEYS[name], set(top) ^ AGENT_KEYS[name]
    assert top["name"] == name[:-3]
    assert "Started by roadmap commands only" in top["description"]
    body = " ".join(body.split())
    assert "kickoff prompt" in body or "prompt the slice lead gives you" in body
    assert "is your instruction; follow it exactly." in body
    if "experimental" in top:
        assert top["experimental"] == "" and nested == {"experimental": ["cacheTtl: 1h"]}
    else:
        assert nested == {}
    text = (AGENTS / name).read_text(encoding="utf-8")
    assert not MODEL_ALIAS_RX.search(text), f"{name} names a model"
    for key in ("model", "autoCompactWindow", "omitClaudeMd", "permissionMode", "hooks", "mcpServers",
                "initialPrompt", "disallowedTools"):
        assert not re.search(rf"(?m)^\s*{key}\s*:", text), f"{name}: {key}"


def test_implementer_tool_list_is_short_and_safe() -> None:
    top, _, _ = agent_frontmatter("implementer.md")
    tools = [name.strip() for name in top["tools"].split(",")]
    assert tools and all(re.fullmatch(r"[A-Z][A-Za-z]+", name) for name in tools), tools
    assert len(set(tools)) == len(tools)
    assert not any(name.startswith("mcp__") for name in tools)
    assert "Agent" not in tools and "Skill" not in tools
    assert {"Read", "Edit", "Write", "Bash"} <= set(tools), "the shell and the file tools"


def test_agent_names_are_the_state_tools() -> None:
    names = {f"roadmap:{agent_frontmatter(name)[0]['name']}" for name in AGENT_FILES}
    assert names == set(rs.settings.AGENT_TYPES.values())


@pytest.mark.parametrize("path, role", AGENT_LAUNCH_SITES.items())
def test_lead_and_planner_launches_pass_the_agent_type(path: str, role: str) -> None:
    flat = " ".join((ROOT / path).read_text(encoding="utf-8").split())
    sentence = (f"pass `subagent_type: <agents.{role} from models show>`; when it is null, pass no"
                " `subagent_type`.")
    assert sentence in flat, path
    model = flat.lower().index(f"pass `model: <roles.{role} from models show>` on this agent call")
    assert 0 < flat.index(sentence) - model < 300, "the agent type sits beside the model"


def test_no_headless_line_takes_an_agent_type() -> None:
    hits = [f"{path.relative_to(ROOT).as_posix()}:{n}" for path in doc_files()
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if "claude -p " in line and ("subagent_type" in line or "--agent" in line)]
    assert not hits, hits


def test_bypass_mode_is_never_started_from_a_session_without_it() -> None:
    """A headless planner starts only from a session in bypass mode, and intake says what a headless
    slice means before the user agrees to one."""
    planning = flat_text(reference("planning.md"))
    rule = "Lead `headless`: only when this session itself runs in bypass mode. In any other mode, launch its planner as for lead `agent`"
    assert planning.count(rule) == 1 and planning.index(rule) < planning.index("claude -p --model <roles.planner>")
    assert "(headless: `--out`" not in planning, "a re-check and an early planner follow step 3's rule"
    assert planning.count("where step 3 launches") == 2
    intake = flat_text(skill_text("intake"))
    assert ("A question that offers `lead: headless` says what a yes means: that slice's lead runs as a separate"
            " `claude -p` process in bypass mode, so it runs commands on this machine without asking.") in intake


def test_headless_lead_needs_the_users_yes_and_a_bypass_session() -> None:
    """The row holds the user's answer; no plan writes it. A headless lead starts only from a session in
    bypass mode, checked before the lease: a refusal after it would leave a `building` row with no lead."""
    planning = flat_text(reference("planning.md"))
    assert "`STATE set slice <id> plan=<plan> size=<size> lead-id= blocked=`" in planning
    assert "lead=<lead>" not in planning
    assert "`lead` is `$lead`, the user's answer" in flat_text(reference("plan-kickoff.md"))
    assert "so no plan chooses it" in flat_text(reference("handoff-block.md"))
    assert "- a `headless` slice: its lead runs commands" in flat_text(reference("rules.md"))
    start = flat_text(run_file("run-start.md"))
    assert ("While a slice neither merged nor parked has `lead: headless`, it is ok only in bypass mode") in start
    launch = flat_text(section(run_file("run-dispatch.md"), "## 7. Leads — lease first, then launch"))
    rule = "A `lead: headless` slice gets a lease, a launch or a relaunch only when this session itself runs in bypass mode."
    assert launch.index(rule) < launch.index("`STATE set slice <id> lead-id=lead-<id>`")
    # every way back into a run passes the same check: a resume never reaches §2
    assert ("`running`: a resume (§11.2). Judge the `permission mode` row of §2 first, before anything is relaunched:"
            " when it fails, print its line and end the turn.") in start
    run = flat_text(skill_text("run"))
    assert "- a headless slice outside bypass mode (§7);" in run
    # a standing go does not answer it, and a mismatched plan has a way on
    assert "A question that offers `lead: headless` is always asked." in flat_text(skill_text("intake"))
    assert "a `headless` slice, and every question that has no recommended answer" in flat_text(skill_text("go"))
    assert "`ok: false` with a `handoff lead` problem: the row decides" in planning


def test_agent_types_named_only_at_their_launch_sites() -> None:
    """Only the two launch sites and the models reference name `subagent_type`; the lead's own
    sentence lives in the state tool and reaches the lead through its kickoff."""
    have = sorted(path.relative_to(ROOT).as_posix() for path in doc_files()
                  if "subagent_type" in path.read_text(encoding="utf-8"))
    assert have == sorted([*AGENT_LAUNCH_SITES, "references/models.md"])


def test_models_reference_explains_the_agent_definitions() -> None:
    models = " ".join(reference("models.md").split())
    section_text = models[models.index("## Agent definitions"):models.index("## One place for model names")]
    for agent in rs.settings.AGENT_TYPES.values():
        assert f"`{agent}`" in section_text, agent
    for phrase in ("`lean_agents`", "`models show`", "`agents`",
                   "`tools: standard`", "`tools: full`", "`agents/implementer.md`", "pass no `subagent_type`",
                   "`AGENT_TYPES` in `scripts/settings.py`", "never takes an agent type"):
        assert phrase in section_text, phrase


def test_install_asks_lean_agents_in_plain_words() -> None:
    settings_part = " ".join(section(skill_text("install"), "## 3. Settings").split())
    lean = settings_part[settings_part.index("(`lean_agents`)"):settings_part.index("(`memory_command`)")]
    assert ("Roadmap can start its implementers with a short tool list unless their task needs more, and give"
            " slice leads and planners a one-hour prompt cache.") in lean
    assert ("The short list makes an implementer's first request smaller, and the longer cache makes a lead's or"
            " planner's re-reads after a wait cheaper.") in lean
    assert "Both make each agent's first request smaller" not in lean, "untrue for the cache"
    assert "Off starts every agent as before." in lean
    assert lean.index("Turn lean agents on?") < lean.index("Recommended: yes, because")
    assert "A yes writes `lean_agents=on`, a no `lean_agents=off`." in lean
    assert "subagent_type" not in lean and "MCP" not in lean, "the user sees plain words"



# ---------------------------------------------------------------- the memory command

MEMORY_PARAGRAPH = (
    "Run `memory show`. `none`: continue. `slash`: invoke that command once; if it errors, log"
    " `memory command failed: <why>` and continue. `shell`: run `memory run`; report a failure in one line"
    " and continue. The memory command never blocks the run."
)
MEMORY_FILES = ("skills/run/SKILL.md", "references/run-wave.md", "skills/done/SKILL.md", "references/tail.md")


def test_memory_show_only_in_run_done_and_tail() -> None:
    have = sorted(path.relative_to(ROOT).as_posix() for path in skill_files() + reference_files()
                  if "memory show" in path.read_text(encoding="utf-8"))
    assert have == sorted(MEMORY_FILES)


@pytest.mark.parametrize("path", MEMORY_FILES, ids=[f"memory-{p.split('/')[-2 if 'SKILL' in p else -1]}"
                                                    for p in MEMORY_FILES])
def test_memory_command_never_blocks_the_run(path: str) -> None:
    own = " ".join((ROOT / path).read_text(encoding="utf-8").split())
    # the core names the memory command but holds no paragraph: for it, the run skill whole
    flat = " ".join(doc_text(path).split()) if path == RUN_CORE else own
    # the core's tail (§14) that says so stands in references/run-wave.md since the core was shortened
    assert "never blocks the run" in (flat if path == RUN_CORE else own), path
    assert MEMORY_PARAGRAPH in flat, f"{path}: the memory paragraph, word for word"


def test_memory_paragraph_at_each_capture_point() -> None:
    wave = section(run_file("run-wave.md"), "## 13. Wave boundary")
    assert MEMORY_PARAGRAPH in " ".join(wave.split()), "after each wave"
    tail = reference("tail.md")
    step8 = " ".join(tail[tail.index("8. **Capture.**"):tail.index("9. **Release stop.**")].split())
    assert MEMORY_PARAGRAPH in step8 and 'STATE log "captured' in step8, "at the close"
    assert "STATE memory show" in step8 and "STATE memory run" in step8, "a reference file names the full alias"
    orphaned = section(skill_text("done"), "## 2. The orphaned tail")
    assert MEMORY_PARAGRAPH in " ".join(orphaned.split()), "the close /roadmap:done finishes"
    for name in ("run", "done"):
        assert "Run the memory command (`memory show`)" not in command_text(name), f"{name}: placeholder left"


# ---------------------------------------------------------------- the installer

NO_GITHUB = ("Roadmap works with GitHub repositories only. This one has no GitHub remote. Fix: `gh repo create`,"
             " or add the remote, then type `/roadmap:intake` again.")


def test_install_frontmatter() -> None:
    fm = frontmatter(skill_text("install"))
    assert fm["name"] == "install" and fm["disable-model-invocation"] == "true"
    assert len(fm["description"]) > 40


def test_install_text() -> None:
    text = skill_text("install")
    flat = " ".join(text.split())
    for phrase in (
        f"{FULL_STATE} doctor", "superpowers@claude-plugins-official", "openai/codex-plugin-cc",
        "codex@openai-codex", "Type /roadmap:intake", "needs nothing from you", "--permission-mode bypassPermissions",
        "only in a repository you trust", "whether it worked", f"{FULL_STATE} settings show",
        f"{FULL_STATE} settings set", f"{FULL_STATE} models show", f"{FULL_STATE} memory run",
        "The board works but no browser could be opened", "Codex never blocks the install",
        "roadmap asks you every time before it releases that trunk to main;",
        "when you build on main itself, each slice merges into main as it finishes.",
    ):
        assert phrase in flat, phrase
    assert flat.count("Recommended:") >= 5, "the five settings questions each carry a recommendation"
    order = [text.index(h) for h in ("## 1. Checks", "## 2. Plugins", "## 3. Settings", "## 4. Close", "## Re-entry")]
    assert order == sorted(order), "checks, plugins, settings, close, in that order"
    assert "CLAUDE_CODE_SUBAGENT_MODEL" not in text, "the 1M window needs no environment variable"


def test_install_checks_propose_fixes_one_at_a_time() -> None:
    """Several fixes to propose: one per message, each recommended with its reason, all before
    the plugins step."""
    checks = " ".join(section(skill_text("install"), "## 1. Checks").split())
    assert ("When more than one failure has a fix that is a command to propose with `yes`, ask them one per"
            " message, each with a `Recommended:` line and its reason") in checks
    assert "finish them all before step 2." in checks


def test_install_board_failure_in_plain_words_with_its_fix() -> None:
    checks = " ".join(section(skill_text("install"), "## 1. Checks").split())
    line = checks[checks.index("`The board did not work:"):]
    assert line.startswith("`The board did not work: <what failed, in plain words>. Fix: type /roadmap:install again;")
    assert "report the board's address" in line and "never the raw script message alone" in line


def test_install_memory_shell_is_roadmaps_shell() -> None:
    memory = section(skill_text("install"), "## 3. Settings")
    assert "A shell command runs in the same shell roadmap uses (Git Bash on Windows)." in memory


OWNER_MEMORY_QUESTION = (
    "Roadmap already generates its own LLM wiki inside each repo. It is always on for the agents and needs nothing"
    " from you. Do you also keep a memory system outside the repo, such as your own notes or an Obsidian vault? If"
    " so, type the command you would normally run, for example a skill such as `/notes:save` or a shell command,"
    " and roadmap's agents will run it for you after each wave and at the close."
)


def test_install_memory_question_in_the_owners_words() -> None:
    settings_part = section(skill_text("install"), "## 3. Settings")
    memory = " ".join(settings_part[settings_part.index("(`memory_command`)"):].split())
    assert OWNER_MEMORY_QUESTION in memory, "the owner's wording, word for word"
    assert f"{FULL_STATE} memory skills" in memory, "the candidates come from the state tool"
    assert memory.index("memory skills") < memory.index(OWNER_MEMORY_QUESTION), "found before the question is put"
    assert "Skills here that look like one: <candidates>." in memory
    assert "only when `candidates` is not empty" in memory
    assert '"None" writes `memory_command=` (empty); say nothing about it' in memory


def test_install_warns_about_a_user_only_memory_command() -> None:
    """The run invokes a slash memory command through the Skill tool, which refuses a user-only
    skill: the install warns before the command is written, and never tries it once."""
    settings_part = section(skill_text("install"), "## 3. Settings")
    memory = " ".join(settings_part[settings_part.index("(`memory_command`)"):].split())
    warning = memory[memory.index("listed in `user_only`"):]
    for phrase in (
        "<command> is a user-only command: its skill says disable-model-invocation: true, so Claude Code starts it"
        " only when you type it.",
        "every checkpoint would report it as failed.",
        "deleting that line from its SKILL.md lets the agents run it.",
        "Give another command, or keep this one? Recommended: another command, a shell command or a skill without"
        " that line, because this one would fail after every wave.",
        '"Keep": write it and skip the run-once question below',
    ):
        assert phrase in warning, phrase
    assert memory.index("This answer is written only after the checks below") < memory.index("listed in `user_only`")
    assert warning.index("disable-model-invocation") < warning.index("Run <command> once now"), "warned before the trial"


def test_install_codex_is_one_recommended_question() -> None:
    plugins = " ".join(section(skill_text("install"), "## 2. Plugins").split())
    codex = plugins[plugins.index("**Codex**"):]
    assert ("Add Codex? It gives the plan of every large slice and every slice under a contract a second review,"
            " by OpenAI's Codex, before the slice is built." in codex), "Codex reviews the plan"
    assert "each slice's plan" not in codex, "by default Codex reviews only large and contract slices"
    assert codex.index("Add Codex?") < codex.index("Recommended: yes, because") < codex.index("claude plugin marketplace")
    assert "Recommended: no" not in codex
    assert "On a yes, always run the two commands one after the other, whatever the program's facts say" in codex


def test_install_codex_offer_says_what_goes_to_openai() -> None:
    """`codex prompt` sends the slice's spec and plan, the contract skill pastes a contract's text, and Codex may
    read the repository: the offer says so before the user answers, inside the block the user reads."""
    plugins = section(skill_text("install"), "## 2. Plugins")
    block = plugins[plugins.index("Add Codex?"):plugins.index("Recommended: yes, because a second reviewer")]
    assert ("With Codex on, what it reviews goes to OpenAI through your own Codex setup: each reviewed slice's spec"
            " and plan, a contract's text when a slice runs under one, and any file of the repository Codex reads to"
            " check them.") in block
    assert "```" not in block, "the sentence stands inside the question's block"


def test_install_codex_says_what_else_it_needs() -> None:
    """From the doctor's facts (never probed again here): the program, then its login."""
    text = skill_text("install")
    codex = " ".join(section(text, "## 2. Plugins").split())
    codex = codex[codex.index("**Codex**"):]
    assert ("The doctor gives two Codex facts: the plugin (`plugins.codex`), and the `codex` program"
            " (`codex_cli.installed`: on PATH or not; `codex_cli.logged_in`: logged in or not).") in codex
    assert ("Codex also needs the codex program, which roadmap does not install. Fix: install it from"
            " https://github.com/openai/codex, then run codex login in a terminal, with a ChatGPT plan or an OpenAI"
            " API key.") in codex
    assert "Codex is not logged in. Fix: run codex login in a terminal, with a ChatGPT plan or an OpenAI API key." in codex
    assert ("the planner of each large slice and each slice under a contract reports the Codex review as failed"
            " and carries on.") in codex, "Codex reviews only the plans of large and contract slices"
    assert "each planner reports" not in codex
    assert "when it is null, the check could not finish, so print no login line" in codex, "a timeout is unknown"
    assert codex.index("When the plugin is enabled or was just added") < codex.index("Codex also needs")
    assert "codex login status" not in text, "the doctor's facts are used, not probed again"


def test_install_tiers_are_a_yes_on_the_recommended_tier() -> None:
    settings_part = " ".join(section(skill_text("install"), "## 3. Settings").split())
    for question, recommended in (
        ("Judge on top (<top name>)?", "Recommended: yes, because a wrong plan costs more"),
        ("Build on second (<second name>)?", "Recommended: yes, because it builds well from a good plan"),
    ):
        start = settings_part.index(question)
        assert settings_part.index(recommended, start) - start < 40, question
    for other in ("Which tier for the agents that judge? second is today <second name>",
                  "Which tier for the agents that build? third is today <third name>"):
        start = settings_part.index(other)
        assert settings_part.index("Recommended:", start) < settings_part.index("```", start), "the no gets a recommendation"
    assert ("Both tiers apply only to the agents roadmap starts; this session keeps the model you chose. Change them"
            " any time with /roadmap:install.") in settings_part
    assert "write `this session's model` in its place" in settings_part


def test_install_superpowers_from_any_marketplace() -> None:
    plugins = " ".join(section(skill_text("install"), "## 2. Plugins").split())
    assert "A copy from any marketplace counts." in plugins
    assert "`claude plugin enable <id>` with the id it is installed under" in plugins


def test_install_asks_each_setting_once_with_its_reason() -> None:
    settings_part = section(skill_text("install"), "## 3. Settings")
    for key in ("worktree_root", "top_tier", "builder_tier", "lean_agents", "memory_command"):
        assert f"(`{key}`)" in settings_part, key
    recommended = [line.strip() for line in settings_part.splitlines() if line.strip().startswith("Recommended:")]
    assert len(recommended) >= 5
    for line in recommended:
        assert ", because " in line, f"every recommendation gives its reason: {line}"
    # the wiki sentence opens the memory question, before the question is put
    memory = settings_part[settings_part.index("(`memory_command`)"):]
    assert memory.index("needs nothing from you") < memory.index("Do you also keep")


def test_install_superpowers_only_after_a_go() -> None:
    plugins = section(skill_text("install"), "## 2. Plugins")
    ask = plugins.index("Install it now?")
    assert ask < plugins.index("claude plugin install superpowers@claude-plugins-official\n"), "asked before installed"
    assert "Only a yes in the user's own message installs it" in plugins
    codex = plugins[plugins.index("**Codex**"):]
    assert codex.index("Add Codex?") < codex.index("claude plugin marketplace add openai/codex-plugin-cc")
    assert "never blocks" in codex


def test_install_statements_are_not_questions() -> None:
    settings_part = section(skill_text("install"), "## 3. Settings")
    statements = settings_part[settings_part.index("Then two statements, not questions"):]
    for block in ("This folder is inside <synced folder>", "A run starts many agents"):
        start = statements.index(block)
        sentence_block = statements[start:statements.index("```", start)]
        assert "?" not in sentence_block, block


def test_install_reruns_safely() -> None:
    reentry = section(skill_text("install"), "## Re-entry")
    assert "safe to run again; shows current values and asks only what you want to change" in " ".join(
        reentry.split()).lower()


def test_install_close_printed_once_as_written() -> None:
    """Once, as written, nothing before it; the worktree folder as stored; Re-entry prints its own line."""
    text = skill_text("install")
    close = " ".join(section(text, "## 4. Close").split())
    assert ("Print the block below exactly as written, once, with the five values filled in. Nothing comes before"
            " it:") in close
    assert "  Lean agents:      <lean_agents>" in section(text, "## 4. Close")
    assert "a worktree folder of `~/worktrees` stays `~/worktrees`, never the expanded path." in close
    assert [line for line in fenced_lines(text) if "Roadmap is set up." in line] == ["Roadmap is set up."]
    reentry = " ".join(section(text, "## Re-entry").split())
    assert "as the close does" not in reentry
    assert "under the line `Current settings:` (never `Roadmap is set up.`, which only the close prints)" in reentry


def test_install_close_ends_with_intake() -> None:
    close = section(skill_text("install"), "## 4. Close")
    fenced = [line for line in fenced_lines(close) if line.strip()]
    assert fenced[-1].startswith("Type /roadmap:intake"), "the close ends by naming the next command"


SUPERPOWERS_STOP = ("Roadmap needs the superpowers plugin, and it is not installed or not enabled. Fix: type"
                    " /roadmap:install, or run <plugins.superpowers.fix> and restart Claude Code.")


@pytest.mark.parametrize("name", ("intake", "plan", "tune"))
def test_superpowers_checked_before_anything_else(name: str) -> None:
    """The first state command is `plugins`; a missing superpowers stops there, before any state
    file is read or written. A plugin list that cannot be read stops nothing."""
    text = skill_text(name)
    calls = [m.start() for m in re.finditer(re.escape(FULL_STATE) + " (?!<subcommand>)", text)]
    first = text.index(f"{FULL_STATE} plugins\n")
    assert calls and calls[0] == first, f"{name}: plugins is the first state command"
    where = section(text, "## 1. Where are we")
    assert f"{FULL_STATE} plugins" in where
    assert SUPERPOWERS_STOP in where.splitlines(), "the stop line, word for word, on a line of its own"
    flat = " ".join(where.split())
    assert ("`plugin_list.ok` false: the plugin list could not be read, so nothing is known; continue. Otherwise,"
            " `plugins.superpowers.enabled` false: say this line and stop.") in flat


@pytest.mark.parametrize("name", ("intake", "setup"))
def test_intake_and_setup_stop_without_github(name: str) -> None:
    text = skill_text(name)
    assert "GitHub repositories only" in text
    assert NO_GITHUB in text.splitlines(), "the line, word for word, on a line of its own"
    assert "`github_remote` false" in text
    if name == "intake":
        assert text.index(NO_GITHUB) < text.index("## 2. Two doors"), "checked before any work starts"


# ---------------------------------------------------------------- /roadmap:next and the recovery wording

HOOK_ENTRY = ('python3 "${CLAUDE_PLUGIN_ROOT}/hooks/roadmap-open.py" 2>/dev/null'
              ' || python "${CLAUDE_PLUGIN_ROOT}/hooks/roadmap-open.py"')


def test_next_frontmatter() -> None:
    fm = frontmatter(skill_text("next"))
    assert fm["name"] == "next" and fm["disable-model-invocation"] == "true"
    assert len(fm["description"]) > 40
    assert "${user_config" not in skill_text("next"), "the probe stub is gone"
    assert fm["description"].startswith("The command for when you are lost. "), \
        "/roadmap:intake is the one command to remember (README); next is for when you are lost"
    assert "command to remember" not in fm["description"]


def test_next_text() -> None:
    text = skill_text("next")
    flat = " ".join(text.split())
    for phrase in (
        f"{FULL_STATE} next", "--permission-mode bypassPermissions", "Nothing is lost",
        "The board is not running. Open it?", "board start", "at most twelve lines",
        "Type <next.command> in <next.folder>.", "Type <resume.command> in <resume.folder>.",
        "The last session stopped before it finished. Nothing is lost.",
        "<title> has been quiet for <quiet_minutes> minutes; /roadmap:run checks on it.",
        "Type /roadmap:run in <next.folder>, in a session started with claude --permission-mode bypassPermissions.",
        "none; next is stateless",
    ):
        assert phrase in flat, phrase
    order = [flat.index(p) for p in ("1. `where`", "2. What you do now", "3. When `interrupted`", "4. The one command",
                                     "5. When `board.offer`")]
    assert order == sorted(order), "the five parts of the next answer, in order"


def test_next_board_offer_is_recommended() -> None:
    flat = " ".join(skill_text("next").split())
    offer = flat[flat.index("`The board is not running. Open it?`"):]
    assert offer.index("Recommended: yes, because ") < offer.index("end the turn")


def test_next_runs_only_the_brief_and_the_board() -> None:
    """Next reads: the state tool commands it names are `next` and, on a yes, `board start`."""
    text = skill_text("next")
    subcommands = {m.group(1).strip() for m in re.finditer(re.escape(FULL_STATE) + r" ([a-z][a-z -]*)", text)}
    assert subcommands == {"next", "board start"}, subcommands
    never = never_section(text)
    assert "Invoke `/roadgit`" in never and "Type a command for the user" in never


def test_next_offers_the_go_only_where_the_command_runs() -> None:
    """The go is offered only when the session is in the command's folder and,
    for a run, unattended; elsewhere the command and folder only; never by itself."""
    text = skill_text("next")
    go = " ".join(section(text, "## 3. The go, only in the folder the command needs").split())
    for phrase in (
        "`here`", "`unattended`", "print the command and its folder only (§2) and never offer to continue",
        "say go and I continue here", "On go, yes or approved in the user's own message",
        "exactly as if the user had typed the command", "`/roadmap:done` asks its release question itself",
        "a go given here never answers it",
        "It never approves the release to main; /roadmap:done asks that itself.",
        "It is not the release approval: /roadmap:done asks its release question itself.",
    ):
        assert phrase in go, phrase
    fenced = [line.strip() for line in fenced_lines(section(text, "## 3. The go, only in the folder the command needs")) if line.strip()]
    assert fenced == ["Type <next.command> in <next.folder>, or say go and I continue here."], fenced
    never = " ".join(never_section(text).split())
    assert "Continue into a command without a go, yes or approved in the user's own message" in never
    assert "or when §3 offers no go" in never
    assert "never continues by itself" in frontmatter(text)["description"]


def test_next_offers_no_go_while_a_run_may_be_live() -> None:
    """`maybe_live`: a lead still shows a fresh sign of life, so no resume line, no go, no `say go`
    line; the user looks at the other terminal or /roadmap:status first."""
    text = skill_text("next")
    flat = " ".join(text.split())
    assert "`interrupted`, `maybe_live`, `resume`" in flat
    say = " ".join(section(text, "## 2. Say it, in at most twelve lines").split())
    for phrase in (
        "When `maybe_live` is true instead", "print no resume line", "look at the other terminal or at /roadmap:status",
        "type /roadmap:run only if no other session is running it", "§3 offers no go",
    ):
        assert phrase in say, phrase
    go = " ".join(section(text, "## 3. The go, only in the folder the command needs").split())
    assert go.index("When `maybe_live` is true, never offer the go") < go.index("Otherwise, offer the go in two cases")
    assert "Print line 4 of §2 as `Type <next.command> in <next.folder>.` and no `say go` line." in go


def test_next_run_go_falls_back_on_the_session_own_judgement() -> None:
    """A session started with `--permission-mode bypassPermissions` and no configured default:
    `go` is false, so the session judges its own mode the way run's preflight row does."""
    go = " ".join(section(skill_text("next"), "## 3. The go, only in the folder the command needs").split())
    for phrase in (
        "`here` is true, the command is `/roadmap:run` and `go` is false: judge your own session's permission"
        " mode exactly as run's preflight row `permission mode` does.",
        "When your session cannot prompt per tool (bypass or auto-approve), treat `go` as true and offer it;"
        " the run's own preflight checks again.",
        "When it can prompt, or you cannot tell, print the plain `Type /roadmap:run in <next.folder>, in a session"
        " started with claude --permission-mode bypassPermissions.` line of §2 and offer nothing.",
    ):
        assert phrase in go, phrase
    run = " ".join(run_text().split())
    assert ("`permission mode` — ok only when your session cannot prompt per tool (bypass or auto-approve)"
            in run), "the judgement next borrows is run's own preflight row"


def test_next_continues_through_the_command_skill_file() -> None:
    """A user-only skill cannot be started with the Skill tool, so a go opens its SKILL.md and maps
    its plugin paths the way intake and tune do."""
    flat = " ".join(skill_text("next").split())
    assert '`"${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md"`' in flat
    assert "the Skill tool refuses them" in flat
    assert "plugin paths stay unfilled there" in flat and "as `STATE <subcommand>`" in flat
    assert "in the references folder named at the top of this skill" in flat


def test_rules_count_a_go_to_next_as_typing_run() -> None:
    standing = " ".join(section(reference("rules.md"), "## The standing go").split())
    assert "given to `/roadmap:next` when it offers to continue into `/roadmap:run` counts as typing it" in standing


def test_done_release_question_says_what_changes() -> None:
    done = skill_text("done")
    lines = [line.strip() for line in done.splitlines()]
    assert "Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?" in lines
    assert "Release <k> repositories. Each push to main may deploy a live site. Go?" in lines
    assert "deploys to production?" not in done
    git_rules = " ".join(reference("git-rules.md").split())
    for question in ("Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?",
                     "Release <k> repositories. Each push to main may deploy a live site. Go?"):
        assert f"`{question}`" in git_rules, f"git-rules.md quotes done's release question word for word: {question}"
    assert "deploys to production" not in git_rules
    release = " ".join(section(done, "## 3. Release, per repository").split())
    assert ("This question is asked every time, however this command started (typed, or continued from"
            " `/roadmap:next` on a go), and no earlier approval covers it.") in release


def test_done_release_no_answer_names_every_go_answer() -> None:
    """The sentence saying what leaves the roadmap at `merged` names every answer the go step
    accepts, so a user told to answer yes is not told that only go releases."""
    release = " ".join(section(skill_text("done"), "## 3. Release, per repository").split())
    step = re.search(r"\*\*On ([^*]+)\*\* in the user's own message", release)
    assert step, "the release section has no **On go / ...** step"
    accepted = [answer.strip() for answer in step.group(1).split("/")]
    assert "yes" in accepted, accepted
    sentence = re.search(r"Nothing is marked `released` yet: ([^.]*leaves the roadmap at `merged`)", release)
    assert sentence, "the release section has no sentence saying what leaves the roadmap at `merged`"
    missing = [a for a in accepted if not re.search(rf"\b{re.escape(a)}\b", sentence.group(1))]
    assert not missing, f"{sentence.group(1)!r} does not name {missing}"


def test_lead_kickoff_sign_of_life() -> None:
    lead = " ".join(reference("lead-kickoff.md").split())
    assert ("At least every 15 minutes while you work, save your checklist (`$worktree/tasks/roadmap/$id.md`)"
            " with the current step; the orchestrator reads its change time as your sign of life.") in lead


READ_RULE = "Read a file over 400 lines with `offset` and `limit` after a search, never whole and never through `cat` or `sed`."
ADVISOR_OFF = "If an advisor tool is offered to you, do not call it:"
IMPLEMENTER_ADVISOR = f"{ADVISOR_OFF} your lead reviews your work."


def test_lead_kickoff_hands_each_implementer_its_task_only() -> None:
    lead = " ".join(reference("lead-kickoff.md").split())
    where = lead[lead.index("Where you work"):lead.index("What you build")]
    assert f"- {READ_RULE}" in where, "the lead's own rule"
    subagents = lead[lead.index("- Subagents for implementation at your discretion"):lead.index("- Commit at every green")]
    assert ("Each implementer's prompt carries the plan's absolute path and the line range of its task, or of each of its"
            " tasks (or the task's text itself when it is short): never the spec and never the whole plan.") in subagents
    clause = re.search(r"Put this line in each implementer's prompt: \"([^\"]+)\"", subagents)
    assert clause and clause.group(1).startswith(f"{READ_RULE} {IMPLEMENTER_ADVISOR} "), \
        "the reading rule and the advisor rule reach the implementer"
    assert "$" not in READ_RULE + IMPLEMENTER_ADVISOR, "plain text, not behind lean_agents"


def test_planner_kickoff_heads_each_task_for_a_line_range() -> None:
    step4 = next(line for line in reference("plan-kickoff.md").splitlines() if line.startswith("4. "))
    assert ("Head each task of the plan `### Task <n>: <name>`, one heading per task, so a lead can hand an"
            " implementer the line range of one task; each task names the section of the spec it needs.") in step4
    assert step4.index("one heading per task") < step4.index("$tools_line"), "always on, before the lean line"


def test_planner_kickoff_advisor_rules() -> None:
    step7 = next(line for line in reference("plan-kickoff.md").splitlines() if line.startswith("7. "))
    assert f"{ADVISOR_OFF} your plan is checked before it is built, by the builder check and the Codex review where they run." in step7
    assert ("on its Agent call, $plan_check_model; put this line in its prompt: \""
            f"{ADVISOR_OFF} you are the check.\"") in step7


def test_lead_kickoff_advisor_rules() -> None:
    lead = " ".join(reference("lead-kickoff.md").split())
    finish = lead[lead.index("Finish 1."):lead.index("Stop list")]
    assert ("The code-review subagent: on its Agent call, $reviewer_model. Put this line in its prompt:"
            f" \"{ADVISOR_OFF} you are the review.\"") in finish
    stop = lead[lead.index("Stop list"):]
    assert ("If an advisor tool is offered to you, call it at two moments only: when you are stuck on a stop-list"
            " case, and before your lead report.") in stop
    assert lead.count("advisor tool") == 3, "the lead's own rule, its implementers' and its reviewer's"


def test_librarian_kickoff_advisor_rule() -> None:
    librarian = " ".join(reference("librarian-kickoff.md").split())
    assert f"- {ADVISOR_OFF} your work is filed pages, and the lint checks them." in librarian


def test_contract_evaluator_advisor_rule() -> None:
    text = (REPO / "plugins" / "contract" / "agents" / "evaluator.md").read_text(encoding="utf-8")
    body = " ".join(text.split("---\n", 2)[2].split())
    assert f"- {ADVISOR_OFF} you are the independent check." in body


def test_roles_that_keep_the_advisor_are_told_nothing() -> None:
    """Triage, the integrator and merge-forward keep the advisor: their text never names it
    ("advisory" is a gate kind, so the match is on "advisor tool")."""
    for text, name in ((reference("integrator-kickoff.md"), "integrator-kickoff.md"),
                       (reference("cut-kickoff.md"), "cut-kickoff.md"),
                       (reference("merge-forward-kickoff.md"), "merge-forward-kickoff.md"),
                       (skill_text("intake"), "intake")):
        assert "advisor tool" not in text.lower(), name


def test_readme_names_the_machine_wide_advisor_switch() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    line = next(line for line in readme.splitlines() if line.startswith("**Tokens spent where they count.**"))
    assert "`CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` turns the advisor off for every session on a machine." in line


def _lean_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """The test settings with lean_agents set; every other key at its default."""
    store = tmp_path / "lean-settings.json"
    store.write_text(json.dumps({**rs.settings.DEFAULTS, "lean_agents": value}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(store))


@pytest.mark.parametrize("lean", ["off", "on"])
def test_lead_kickoff_busy_until_for_lead_and_implementers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           lean: str) -> None:
    """The rendered lead kickoff: the 15-minute line stays, the lead writes `busy-until` before a
    long command, and the line it puts in each implementer's prompt says the same, after the
    reading rule and the advisor rule (always on); with
    lean_agents on, that line also says what to do on a missing tool."""
    _lean_agents(tmp_path, monkeypatch, lean)
    triage = {"concurrency": 1, "slices": [{"id": "api", "title": "API", "lane": "repo", "depends_on": [],
                                            "plan_after": "", "size": "M", "lead": "agent"}], "gates": []}
    state = rs.init_state("demo", tmp_path, triage)
    worktree = (tmp_path / "wt").as_posix()
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md", f"worktree={worktree}", "branch=feature/api"])
    text = " ".join(rs.render_kickoff("lead", state, tmp_path, "api", {}, "main", "").split())
    checklist = f"{worktree}/tasks/roadmap/api.md"
    assert "$" not in text
    assert (f"At least every 15 minutes while you work, save your checklist (`{checklist}`) with the current"
            " step; the orchestrator reads its change time as your sign of life.") in text
    assert ("Before a command expected to run longer than 15 minutes (a full test suite, a long build), write the"
            " line `busy-until: <ISO minute>` into your checklist, the local minute it should be done by"
            " (`YYYY-MM-DDTHH:MM`): the orchestrator counts you alive until that minute, for at most 120 minutes"
            " after that checklist write.") in text
    clause = re.search(r"Put this line in each implementer's prompt: \"([^\"]+)\"", text)
    assert clause, "the lead is given a line to pass to its implementers"
    assert clause.group(1) == (
        f"{READ_RULE} {IMPLEMENTER_ADVISOR} Before a command expected to run longer than 15 minutes, write the line `busy-until: <ISO minute>` into"
        f" `{checklist}`, the local minute it should be done by (`YYYY-MM-DDTHH:MM`); it counts for at most 120"
        " minutes after that write."
        + (" If you need a tool you do not have, stop and say which one; do not work around it." if lean == "on" else "")
    )
    subagents = text[text.index("- Subagents for implementation at your discretion"):text.index("- Commit at every green")]
    assert clause.group(0) in subagents, "the clause sits with the implementer instructions"


def run_watchdog_section(run: str, start: str, end: str) -> str:
    """The run skill's text from the line starting with `start` up to the line starting with `end`. Pass the
    run file that holds `start`: when the heading `end` is in another file, the text runs up to this file's next
    heading, or its end."""
    lines = run.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith(start))
    last = next((i for i in range(first + 1, len(lines)) if lines[i].startswith(end)), None)
    if last is None and end.startswith("#"):
        last = next((i for i in range(first + 1, len(lines)) if lines[i].startswith(("## ", "### "))), len(lines))
    if last is None:
        raise ValueError(f"no line starts with {end!r} after {start!r}")
    return " ".join(" ".join(lines[first:last]).split())


def test_run_skill_ladder_runs_on_stale_and_dead_lines() -> None:
    run = run_text()
    assert "strikes" not in run
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "## A lead's report")
    for line in ("`stale id=<id> age=<n>m`", "`dead id=<id> age=<n>m`", "`heartbeat id=<id> age=<n>m`",
                 "`done id=<id> status=merged|pr-open`", "`gone id=<id>`", "`error <text>`"):
        assert line in watchdog, line
    assert "repeated once every 30 minutes" in watchdog and "A slice that is working prints nothing." in watchdog
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    assert "**`stale`** is the nudge, sent once per stage" in ladder
    assert "A repeated `stale` line inside the same stage (one every 30 minutes) needs no second nudge." in ladder
    assert "**`dead`** (the age passed twice `stale-after`) is the relaunch" in ladder
    assert "note the line's `age`" not in ladder and "are ignored while their `age`" not in ladder
    assert "drops the dead lead's stage, the time of its last line and its signature" in ladder
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "## 12.") + " " + run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.")
    assert "its `dead` line means it died" in resume and "whose `age` reaches" not in resume


def test_run_skill_smoke_does_not_wait_for_a_heartbeat_line() -> None:
    smoke = " ".join(section(run_file("run-start.md"), "## 8. One-slice smoke (first run of a project only)").split())
    assert smoke, "the smoke section is there"
    assert "heartbeat" not in smoke
    assert "the watchdog printed no `dead id=<id>`, `gone id=<id>` or `error` line while the slice built" in smoke


def test_no_document_names_a_model_id() -> None:
    hits = [
        f"{path.relative_to(ROOT).as_posix()}:{number}"
        for path in doc_files()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"\b(fable|opus|sonnet|haiku)-\d", line, re.IGNORECASE)
    ]
    assert not hits, hits


def test_memory_run_gets_a_tool_timeout_above_its_own() -> None:
    assert rs.MEMORY_TIMEOUT_S == 300
    for path in MEMORY_FILES:
        own = (ROOT / path).read_text(encoding="utf-8")
        flat = " ".join((doc_text(path) if path == RUN_CORE else own).split())  # the core runs no memory command
        assert "a timeout of 330000 ms: the command may take up to 300 s" in flat, path


def test_hooks_json_registers_the_reminder_once() -> None:
    """One shell-form entry runs the reminder, one the PreCompact hook: the exec form with `args`
    is not used."""
    compact_entry = ('python3 "${CLAUDE_PLUGIN_ROOT}/hooks/roadmap-compact.py" 2>/dev/null'
                     ' || python "${CLAUDE_PLUGIN_ROOT}/hooks/roadmap-compact.py" 2>/dev/null || true')
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert set(hooks) == {"hooks"} and set(hooks["hooks"]) == {"SessionStart", "PreCompact"}
    entries = [h for group in hooks["hooks"]["SessionStart"] for h in group["hooks"]]
    assert entries == [{"type": "command", "command": HOOK_ENTRY}], entries
    assert "roadmap-open.py" in entries[0]["command"]
    compact = [h for group in hooks["hooks"]["PreCompact"] for h in group["hooks"]]
    assert compact == [{"type": "command", "command": compact_entry}], compact
    assert "roadmap-compact.py" in compact[0]["command"] and compact[0]["command"].endswith(" || true")
    assert (ROOT / "hooks" / "roadmap-open.py").is_file()
    assert (ROOT / "hooks" / "roadmap-compact.py").is_file()
    assert sorted(p.name for p in (ROOT / "hooks").iterdir() if p.is_file()) == [
        "hooks.json", "roadmap-compact.py", "roadmap-open.py"]


def test_run_skill_relaunches_through_the_subcommand() -> None:
    run = run_text()
    flat = " ".join(run.split())
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    assert "1. `STATE relaunch <id> --cause stalled`." in ladder
    # no line sets relaunches by hand, and none counts them itself
    assert not re.search(r"relaunches=", run), "relaunches is the script's to write"
    assert "relaunches=<n+1>" not in run and "`relaunches` +1" not in run
    assert not re.search(r"set slice <id>[^`\n]*\b(relaunches|started=<ISO minute now>)", run)
    assert "you never set `relaunches`, or a relaunch's `started`, yourself" in ladder
    # TaskStop and the bookkeeping commit follow an accepted relaunch, never a refused one
    assert ladder.index("relaunch <id> --cause stalled") < ladder.index("2. `TaskStop` the lead")
    assert "`done_already: true`" in ladder and "Nothing to do." in ladder
    refusal = ladder[ladder.index("an error naming a process"):ladder.index("an error for a third relaunch")]
    assert "Leave the slice as it is (no `TaskStop`, no message, no commit) until its next `dead` line" in refusal
    assert 'the script has written `blocked="third relaunch due"`. It is a stop (§15)' in ladder
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    assert "(`relaunch <id> --cause stalled`, which counts it; the \"you replace a stalled lead\" paragraph)" in resume
    clean = loop_part("The dirty tree (part of section 9)")
    assert "relaunch steps (`relaunch <id> --cause stalled`, which counts it)" in " ".join(clean.split())
    # every relaunch the skill names is one the script has
    parser = rs.build_parser()
    for kind, value in re.findall(r"relaunch <id> --(cause|pause) ([a-z<>-]+)", flat):
        if value.startswith("<"):
            continue
        allowed = rs.RELAUNCH_CAUSES if kind == "cause" else rs.PAUSE_KINDS
        assert value in allowed, (kind, value)
        parser.parse_args(["relaunch", "api", f"--{kind}", value])
    assert "or other than through `relaunch`; set `relaunches`" in flat


def test_run_skill_paused_slices_wait_and_are_probed_again() -> None:
    run = skill_text("run")
    paused = run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.")
    assert "it draws no watchdog line, holds no lead slot, is no stop (§15), and is never listed as blocked" in paused
    assert ("Only those two texts are a pause; any other `blocked` text, one a person wrote that starts with"
            " `paused:` included, is an ordinary block.") in paused
    # the loop, at each monitor expiry, and the resume probe again: due -> relaunched
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "## A lead's report")
    assert "At each monitor expiry, before you re-arm, probe the paused slices (§11.3)." in watchdog
    assert "A paused slice (§11.3) draws no line, however old its heartbeat." in watchdog
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    assert "`paused` rows (status `paused`, listed in `status`'s `paused`)" in resume
    assert "Probe them at once by §11.3, and again at each monitor expiry." in resume
    assert ("**Probe.** At each monitor expiry (§9) and on a resume (§11.2), read the `paused:` line of the `brief`"
            " just read there (§9's `brief --live <this session's lead ids>`, §11.2's `brief --live \"\"`); the probe"
            " runs no `status` of its own.") in flat_text(paused)
    assert ("An entry with `due=true` (its retry minute has come and a lead slot is free) is relaunched with"
            " `relaunch <id> --cause <cause>`") in flat_text(paused)
    dispatch = " ".join(section(run, "## 9. The PM loop").split())
    assert "a paused slice holds none and is listed under `waiting` with its `paused:` text" in dispatch
    # §15: no stop, no quiescence, not in the blocked list of the report
    stops = " ".join(section(run, "## 15. Stops and quiescence").split())
    assert "A pause (§11.3) is not a stop: the run relaunches a paused slice by itself." in stops
    assert "no slice is paused, and nothing can be dispatched without a human" in stops
    assert ("a run whose every lead is paused on a usage limit waits and retries, with the watchdog armed and"
            " each monitor expiry probing again (§11.3); it does not end") in stops
    report = " ".join(loop_part("Quiescence and replies (part of section 15)").split())
    assert "the slices blocked, each with its owner and the line to type (a paused slice is never one of them)" in report
    status = " ".join(section(skill_text("status"), "## 3. Report").split())
    assert "A `paused` slice is not blocked: one line per entry of `paused`" in status


def test_run_skill_usage_limit_death_is_a_pause_not_a_stall() -> None:
    run = skill_text("run")
    paused = run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.")
    rule = paused[paused.index("**A usage-limit death is not a stall.**"):paused.index("**Probe.**")]
    assert "Pause the slice with `--pause limit`, never count it as a relaunch, when either leg holds" in rule
    # leg 1: the failed idle notification; leg 2: the orchestrator's own return from the limit
    assert ("an idle notification from `lead-<id>` whose `idleReason` is `failed` and whose `failureReason`"
            " names a usage limit") in rule
    assert ("A `stale` or `dead` line, or an `orphaned` row, comes for a lead just after you yourself came back"
            " from a usage limit") in rule
    assert "The pause is a fixed 60 minutes." in rule and rs.PAUSE_LIMIT_MIN == 60
    assert "The reset time the message names is never parsed" in rule
    probe = paused[paused.index("**Probe.**"):]
    assert ("Usage-limit pauses go one at a time: relaunch one such slice first; the others wait until it shows"
            " a sign of life") in probe
    assert "A lead that fails on the limit again is paused again for another 60 minutes, still uncounted." in probe
    # the places that meet such a death send it to §11.3
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    assert ("A `stale` or `dead` line that comes just after you yourself came back from a usage limit is no"
            " stall: pause the slice instead (§11.3).") in ladder
    loop = " ".join(loop_part("A lead's report (part of section 9)").split())
    assert ("No lead report but a failed idle notification that names a usage limit → §11.3, a pause, never a"
            " block or a relaunch.") in loop
    assert "When this session has just come back from a usage limit, pause the row instead (§11.3)." in (
        run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    )


def test_run_skill_resume_relaunches_agent_leads_by_the_lease() -> None:
    run = run_text()
    flat = " ".join(run.split())
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    # the sentence that called it unproven is replaced by what the run showed
    assert "unproven" not in run and "whether Agent leads outlive" not in run
    assert ("What a live run showed: an agent lead does not outlive the session that started it (in one run of"
            " 17 slices, 4 of 13 lead relaunches were agent leads that died when the orchestrator's session was"
            " closed); a headless lead can.") in resume
    # brief --live "" first, before any watchdog is armed
    first = resume.index('before the watchdog is armed, run `STATE brief --live ""`')
    assert first < resume.index("Arm the watchdog") < resume.index("Then arm the watchdog")
    assert ("reads the watcher's lease (§9) into its `watcher:` line: `watcher: none` when no lease is live, else"
            " `watcher: runs mine|other|unknown gh=<true|false|unknown> pid=<pid>`.") in resume
    assert ("A lease is live while its process runs, however old; a lease whose process is gone, or cannot be"
            " checked, still counts as live until it is 10 minutes old") in resume
    assert rs.WATCH_LEASE_FALLBACK_MIN == 10
    # a live lease of this session's own watcher: keep it, arm no second one, resume
    own = resume[resume.index("- `watcher: runs mine`"):resume.index("- `watcher: runs other` or `runs unknown`")]
    assert ("- `watcher: runs mine`: the watcher is this session's own; it outlived a cleared context or a"
            " compaction inside the same Claude Code process. No other session runs this roadmap: keep that"
            " monitor, arm no second one (`watch` would refuse it, §9), and go on with the resume below as when no"
            " session watches.") in own
    # a live lease of another session's, or of one that cannot be told: no lead, no watchdog, end the turn
    live = resume[resume.index("- `watcher: runs other` or `runs unknown`"):resume.index("Otherwise (`watcher: none`")]
    assert ("- `watcher: runs other` or `runs unknown` (whose lease cannot be told: it is read as another's, as the"
            " released skill reads every live lease): another session is running this roadmap. Say so:") in live
    assert "Otherwise (`watcher: none`, no live lease) no session watches this roadmap." in resume
    assert "Close that session, or wait until it ends, then type /roadmap:run here again." in live
    assert ("Start no lead, arm no watchdog (`watch` refuses a second watcher while that one's process runs, §9),"
            " relaunch and commit nothing, and end the turn.") in live
    assert "take over" not in run
    assert "they end process `<pid>` themselves, then type `/roadmap:run` again." in live
    # an orphaned agent row with no live lease: relaunched at once, uncounted
    gone = resume[resume.index("- `lead-lost` (an agent lead)"):resume.index("- `orphaned` without `lead-lost`")]
    assert ("it died with its session. Relaunch it at once, without waiting out `stale-after`:"
            " `STATE relaunch <id> --cause session-end` (uncounted;") in gone
    assert "a fresh `lead-<id>` as in §11.1 step 4 (the \"you replace a stalled lead\" paragraph)" in gone
    assert "the watchdog armed below takes `--forget <id>`" in gone
    assert "`relaunch <id> --pause limit` instead (§11.3)" in gone
    assert "`status` adds `lead-lost` to every orphaned `lead: agent` row, never to a headless one." in resume
    # headless leads keep today's path: wait while fresh, the counted stalled relaunch once stale
    headless = resume[resume.index("- `orphaned` without `lead-lost` (a headless lead)"):resume.index("- `paused` rows")]
    assert "and **not** `stale` (heartbeat younger than `stale-after`)" in headless and "Do not relaunch." in headless
    assert "Arm the watchdog **with `--gh`**" in headless
    assert "- A headless lead's row `orphaned` and `stale`: the previous execution is gone." in headless
    assert "(`relaunch <id> --cause stalled`, which counts it;" in headless
    assert "`--cause session-end`" not in headless
    assert "a stop for that slice (§15)" in resume[resume.index("- `gone` or `no-base-sha`"):]
    assert ("A resume's relaunch counts only when a stale heartbeat caused it (`--cause stalled`); a `session-end`"
            " relaunch never counts.") in resume
    assert "Resume never counts as a relaunch by itself" not in flat
    # §7 and §16 agree
    leads = " ".join(section(run_file("run-dispatch.md"), "## 7. Leads — lease first, then launch").split())
    assert "a crash before the launch leaves an orphaned row that §11.2 handles" not in leads
    assert "the sweep at the next monitor expiry relaunches it (§9), and after a crash the resume does (§11.2)" in leads
    never = " ".join(section(skill_text("run"), "## 16. Never").split())
    assert ("Start a lead or arm a watchdog while another session's watcher holds a live lease (`mine` not true,"
            " §11.2).") in never
    # the script has what the skill names: the cause, the flag, the field
    rs.build_parser().parse_args(["relaunch", "api", "--cause", "session-end"])
    rs.build_parser().parse_args(["status", "--live", ""])
    building = dict(rs._blank_slice(id="api", title="API"), **{"lead-id": "lead-api", "lead": "agent"})
    facts = {"worktree_registered": True, "worktree_exists": True, "age_min": 3}
    assert rs.derive_flags(building, facts, 45, [], watcher_live=False) == ["orphaned", "lead-lost"]
    assert rs.derive_flags(dict(building, lead="headless"), facts, 45, [], watcher_live=False) == ["orphaned"]
    status = " ".join(skill_text("status").split())
    assert "an orphaned `lead: agent` row also reads `lead-lost`" in status
    assert "`lead-lost`: relaunch at once, uncounted (`--cause session-end`)" in status


def test_run_skill_sweeps_for_lost_leads_at_each_monitor_expiry() -> None:
    run = skill_text("run")
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "## A lead's report")
    sweep = watchdog[watchdog.index("**Sweep for lost leads.**"):]
    assert sweep.startswith("**Sweep for lost leads.** At each monitor expiry, before you re-arm, read the slice"
                            " lines of that expiry's `brief --live <this session's lead ids>` (above); the sweep runs"
                            " no `status --live` of its own.")
    assert ("This session's lead ids are the `lead-<id>` names, comma-separated, of the leads this session launched"
            " that its task list shows as running, read at that moment with `ListAgents`, never from memory and"
            " also right after a compaction (an agent lead whose task has ended or failed without a"
            " report is not one of them; a lead you sent a message and wait on is, while its task runs), plus every"
            " headless lead the resume chose to wait for (§11.2): this session cannot see its process, so it stays"
            " in the list until its `dead` line or its PR; a headless lead this session launched itself counts"
            " while its background task runs") in sweep
    assert "whose background task or process id is still seen" not in sweep
    assert "that have not reported yet" not in sweep, "a lead that died without a report must come back orphaned"
    assert '`--live ""` when there are none' in sweep
    assert "A `building` row that comes back `orphaned` lost its lead without a notification" in sweep
    assert "so does a launch that never happened after its lease commit, §7" in sweep
    assert "Relaunch it at once: `STATE relaunch <id> --cause session-end` (uncounted;" in sweep
    assert "a fresh `lead-<id>` with the \"you replace a stalled lead\" paragraph (§11.1 step 4)" in sweep
    assert "the watchdog you re-arm now takes `--forget <id>`" in sweep
    pause = sweep[sweep.index("When you yourself have just come back from a usage limit"):]
    assert pause.startswith("When you yourself have just come back from a usage limit, pause it instead with"
                            " `STATE relaunch <id> --pause limit` (§11.3).")
    # the watcher writes the lease that status reads
    assert ("At the start of every poll the watcher rewrites its lease, a file beside its watch file holding its"
            " process id and the time") in watchdog
    # the leads a resume waits for are this session's too, so the sweep never relaunches them
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    assert "counting its `lead-<id>` among this session's lead ids (§9)" in resume
    # what the sweep runs exists: a comma-separated --live, an uncounted cause, a limit pause
    args = rs.build_parser().parse_args(["status", "--live", "lead-api,lead-ui"])
    assert rs.split_list(args.live) == ["lead-api", "lead-ui"]
    assert "session-end" in rs.RELAUNCH_CAUSES and "limit" in rs.PAUSE_KINDS
    rs.build_parser().parse_args(["relaunch", "api", "--pause", "limit"])


def test_run_skill_records_whose_lead_it_is() -> None:
    """`launched` after the lease and after each accepted relaunch; the headless lead's command
    line names its worktree; `--ended` from `ListAgents` read at that moment; the three refusals."""
    run = run_text()
    leads = " ".join(section(run_file("run-dispatch.md"), "## 7. Leads — lease first, then launch").split())
    assert ("**Lease.** `STATE set slice <id> lead-id=lead-<id>`, then `STATE launched <id>`,"
            " and the bookkeeping commit.") in leads
    assert "where that process cannot be found it writes nothing" in leads
    headless = [line for line in run.splitlines() if "claude -p " in line]
    assert len(headless) == 1 and '--append-system-prompt "roadmap lead-<id> in <worktree>"' in headless[0], headless
    assert headless[0].index("--append-system-prompt") < headless[0].index(' < "<runfiles>/lead-<id>.md"')
    assert ("The appended text puts the worktree in the lead's own command line, so a later session can see that"
            " the lead is alive and `relaunch` does not start a second one.") in leads
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "## A lead's report")
    sweep = watchdog[watchdog.index("**Sweep for lost leads.**"):]
    assert ("(uncounted; nothing to `TaskStop`; add `--ended` when that `ListAgents` list shows its `lead-<id>` task"
            " ended, or no longer holds it), then `STATE launched <id>`, the bookkeeping commit, and a"
            " fresh `lead-<id>`") in sweep
    refusals = sweep[sweep.index("The relaunch refuses, and changes nothing,"):]
    for phrase in ("when this session launched the lead and `--ended` is absent",
                   "when another session that still runs started it",
                   "when a Claude Code process whose command line names the worktree still runs",
                   "`--cause limit` refuses on this one too",
                   "leave the lead to the watchdog's ladder (§11.1) and never start a second lead"):
        assert phrase in refusals, phrase
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    assert "Then `STATE launched <id>` and the bookkeeping commit (the new `started`" in ladder
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    lost = resume[resume.index("- `lead-lost` (an agent lead)"):resume.index("- `orphaned` without `lead-lost`")]
    assert "`--ended` as in the sweep (§9), from `ListAgents` read at that moment" in lost
    assert "then `STATE launched <id>`, the bookkeeping commit and a fresh `lead-<id>` as in §11.1 step 4" in lost
    assert "A refusal is one of the sweep's three (§9): leave the lead to the watchdog's ladder, never start a second lead." in lost
    paused = " ".join(run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.").split())
    probe = paused[paused.index("**Probe.**"):paused.index("**Slot pause.**")]
    assert ("its `cause` (`limit` or `slot`); then `STATE launched <id>`, the bookkeeping commit,"
            " the watchdog armed with `--forget <id>`") in probe
    assert ("`--cause limit` also refuses while a Claude Code process whose command line names the worktree"
            " still runs (a headless lead that is alive): leave it to the watchdog's ladder (§11.1)") in probe
    # every accepted relaunch in the run skill is followed by `launched <id>`: §9, §11.1, §11.2, §11.3
    assert " ".join(run.split()).count("`roadmap_state.py launched <id>`") + " ".join(run.split()).count(
        "`STATE launched <id>`") == 5, "the lease and four relaunch sites"
    # the script has what the skill names, and its refusals say what the skill quotes
    rs.build_parser().parse_args(["launched", "api"])
    rs.build_parser().parse_args(["relaunch", "api", "--cause", "session-end", "--ended"])
    script = (ROOT / "scripts" / "roadmap_state.py").read_text(encoding="utf-8")
    for quoted in ("reported ended: check the task list, then run it again with --ended; nothing changed",
                   "another session that still runs started it", "so its headless lead is alive; nothing changed"):
        assert quoted in script, quoted


def test_run_skill_names_the_process_stop() -> None:
    run = skill_text("run")
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    refusal = ladder[ladder.index("an error naming a process"):ladder.index("an error that names a running process")]
    # what the guard can and cannot see
    assert "The guard sees command lines, not working folders" in refusal
    assert ("a command the lead started inside the worktree with relative paths (`cd \"<worktree>\" && pytest`)"
            " names no worktree and is not seen") in refusal
    assert "What covers such a command is the heartbeat (the files it edits) and the checklist's `busy-until` line" in refusal
    # the refusal has an end: past three stale-afters it is a stop with an owner
    stop = ladder[ladder.index("an error that names a running process"):ladder.index("an error for a third relaunch")]
    assert "the row's age is past three times `stale-after`, so the refusal has ended" in stop
    assert '`blocked="process <name> pid <pid> still runs in the worktree"`' in stop
    assert "it stopped nothing. It is a stop (§15) with an owner" in stop
    assert "`TaskStop` the lead, make the bookkeeping commit, launch nothing" in stop
    stops = " ".join(section(run, "## 15. Stops and quiescence").split())
    assert ("- a process that still runs in the worktree of a lead whose age is past three times `stale-after`"
            ' (§11.1: the script writes `blocked="process <name> pid <pid> still runs in the worktree"`);') in stops
    # the script agrees: the factor, the text, and the accepted answer's honesty
    assert rs.PROCESS_REFUSAL_STALE_AFTERS == 3
    script = (ROOT / "scripts" / "roadmap_state.py").read_text(encoding="utf-8")
    assert 'f"process {name} pid {first.pid} still runs in the worktree"' in script
    assert '"clear: no build, test or tool command line names the worktree (working folders are not checked)"' in script


def test_run_skill_arms_nothing_when_a_second_watcher_is_refused() -> None:
    run = skill_text("run")
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "**Sweep for lost leads.**")
    line = "`error a watcher for <slug> already runs (pid <n>)`"
    rule = watchdog[watchdog.index("A second watcher of a roadmap never starts"):]
    assert ("A second watcher of a roadmap never starts: while the process of the lease's watcher still runs,"
            f" `watch` prints {line} and exits.") in rule
    assert "That line is no failed poll (§11.1): arm nothing." in rule
    assert "Run `STATE brief --live \"\"` and read its `watcher:` line." in rule
    assert "`runs other` or `runs unknown`: another session runs this roadmap, which is a stop (§15)." in rule
    stops = flat_text(section(run, "## 15. Stops and quiescence"))
    # not in the list whose stops each hold one slice, gate or wave: its own paragraph after it
    listed = stops[stops.index("Only these stop anything"):stops.index("The one-slice smoke failing (§8)")]
    assert "second watcher" not in listed
    assert "each stops one slice, gate or wave, never the run" in listed
    rule = stops[stops.index("The one-slice smoke failing (§8)"):stops.index("A stop marks its slice")]
    assert ("A second watcher refused while the `watcher:` line does not read `runs mine` (§9) is the one stop of this"
            " session's whole run: another session drives this roadmap. Start no lead, arm nothing, relaunch and commit"
            " nothing; tell the user so, and to close one of the two sessions; end the turn (a watcher of this session's"
            " own that outlived its monitor stops the run the same way, with §9's line to the user instead).") in rule
    # the script prints the line the skill names
    script = (ROOT / "scripts" / "roadmap_state.py").read_text(encoding="utf-8")
    assert 'f"error a watcher for {state.slug} already runs (pid {other})"' in script


def test_run_skill_checks_for_a_pr_before_pausing() -> None:
    run = skill_text("run")
    paused = run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.")
    rule = paused[paused.index("**A usage-limit death is not a stall.**"):paused.index("**Probe.**")]
    assert "Before you pause a lead, run `STATE pr-check <id>`." in rule
    assert ("When its PR is open, the lead had finished before it died: do not pause it; go to the merge step"
            " instead (§9 step 2, from that `pr-check`).") in rule
    assert rule.index("Before you pause a lead") < rule.index("Then `TaskStop` the lead")
    # the script agrees: an open PR wins over a pause, not over a block
    building = dict(rs._blank_slice(id="api", title="API"), **{"lead-id": "lead-api"})
    facts = {"worktree_registered": True, "worktree_exists": True, "pr": {"state": "OPEN"}}
    assert rs.derive_status(dict(building, blocked=rs.PAUSE_SLOT_TEXT), facts) == "pr-open"
    assert rs.derive_status(dict(building, blocked="tests red"), facts) == "blocked"
    # after a compaction the Log says which slice came out of the limit first
    probe = paused[paused.index("**Probe.**"):]
    assert ("After a compaction, the state file's Log line `relaunch <id> cause=limit` is the record of which"
            " slice came out of the limit first.") in probe
    # when a slot pause is written
    slot = paused[paused.index("**Slot pause.**"):]
    assert "Write `relaunch <id> --pause slot` when:" in slot
    assert "a relaunch out of a usage-limit pause is refused with `stays paused: no lead slot is free`" in slot
    assert "while `status` counts more `building` slices than `concurrency` (it was lowered)" in slot
    assert "The probe at each monitor expiry relaunches it with `--cause slot` once a slot frees." in slot
    assert "stays paused: no lead slot is free" in (ROOT / "scripts" / "roadmap_state.py").read_text(encoding="utf-8")


def test_run_skill_does_not_relaunch_a_lead_that_dies_at_launch_for_ever() -> None:
    run = run_text()
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "## A lead's report")
    sweep = watchdog[watchdog.index("**Sweep for lost leads.**"):]
    rule = sweep[sweep.index("A lead that dies at launch is not relaunched uncounted for ever"):]
    assert ("when the state file's Log shows that this slice's last relaunch was already an uncounted one"
            " (`relaunch <id> cause=session-end` or `cause=limit`) and the row shows no sign of life since (its age"
            " in `status` equals the minutes since its `started`), do not relaunch it uncounted again.") in rule
    assert ("Ask `STATE relaunch <id> --cause stalled` instead (§11.1 step 1): it answers `done_already`"
            " until `stale-after` has passed since `started`, then counts, and the third is a stop.") in rule
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    lost = resume[resume.index("- `lead-lost` (an agent lead)"):resume.index("- `orphaned` without `lead-lost`")]
    assert ("The sweep's limit holds here too (§9): when the Log shows this slice's last relaunch was already"
            " uncounted (`relaunch <id> cause=session-end` or `cause=limit`) and the row shows no sign of life"
            " since, the lead dies at launch: ask `relaunch <id> --cause stalled` instead.") in lost
    # the Log lines the rule reads are the ones the script writes
    script = (ROOT / "scripts" / "roadmap_state.py").read_text(encoding="utf-8")
    assert 'f"relaunch {slice_id} cause={cause} relaunches={relaunches}"' in script
    # the flag is `lead-lost`, a word apart from the stop `gone`
    assert "lead-gone" not in run and "lead-gone" not in skill_text("status")


FOREGROUND_RULE = ("Run every check in the foreground with a long timeout (a full suite can take many minutes),"
                   " never in the background, and never end your turn while a job you started is still running:"
                   " its result would reach no one.")


def test_six_kickoffs_forbid_ending_a_turn_on_a_background_job_and_five_hold_the_watch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    triage = {"concurrency": 1, "slices": [
        {"id": "api", "title": "API", "lane": "repo", "depends_on": [], "plan_after": "", "size": "M", "lead": "agent"},
        {"id": "ui", "title": "UI", "lane": "repo", "depends_on": [], "plan_after": "", "size": "M", "lead": "agent"},
    ], "gates": []}
    state = rs.init_state("demo", tmp_path, triage)
    worktree = (tmp_path / "wt").as_posix()
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md", f"worktree={worktree}", "branch=feature/api"])
    # the librarian needs a repo wiki with raw notes and the roadwiki plugin's compile skill and script
    (tmp_path / "docs" / "wiki" / "raw").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    (tmp_path / "docs" / "wiki" / "raw" / "2026-11-27-api-note.md").write_text("x\n", encoding="utf-8")
    plugin = tmp_path / "roadwiki"
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADWIKI", str(plugin))
    (plugin / "skills" / "compile").mkdir(parents=True)
    (plugin / "skills" / "compile" / "SKILL.md").write_text("# compile\n", encoding="utf-8")
    (plugin / "scripts").mkdir()
    (plugin / "scripts" / "wiki_compile.py").write_text("# stub\n", encoding="utf-8")
    rendered = {
        "lead": rs.render_kickoff("lead", state, tmp_path, "api", {}, "main", ""),
        "integrator": rs.render_kickoff("integrator", state, tmp_path, None, {}, "main", "", problem="a conflict"),
        "merge-forward": rs.render_kickoff("merge-forward", state, tmp_path, "api", {}, "main", ""),
        "librarian": rs.render_kickoff("librarian", state, tmp_path, None, {}, "main", ""),
        "cut": rs.render_kickoff("cut", state, tmp_path, "api", {}, "main", "", problem="a conflict"),
        "planner": rs.render_kickoff("planner", rs.init_state("demo", tmp_path, triage), tmp_path, "ui", {}, "main", ""),
    }
    for kind, name in (("integrator", "integrator-w1"), ("cut", "cut-api"), ("merge-forward", "mf-api"), ("planner", "plan-ui"),
                       ("librarian", "librarian-w1")):
        flat = " ".join(rendered[kind].split())
        busy = f"agent busy {name} --for <minutes> --slug demo` (whole minutes, 1 to 120)"
        assert busy in flat, kind
        assert flat.count("agent busy") == 1, kind
    assert "agent busy" not in rendered["lead"], "a lead holds its watch in its checklist"
    for kind, text in rendered.items():
        flat = " ".join(text.split())
        assert "$" not in text, kind
        assert FOREGROUND_RULE in flat, kind
        assert flat.count("never end your turn while a job you started is still running") == 1, kind
    # where each says it: with the rules on how to run commands, before the work starts
    lead = " ".join(rendered["lead"].split())
    assert lead.index(FOREGROUND_RULE) < lead.index("What you build")
    integrator = " ".join(rendered["integrator"].split())
    assert integrator.index(FOREGROUND_RULE) < integrator.index("What you do")
    cut = " ".join(rendered["cut"].split())
    assert cut.index(FOREGROUND_RULE) < cut.index("What you do")
    merge = " ".join(rendered["merge-forward"].split())
    assert merge.index(FOREGROUND_RULE) < merge.index("git fetch origin && git merge")
    librarian = " ".join(rendered["librarian"].split())
    assert librarian.index("What you do") < librarian.index(FOREGROUND_RULE) < librarian.index("Finish")
    planner = " ".join(rendered["planner"].split())
    assert planner.index(FOREGROUND_RULE) < planner.index("2. Inputs")
    assert "The Codex review (step 6) is the one job you start in the background: wait for its completion notice" in planner


def render_six_kickoffs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, str]:
    """The six kickoffs as the state tool renders them, for roadmap `demo`: slice `api` (with a
    worktree) for the lead, cut and merge-forward, slice `ui` for the planner, wave 1 for the
    integrator and the librarian (a repo wiki with one raw note, the roadwiki plugin stubbed)."""
    triage = {"concurrency": 1, "slices": [
        {"id": "api", "title": "API", "lane": "repo", "depends_on": [], "plan_after": "", "size": "M", "lead": "agent"},
        {"id": "ui", "title": "UI", "lane": "repo", "depends_on": [], "plan_after": "", "size": "M", "lead": "agent"},
    ], "gates": []}
    state = rs.init_state("demo", tmp_path, triage)
    worktree = (tmp_path / "wt").as_posix()
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md", f"worktree={worktree}", "branch=feature/api"])
    (tmp_path / "docs" / "wiki" / "raw").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    (tmp_path / "docs" / "wiki" / "raw" / "2026-11-27-api-note.md").write_text("x\n", encoding="utf-8")
    plugin = tmp_path / "roadwiki"
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADWIKI", str(plugin))
    (plugin / "skills" / "compile").mkdir(parents=True)
    (plugin / "skills" / "compile" / "SKILL.md").write_text("# compile\n", encoding="utf-8")
    (plugin / "scripts").mkdir()
    (plugin / "scripts" / "wiki_compile.py").write_text("# stub\n", encoding="utf-8")
    return {
        "lead": rs.render_kickoff("lead", state, tmp_path, "api", {}, "main", ""),
        "planner": rs.render_kickoff("planner", rs.init_state("demo", tmp_path, triage), tmp_path, "ui", {}, "main", ""),
        "integrator": rs.render_kickoff("integrator", state, tmp_path, None, {}, "main", "", problem="a conflict"),
        "librarian": rs.render_kickoff("librarian", state, tmp_path, None, {}, "main", ""),
        "cut": rs.render_kickoff("cut", state, tmp_path, "api", {}, "main", "", problem="a conflict"),
        "merge-forward": rs.render_kickoff("merge-forward", state, tmp_path, "api", {}, "main", ""),
    }


def kickoff_items(text: str) -> List[str]:
    """A kickoff cut into its items, each flattened to one line: a line that starts at the margin
    opens an item (a bullet, a numbered step, a heading), an indented line continues it."""
    items: List[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[0].isspace() and items:
            items[-1] += " " + line.strip()
        else:
            items.append(line.strip())
    return items


def compaction_line_problems(text: str, place: str, command: str) -> List[str]:
    """What the one item of a rendered kickoff that names a compaction lacks: the agent's place
    (`place`, then the command or path that shows it, `command`) and the failed-attempt sentence
    with the report path the kickoff's own reply names. Empty when it has both."""
    holding = [item for item in kickoff_items(text) if "compaction" in item]
    if len(holding) != 1:
        return [f"{len(holding)} items name a compaction, not one"]
    item, problems = holding[0], []
    report = re.search(r"`report: ([^`]+)`", text)
    if not report:
        return ["no `report: <path>` reply line to take the report path from"]
    for phrase in ("After a compaction of your own context, your place is", place, command, "not the summary"):
        if phrase not in item:
            problems.append(f"the place: {phrase!r}")
    if not (item.index(place) < item.index(command) if place in item and command in item else False):
        problems.append("the place's command comes after its name")
    for phrase in ("failed attempt", f"into your report file `{report.group(1)}`", "when it happens",
                   "not only at the end", "so a compaction cannot lose it", "write the block below them"):
        if phrase not in item:
            problems.append(f"the failed attempt: {phrase!r}")
    return problems


@pytest.mark.parametrize("kind", ("lead", "planner", "integrator", "librarian", "cut", "merge-forward"))
def test_every_kickoff_says_where_its_place_is_after_a_compaction(kind: str, tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """A1: each rendered kickoff tells its agent, after a compaction of its own context, where its
    place is written (the lead's checklist, `plan-check`, the integration's logged steps, the
    librarian's list, `cut-check`, git), with the command that shows it, and that a failed attempt
    goes into its report file when it happens, so the summary is never the only record of it."""
    text = render_six_kickoffs(tmp_path, monkeypatch)[kind]
    state = rs.state_command()
    place, command = {
        "lead": ("your place is your checklist", f"`{(tmp_path / 'wt').as_posix()}/tasks/roadmap/api.md`"),
        "planner": ("your place is `", f"`{state} plan-check ui --slug demo`"),
        "integrator": ("your place is the integration's logged steps", f"{state} integrate steps --slug demo`"),
        "librarian": ("your place is your list of the raw notes that wait",
                      f"`{state} wiki compile --wiki <the wiki folder> list`"),
        "cut": ("your place is `cut-check`", f"{state} --slug demo cut-check api`"),
        "merge-forward": ("your place is git", "git status && git log"),
    }[kind]
    assert compaction_line_problems(text, place, command) == [], kind

    def without(phrase: str, instead: str) -> str:  # the phrase may wrap over lines in the template
        swapped = re.sub(r"\s+".join(re.escape(word) for word in phrase.split()), instead, text)
        assert swapped != text, phrase
        return swapped

    # the check fails for a kickoff that lacks either half
    assert compaction_line_problems(without(place, "your work is"), place, command), kind
    assert compaction_line_problems(without(command, "the summary"), place, command), kind
    assert compaction_line_problems(without("into your report file", "into your notes"), place, command), kind
    assert compaction_line_problems(without("when it happens", "at the end"), place, command), kind
    assert compaction_line_problems(without("compaction", "restart"), place, command), kind


# ---------------------------------------------------------------- the cut conflict (run §6 step 2, §6.1)


def flat_text(text: str) -> str:
    return " ".join(text.split())


def test_run_skill_cut_is_a_loop_that_records_first() -> None:
    worktrees = flat_text(section(run_file("run-dispatch.md"), "## 6. Worktrees, per slice as it is dispatched — record first, then act")
                          + "\n" + run_file("run-cut.md"))
    # the two sentences that made a conflict a stop are gone
    for gone in ("adopt it as is", "resolving nothing by hand — a conflict here is a stop for that slice (§15)"):
        assert gone not in worktrees, gone
    assert "`worktree`: adopt the worktree; the cut below checks what it holds." in worktrees
    assert "the other branches are merged in by the cut below." in worktrees
    cut = flat_text(section(run_file("run-cut.md"), "## The cut loop (step 2 of section 6)"))
    for sentence in (
        "For every `existing` but `mismatch`, once the worktree exists,",
        "You resolve nothing by hand: a conflict goes to a cut agent.",
        "Every way back into a cut starts at step 1, never at step 3: a refused report, an agent that ended"
        " without one, the sweep of §9, §11.2's resume and the owner's answer of §6.1 all do.",
        "`STATE cut-check <id>`. A merge found in progress with `merging: stale` is aborted"
        ' (`cd "<worktree>" && git add -A && git merge --abort`) and the loop starts over.',
        "When `cut-check` still shows a merge in progress after that abort, run `STATE cut <id> --stop`"
        " and make the bookkeeping commit: the cut stops for the owner, and no agent is started.",
        'For each branch in `remaining`: `cd "<worktree>" && git merge --no-ff --no-edit <branch>`.',
        "A conflict, or a merge found in progress for the branch that `merging` names:",
        "**record first, then the agent.** Run `STATE cut <id> --resolving <branch>` and make the"
        " bookkeeping commit;",
        "returns `start`, the number of agent starts for that branch since the owner's last answer.",
        "copy the `.env` as step 3 does (the install is the agent's, on the resolved tree);",
        "write the problem with the Write tool to `<runfiles>/cut-<id>-problem.md`",
        "`STATE kickoff cut <id> --problem-from <runfiles>/cut-<id>-problem.md --prompt-to <runfiles>/cut-<id>.md`",
        '`Agent({name: "cut-<id>", prompt: <its prompt>})`. Pass `model: <roles.integrator from models show>`'
        " on this Agent call; when it is null, pass no `model`.",
        "When `start` is above 2, start no agent: run `STATE cut <id> --no-report <branch>`",
        "`STATE report <reply> --kind cut` and `STATE cut-check <id>`",
        "`done`, and the check agrees (no merge in progress, no marker, a clean tree):"
        " `STATE cut <id> --clear --report-from <reply>`, and the loop goes on at step 1",
        "(a dependency that moved meanwhile is simply merged again there).",
        "- `blocked`: §6.1.",
        "a `done` the check disagrees with (a marker, a merge still in progress), or either status with a dirty tree:"
        " the report is refused. Go back to step 1, never straight to step 3:",
        "A failure that names a usage limit: the start is not counted.",
        "`--resolving <branch> --after-limit`",
        "go back to step 1 as the sweep does",
        "`STATE cut <id> --done`, which moves `base-sha` to the cut tip when the cut merged anything"
        " and, in the same save, empties the row's cut text (`cut: resolving` or `cut conflict:`);",
        "When it declines with `check_ok` true (an owner's resolution that holds an ordinary commit), it has logged"
        " its `reason` itself: go on with the old value.",
        "When `check_ok` is false, `cut-check` is not `ok` for a reason no agent can fix (a dirty tree with nothing in"
        " progress, a committed marker): run `STATE cut <id> --stop`, which writes"
        " `cut stopped: <reason>; owner: user` from `cut-check`'s findings, and make the bookkeeping commit."
        " No setup and no lease follow a stop.",
        "Setup and the lease follow in the same step only for a pass that began from a `dispatch` entry and started no"
        " agent; every other exit (an agent started, an answer taken, a sweep or a resume re-entering the loop, a stop)"
        " leaves the row `planned`, and the next `dispatch` hands it out with `existing: worktree`, once a lead slot"
        " is free.",
        "A `cut: resolving` row is never at rest. Like a paused slice it keeps the run awake (§15), and at each"
        " monitor expiry (§9) a `cut: resolving` row with no live `cut-<id>` agent of this session enters this loop"
        " again at step 1, so a dead agent is replaced without a watchdog of its own.",
    ):
        assert sentence in cut, sentence
    # the order: record, commit, then the agent; the install is the agent's, never run before it
    step3 = cut[cut.index("**record first, then the agent.**"):]
    assert step3.index("--resolving <branch>") < step3.index("bookkeeping commit") < step3.index("copy the `.env`") \
        < step3.index("Write tool") < step3.index("kickoff cut") < step3.index('Agent({name: "cut-<id>"')
    assert "<setup-install>" not in cut
    # the problem text never goes through a shell line
    assert "never into a shell line" in flat_text(section(run_file("run-cut.md"), "### 6.1 A cut conflict that needs the owner"))


def test_run_skill_sweeps_cuts_at_the_monitor_expiry() -> None:
    run = skill_text("run")
    watchdog = run_watchdog_section(run_file("run-loop.md"), "**Watchdog.**", "## A lead's report")
    assert ("At each monitor expiry, before you re-arm, probe the paused slices (§11.3). Sweep the cuts there too:"
            " a `cut: resolving` row with no live `cut-<id>` agent of this session enters the loop of §6 step 2 again,"
            " at step 1.") in watchdog
    paused = run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.")
    assert "A cut agent that dies on a usage limit is no lead: §6 step 2 restarts it uncounted" in paused


def test_run_skill_cut_question_and_answer() -> None:
    run = skill_text("run")
    q = run_file("run-cut.md")[run_file("run-cut.md").index("### 6.1"):]
    flat = flat_text(q)
    for sentence in (
        "On a `blocked` cut report, first make sure no merge is in progress (`cut-check`;"
        ' `cd "<worktree>" && git add -A && git merge --abort` when the agent left one; when `cut-check` still shows a'
        " merge in progress after that, run `STATE cut <id> --stop`, make the bookkeeping commit and print no"
        " question).",
        "Then `STATE cut <id> --question-from <reply>`: the script writes"
        " `cut conflict: <branch>: <question> Recommended: <recommended>; owner: user` and its Log line,",
        "Make the bookkeeping commit and print at once, in plain words:",
        "It opens no dialog: the run goes on with the other slices,",
        "is read only for a row whose `blocked` text is `cut conflict:`; for any other row, say what state the slice"
        " is in and do nothing.",
        "- exactly `yes`: take the `Recommended:` text stored in the row.",
        "- exactly `done`: run `cut-check <id>`. When it agrees as in step 4 (no merge in progress, no marker, a clean"
        " tree), enter the loop of §6 step 2 at step 1: it merges what remains, and its"
        " `STATE cut <id> --done` empties the row's cut text;",
        "otherwise say what it found and keep the block.",
        "- anything else, a text that begins with one of those words included, is the owner's instruction, taken whole.",
        "For `yes` and an instruction, §6.1 runs no `--resolving` of its own: it writes the owner's decision to"
        " `<runfiles>/cut-<id>-problem.md` with the Write tool, never into a shell line, and enters the loop of §6"
        " step 2 at step 1. When the merge conflicts again, step 3 records the start and starts the agent with that"
        " problem plus the owner's decision.",
    ):
        assert sentence in flat, sentence
    block = q[q.index("```\nQuestion on"):q.index("```\n\nIt opens no dialog")]
    assert block == (
        "```\nQuestion on <id> (<title>): it builds on <deps>, and <branch> does not fit with the others.\n"
        "<question>\nRecommended: <recommended>\n"
        "Reply `cut <id> yes` to do that, `cut <id> <what to do instead>` for another way,\n"
        "or resolve it yourself in <worktree> (`git merge <branch>`, commit) and reply `cut <id> done`.\n"
        "<id> waits for your answer, and so does the merge of wave <N>: it needs every slice of the wave.\n"
        "The other slices keep building meanwhile.\n"
    )
    assert "`/roadmap:run cut <id> ...` in a fresh one" in flat
    # §1 and §15 route the reply
    assert "Typed as `/roadmap:run cut <id> <reply>`" in flat_text(section(run_file("run-start.md"), "## 1. Where are we"))
    assert "A reply that starts with `cut <id>` follows §6.1" in flat_text(loop_part("Quiescence and replies (part of section 15)"))


UNSTORED_CUT_ANSWER_LOG = "answer to the cut question of <id> applied unstored, over 300 characters"


def test_run_skill_stores_the_cut_answer_before_it_is_applied_and_reads_it_on_re_entry() -> None:
    q = flat_text(run_file("run-cut.md")[run_file("run-cut.md").index("### 6.1"):])
    for sentence in (
        "**Store the answer first.** Write the decision with the Write tool to `<runfiles>/cut-<id>-answer.md`,"
        " never into a shell line: the `Recommended:` text for `yes`, `done` for `done`, the instruction as given"
        " otherwise.",
        "Run `STATE cut <id> --answer-from <runfiles>/cut-<id>-answer.md` and make the bookkeeping"
        " commit; only then apply it.",
        "shows it as `answer` in the row's `cut` in `status` and in `cut-check`, until the next `--question-from`,"
        " `--no-report` or `--done`.",
        "On re-entry (a compaction, §11.2's resume, a fresh session), a `cut conflict:` row whose `answer` is not"
        " null is answered: apply that answer as above and do not ask again.",
        "For a `cut: resolving` row, `answer` is the owner's decision that the problem file of §6 step 2 carries"
        " when it is written again.",
    ):
        assert sentence in q, sentence
    # stored before the paragraph that applies it
    assert q.index("--answer-from") < q.index("For `yes` and an instruction, §6.1 runs no `--resolving` of its own")
    # never stored cut short: several lines are joined; one the script still refuses is applied unstored, said in the Log
    assert "(one line, no `status=`, at most 300 characters: a longer one is refused, never cut short)" in q
    unstored = UNSTORED_CUT_ANSWER_LOG.replace("<id>", "gamma")
    assert ("An instruction of several lines is joined into one line in that file. When the script still refuses it"
            " (over 300 characters), apply the answer without storing it and run"
            f" `STATE log \"{UNSTORED_CUT_ANSWER_LOG}\"` with the bookkeeping commit: a fresh session then"
            " asks the question again.") in q
    assert rs.check_log_text(unstored) == unstored
    assert not rs.CUT_LOG_RE.match(f"- 2026-11-29 10:00 {unstored}"), "no `cut <id>:` line, which would end a start count"
    assert not rs.CUT_ANSWER_LOG_RE.match(f"- 2026-11-29 10:00 {unstored}")


def test_run_skill_writes_a_spoken_go_and_ends_it_where_the_run_ends() -> None:
    stops = flat_text(loop_part("Quiescence and replies (part of section 15)"))
    for sentence in (
        "A go the user gave in plain words for this run (`rules.md`, \"The standing go\"; tune's, carried into the"
        " run, included) is written at once with `STATE go spoken`, so a compaction keeps it:"
        " `standing_go.spoken` in `status` is true while it holds for this session.",
        "It ends where the run's command ends, not where a turn ends: when `standing_go.spoken` is true, run"
        " `STATE go spoken --end` at §14 step 3, and before §1 or §2 ends the turn on"
        " an approval line for the next `/roadmap:run`.",
        "At the quiescence it still holds: the run goes on in this session when the user answers.",
        "The stop of a second watcher writes nothing for it: the line is this process's alone and ends with this"
        " session.",
        "It is not the go of `/roadmap:go` and never turns it on.",
    ):
        assert sentence in stops, sentence
    assert "before step 2 of the quiescence" not in stops and "the one write at the stop" not in stops


def test_an_answered_cut_row_is_applied_not_listed_again() -> None:
    resume = flat_text(run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3"))
    assert ("- `cut conflict:` rows belong to the owner: list each with its reply lines (§6.1), never retry one and"
            " never clear one by the re-probe rule of the `blocked` rows above. A row whose `cut` shows an `answer`"
            " is answered: apply it by §6.1 and do not list it.") in resume
    status = flat_text(section(skill_text("status"), "## 3. Report"))
    assert ("A question row whose `cut` also shows an `answer` is answered: print"
            " `<id> cut: answered (<answer>); the next /roadmap:run applies it` in place of its question block,"
            " and do not say that it waits for an answer.") in status


def test_run_skill_cut_in_resume_stops_quiescence_and_never() -> None:
    run = skill_text("run")
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    assert ("- `cut: resolving` rows: a fresh session has no live `cut-<id>` agent. Enter the loop of §6 step 2"
            " again at step 1 for each; it is safe to repeat.") in resume
    assert ("- `cut stopped:` rows are ordinary blocked rows, the owner's: re-probe each with `cut-check <id>` as the"
            " probe. Once it is `ok`, run `STATE cut <id> --clear`, make the bookkeeping commit, and the"
            " next `dispatch` hands the slice out.") in " ".join(resume.split())
    assert ("- `cut conflict:` rows belong to the owner: list each with its reply lines (§6.1), never retry one and"
            " never clear one by the re-probe rule of the `blocked` rows above.") in resume
    stops = flat_text(section(run, "## 15. Stops and quiescence"))
    assert ("- a cut conflict the cut agent could not settle: the row's `cut conflict:` text, with the question for"
            " the owner (§6.1);") in stops
    assert "Neither is a `cut: resolving` row: its agent is working, and the run handles it (§6 step 2)." in stops
    assert ("no lead, planner, integrator or librarian is live, no cut agent is live, no row is `cut: resolving`,"
            " no slice is paused, and nothing can be dispatched without a human.") in stops
    report = flat_text(loop_part("Quiescence and replies (part of section 15)"))
    assert "a `cut conflict:` row is listed with the block of §6.1, reply lines included" in report
    assert "a `cut: resolving` row is none either, and a `cut conflict:` row is listed" in report
    never = flat_text(section(run, "## 16. Never"))
    assert "Resolve a merge conflict yourself." in never
    assert ("- a cut that `cut-check` finds not `ok` for a reason no agent can fix: the row's `cut stopped:` text,"
            " written by `cut <id> --stop` (§6 step 2);") in stops
    assert ("Write or clear a cut text (`cut: resolving`, `cut conflict:`, `cut stopped:`) other than through `cut`."
            " Start a lead in a"
            " worktree whose `cut-check` is not `ok`.") in never


def test_run_skill_names_cut_in_description_and_argument_hint() -> None:
    fm = frontmatter(skill_text("run"))
    assert fm["argument-hint"] == '"[tick <gate>... | cut <id> <reply>]"'
    assert "Triggers on /roadmap:run [tick <gate>... | cut <id> <reply>]." in fm["description"]
    assert "a merge conflict at a slice's cut goes to a cut agent" in fm["description"].lower()
    assert "`cut <id> yes`, `cut <id> done` or `cut <id> <instruction>`" in fm["description"]


def test_status_later_moves_a_gate_after_the_release() -> None:
    """`/roadmap:status later <gate>` has the shape of `tick`: named in the description and the argument hint,
    one state command, the same bookkeeping commit, and the Never list allows its one write. The manifest's gate
    kinds and the readiness values name `status:released`."""
    text = skill_text("status")
    fm = frontmatter(text)
    assert fm["argument-hint"] == '"[tick <gate>... | later <gate>]"'
    assert "Triggers on /roadmap:status [tick <gate>... | later <gate>]." in fm["description"]
    assert "`later <gate>` moves an advisory gate after the release." in fm["description"]
    assert "\n# /roadmap:status [tick <gate>... | later <gate>]\n" in text
    first = flat_text(section(text, "## 1. Tick or later first, when asked"))
    assert "`later <gate>`: `roadmap_state.py gates later <gate>` (one id; refuses outside home;" in first
    assert "`moved: false` means it already waited for the release: say so, and commit nothing." in first
    assert "Otherwise make the same bookkeeping commit as `tick`." in first
    assert "Write anything but the gate tick, the move of `later`, and the Map section" in flat_text(section(text, "## Never"))
    manifest = flat_text((ROOT / "references" / "manifest.md").read_text(encoding="utf-8"))
    assert ("A `ready-when` of `status:released` marks an `advisory` gate as a task done after the release: it turns"
            " ready only at `released`, and a `slice` or `release` gate refuses it.") in manifest
    assert ("the run never waits on an `advisory` gate, and the close asks once: an open one due before the review"
            " holds `/roadmap:done`, and \"later\" moves it after the release.") in manifest, "PR 3's sentence"
    assert ("`release` gates are the review's checks: the closing message lists each open one, and the go of"
            " `/roadmap:done`'s question confirms them.") in manifest
    assert "never waited on" not in manifest and "refuses to release while one is open" not in manifest
    assert "a gate after the release reads `blocks: none, after the release`" in manifest
    loop = flat_text((ROOT / "references" / "run-loop.md").read_text(encoding="utf-8"))
    assert "or after the release (`status:released`, an `advisory` gate only, never ready during the run)." in loop


# task 2.3: where a gate is written, a task after the release is proposed, a title is short, a `release` check is
# one the preview can show. The triage subagent reads only intake's quoted instruction, so its rules stand there.
PROPOSE_AFTER_RELEASE = (
    "A manual task that needs the release to be live (a deploy, a backfill, a data repair) and that neither a slice"
    " nor the review needs is kind `advisory` with `ready_when` `status:released`; a task the user must do before"
    " the review stays `advisory` with one of the values above."
)
RELEASE_GATE_NOT_AFTER = (
    "A `release` gate never takes `status:released`: a check that needs the live release is such a task instead."
)
PREVIEW_HOLDS = (
    "names what the preview of the trunk `<trunk>` shows at the review, with the data the preview holds; a check"
    " that needs a day, a record or an event the preview does not hold is reworded to one it holds, or it becomes a"
    " task after the release."
)
SHORT_GATE_TITLE = (
    "A gate's `title` holds at most 60 characters and names the task only; its date, time window or condition is"
    " the first step of its `kickoff`, `When: ...`, and the task's own steps follow it, separated by `;`."
)
SAY_AFTER_RELEASE = (
    "The question that settles the gates says of each gate whose `ready_when` is `status:released` that it is done"
    " after the release, and why; a no gives it another `ready_when`."
)
KICKOFF_HOLDS = (
    "`kickoff` is optional: the task's steps in order, separated by `;`, a `When: ...` step first when the task has"
    " a date, a window or a condition."
)
READY_WHEN_VALUES = (
    "`ready_when` is `\"\"`, `merged:<id>[,<id>...]`, `status:merged` or `status:released` (a task after the"
    " release, an `advisory` gate only); `init` and `slices add` refuse any other value, an unknown slice, a slice"
    " the gate blocks, and a gate `title` over 60 characters. " + KICKOFF_HOLDS
)
TUNE_GATE_RULES = (
    "A task that needs the release to be live (a deploy, a backfill, a data repair) and that neither a slice nor"
    " the review needs is `advisory` with `ready_when` `status:released`: say to the user that it is done after the"
    " release. A `release` gate never takes that value, and its `done_when` " + PREVIEW_HOLDS + " A `title` holds"
    " at most 60 characters and names the task only; its date, time window or condition is the first step of"
    " `kickoff`, `When: ...`, before the task's own steps, separated by `;`. " + KICKOFF_HOLDS
)


def test_intake_proposes_after_release_tasks_short_gate_titles_and_preview_checks() -> None:
    """Intake's triage instruction carries the three rules, the user hears which gates come after the release,
    the release-gate question asks for a check the preview can show, and the four `ready_when` values are listed.
    The JSON example holds a task after the release and goes through `init` as it stands."""
    project = section(skill_text("intake"), "## 5. Project-wide pass")
    quoted = " ".join(line.strip()[1:].strip() for line in project.splitlines() if line.strip().startswith(">"))
    for rule in (PROPOSE_AFTER_RELEASE, RELEASE_GATE_NOT_AFTER, "A `release` gate's `done_when` " + PREVIEW_HOLDS,
                 SHORT_GATE_TITLE):
        assert rule in quoted, rule
    flat = flat_text(project)
    assert READY_WHEN_VALUES in flat
    cut = flat[flat.index("2. **The cut"):flat.index("3. **To-be map")]
    assert SAY_AFTER_RELEASE in cut
    assert ("Recommend a release gate only when a slice's done-when names a visual or production check. Its check "
            + PREVIEW_HOLDS) in cut
    example = json.loads(re.search(r"```json\n(.*?)```", project, re.S).group(1))
    assert all(len(gate["title"]) <= rs.GATE_TITLE_MAX for gate in example["gates"])
    state = rs.init_state("demo", ROOT, example)
    after = [gate for gate in state.gates if gate["ready-when"] == "status:released"]
    assert [(gate["kind"], gate["kickoff"].startswith("When: ")) for gate in after] == [("advisory", True)]


def test_tune_gates_follow_the_intake_rules() -> None:
    """Tune's gate additions carry the same three rules, worded for its own JSON."""
    write = flat_text(section(skill_text("tune"), "## 4. Write"))
    assert TUNE_GATE_RULES in write
    raw = section(skill_text("tune"), "## 4. Write")
    example = json.loads(re.search(r"```json\n(.*?)```", raw, re.S).group(1))
    assert [gate["kickoff"] for gate in example["gates"]] == ["Open the preview; Compare each card with the legend"]


def test_status_skill_lists_cut_rows() -> None:
    status = flat_text(section(skill_text("status"), "## 3. Report"))
    assert "per `blocked` slice whose `cut` is not `resolving`." in status
    assert ('A slice whose `cut` is `{state: "question"}` is blocked on a `cut conflict:` text: print its question'
            " block with the reply lines (`cut <id> yes`, `cut <id> <what to do instead>`, `cut <id> done`)") in status
    assert "and say that the merge of its wave waits for the answer." in status
    assert ('A slice whose `cut` is `{state: "resolving"}` is not blocked: list it apart, `<id> cut: resolving <branch>`,'
            " with the sentence `A merge conflict at the cut is with an agent; the run handles it.`") in status


def test_run_skill_integration_takes_the_cuts_resolution_before_the_integrator() -> None:
    integrate = flat_text(section(run_file("run-wave.md"), "## 10. Integrate policy, in its own worktree"))
    for sentence in (
        "A branch that is already an ancestor of the integration branch is not merged again.",
        "A conflict merging `<id>` goes first to the cut's resolution, then, if that does not take it, to the integrator.",
        "A pair of slices that conflicted at a cut was resolved there, by the cut agent or by the owner's answer,"
        " and it is not resolved a second time.",
        "run `STATE integrate carried <id>`; it returns `{id, tips: [{slice, tip, whole}]}`",
        "(the `base-sha` of a later slice of the wave, when that is a merge commit) that hold a commit of `<id>`'s own work,"
        " in the merge order of the wave.",
        "A tip that holds none of `<id>`'s work, and a tip of a slice outside the wave, is not offered."
        " With no tip, go to the integrator at once.",
        'Take the first tip. `cd "<worktree>" && git merge --abort`, then `git merge --no-ff --no-edit <tip>`.',
        'Clean: `STATE integrate step <N> merged <id> --via <slice>`, run the checks as above,'
        " and go on with the next id in `order`.",
        "A tip with `whole` false is merged the same way, and then `<id>` is merged again: that merge brings only what"
        " `<id>` gained since the cut, and a conflict there is a new one, which goes to the integrator.",
        "Not clean: `git merge --abort`, merge `<id>` again, and go to the integrator as below; the tips that follow are not tried.",
        "A tip that conflicts too is no failure: `integrate carried` still lists it, and the orchestrator falls back to the integrator.",
    ):
        assert sentence in integrate, sentence
    # the cut's resolution is tried before the integrator's problem file is written
    assert integrate.index("**The cut's resolution.**") < integrate.index("1. Write the problem to")



def test_every_log_call_in_the_skills_passes_the_state_script_refusal() -> None:
    """`log` refuses a newline and a text that starts like a go, models or look-at line: no skill writes one."""
    files = [*REPO.glob("plugins/*/skills/**/SKILL.md"), *(ROOT / "references").glob("*.md")]
    call = re.compile(r'(?<![\w-])log "([^"]*)"')
    found = [(path.name, m.group(1)) for path in files for m in call.finditer(path.read_text(encoding="utf-8"))]
    assert any(text.startswith("released") for _, text in found) and len(found) >= 15, found
    for name, text in found:
        assert rs.check_log_text(text) == text, (name, text)


# ---------------------------------------------------------------- /roadmap:go and /roadmap:ask (step 3, task 2)


def test_go_and_ask_are_user_invoked_and_say_what_they_do() -> None:
    go = skill_text("go")
    ask = skill_text("ask")
    assert frontmatter(go)["name"] == "go" and frontmatter(ask)["name"] == "ask"
    for text in (go, ask):
        assert frontmatter(text)["disable-model-invocation"] == "true"
    flat = flat_text(go)
    assert f"{FULL_STATE} locate" in go
    assert 'cd "<home>" && ' + FULL_STATE + " go on" in go
    assert "Go is on for <section>: recommended answers are taken. /roadmap:ask switches it off." in flat
    assert "No open roadmap in this repo. Start one with /roadmap:intake." in flat
    assert "It is written into the roadmap as soon as intake has made it." in flat
    # typed before `init`, go does not end the turn: intake goes on, its pending question answered
    assert "Then go on with intake at once: the question it was waiting on is answered by the rule" in flat
    assert "the roadmap is merged or released" in flat and "Print the error's sentence as it is" in flat
    for phrase in ("It never types the next command for the user", "the release, the prod move, manual gates, the trunk"):
        assert phrase in flat, phrase
    assert "Count go as the build approval" in " ".join(never_section(go).split())
    assert 'cd "<home>" && ' + FULL_STATE + " go off" in ask
    assert "Go is off. Every question is asked again." in ask
    assert "Decided for you:" in ask


def test_the_standing_go_rule_names_the_third_giver() -> None:
    standing = " ".join(section(reference("rules.md"), "## The standing go").split())
    assert "Three things give it:" in standing
    assert "The user's typing `/roadmap:go`, for one section" in standing
    assert "`standing_go.on` in the status payload and in the `next` brief says it holds" in standing
    assert "and at once with `/roadmap:ask`" in standing
    assert 'every rule says to log with `STATE go took --from "<file>"`' not in standing
    for phrase in (
        "Under `/roadmap:go` the numbered rules apply as they do for the other two givers, while `standing_go.on` is true;"
        " nothing on the always-asked list below is loosened.",
        'Write the choice each rule says to log with `STATE go took --from "<file>"`',
        "never put on a shell line", "A question that asks for the user's own message is still asked.",
        "`STATE go take-cut <id>`", "print what go answered under `Decided for you:`",
    ):
        assert phrase in standing, phrase
    assert "6. Never type `/roadmap:run` for the user: the approval line stays the user's. Never remove a worktree a" in standing
    assert "Always asked." in standing and "release to main: `/roadmap:done` asks before it merges a trunk into main;" in standing


@pytest.mark.parametrize("name", ["intake", "setup", "plan", "tune", "run"])
def test_each_planning_and_run_skill_reads_standing_go_and_points_at_the_rule(name: str) -> None:
    flat = flat_text(command_text(name))
    assert "standing_go" in flat, name
    assert "references/rules.md" in flat and '"The standing go"' in flat, name


def test_the_questions_go_answers_carry_their_recommended_line() -> None:
    intake = flat_text(skill_text("intake"))
    for phrase in (
        "Recommended: the summary, because it is the quickest way to see what is open.",
        "Recommended: no, because the discussion is this round's input.",
        "Recommended: no, because the list above is complete as it stands.",
        "Recommended: in, because the user listed it.",
        "all <n> listed tasks are in",
        "Recommended: none, because the address can be set later with set header preview-url.",
        "Recommended: no, because the list is settled.",
        "Recommended: yes, because the user raised it.",
    ):
        assert phrase in intake, phrase
    assert "This question has no recommended answer, so the standing go does not answer it" in intake
    assert "Recommended: write, because the screen already holds the decisions." in skill_text("plan")
    assert "Do you want to discuss, or shall I write the spec from this?" in skill_text("plan")


def test_intake_writes_the_go_after_init_and_tune_once_the_round_is_tuning() -> None:
    intake = flat_text(section(skill_text("intake"), "## 5. Project-wide pass"))
    assert intake.index("--status intake") < intake.index(FULL_STATE + " go on")
    assert "When the standing go was given before this point, write it now" in intake
    assert "Before `init` there is no state file" in flat_text(skill_text("intake"))
    tune = flat_text(skill_text("tune"))
    assert tune.index("tune add --from") < tune.index(FULL_STATE + " go on")
    assert "write it now that the status is `tuning`" in tune
    assert "refuses a merged roadmap" in tune


def test_run_cut_question_asks_the_script_after_printing_it() -> None:
    run = run_text()
    q = run_file("run-cut.md")[run_file("run-cut.md").index("### 6.1"):]
    flat = flat_text(q)
    assert q.index("Question on <id> (<title>)") < q.index("STATE go take-cut <id>") \
        < q.index("**The answer**"), "print, ask the script, then the yes path"
    for phrase in (
        "right after printing the block, ask the script whether go answers it",
        "take the answer `cut <id> yes` at once, following the `yes` path below",
        "Decision (taken under /roadmap:go): <recommended>",
        "`taken` false: leave the question for the owner",
    ):
        assert phrase in flat, phrase
    assert "taken under /roadmap:go" in flat
    assert "It never covers a preflight `ask` row, a `user` row, a manual gate" in flat_text(run)


def test_decided_for_you_is_printed_where_the_section_ends() -> None:
    run = flat_text(loop_part("Quiescence and replies (part of section 15)"))
    assert "`STATE go show` lists answers taken (`took`, after the last `go: on`)" in run
    assert "under `Decided for you:`" in run
    planning = flat_text(reference("planning.md"))
    assert "print them just above the approval line, under `Decided for you:`" in planning
    manifest = flat_text(skill_text("manifest"))
    assert "`Decided for you:`" in manifest and manifest.index("Decided for you") < manifest.index("`approval_line` verbatim")
    assert "`Decided for you:` just above the approval line" in flat_text(skill_text("setup"))


@pytest.mark.parametrize("name", ["status", "next"])
def test_status_and_next_print_one_line_when_go_is_on(name: str) -> None:
    flat = flat_text(skill_text(name))
    line = "`Go is on for <standing_go.section>: recommended answers are taken. /roadmap:ask switches it off.`"
    assert flat.count(line) == 1
    assert "`standing_go.on` is true" in flat


def test_next_does_not_continue_into_go_or_ask() -> None:
    text = skill_text("next")
    go = section(text, "## 3. The go, only in the folder the command needs")
    for new in ("/roadmap:go", "/roadmap:ask"):
        assert new not in go and new not in never_section(text), new
        assert new not in frontmatter(text)["description"], new
    assert "(`run`, `done`, `intake`, `setup`, `tune`)" in flat_text(go)


def test_the_sentences_go_must_not_change_are_unchanged() -> None:
    standing = flat_text(section(reference("rules.md"), "## The standing go"))
    assert ("6. Never type `/roadmap:run` for the user: the approval line stays the user's. Never remove a worktree a"
            " roadmap run did not create.") in standing
    assert "release to main: `/roadmap:done` asks before it merges a trunk into main;" in standing
    assert "only an answer in the user's own message counts" in standing
    intake = flat_text(skill_text("intake"))
    assert "The answer, in the user's own message:" in intake, "the trunk question"
    run = flat_text(run_text())
    assert "Run a preflight `ask` fix without the user's `yes`, or a `user` fix at all." in run
    assert "Reply yes to run it." in run
    done = flat_text(skill_text("done"))
    assert "Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?" in done
    for name in ("go", "ask"):
        assert "Never type `/roadmap:run`" not in skill_text(name)


# ---------------------------------------------------------------- /roadmap:models (step 3, task 3)

MODELS_RUN_LINE = ("Models for this roadmap: judgement work on <name> (<tier>), building on <name> (<tier>),"
                   " <this roadmap's choice | this machine's defaults>. Change them with /roadmap:models.")
MODELS_INTAKE_LINE = ("Models for this roadmap: judgement work on <top name>, building on <builder name>"
                      " (this machine's defaults). Keep them? Recommended: yes")


def test_models_skill_is_user_invoked_and_has_the_three_forms() -> None:
    text = skill_text("models")
    flat = flat_text(text)
    assert frontmatter(text)["name"] == "models" and frontmatter(text)["disable-model-invocation"] == "true"
    assert f"{FULL_STATE} locate" in text and "No open roadmap in this repo. Start one with /roadmap:intake." in flat
    for command in ("models show --slug <slug>", "models set --slug <slug> --top <first> --builder <second>",
                    "models machine --slug <slug>"):
        assert f'cd "<home>" && {FULL_STATE} {command}' in text, command
    assert "Models for this roadmap: judgement work on <name> (<tier>), building on <name> (<tier>)," in flat
    assert f'git add docs/roadmap && git commit -m "Update roadmap <slug>" && {FULL_STATE} trunk push --slug <slug>' in flat
    assert "as `/roadmap:status tick` does" in flat
    assert "Leads already running keep the models they started with until they end." in flat
    never = " ".join(never_section(text).split())
    assert "Change the machine's settings: that is `/roadmap:install`." in never and "tier names only" in never
    assert "Invoke `/roadgit`" in never


def test_models_skill_is_not_a_phase_and_next_does_not_continue_into_it() -> None:
    assert "models" in ADDED and "models" not in COMMANDS
    next_text = skill_text("next")
    go = section(next_text, "## 3. The go, only in the folder the command needs")
    assert "/roadmap:models" not in go and "/roadmap:models" not in frontmatter(next_text)["description"]


def test_every_models_show_a_skill_runs_names_its_roadmap_or_the_machine() -> None:
    """Each command line `models show` in a skill or reference carries `--slug <slug>`, `--machine` or the what-if
    flags; the pointers `roles.X from models show` are not command lines."""
    seen = 0
    for path in sorted(ROOT.glob("skills/*/SKILL.md")) + sorted(ROOT.glob("references/*.md")):
        if path.name in ("models.md", "SKILL.md") and path.parent.name == "models":
            continue
        flat = " ".join(path.read_text(encoding="utf-8").split())
        for found in re.finditer(r"(roadmap_state\.py|STATE|\"\$\{CLAUDE_PLUGIN_DATA\}\") models show\b", flat):
            seen += 1
            tail = flat[found.end():found.end() + 30]
            if path.parent.name == "references" and path.name == "models.md":
                continue
            assert tail.startswith((" --slug <slug>", " --machine", " --top <tier>")), (path.name, tail)
    assert seen >= 6, seen
    assert f"{FULL_STATE} models show --machine" in skill_text("install")


def test_intake_asks_for_models_before_the_triage_subagent() -> None:
    intake = skill_text("intake")
    flat = flat_text(intake)
    assert MODELS_INTAKE_LINE in flat
    assert MODELS_INTAKE_LINE in flat_text(section(intake, "## 4. Home")), "the last question of the trunk step"
    assert flat.index(MODELS_INTAKE_LINE) < flat.index("**Triage draft (subagent).**"), "before the triage agent starts"
    assert flat.index("From here on, every shell command of this session starts with") < flat.index(MODELS_INTAKE_LINE)
    for phrase in (
        "models show --machine", "A yes stores nothing: the roadmap follows the machine's settings.",
        "A no: ask the two questions below, each in its own message, worded as `/roadmap:install` words them",
        "models show --top <tier> --builder <tier>", "(it stores nothing;",
        "they go into `init`'s `models` object",
        "this question is answered with its recommendation, a yes, like any other",
        '"models": {"top": "<tier>", "builder": "<tier>"}',
        "pass `model: <roles.triage from models show>` on this Agent call",
    ):
        assert phrase in flat, phrase


def test_run_prints_the_models_line_before_its_first_agent_and_asks_nothing() -> None:
    flat = flat_text(section(run_file("run-start.md"), "## 1. Where are we"))
    assert MODELS_RUN_LINE in flat
    assert "Print this one line, and ask nothing" in flat
    assert flat.index("**Models.**") < flat.index("`setup`: follow `references/planning.md`"), "before any agent starts"
    assert "models show --slug <slug>" in flat and "once, before the first agent of this session starts" in flat
    assert "`this roadmap's choice` when `source` is `roadmap`, else `this machine's defaults`" in flat
    assert "Whenever the status payload is read again, compare its `models` (`top`, `builder`, `source`)" in flat
    assert "`brief`'s `models:` line (`top=`, `builder=`, `source=`) is compared the same way." in flat
    assert "When they differ, run `models show --slug <slug>` again" in flat
    assert "A lead already running keeps the models its kickoff named until it ends." in flat


def test_models_reference_describes_a_roadmaps_own_tiers() -> None:
    flat = flat_text(reference("models.md"))
    for phrase in (
        "`models: top=<tier> builder=<tier>`", "`models: machine`", "The last such line in the file wins.",
        "never a model name", "`--machine` gives the machine's settings whatever the folder.",
        "`--top <tier> --builder <tier>` shows what a choice would give and stores nothing",
        "an error that asks for one", "A lead that is already running keeps the models its kickoff named",
        "STATE models show --slug <slug>",
    ):
        assert phrase in flat, phrase


def test_lead_kickoff_holds_the_look_at_placeholder_before_the_report() -> None:
    """Task 4: the gates a slice's merge makes ready are named in the Finish steps, before the report block."""
    lead = reference("lead-kickoff.md")
    assert "$look_at" in lead and lead.index("$look_at") < lead.index("5. Write exactly this block")
    assert "$look_at" not in reference("merge-forward-kickoff.md")
    assert "look_at" in rs.KICKOFF_KEYS


def test_run_prints_the_link_and_records_the_leads_look_at_lines() -> None:
    text = run_text()
    flat = " ".join(text.split())
    assert "Waiting on you: <id> — <done_when> Look at: <look_at> When done, reply: <reply>" in flat
    assert "printed only when the item's `look_at` is not empty" in flat
    for phrase in ("- look-at: <gate id> <path, URL or none>", "`look-at <gate-id>: <value>`", "`link gap` line",
                   "a missing link never turns a finished slice into a block"):
        assert phrase in flat, phrase


def test_status_prints_the_look_at_of_a_gate_and_of_a_waiting_item() -> None:
    flat = " ".join(skill_text("status").split())
    assert "` Look at: <look_at>.` when the gate's `look_at` is not empty" in flat
    assert "` Look at: <look_at>.` after the done-when when the item's `look_at` is not empty" in flat
    assert "Preview: <preview_url>.` when `preview_url` is set, and ` Look at: <look_at>.`" in flat


def test_bro_runs_nothing_and_writes_nothing() -> None:
    """Task 6: the bro skill's text names no state subcommand and no writing tool; /roadmap:next does not continue into it."""
    pinned = {SHARED_RULES, INTERPRETER, STATE_LINE}
    lines = [ln for ln in skill_text("bro").splitlines() if ln not in pinned and "`STATE <subcommand>`" not in ln]
    body = "\n".join(lines)
    assert "roadmap_state.py" not in body
    assert not re.search(r"\bSTATE\s+[a-z]", body), "bro names a state subcommand"
    assert not re.search(r"\b(Write|Edit|NotebookEdit|Agent)\b", body)
    assert not re.search(r"git (commit|push)", body)
    assert "```" not in body, "bro has no command block to run"
    nxt = " ".join(skill_text("next").split())
    assert "/roadmap:bro" not in nxt


def test_go_typed_in_tune_or_over_a_released_roadmap_is_held_in_chat() -> None:
    flat = flat_text(skill_text("go"))
    assert "whose `status` is `released` while `/roadmap:intake` is under way" in flat
    assert "hold the go in chat, and go on with intake, which writes the go after `init`" in flat
    assert "The one exception: while `/roadmap:tune` is under way in this session (the status is `merged`), the go is held in chat" in flat
    assert "writes the go once its status is `tuning`" in flat
    assert "a go typed now is held in chat" in flat_text(skill_text("tune"))
    assert "Before `init` there is no state file" in flat_text(skill_text("intake"))


def test_each_decided_for_you_block_prints_only_its_own_sections_answers() -> None:
    assert "`section_of_took` is `run`" in flat_text(run_text())
    assert "`section_of_took` is `planning`" in " ".join((ROOT / "references" / "planning.md").read_text(encoding="utf-8").split())
    assert "`section_of_took` `planning`" in flat_text(skill_text("manifest"))


# ---------------------------------------------------------------- the agent record and its watch (step 4, task 2)


def test_the_run_skill_has_the_per_role_table_of_what_a_stale_and_a_dead_agent_gets() -> None:
    run = " ".join(run_text().split())
    assert "| Role | `stale` | `dead` | Cap (second `dead`) |" in run
    rows = {
        "planner": ["stop it; `plan-check <id>` first, and adopt valid files as a resume does (§11.2; close its record with `agent end plan-<id> --outcome done`); otherwise move its two files to the scratchpad, never delete them, and start it again", "the row is blocked `planner stopped twice` for the owner"],
        "integrator": ["`git add -A && git merge --abort` in the integration worktree when a merge is in progress; enter §10 again", "check the worktree back out to its branch when `detached`, then follow `next`", "the wave's integration is blocked for the owner, as a failed integration is today"],
        "librarian": ["reclaim the compile lock only once no compile process for this wiki still runs, else wait for its 3600 s; start it again", "`librarian blocked: stopped twice`, as today"],
        "cut": ["stop it, enter the cut loop again", "a counted start: after the third, step 2's no-report question", "the existing `--no-report` question"],
        "merge-forward": ["already holds the merge of the trunk `<trunk>`, close it as done (`pr-check`); else abort an unfinished merge and start it again", "the row is blocked for the owner"],
    }
    for role, parts in rows.items():
        start = run.index(f"| {role} | nudge |")
        for part in parts:
            assert part in run[start:start + 900], (role, part)
    assert "`SendMessage({to: \"<name>\"" in run and "Roadmap PM: no commit, file edit or hold for <age>m" in run
    assert "read the agent's `restarts` in `status`'s `agents` first; `0` is the restart, `1` or more is the cap" in run
    assert "`STATE agent start <name> --role <role> --subject <subject> --cause dead`" in run
    assert "`agent end --outcome no-report` and the same restart (`--cause no-report`, counted with `dead`)" in run


def test_the_nudge_asks_for_minutes_and_the_reply_is_recorded() -> None:
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    assert ("\"Roadmap PM: no commit, checklist change or file edit for <age>m. Reply with your current task, whether you are"
            " blocked, and how many more minutes you need; commit what is green.\"") in ladder
    assert ("\"Roadmap PM: no commit, file edit or hold for <age>m. Reply with your current task, whether you are blocked,"
            " and how many more minutes you need.\"") in ladder
    assert "run `STATE agent extend <name> --for <minutes>`" in ladder and "30 when it names no number" in ladder
    assert "Blocked: no extension" in ladder and "`granted: false` needs no action" in ladder
    assert "The first `stale` line after an extension ended is nudged like a first one." in ladder
    loop = " ".join(run_file("run-loop.md").split())
    assert "An extended agent (§11.1) draws no line until its extension ends" in loop


def test_no_kill_without_the_check() -> None:
    ladder = run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2")
    answers = ladder[ladder.index("Its answers:"):ladder.index("2. `TaskStop` the lead")]
    assert "`extended: true`" in answers and "no `TaskStop`, no message, no commit" in answers[answers.index("`extended: true`"):]
    check = ladder.index("run `STATE agent check <name>`")
    assert check < ladder.index("| Role | `stale` | `dead` |")
    assert "Only `stop` goes on to the `TaskStop`; `extended` and `alive` do nothing" in ladder[check:]
    # an agent known gone is not asked about, a slot pause is a stop too, and a slice with an open PR has no watcher line
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    assert "Run no `agent check` here: the agent is gone, not silent." in resume
    assert "never for a record a resume found `lost` (§11.2)" in ladder
    paused = run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.")
    assert "On a `dead` line, run `STATE agent check lead-<id>` first and pause only on `stop`." in paused
    assert "When it answers `extended: true`, run `pr-check` again once its `until` has passed" in flat_text(loop_part("The dirty tree (part of section 9)"))
    assert "relaunch once its age passes twice `stale-after`, unless it is extended" in " ".join(skill_text("status").split())


def test_the_watcher_lines_for_agents_and_the_usage_limit_and_resume_rules_are_documented() -> None:
    run = " ".join(run_text().split())
    assert ("`stale agent <name> age=<n>m`, `dead agent <name> age=<n>m` and `heartbeat agent <name> age=<n>m`,"
            " with the same stages, thresholds and 30-minute repeat as a lead's") in run
    assert "a new attempt's record starts clean" in run
    resume = " ".join(run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3").split())
    assert "An open agent record (an entry of `status`'s `agents` that is no lead, with `lost` true" in resume
    assert "(`agent start ... --cause dead`, counted, so an agent that dies at launch cannot loop" in resume
    limit = " ".join(run_text().split())
    assert "`agent start <name> --role <role> --subject <subject> --cause limit`, which keeps its attempt number and is not counted" in limit
    assert "`--cause limit` (it died on a usage limit, §11.3; not counted)" in limit
    assert "`--cause no-report` (no usable report; counted like `dead`)" in limit


def test_the_usage_limit_is_written_to_disk_and_read_back_by_a_fresh_session() -> None:
    """Step 5, task 4: `limit back` is written where the session comes back from a limit, `agent end
    --outcome limit` where an agent died on one, and a fresh session reads `limit_back` and `wait_until`."""
    run = run_text()
    flat = " ".join(run.split())
    back = "Run `roadmap_state.py limit back` once, at that moment, before anything else (§11.3)."
    moved = back.replace("roadmap_state.py ", "STATE ")  # the same line in a reference file
    sweep = " ".join(run_file("run-loop.md").split())
    ladder = " ".join(run_watchdog_section(run_file("run-watchdog.md"), "### 11.1", "### 11.2").split())
    resume = " ".join(run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3").split())
    paused = " ".join(run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12.").split())
    assert moved in sweep and ladder.count(moved) == 2 and resume.count(moved) == 2
    assert resume.count("In a fresh session, a `limit_back` in `status` that is not null says the same.") == 2
    assert ("Run `STATE limit back` once, at that moment, before anything else, and make the bookkeeping"
            " commit: `status` then shows `limit_back` (`at`, `minutes`) for 60 minutes") in paused
    assert ("A `limit_back` that is not null is this leg: this roadmap's session came back from a usage limit"
            " `minutes` ago, so treat a lead lost in that time as paused by the limit.") in paused
    # an agent that died on a usage limit: its record is closed with the outcome, and its wait is read back
    cut = run_watchdog_section(run_file("run-dispatch.md"), "## 6.", "## 7.") + " " + flat_text(run_file("run-cut.md"))
    assert ("A failure that names a usage limit: the start is not counted. Close its record with"
            " `STATE agent end cut-<id> --outcome limit` (no `--from`), not `no-report`.") in cut
    assert ("One whose agent died on a usage limit waits there until the `wait_until` of `cut-<id>` in `status`'s"
            " `agents` has passed (its record ended with `--outcome limit`, step 4): do not start it again before it."
            " Then `cut --resolving` reads that end from the Log and does not count the start, in a fresh session"
            " too.") in cut
    assert "A fresh session also reads `status`'s `limit_back`: when it is not null" in cut
    assert "cannot know" not in cut
    assert "`--cause limit` beside `--after-limit` or when `cut` answers `counted: false`" in cut
    assert ("An agent that died on a usage limit ends with `agent end <name> --outcome limit`, no `--from`: its entry"
            " in `agents` then carries `wait_until` (its end plus 60 minutes) and runs nowhere; start it again no"
            " earlier, with `--cause limit` (§11.3). Until then it keeps the run awake (§15).") in flat
    assert ("When it dies, close its record with `agent end <name> --outcome limit` (no `--from`); its entry in"
            " `status`'s `agents` then carries `wait_until`: do not start it again before that minute. That entry"
            " keeps the run awake (§15); at each monitor expiry (§9) and on a resume (§11.2), one whose"
            " `wait_until` has passed restarts as above (a cut agent through §6 step 2).") in paused
    # §15 counts it live already: an entry of `agents` that is no lead
    quiet = " ".join(section(run, "## 15. Stops and quiescence").split())
    assert "An open agent record (an entry of `status`'s `agents` that is no lead, §9)" in quiet
    # what the text runs exists
    assert "limit" in rs.AGENT_OUTCOMES
    rs.build_parser().parse_args(["limit", "back"])
    rs.build_parser().parse_args(["agent", "end", "cut-api", "--outcome", "limit"])


def test_every_agent_start_and_end_is_written_where_the_skills_read_the_report() -> None:
    run = " ".join(run_text().split())
    done = " ".join(skill_text("done").split())
    planning = " ".join(reference("planning.md").split())
    for name, text, state in (("run", run, "STATE"), ("done", done, "roadmap_state.py")):  # run's is in run-wave.md
        assert f"`{state} agent start librarian-w<N> --role librarian --subject <N>`" in text, name
        assert f"`{state} agent end librarian-w<N> --outcome done --from <reply>`" in text, name
        assert f"`{state} agent end librarian-w<N> --outcome blocked --from <reply>`" in text, name
    assert "`STATE agent start integrator-w<N> --role integrator --subject <N>`" in run
    assert "`STATE agent end integrator-w<N> --outcome done --from <reply>`" in run
    assert "`STATE agent end integrator-w<N> --outcome blocked --from <reply>`" in run
    assert "`STATE agent start mf-<id> --role merge-forward --subject <id>`" in run
    assert "`STATE agent end mf-<id> --outcome done|blocked|no-report [--from <reply>]`" in run
    assert "`STATE agent start cut-<id> --role cut --subject <id>`" in run
    assert "`STATE agent end cut-<id> --outcome done|blocked --from <reply>`" in run
    assert "`STATE agent start plan-<id> --role planner --subject <id>`" in planning
    assert "`STATE agent end plan-<id> --outcome done|blocked --from <reply file>`" in planning
    # the old free lines are gone: the concerns reach the Log through the report file
    for text in (run, done):
        assert 'log "wave <N> integration blocked' not in text
        assert 'log "librarian blocked: <collisions' not in text
    assert 'log "librarian blocked: stopped twice"' in run and 'log "librarian blocked: stopped twice"' in done


def test_an_open_agent_record_keeps_the_run_awake_and_no_agent_line_is_written_by_hand() -> None:
    run = " ".join(run_text().split())
    assert ("An open agent record (an entry of `status`'s `agents` that is no lead, §9), merge-forward's included,"
            " is a live agent.") in run
    assert "A record with no end line is an open agent: it keeps the run awake (§15)." in run
    assert ("Write an `agent` or `integration ` Log line, or type an agent's report text into a shell line:"
            " the script writes them") in run
    assert "(`log` refuses a text that starts `agent `)" in run


def test_run_skill_section_10_writes_every_integration_step_through_the_script() -> None:
    run = " ".join(run_text().split())
    for sentence in (
        "Every step of the integration is a Log line the script writes (`STATE integrate step <N> <kind> [<id>]`;"
        " `log` refuses a text that starts `integration `)",
        "`integrate step <N> started` here, unless `STATE integrate steps` already shows `started: true` (a re-entry)",
        "`STATE integrate steps` lists such a merge under `needs_checks` until its run passes (`next` is `checks`).",
        "`integrate step <N> merging <id>`, `cd \"<worktree>\" && git merge --no-ff <that slice's branch>`, then"
        " `integrate step <N> merged <id>`; one bookkeeping commit per merge holds its steps.",
        "`integrate step <N> checks-passed <id>` or `checks-failed <id>`, and the bookkeeping commit.",
        "`STATE integrate step <N> merged <id> --via <slice>`",
        "for a conflict `STATE integrate step <N> conflict <id>`",
        "then `STATE integrate step <N> opened --pr <n>` and the bookkeeping commit",
    ):
        assert sentence in run, sentence
    assert "came in through the cut" not in run and 'log "integration' not in run
    script = (ROOT / "scripts" / "roadmap_state.py").read_text(encoding="utf-8")
    assert "LOG_INTEGRATION_LEGACY_RE" not in script


def test_run_integration_merges_all_then_checks_once() -> None:
    run = " ".join(run_text().split())
    step3 = run[run.index("3. **Merge every slice, then run the checks once.**"):run.index("4. **Land.**")]
    for sentence in (
        "Run no checks between two clean merges: the next merge follows at once.",
        "A merge that needed a resolution (a `--via` merge, or the integrator's after a conflict) gets its own"
        " run of the checks before the next merge, under the red-check rule (§9)",
        "After the last merge, run the checks once at the tip, in the worktree on its branch, in one Bash call:",
        'cd "<worktree>" && <setup-checks> > <scratchpad>/integrate-w<N>-tip.txt 2>&1; code=$?;'
        ' cd "<home>" && STATE integrate tip --from <scratchpad>/integrate-w<N>-tip.txt --exit "$code"',
        'cd "<worktree>" && git checkout --detach <probe_at sha> || exit 1; <setup-checks> >'
        ' <scratchpad>/integrate-w<N>-probe.txt 2>&1; code=$?; git checkout <branch> || exit 1; cd "<home>" &&'
        ' STATE integrate probe --at <probe_at sha> --from <scratchpad>/integrate-w<N>-probe.txt --exit "$code"',
        "`integrate tip` judges the run in place of the red-check rule's comparison",
        "it subtracts the flaky ids of every slice of the wave",
        "`cd \"<worktree>\" && git checkout --detach <probe_at sha>`",
        "`cd \"<worktree>\" && git checkout <branch>`",
        "`STATE integrate probe --at <probe_at sha> --from <scratchpad>/integrate-w<N>-probe.txt --exit \"$code\"`",
        "Never judge a probe yourself",
        "`STATE integrate problem --to <scratchpad>/integrate-w<N>-problem.md`",
        "After its `done`, `next` is `tip`: run the tip again.",
        "`next` is `blocked` (the same ids red after two integrator rounds, or a third search): the wave is blocked",
        "**A resume** (a re-entry, a compaction, the integrator's restart of §11.1) runs `STATE integrate steps`.",
        "When `detached` is true, run `cd \"<worktree>\" && git checkout <branch>` first. Then follow `next`:",
    ):
        assert sentence in step3, sentence
    for value in ("`merge`", "`checks`", "`tip`", "`probe`", "`integrator`", "`land`", "`blocked`"):
        assert value in step3[step3.index("Then follow `next`:"):][:400], value
    assert step3.index("git checkout <branch>` first") < step3.index("Then follow `next`:")
    assert "integrate-w<N>-<id>.txt" in step3 and step3.count("integrate-w<N>-<id>.txt") == 1  # the resolved merge's own run
    assert "its checks are not run again" not in run
    assert "merge nothing, run that slice's checks again" not in run
    assert "`needs_checks` every slice whose `merged` step has no `checks-passed` after it" not in run
    assert "**Merge, one slice at a time,**" not in run


def test_run_integration_tip_refused_on_an_uncommitted_change() -> None:
    run = " ".join(run_text().split())
    step3 = run[run.index("3. **Merge every slice, then run the checks once.**"):run.index("4. **Land.**")]
    for sentence in (
        "An `error` that the worktree holds uncommitted changes is a stop (§15): print the paths it names; never commit,"
        " stash or discard them yourself.",
        "Nothing was written, so no bookkeeping commit follows.",
    ):
        assert sentence in step3, sentence
    assert step3.index("could not start") < step3.index("uncommitted changes") < step3.index("A tip that passed: step 4.")


def test_run_integration_close_follows_the_landing() -> None:
    run = " ".join(run_text().split())
    step3 = run[run.index("3. **Merge every slice, then run the checks once.**"):run.index("4. **Land.**")]
    assert "`land` (step 4), `close` (step 5), `blocked`; null: nothing is left." in step3
    step5 = run[run.index("5. **Close the slice PRs**"):run.index("The integration worktree stays")]
    assert ("A re-entry whose `integrate steps` gives `next: close` goes to this step directly: no push, no"
            " `gh pr create`, no merge again.") in step5


def test_run_baseline_tries_reuse_first() -> None:
    baseline = " ".join(section(run_file("run-wave.md"), "## 3. Baseline, once per wave").split())
    assert baseline.index("run `STATE baseline reuse`") < baseline.index("baseline capture --from")
    assert "Before the command, run `STATE baseline reuse`" in baseline
    assert "`reused: true`: the baseline is taken; make the bookkeeping commit and skip the command below." in baseline
    assert "`reused: false`: run the baseline as follows." in baseline
    assert "Skip it when the Log already holds a `baseline:` line for wave `<N>` (a resume)." in baseline


def test_the_lead_kickoff_has_the_helper_lines() -> None:
    text = " ".join((ROOT / "references" / "lead-kickoff.md").read_text(encoding="utf-8").split())
    for sentence in (
        "When you start an implementer or the reviewer, write the line `- helper <name> started <ISO minute>` into your checklist,"
        " and `- helper <name> ended <ISO minute>` when it reports:",
        "`<name>` is the `name` of its Agent call (lower-case letters, digits and hyphens) and the minute the local `YYYY-MM-DDTHH:MM`.",
        "The orchestrator lists the helpers that have started and not ended under your row; the write is a sign of life too.",
    ):
        assert sentence in text, sentence
    assert text.index("busy-until: <ISO minute>") < text.index("- helper <name> started") < text.index("Subagents for implementation")


def test_planners_get_their_record_right_before_launch_and_the_cut_restart_writes_one_start() -> None:
    planning = " ".join(reference("planning.md").split())
    assert ("Right before each planner's launch, not while it waits for a free slot, run"
            " `STATE agent start plan-<id> --role planner --subject <id>` (run §9)") in planning
    assert "`STATE agent end plan-<id> --outcome done`" in planning
    assert "`STATE set slice <id> lead-id=plan-<id>` for each slice of this round" in planning
    run = " ".join(run_text().split())
    assert ("The cut agent is the exception: its restart enters the cut loop (§6 step 2), whose step 3 writes the start,"
            " with `--cause dead`; write no other.") in run
    assert "This is the cut agent's only start: the restart of §11.1 writes no second one." in run


def test_each_mark_is_written_by_its_step_and_read_by_the_step_that_would_repeat_it() -> None:
    """Step 5, task 6: the smoke's head, the wave's memory command, the slice PRs' close, the tail's changelog
    entry and note are written when their step is done and read back on a re-entry; the red check reads `flaky`."""
    run = " ".join(run_text().split())
    leads = " ".join(section(run_file("run-dispatch.md"), "## 7. Leads — lease first, then launch").split())
    assert ("plus `flaky` when it carries its optional `- flaky: <ids, comma-separated, or none>` line (the script"
            " logs it as `flaky <id>: <ids>`, which the red check reads, §9)") in leads
    smoke = " ".join(section(run_file("run-start.md"), "## 8. One-slice smoke (first run of a project only)").split())
    assert "write it at once: `STATE mark smoke-start --value <that head>`." in smoke
    assert "A re-entry whose `status` shows `smoke-start` in `marks` notes no new head: that value is the noted head." in smoke
    assert ("Read those from `flaky` in `status` (the slice's ids, which `report` stored from the report's `- flaky:`"
            " line); a report without that line names them in its `verification` or `concerns`.") in run
    integrate = " ".join(section(run_file("run-wave.md"), "## 10. Integrate policy, in its own worktree").split())
    assert ("After the last one, `STATE integrate step <N> closed` and the bookkeeping commit. A re-entry"
            " whose `integrate steps` lists a `closed` step closes nothing again.") in integrate
    boundary = " ".join(section(run_file("run-wave.md"), "## 13. Wave boundary").split())
    assert ("Then write it at once: `STATE mark memory-w<N>`, whatever its result. A re-entry whose `status`"
            " shows `memory-w<N>` in `marks` does not run the memory command again.") in boundary
    tail = " ".join(reference("tail.md").split())
    assert "run `STATE mark tail-changelog --value <the changelog's path>` at once." in tail
    assert "already holds `tail-changelog` (a re-entry), the entry is there: do not write it again." in tail
    assert "run `STATE mark tail-note --value <the note's path>` at once." in tail
    assert "already holds `tail-note` (a re-entry), the note is at that path: do not create another." in tail
    assert "the path the `tail-note` mark in `marks` holds (no `--note` when there is no such mark" in tail


# ---------------------------------------------------------------- step 5, task 7: kickoffs and reports by path

RUNFILES_LAUNCHES = {
    "references/run-loop.md": ("`STATE kickoff merge-forward <id> --prompt-to <runfiles>/mf-<id>.md`",),
    "references/run-dispatch.md": ("`STATE kickoff lead <id> --prompt-to <runfiles>/lead-<id>.md`",),
    "references/run-cut.md": (
        "`STATE kickoff cut <id> --problem-from <runfiles>/cut-<id>-problem.md --prompt-to <runfiles>/cut-<id>.md`",
    ),
    "references/run-wave.md": (
        "`STATE kickoff integrator --problem-from <scratchpad>/integrate-w<N>-problem.md"
        " --prompt-to <runfiles>/integrator-w<N>.md`",
        "`STATE kickoff librarian --prompt-to <runfiles>/librarian-w<N>.md`",
    ),
    "skills/done/SKILL.md": ("`roadmap_state.py kickoff librarian --prompt-to <runfiles>/librarian-w<N>.md`",),
    "references/planning.md": ("`STATE kickoff planner <id> --prompt-to <runfiles>/plan-<id>.md`",),
}
RUNFILES_AGENTS = {
    "references/run-loop.md": ("mf-<id>",),
    "references/run-dispatch.md": ("lead-<id>",),
    "references/run-cut.md": ("cut-<id>",),
    "references/run-wave.md": ("integrator-w<N>", "librarian-w<N>"),
    "skills/done/SKILL.md": ("librarian-w<N>",),
    "references/planning.md": ("plan-<id>",),
}
REPORTS_BY_PATH = (
    "**Reports by path.** Every agent, a lead too, writes its closing block to `<runfiles>/report-<name>.md`, the"
    " file its kickoff names (`<name>` is its agent name: `lead-<id>` for a lead), and replies with two lines:"
    " `report: <that path>` and `status: <the block's status>`. That path is `<reply>` wherever a step passes one,"
    " here and in §6, §7, §10 and §12: give it to `report`, `agent end --from` and `cut` as it is, without reading"
    " or copying it. A reply that holds the block itself (the agent could not write the file): save it with the"
    " Write tool to `<runfiles>/report-<name>.md` and pass that. Rendering a kickoff removes the report file an"
    " earlier agent of that name left, so a relaunched agent starts with no report file."
)
ONE_LINE_PROMPT = "When your prompt is one line that names a file as your whole instruction, read that file first and follow it."


@pytest.mark.parametrize("path", sorted(RUNFILES_LAUNCHES))
def test_every_launch_renders_its_kickoff_into_the_hand_off_folder(path: str) -> None:
    flat = flat_text((ROOT / path).read_text(encoding="utf-8"))
    for launch in RUNFILES_LAUNCHES[path]:
        assert launch in flat, launch
    for name in RUNFILES_AGENTS[path]:
        assert f'`Agent({{name: "{name}", prompt: <its prompt>}})`' in flat, name


def test_no_launch_passes_the_kickoff_text_or_saves_a_reply_in_the_scratchpad() -> None:
    banned = ("<its text>", "prompt: <text", "Save its reply", "Save each reply", "Save the planner's reply",
              "<scratchpad>/lead-", "<scratchpad>/plan-", "<scratchpad>/cut-<id>", "<scratchpad>/integrator-",
              "<scratchpad>/librarian-")
    hits = [f"{path.relative_to(ROOT).as_posix()}: {phrase}" for path in doc_files() for phrase in banned
            if phrase in flat_text(path.read_text(encoding="utf-8"))]
    assert not hits, hits


def test_the_hand_off_folder_and_reports_by_path_are_defined() -> None:
    run = skill_text("run")
    opening = flat_text(run[:run.index("## Index")])
    assert ("`<runfiles>` is this roadmap's hand-off folder: the `dir` that `roadmap_state.py runfiles` prints (run it"
            " once per session; it creates the folder). Kickoffs, agents' reports and the cut's problem and answer files"
            " go there, never into the scratchpad; the orchestrator never reads a kickoff file.") in opening
    assert REPORTS_BY_PATH in flat_text(section(run, "## 9. The PM loop"))
    leads = flat_text(section(run_file("run-dispatch.md"), "## 7. Leads — lease first, then launch"))
    assert ("Leads report with a `## Lead report` block in the report file their kickoff names (§9): parse it with"
            " `STATE report <reply>`, which returns `slice, pr, status, verification, concerns`") in leads
    assert "the prompt is the `prompt` of its JSON, one line that names the file." in leads
    planning = flat_text(reference("planning.md"))
    assert ("`<runfiles>` is the roadmap's hand-off folder, the `dir` that `STATE runfiles` prints (run it once per"
            " session): kickoffs and reports go there, and the orchestrator never reads a kickoff file.") in planning
    assert ("The planner's reply names its report file, `<runfiles>/report-plan-<id>.md`, the reply file below (a"
            " reply that holds the block itself: save it there with the Write tool; a headless planner's reply is"
            " `<runfiles>/plan-<id>.out`, which the script follows to that file).") in planning
    done = flat_text(skill_text("done"))
    assert "where `<runfiles>` is the `dir` of `roadmap_state.py runfiles`" in done
    assert "`<reply>` is the report file its reply names, as run §9 says" in done



# the seven kickoffs whose agent writes a report file, and the one rule each holds for a refused Write (task 1.3)
REPORT_KICKOFFS = ("lead-kickoff.md", "plan-kickoff.md", "recheck-kickoff.md", "cut-kickoff.md",
                   "integrator-kickoff.md", "librarian-kickoff.md", "merge-forward-kickoff.md")
REPORT_REFUSED_RULE = (
    "If the Write tool refuses your report file, from that refusal on never write it another way: no shell command,"
    " no other tool, no other file name. Keep your failed-attempt lines, and reply once, in place of the two lines and"
    " as the last thing you say: start the reply with the block below, then write a line `## Attempts` and those lines"
    " under it, so a reply cut short loses attempt lines, never the block. The orchestrator saves that reply as your"
    " report file. The block:"
)


@pytest.mark.parametrize("name", REPORT_KICKOFFS)
def test_every_kickoff_holds_the_one_rule_for_a_refused_report_file(name: str) -> None:
    flat = flat_text(reference(name))
    assert flat.count(REPORT_REFUSED_RULE) == 1, name
    assert "cannot be written" not in flat and "reply with the block itself instead" not in flat, name
    # the rule comes after the failed-attempt line, which writes into the same file, and right before the block
    assert flat.index("Write each failed attempt") < flat.index(REPORT_REFUSED_RULE), name
    assert flat[flat.index(REPORT_REFUSED_RULE) + len(REPORT_REFUSED_RULE):].lstrip().startswith("## "), name
    # the reply puts the block first and the attempts after it, so a notification cut at its end keeps the block;
    # the report file written by the Write tool keeps its own order: attempt lines, then the block
    assert REPORT_REFUSED_RULE.index("start the reply with the block") < REPORT_REFUSED_RULE.index("`## Attempts`")
    assert "keep those lines and write the block below them" in flat, name
    # nothing else says to write the report through a shell: no sentence that names the report file names a shell
    rest = flat.replace(REPORT_REFUSED_RULE, " ")
    sentences = re.split(r"(?<=[.;:])\s", rest)
    shell = [s for s in sentences if ("$report_path" in s or "report file" in s) and re.search(r"\bshell\b", s)]
    assert not shell, (name, shell)
    assert not re.search(r"(?:>>?|\btee|\bOut-File|\bSet-Content)\s*\"?\$report_path", rest), name


def test_the_orchestrator_saves_a_reply_that_holds_the_block() -> None:
    # one rule on the orchestrator's side, run §9; every other pick-up points at it or says the same
    assert ("A reply that holds the block itself (the agent could not write the file): save it with the"
            " Write tool to `<runfiles>/report-<name>.md` and pass that.") in REPORTS_BY_PATH
    for path in ("references/run-cut.md", "references/run-wave.md"):
        flat = flat_text((ROOT / path).read_text(encoding="utf-8"))
        assert "`<reply>` is the report file its reply names (§9)" in flat, path
    assert "`STATE agent end mf-<id> --outcome done|blocked|no-report [--from <reply>]` (§9)" in flat_text(
        run_file("run-loop.md"))
    planning = flat_text(reference("planning.md"))
    assert ("When it reports (its reply file as step 5.1 says, a reply that holds the block included), run"
            " `STATE agent end plan-<id> --outcome done|blocked --from <reply file>`") in planning
    assert ("(a reply that holds the block itself: save it with the Write tool to"
            " `<runfiles>/report-librarian-w<N>.md`)") in flat_text(skill_text("done"))


ANSWERS_LEAD = (
    "Before you report `status: blocked`, here or in step 5, read `$answers_path` when that file exists: the"
    " orchestrator writes the user's answers there, one dated line each. An answer there that settles what blocks"
    " you is followed: note it in your checklist and go on. Otherwise report `blocked`. Never write that file."
)
ANSWERS_ORCHESTRATOR = (
    "**An answer for a live agent.** Whenever the user's answer, approval or instruction is meant for a live agent,"
    " first write it to `<runfiles>/answers-<name>.md` (`<name>` is the agent's name: `lead-<id>` for a lead), and"
    " only then send it with `SendMessage`. Write that file with the Write tool, never through a shell line: read it"
    " first when it is there, then write it whole with the answer added as a new last line,"
    " `<YYYY-MM-DD HH:MM> <the answer>`, since the Write tool replaces the file. Never put a secret value in it. A"
    " lead reads that file before it reports `blocked`, and a relaunched lead finds it there."
)


def test_a_lead_reads_its_answers_file_before_it_reports_blocked() -> None:
    lead = reference("lead-kickoff.md")
    stops = flat_text(lead[lead.index("\nStop list\n"):])
    assert ANSWERS_LEAD in stops
    flat = flat_text(lead)
    assert ("except your report file `$report_path` (the last step) and the answers file `$answers_path`, which you"
            " only read.") in flat
    assert flat.index("Stop list") < flat.index("read `$answers_path`")
    for name in REPORT_KICKOFFS:
        if name != "lead-kickoff.md":
            assert "$answers_path" not in reference(name), f"{name}: leads only"


def test_the_orchestrator_writes_an_answer_before_it_sends_it() -> None:
    replies = flat_text(section(run_file("run-loop.md"), "## Quiescence and replies (part of section 15)"))
    assert ANSWERS_ORCHESTRATOR in replies
    # reachable while the run is awake: the core's §9 Events list names the event and the place
    events = section(skill_text("run"), "## 9. The PM loop")
    events = events[events.index("**Events**, each read when it comes:"):events.index("Loop until the wave is merged")]
    assert ('- the user\'s answer for a live agent: `run-loop.md`, "Quiescence and replies", "An answer for a live'
            ' agent";') in events.splitlines()
    rule = ANSWERS_ORCHESTRATOR
    assert rule.index("first write it to `<runfiles>/answers-<name>.md`") < rule.index("only then send it with `SendMessage`")
    assert "never through a shell line" in rule and "Never put a secret value in it" in rule


REPEATED_REPORT = (
    "**A repeated report.** This holds for every agent: a lead, a planner and every other. A notification from an"
    " agent whose report of the same launch was already parsed, that carries nothing new (the same report again, or"
    " a note that nothing changed), gets no action and no chat line. A report that differs from the parsed one (a concern added, a tree"
    " made clean) is new: parse it as the first one was, unless the agent's `agent end` has run or it is a lead whose"
    " slice is merged. Such a report gets no `agent end` and no `pr-check` (the first is refused, the second fails on a"
    " merged PR): write `late report <name>: <what changed>` with the Write tool to `<scratchpad>/late-<name>.txt` and"
    " run `STATE log --from \"<scratchpad>/late-<name>.txt\"`, and nothing else. The reply to a message the orchestrator sent that agent (the"
    " dirty tree, a nudge) is never a repeat, even when it reads the same."
)
SLICE_COUNTS = (
    "**Slice counts in chat.** Every number of slices written in chat (merged, building, planned, left) is read from"
    " `STATE brief`, run at that moment: `merged=<merged slices>/<all slices>` on its first line, and one line per"
    " slice that is not merged, with its status. Never take a count from memory or from the notifications."
)


def test_a_repeated_report_draws_no_chat_line_and_counts_come_from_brief() -> None:
    report = flat_text(section(run_file("run-loop.md"), "## A lead's report (part of section 9)"))
    assert REPEATED_REPORT in report and SLICE_COUNTS in report
    assert flat_text(run_text()).count("**A repeated report.**") == 1, "stated once"
    assert ("A repeated report, and every count of slices in chat: `run-loop.md` in this folder, part \"A lead's"
            " report\", paragraphs \"A repeated report\" and \"Slice counts in chat\".") in flat_text(reference("planning.md"))
    # `brief` prints the count the rule names
    assert "`roadmap <slug> status=<status> wave=<N> trunk=<trunk> merged=<merged slices>/<all slices>`" in flat_text(
        run_file("run-start.md"))


def test_headless_launches_read_and_write_in_the_hand_off_folder() -> None:
    run = [line for line in run_text().splitlines() if "claude -p " in line]
    assert len(run) == 1 and ' < "<runfiles>/lead-<id>.md" > "<runfiles>/lead-<id>.out"' in run[0], run
    planning = [line for line in reference("planning.md").splitlines() if "claude -p " in line]
    assert len(planning) == 1 and ' < "<runfiles>/plan-<id>.md" > "<runfiles>/plan-<id>.out"' in planning[0], planning
    leads = flat_text(section(run_file("run-dispatch.md"), "## 7. Leads — lease first, then launch"))
    assert "`STATE kickoff lead <id> --out <runfiles>/lead-<id>.md` writes it byte for byte" in leads
    assert ("`<runfiles>/lead-<id>.out` holds its reply: pass that file as `<reply>`, and the script reads the report"
            " file its `report:` line names") in leads
    assert "`STATE kickoff planner <id> --out <runfiles>/plan-<id>.md`" in flat_text(reference("planning.md"))


def test_a_stalled_lead_s_replacement_gets_the_paragraph_and_the_prompt_line() -> None:
    watchdog = flat_text(section(run_file("run-watchdog.md"), "## 11. Stale ladder and resume"))
    assert ("Launch a fresh `lead-<id>` (§7 step 2) whose prompt is this paragraph, a blank line, then the `prompt`"
            " line of its kickoff (a headless lead gets the paragraph inserted at the top of its kickoff, after the"
            " `/contract` line when the kickoff opens with one, written to its `--out` file with the Write tool):") in watchdog


def test_done_clears_the_hand_off_folder_after_its_last_report() -> None:
    done = skill_text("done")
    close = flat_text(section(done, "## 4. Close"))
    assert ("when home is still there). In the same run, from home (`<home>`), `roadmap_state.py runfiles --clear`: it removes"
            " this roadmap's hand-off folder, whose kickoffs and reports are no longer needed; a folder already gone is"
            " no error.") in close
    flat = flat_text(done)
    assert flat.count("runfiles --clear") == 1
    assert flat.index("agent end librarian-w<N> --outcome no-report") < flat.index("runfiles --clear")


@pytest.mark.parametrize("name", AGENT_FILES)
def test_agent_definitions_read_the_file_a_one_line_prompt_names(name: str) -> None:
    _, _, body = agent_frontmatter(name)
    assert ONE_LINE_PROMPT in " ".join(body.split()), name


# ---------------------------------------------------------------- brief, the short resume (step 5, task 8)

BRIEF_PLAIN = (
    "`brief` prints plain text, not JSON: its first line is"
    " `roadmap <slug> status=<status> wave=<N> trunk=<trunk> merged=<merged slices>/<all slices>`,"
    " then, each only when it holds something, the go (`go:`), the models (`models:`), one line per slice that is"
    " not merged (status, flags,"
    " age, PR, launcher, title), the open agents (`agents:`), the paused slices (`paused:`), what waits for the user"
    " (`waiting:`), the watcher (`watcher:`), a return from a usage limit (`limit:`), the marks (`marks:`), and last"
    " `next:`, what to do and the file and section to read for it."
)
BRIEF_IN_PLACE = (
    "It is the read of a start, of a resume (§11.2) and of each monitor expiry (§9), in place of a full `status`:"
    " a start runs it plain; a resume and an expiry run it with `--live`, which adds each row's `orphaned` and"
    " `lead-lost` flags as `status --live` does. `status` stays where a step needs a value `brief` does not print"
    " (the tuning round's `last_wave`, the red check's `flaky`, the board, `/roadmap:status`)."
)
BRIEF_FIELD_SOURCE = (
    "A step that reads a field `brief` does not print, or prints cut short (a row's `started`, its full"
    " `blocked` text, a cut question's text and its `Recommended:` line, a stored cut `answer`,"
    " `concurrency`, `flaky`, a mark's full value, `last_wave`), runs `STATE status` at that"
    " step and reads it there; no step runs it only to find its place."
)
BRIEF_EXPIRY = (
    "At each monitor expiry, read the task list with `ListAgents`, then make one read, in place of a full `status`:"
    " `STATE brief --live <this session's lead ids>` (the ids as the sweep below defines them). Its"
    " `paused:` line is what the probe reads (`due=true`; the probe itself is §11.3's), its slice lines carry the"
    " `orphaned` flags the sweep reads, its `agents:` line shows each `wait_until`, a slice line with `cut=resolving`"
    " is a row for the cut sweep below, and its `waiting:` line names each cut answer to apply (`cut answered`)."
)
BRIEF_RESUME = (
    "This `brief --live \"\"` is the resume's read, in place of a full `status`: beside the lines of §1's `brief`"
    " (the paused slices, the open agents and their `wait_until`, what waits, `limit:`) it carries each row's"
    " `orphaned` and `lead-lost` flags."
)


def test_brief_reads_name_an_existing_file_and_heading() -> None:
    assert rs.PLUGIN_ROOT == ROOT
    assert set(rs.BRIEF_READS) == set(rs.BRIEF_NEXT)
    for situation, (file, heading) in rs.BRIEF_READS.items():
        path = ROOT / file
        assert path.is_file(), (situation, file)
        lines = path.read_text(encoding="utf-8").splitlines()
        assert any(line == heading or line.startswith(heading + " ") for line in lines), (situation, heading)
        assert rs.brief_reads()[situation] == f"{path.as_posix()} {rs.brief_section_label(heading)}"
    assert rs.brief_section_label("## 9. The PM loop") == "§9"
    assert rs.brief_section_label("### 11.2 Resume") == "§11.2"
    assert rs.brief_section_label("3. **Spawn planners.**") == "step 3 (Spawn planners)"


def test_run_reads_brief_on_a_start_a_resume_and_each_expiry() -> None:
    run = skill_text("run")
    where = section(run_file("run-start.md"), "## 1. Where are we")
    assert "STATE brief\n" in where and "STATE status\n" not in where
    flat = flat_text(where)
    assert BRIEF_PLAIN in flat and BRIEF_IN_PLACE in flat
    assert flat.index(BRIEF_IN_PLACE) < flat.index(BRIEF_FIELD_SOURCE), "every field a step reads has a source"
    assert ("Print its first line. Outside home it refuses with an error that starts `not home`: name the home it"
            " gives and say to open the session there.") in flat
    assert "(`<slug>` from the first line of `brief`)" in flat
    # the tuning bullet needs `last_wave`, which `brief` does not print: it keeps a `status` read
    assert "run `STATE status`: when its `last_wave` exceeds `wave`" in flat
    assert BRIEF_EXPIRY in flat_text(loop_part("The watchdog (part of section 9)"))
    resume = flat_text(run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3"))
    assert BRIEF_RESUME in resume
    assert resume.index('run `STATE brief --live ""`') < resume.index(BRIEF_RESUME)
    # the resume, the expiry, the sweep and the probe run no `status --live` and no `status` of their own
    assert "status --live" not in resume and "`STATE status`" not in resume
    loop = flat_text(section(run, "## 9. The PM loop") + "\n" + run_file("run-loop.md"))
    assert "`roadmap_state.py status --live" not in loop and 'status --live ""' not in loop
    probe = flat_text(run_watchdog_section(run_file("run-watchdog.md"), "### 11.3", "## 12."))
    probe = probe[probe.index("**Probe.**"):probe.index("**Slot pause.**")]
    assert "`STATE status`" not in probe
    rs.build_parser().parse_args(["brief", "--live", ""])
    assert rs.split_list(rs.build_parser().parse_args(["brief", "--live", "lead-api,lead-ui"]).live) == ["lead-api", "lead-ui"]


def test_run_opening_names_brief_as_the_one_plain_text_subcommand() -> None:
    run = skill_text("run")
    opening = flat_text(run[:run.index("## Index")])
    assert ("Every subcommand prints JSON except `brief`, which prints plain text (an error is still the"
            " `{\"error\": ...}` line); `{\"error\": ...}` means stop and show it.") in opening
    assert "`<N>` is the status payload's `wave` (the `wave=` of `brief`'s first line, the same number)" in opening
    assert "The status payload's `standing_go` (from §1's `brief`, its `go:` line)" in opening
    assert "from §1's `status`" not in opening


WATCHER_OUTLIVED = ("`The watcher of roadmap <slug> (pid <n>) is still running after its monitor ended. End that"
                    " process, then type /roadmap:run again.`")


def test_run_stops_when_its_own_watcher_outlived_its_monitor() -> None:
    """A refusal with the watcher `mine`: kept when this session did not just see its monitor end; a stop with
    its own line when the refusal follows that monitor's expiry notice or this session's `TaskStop` of it."""
    run = run_text()
    watchdog = run_watchdog_section(run, "**Watchdog.**", "**Sweep for lost leads.**")
    rule = watchdog[watchdog.index("A second watcher of a roadmap never starts"):]
    assert ("`runs mine`: when this session did not just see its monitor end (a start, a resume, a re-entry after a"
            " compaction or a cleared context), its own monitor still runs: keep it and arm no second.") in rule
    assert ("When the refusal follows this session's own monitor's expiry notice or its own `TaskStop` of it, the"
            " watcher's process outlived its monitor and its lines reach no one: tell the user"
            f" {WATCHER_OUTLIVED} and stop as §15's second-watcher paragraph says (start no lead, arm nothing, end"
            " the turn).") in rule
    resume = run_watchdog_section(run_file("run-start.md"), "### 11.2", "### 11.3")
    own = resume[resume.index("- `watcher: runs mine`"):resume.index("- `watcher: runs other` or `runs unknown`")]
    assert ("A resume did not just see that monitor end; a re-arm refused right after this session's own monitor's"
            " expiry notice or its own `TaskStop` of it is §9's other case (the watcher outlived its monitor).") in own
    assert "/clear" not in run


def test_run_ends_a_spoken_go_of_an_earlier_command() -> None:
    """A cleared context keeps the Claude Code process: a newly typed `/roadmap:run` ends a `go: spoken` it
    finds, unless a go carried into it in the same turn; a re-entry after a compaction keeps it."""
    where = flat_text(section(run_file("run-start.md"), "## 1. Where are we"))
    assert ("When the user typed `/roadmap:run` themselves in this message and no other command carried a go into it"
            " in this same turn (tune's or `/roadmap:next`'s go, as `references/rules.md` describes), a `go: spoken`"
            " line in `brief` is the go of an earlier command: run `STATE go spoken --end` and the"
            " bookkeeping commit before anything else.") in where
    assert "A re-entry after a compaction types no command, so the go still holds there." in where
    rs.build_parser().parse_args(["go", "spoken", "--end"])


# ---------------------------------------------------------------- the run split (step 5, task 11)

RUN_HEADING_RX = re.compile(r"^(?:## (\d+)\.|### (\d+\.\d+)) (.+)$")
SECTION_REF_RX = re.compile(r"§(\d+(?:\.\d+)*)")
# a § number another file writes as the run skill's: `run §9`, `/roadmap:run` §6, the run skill's §6.1
RUN_QUALIFIED_REF_RX = re.compile(r"\brun(?:`| skill's)? §(\d+(?:\.\d+)*)")
# files outside the run files whose § numbers are all the run's: the state script prints them, the board quotes one
RUN_SECTION_SCRIPTS = ("scripts/roadmap_state.py", "scripts/roadmap_board.py")
# an unqualified § number in another file that means the run's section, by the words around it
RUN_SECTION_PHRASES = {"skills/status/SKILL.md": ("(§6.1 there)",), "skills/tune/SKILL.md": ("from its §1",)}
INDEX_LINE_RX = re.compile(r"^- §(\d+(?:\.\d+)?) (.+): (this file|references/run-[\w-]+\.md)$")


def run_headings() -> Dict[str, List[tuple]]:
    """Each section number that heads a block in the run files: every (file, title) that heads it."""
    found: Dict[str, List[tuple]] = {}
    for path in RUN_FILES:
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            match = RUN_HEADING_RX.match(line)
            if match:
                found.setdefault(match.group(1) or match.group(2), []).append((path, match.group(3)))
    return found


def run_section_refs() -> List[tuple]:
    """Every (where, number) of a § number under plugins/ that names a section of the run skill. Tests are out:
    they quote the documents. The other skills number their own sections, so in them only a number written as
    the run's counts."""
    refs: List[tuple] = []
    for path in sorted(REPO.glob("plugins/**/*")):
        if path.suffix not in (".md", ".py", ".json") or "tests" in path.parts or not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix() if ROOT in path.parents else path.relative_to(REPO).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if rel in RUN_FILES or rel in RUN_SECTION_SCRIPTS:
                numbers = SECTION_REF_RX.findall(line)
            else:
                numbers = RUN_QUALIFIED_REF_RX.findall(line)
                for phrase in RUN_SECTION_PHRASES.get(rel, ()):
                    if phrase in line:
                        numbers += SECTION_REF_RX.findall(phrase)
            refs += [(f"{rel}:{number}", n) for n in numbers]
    return refs


def test_run_sections_resolve() -> None:
    headings = run_headings()
    twice = {n: where for n, where in headings.items() if len(where) != 1}
    assert not twice, f"a section number heads more than one block: {twice}"
    refs = run_section_refs()
    assert len(refs) > 50 and any(where.startswith("scripts/roadmap_state.py") for where, _ in refs), len(refs)
    for phrase_file, phrases in RUN_SECTION_PHRASES.items():
        text = (ROOT / phrase_file).read_text(encoding="utf-8")
        assert all(phrase in " ".join(text.split()) for phrase in phrases), phrase_file
    unresolved = sorted({f"{where}: §{n}" for where, n in refs if n not in headings})
    assert not unresolved, unresolved
    # a heading without a section number carries none in its words either (the cut loop's says "section 6")
    for path in RUN_FILES:
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            if line.startswith("#") and not RUN_HEADING_RX.match(line):
                assert not re.search(r"§\d|^#+ \d", line), f"{path}: {line}"


def test_run_core_index_names_every_section_and_its_file() -> None:
    core = skill_text("run")
    assert core.index("## Index") < core.index("## 5. Gates") and not re.search(r"^## \d", core[:core.index("## Index")],
                                                                                    re.M), "after the opening"
    index = section(core, "## Index").splitlines()
    entries = [INDEX_LINE_RX.match(line) for line in index if line.startswith("- §")]
    assert entries and all(entries), [line for line in index if line.startswith("- §") and not INDEX_LINE_RX.match(line)]
    listed = [m.group(1) for m in entries]
    assert len(listed) == len(set(listed)), f"a number listed twice: {listed}"
    headings = run_headings()
    assert set(listed) == set(headings), f"missing: {set(headings) - set(listed)}; no such heading: {set(listed) - set(headings)}"
    for m in entries:
        file = RUN_CORE if m.group(3) == "this file" else m.group(3)
        assert headings[m.group(1)] == [(file, m.group(2))], (m.group(0), headings[m.group(1)])
    assert "- The cut loop (step 2 of §6): references/run-cut.md" in index
    assert "## The cut loop (step 2 of section 6)" in run_file("run-cut.md").splitlines()
    assert "- Re-entry: references/run-start.md" in index and "## Re-entry" in run_file("run-start.md").splitlines()
    # each part of run-loop.md has its index line, in the file's order, and no index line names a part it lacks
    parts = [line[3:] for line in run_file("run-loop.md").splitlines() if line.startswith("## ")]
    listed_parts = [line[2:-len(": references/run-loop.md")] for line in index if line.endswith(": references/run-loop.md")]
    assert parts and [p.replace("(part of section ", "(part of §") for p in parts] == listed_parts, (parts, listed_parts)


def test_run_text_joins_the_core_and_every_run_reference() -> None:
    on_disk = sorted(p.name for p in (ROOT / "references").glob("run-*.md"))
    assert on_disk == sorted(RUN_REFERENCES), f"in the folder: {on_disk}; joined: {sorted(RUN_REFERENCES)}"
    text = run_text()
    assert text.startswith(skill_text("run"))
    for name in RUN_REFERENCES:
        part = run_file(name)
        assert part.strip() and part in text, name
        assert part.startswith("# Run: ") and "Part of `/roadmap:run`" in part.splitlines()[2], name
        assert "Every `STATE <subcommand>` below is the state tool command named by the `STATE` line" in part, name


# ---------------------------------------------------------------- the loop's rules (step 5, task 12)
# Every rule that §5, §9, §15 and §16 of the run core held at the move commit (the commit that adds
# references/run-start.md), one entry per rule, written before the core was shortened. `phrase` carries the rule, both
# its condition and its action where one sentence holds both, and must stand (whitespace flattened) in `file`, a run
# file named from the plugin root: a rewording or a move changes `phrase` and `file` together. `source` is a phrase
# of the text at the move commit that locates the paragraph or list item the rule comes from; it never changes.
# tools/check_run_split.py --rules-cover checks that every paragraph and list item of those sections holds a
# `source` here or a phrase of LOOP_NOT_RULES.

from typing import NamedTuple  # noqa: E402


class LoopRule(NamedTuple):
    id: str
    phrase: str
    file: str
    source: str


LOOP_RULES = (
    # §5 Gates
    LoopRule("g-auto-tick-before-each-dispatch-round",
             "`gates auto-tick` before each dispatch round (§9 step 1)",
             "skills/run/SKILL.md",
             "`gates auto-tick` before each dispatch round (§9 step 1)"),
    LoopRule("g-auto-tick-ticks-open-slice-gate-whose-env-key-holds",
             "It ticks an open `slice` gate whose `<KEY> in .env` done-when now holds",
             "skills/run/SKILL.md",
             "It ticks an open `slice` gate whose `<KEY> in .env` done-when now holds"),
    LoopRule("g-non-empty-ticked-gets-bookkeeping-commit",
             "a non-empty `ticked` gets the bookkeeping commit",
             "skills/run/SKILL.md",
             "a non-empty `ticked` gets the bookkeeping commit"),
    LoopRule("g-untickable-slice-gate-keeps-its-slices-waiting",
             "A `slice` gate it cannot tick keeps its slices under `dispatch`'s `waiting` (`gate <id> open`)",
             "skills/run/SKILL.md",
             "A `slice` gate it cannot tick keeps its slices under `dispatch`'s `waiting` (`gate <id> open`)"),
    LoopRule("g-untickable-slice-gate-stops-only-its-slices",
             "a stop for those slices (§15), never for the rest",
             "skills/run/SKILL.md",
             "a stop for those slices (§15), never for the rest"),
    LoopRule("g-advisory-gates-hold-nothing",
             "Advisory gates hold nothing",
             "skills/run/SKILL.md",
             "Advisory gates hold nothing"),
    LoopRule("g-release-gates-wait-for-the-release-stop",
             "release gates wait for the release stop",
             "skills/run/SKILL.md",
             "release gates wait for the release stop"),
    LoopRule("g-ready-when-empty-means-at-once",
             "**Readiness.** A gate's `ready-when` says when the user can do it: at once (empty)",
             "references/run-loop.md",
             "**Readiness.** A gate's `ready-when` says when the user can do it: at once (empty)"),
    LoopRule("g-ready-when-merged-list-waits-for-named-slices",
             "once named slices merge (`merged:<id>,...`)",
             "references/run-loop.md",
             "once named slices merge (`merged:<id>,...`)"),
    LoopRule("g-ready-when-status-merged-default-for-release",
             "at the roadmap's merge (`status:merged`, the default for a `release` gate)",
             "references/run-loop.md",
             "at the roadmap's merge (`status:merged`, the default for a `release` gate)"),
    LoopRule("g-gate-state-waiting-ready-done",
             "The status payload gives each gate a `state`: `waiting`, `ready` or `done`.",
             "references/run-loop.md",
             "The status payload gives each gate a `state`: `waiting`, `ready` or `done`."),
    LoopRule("g-gates-ready-after-every-merge-and-at-tail",
             "After every merge (§9 step 2, §10 step 4) and at the tail (`references/tail.md` step 6), run `STATE gates ready`",
             "references/run-loop.md",
             "After every merge (§9 step 2, §10 step 4) and at the tail (`references/tail.md` step 6), run `roadmap_state.py gates ready`"),
    LoopRule("g-gates-ready-returns-gates-just-turned-ready",
             "It returns the user's gates that just turned ready",
             "references/run-loop.md",
             "It returns the user's gates that just turned ready"),
    LoopRule("g-gates-ready-logs-once-and-rewrites-instruction-file",
             "logs `gate <id> ready` once for each and rewrites the instruction file",
             "references/run-loop.md",
             "logs `gate <id> ready` once for each and rewrites the instruction file"),
    LoopRule("g-print-each-ready-line-once-as-it-comes",
             "print each of its `lines` (`Ready for you now: <title> — <instruction file>`) once, as it comes",
             "references/run-loop.md",
             "print each of its `lines` (`Ready for you now: <title> — <instruction file>`) once, as it comes"),
    LoopRule("g-gates-ready-commit-with-the-merges",
             "make the bookkeeping commit with the merge's",
             "references/run-loop.md",
             "make the bookkeeping commit with the merge's"),
    LoopRule("g-gates-ready-second-call-returns-nothing-new",
             "A second call returns nothing new.",
             "references/run-loop.md",
             "A second call returns nothing new."),
    # §9 The PM loop: bookkeeping, reports, agent record
    LoopRule("l-bookkeeping-commit-after-every-state-change",
             "**Bookkeeping commit.** Every state change (`set`, `log`, and every subcommand that writes the state file) is followed",
             "skills/run/SKILL.md",
             "**Bookkeeping commit.** Every state change (`set`, `log`, and every subcommand that writes the state file) is followed"),
    LoopRule("l-bookkeeping-commit-on-trunk-from-home",
             "is followed, on the trunk `<trunk>` from home (`<home>`), by",
             "skills/run/SKILL.md",
             "is followed, on the trunk `<trunk>` from home (`<home>`), by"),
    LoopRule("l-bookkeeping-commit-command",
             'git add docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push',
             "skills/run/SKILL.md",
             'git add docs/roadmap && git commit -m "Update roadmap <slug>" && git push origin <trunk>:<trunk>'),
    LoopRule("l-bookkeeping-commit-trailers-per-git-rules",
             "(trailers per `references/git-rules.md`) so a fresh session can resume from the file alone",
             "skills/run/SKILL.md",
             "(trailers per `references/git-rules.md`) so a fresh session can resume from the file alone"),
    LoopRule("l-bookkeeping-batch-one-events-calls-into-one-commit",
             "Batch the `set` and `log` calls of one event into one commit.",
             "skills/run/SKILL.md",
             "Batch the `set` and `log` calls of one event into one commit."),
    LoopRule("l-report-closing-block-to-runfiles-report-name",
             "**Reports by path.** Every agent, a lead too, writes its closing block to `<runfiles>/report-<name>.md`, the file its kickoff names",
             "skills/run/SKILL.md",
             "**Reports by path.** Every agent, a lead too, writes its closing block to `<runfiles>/report-<name>.md`, the file its kickoff names"),
    LoopRule("l-report-name-is-the-agent-name",
             "(`<name>` is its agent name: `lead-<id>` for a lead)",
             "skills/run/SKILL.md",
             "(`<name>` is its agent name: `lead-<id>` for a lead)"),
    LoopRule("l-report-reply-is-two-lines",
             "replies with two lines: `report: <that path>` and `status: <the block's status>`",
             "skills/run/SKILL.md",
             "replies with two lines: `report: <that path>` and `status: <the block's status>`"),
    LoopRule("l-report-path-is-reply-in-every-step",
             "That path is `<reply>` wherever a step passes one, here and in §6, §7, §10 and §12",
             "skills/run/SKILL.md",
             "That path is `<reply>` wherever a step passes one, here and in §6, §7, §10 and §12"),
    LoopRule("l-report-pass-reply-as-is-without-reading",
             "give it to `report`, `agent end --from` and `cut` as it is, without reading or copying it",
             "skills/run/SKILL.md",
             "give it to `report`, `agent end --from` and `cut` as it is, without reading or copying it"),
    LoopRule("l-report-reply-holding-block-saved-with-write-tool",
             "A reply that holds the block itself (the agent could not write the file): save it with the Write tool to `<runfiles>/report-<name>.md` and pass that",
             "skills/run/SKILL.md",
             "A reply that holds the block itself (the agent could not write the file): save it with the Write tool to `<runfiles>/report-<name>.md` and pass that"),
    LoopRule("l-report-rendering-kickoff-removes-old-report",
             "Rendering a kickoff removes the report file an earlier agent of that name left, so a relaunched agent starts with no report file",
             "skills/run/SKILL.md",
             "Rendering a kickoff removes the report file an earlier agent of that name left, so a relaunched agent starts with no report file"),
    LoopRule("l-agent-record-for-every-non-lead-agent",
             "**The agent record.** Every planner, the integrator, the librarian, the cut agent and merge-forward has a record in the Log",
             "skills/run/SKILL.md",
             "**The agent record.** Every planner, the integrator, the librarian, the cut agent and merge-forward has a record in the Log"),
    LoopRule("l-agent-record-written-by-the-script-only",
             "written by the script and by nothing else (`log` refuses a text that starts `agent `)",
             "skills/run/SKILL.md",
             "written by the script and by nothing else (`log` refuses a text that starts `agent `)"),
    LoopRule("l-agent-name-fixed-by-role",
             "Its name is fixed by its role: `plan-<id>`, `integrator-w<N>`, `librarian-w<N>`, `cut-<id>`, `mf-<id>`.",
             "skills/run/SKILL.md",
             "Its name is fixed by its role: `plan-<id>`, `integrator-w<N>`, `librarian-w<N>`, `cut-<id>`, `mf-<id>`."),
    LoopRule("l-agent-start-right-before-agent-call",
             "Right before its `Agent` call run `roadmap_state.py agent start <name> --role planner|integrator|librarian|cut|merge-forward --subject <slice id, or the wave number>`",
             "skills/run/SKILL.md",
             "Right before its `Agent` call run `roadmap_state.py agent start <name> --role planner|integrator|librarian|cut|merge-forward --subject <slice id, or the wave number>`"),
    LoopRule("l-agent-start-in-that-steps-bookkeeping-commit",
             "(in the bookkeeping commit of that step)",
             "skills/run/SKILL.md",
             "(in the bookkeeping commit of that step)"),
    LoopRule("l-agent-end-right-after-report-parsed",
             "right after its report is parsed, run `roadmap_state.py agent end <name> --outcome done|blocked --from <reply>`",
             "skills/run/SKILL.md",
             "right after its report is parsed, run `roadmap_state.py agent end <name> --outcome done|blocked --from <reply>`"),
    LoopRule("l-agent-end-script-reads-the-report-not-a-shell-line",
             "the script reads the report file itself and writes its `concerns` (the librarian's `collisions`) into the line, so report text never passes through a shell line",
             "skills/run/SKILL.md",
             "the script reads the report file itself and writes its `concerns` (the librarian's `collisions`) into the line, so report text never passes through a shell line"),
    LoopRule("l-agent-refused-or-no-reply-ends-no-report-and-restarts",
             "A reply the script refuses, or no reply: `agent end <name> --outcome no-report` with no `--from`, and the role's restart below",
             "skills/run/SKILL.md",
             "A reply the script refuses, or no reply: `agent end <name> --outcome no-report` with no `--from`, and the role's restart below"),
    LoopRule("l-agent-restart-cause-dead",
             "A restart is another `agent start` with `--cause dead` (the watcher's `dead agent` line, §11.1)",
             "references/run-loop.md",
             "A restart is another `agent start` with `--cause dead` (the watcher's `dead agent` line, §11.1)"),
    LoopRule("l-agent-restart-cause-no-report-counted-like-dead",
             "`--cause no-report` (no usable report; counted like `dead`)",
             "references/run-loop.md",
             "`--cause no-report` (no usable report; counted like `dead`)"),
    LoopRule("l-agent-restart-cause-limit-not-counted",
             "`--cause limit` (it died on a usage limit, §11.3; not counted)",
             "references/run-loop.md",
             "`--cause limit` (it died on a usage limit, §11.3; not counted)"),
    LoopRule("l-agent-restarts-count-read-from-the-log",
             "The count is `restarts` in the agent's entry of `status`'s `agents`, read from the Log",
             "references/run-loop.md",
             "The count is `restarts` in the agent's entry of `status`'s `agents`, read from the Log"),
    LoopRule("l-agent-died-on-limit-ends-outcome-limit",
             "An agent that died on a usage limit ends with `agent end <name> --outcome limit`, no `--from`",
             "references/run-loop.md",
             "An agent that died on a usage limit ends with `agent end <name> --outcome limit`, no `--from`"),
    LoopRule("l-agent-limit-wait-until-end-plus-60-minutes",
             "its entry in `agents` then carries `wait_until` (its end plus 60 minutes) and runs nowhere",
             "references/run-loop.md",
             "its entry in `agents` then carries `wait_until` (its end plus 60 minutes) and runs nowhere"),
    LoopRule("l-agent-limit-start-again-no-earlier-cause-limit",
             "start it again no earlier, with `--cause limit` (§11.3)",
             "references/run-loop.md",
             "start it again no earlier, with `--cause limit` (§11.3)"),
    LoopRule("l-agent-limit-keeps-the-run-awake-until-then",
             "Until then it keeps the run awake (§15).",
             "references/run-loop.md",
             "Until then it keeps the run awake (§15)."),
    LoopRule("l-open-agent-record-keeps-the-run-awake",
             "A record with no end line is an open agent: it keeps the run awake (§15).",
             "skills/run/SKILL.md",
             "A record with no end line is an open agent: it keeps the run awake (§15)."),
    # §9 The PM loop: watchdog
    LoopRule("l-watchdog-arm-once-per-run",
             "**Watchdog.** Arm it once per run",
             "references/run-loop.md",
             "**Watchdog.** Arm it once per run"),
    LoopRule("l-watchdog-reset-on-a-first-run-not-on-resume",
             "(`--reset` on a first run, not on a resume",
             "references/run-loop.md",
             "(`--reset` on a first run, not on a resume"),
    LoopRule("l-watchdog-gh-on-a-resume",
             "`--gh` on a resume, §11.2)",
             "references/run-loop.md",
             "`--gh` on a resume, §11.2)"),
    LoopRule("l-watchdog-rearm-on-every-expiry-never-while-running",
             "re-arm on every expiry notice, never while one is still running",
             "references/run-loop.md",
             "re-arm on every expiry notice, never while one is still running"),
    LoopRule("l-watchdog-one-monitor-taskstop-old-first",
             "(one monitor at a time; `TaskStop` the old one first if you must replace it)",
             "references/run-loop.md",
             "(one monitor at a time; `TaskStop` the old one first if you must replace it)"),
    LoopRule("l-watchdog-monitor-command-from-home",
             'command: \'cd "<home>" && STATE watch',
             "references/run-loop.md",
             'command: \'cd "<home>" && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_state.py" --data "${CLAUDE_PLUGIN_DATA}" watch'),
    LoopRule("l-watchdog-monitor-watch-interval-60",
             "watch --interval 60 [--reset] [--gh]'",
             "references/run-loop.md",
             "watch --interval 60 [--reset] [--gh]'"),
    LoopRule("l-watchdog-monitor-description",
             'description: "roadmap <slug> heartbeats"',
             "references/run-loop.md",
             'description: "roadmap <slug> heartbeats"'),
    LoopRule("l-watchdog-monitor-timeout-30-minutes",
             "timeout_ms: 1800000",
             "references/run-loop.md",
             "timeout_ms: 1800000"),
    LoopRule("l-watch-prints-only-on-change",
             "It prints a line only when something changes",
             "references/run-loop.md",
             "It prints a line only when something changes"),
    LoopRule("l-watch-never-writes-the-state-file",
             "something changes, and never writes the state file",
             "references/run-loop.md",
             "something changes, and never writes the state file"),
    LoopRule("l-watch-stale-line-when-age-first-passes-stale-after",
             "`stale id=<id> age=<n>m` when a slice's age first passes `stale-after`",
             "references/run-loop.md",
             "`stale id=<id> age=<n>m` when a slice's age first passes `stale-after`"),
    LoopRule("l-watch-dead-line-at-twice-stale-after",
             "`dead id=<id> age=<n>m` when it first passes twice that",
             "references/run-loop.md",
             "`dead id=<id> age=<n>m` when it first passes twice that"),
    LoopRule("l-watch-heartbeat-line-on-sign-of-life",
             "`heartbeat id=<id> age=<n>m` when a slice with a `stale` or `dead` line outstanding shows a sign of life again",
             "references/run-loop.md",
             "`heartbeat id=<id> age=<n>m` when a slice with a `stale` or `dead` line outstanding shows a sign of life again"),
    LoopRule("l-watch-done-line",
             "`done id=<id> status=merged|pr-open`",
             "references/run-loop.md",
             "`done id=<id> status=merged|pr-open`"),
    LoopRule("l-watch-gone-line",
             "`gone id=<id>`, and `error <text>` for a failed poll",
             "references/run-loop.md",
             "`gone id=<id>`, and `error <text>` for a failed poll"),
    LoopRule("l-watch-error-line-is-a-failed-poll",
             "`error <text>` for a failed poll.",
             "references/run-loop.md",
             "`error <text>` for a failed poll."),
    LoopRule("l-watch-walks-every-other-open-agent",
             "The watcher also walks every other open agent of the run (the planners, the integrator, the librarian, the cut agent and merge-forward",
             "references/run-loop.md",
             "The watcher also walks every other open agent of the run (the planners, the integrator, the librarian, the cut agent and merge-forward"),
    LoopRule("l-watch-agents-from-status-agent-lines",
             "the `agents` list of `status`, built from their `agent` lines",
             "references/run-loop.md",
             "the `agents` list of `status`, built from their `agent` lines"),
    LoopRule("l-watch-agent-stale-dead-heartbeat-lines",
             "`stale agent <name> age=<n>m`, `dead agent <name> age=<n>m` and `heartbeat agent <name> age=<n>m`",
             "references/run-loop.md",
             "`stale agent <name> age=<n>m`, `dead agent <name> age=<n>m` and `heartbeat agent <name> age=<n>m`"),
    LoopRule("l-watch-agent-same-stages-thresholds-repeat",
             "with the same stages, thresholds and 30-minute repeat as a lead's",
             "references/run-loop.md",
             "with the same stages, thresholds and 30-minute repeat as a lead's"),
    LoopRule("l-watch-agent-age-counts-only-what-it-owns",
             "Its age counts only what that agent owns, changed since its attempt began, and the hold of `agent busy` (§11.1)",
             "references/run-loop.md",
             "Its age counts only what that agent owns, changed since its attempt began, and the hold of `agent busy` (§11.1)"),
    LoopRule("l-watch-agent-new-attempt-starts-clean",
             "a new attempt's record starts clean",
             "references/run-loop.md",
             "a new attempt's record starts clean"),
    LoopRule("l-watch-paused-slice-draws-no-line",
             "A paused slice (§11.3) draws no line, however old its heartbeat.",
             "references/run-loop.md",
             "A paused slice (§11.3) draws no line, however old its heartbeat."),
    LoopRule("l-watch-age-counts-commit-checklist-files-busy-until",
             "The age counts the last commit, the checklist write, every edited or untracked file of the worktree, and the checklist's `busy-until` hold and its end (§11.1)",
             "references/run-loop.md",
             "The age counts the last commit, the checklist write, every edited or untracked file of the worktree, and the checklist's `busy-until` hold and its end (§11.1)"),
    LoopRule("l-watch-stale-dead-line-repeated-every-30-minutes",
             "While a slice stays `stale` or `dead`, its line is repeated once every 30 minutes, so a line lost to a compaction or a waiting dialog comes back",
             "references/run-loop.md",
             "While a slice stays `stale` or `dead`, its line is repeated once every 30 minutes, so a line lost to a compaction or a waiting dialog comes back"),
    LoopRule("l-watch-working-slice-prints-nothing",
             "A slice that is working prints nothing.",
             "references/run-loop.md",
             "A slice that is working prints nothing."),
    LoopRule("l-watch-rereads-state-so-new-leads-need-no-rearm",
             "The watcher re-reads the state file every poll, so new leads need no re-arm",
             "references/run-loop.md",
             "The watcher re-reads the state file every poll, so new leads need no re-arm"),
    LoopRule("l-watch-stage-and-last-line-survive-rearms",
             "each slice's stage and the time of its last line survive re-arms (persisted under the system temp dir)",
             "references/run-loop.md",
             "each slice's stage and the time of its last line survive re-arms (persisted under the system temp dir)"),
    LoopRule("l-watch-without-gh-done-only-for-merged",
             "Without `--gh`, `done` fires only for merged slices.",
             "references/run-loop.md",
             "Without `--gh`, `done` fires only for merged slices."),
    LoopRule("l-watch-liveness-is-status-business",
             "Liveness (`--live`) is `status`'s business, not the watcher's.",
             "references/run-loop.md",
             "Liveness (`--live`) is `status`'s business, not the watcher's."),
    LoopRule("l-watch-rewrites-its-lease-every-poll",
             "At the start of every poll the watcher rewrites its lease, a file beside its watch file holding its process id and the time",
             "references/run-loop.md",
             "At the start of every poll the watcher rewrites its lease, a file beside its watch file holding its process id and the time"),
    LoopRule("l-watch-status-live-reads-the-lease",
             "`status --live` reads it to tell whether a session is watching this roadmap (§11.2)",
             "references/run-loop.md",
             "`status --live` reads it to tell whether a session is watching this roadmap (§11.2)"),
    LoopRule("l-second-watcher-never-starts",
             "A second watcher of a roadmap never starts: while the process of the lease's watcher still runs, `watch` prints `error a watcher for <slug> already runs (pid <n>)` and exits",
             "references/run-loop.md",
             "A second watcher of a roadmap never starts: while the process of the lease's watcher still runs, `watch` prints `error a watcher for <slug> already runs (pid <n>)` and exits"),
    LoopRule("l-second-watcher-refusal-no-failed-poll-arm-nothing",
             "That line is no failed poll (§11.1): arm nothing.",
             "references/run-loop.md",
             "That line is no failed poll (§11.1): arm nothing."),
    LoopRule("l-second-watcher-run-brief-live-read-watcher-line",
             'Run `STATE brief --live ""` and read its `watcher:` line.',
             "references/run-loop.md",
             'Run `roadmap_state.py brief --live ""` and read its `watcher:` line.'),
    LoopRule("l-runs-mine-when-monitor-not-just-ended",
             "`runs mine`: when this session did not just see its monitor end (a start, a resume, a re-entry after a compaction or a cleared context)",
             "references/run-loop.md",
             "`runs mine`: when this session did not just see its monitor end (a start, a resume, a re-entry after a compaction or a cleared context)"),
    LoopRule("l-runs-mine-keep-own-monitor-arm-no-second",
             "its own monitor still runs: keep it and arm no second.",
             "references/run-loop.md",
             "its own monitor still runs: keep it and arm no second."),
    LoopRule("l-runs-mine-after-own-expiry-watcher-outlived-monitor",
             "When the refusal follows this session's own monitor's expiry notice or its own `TaskStop` of it, the watcher's process outlived its monitor and its lines reach no one",
             "references/run-loop.md",
             "When the refusal follows this session's own monitor's expiry notice or its own `TaskStop` of it, the watcher's process outlived its monitor and its lines reach no one"),
    LoopRule("l-outlived-monitor-tell-the-user-line",
             "`The watcher of roadmap <slug> (pid <n>) is still running after its monitor ended. End that process, then type /roadmap:run again.`",
             "references/run-loop.md",
             "`The watcher of roadmap <slug> (pid <n>) is still running after its monitor ended. End that process, then type /roadmap:run again.`"),
    LoopRule("l-outlived-monitor-stop-as-second-watcher",
             "stop as §15's second-watcher paragraph says (start no lead, arm nothing, end the turn)",
             "references/run-loop.md",
             "stop as §15's second-watcher paragraph says (start no lead, arm nothing, end the turn)"),
    LoopRule("l-runs-other-or-unknown-is-a-stop",
             "`runs other` or `runs unknown`: another session runs this roadmap, which is a stop (§15).",
             "references/run-loop.md",
             "`runs other` or `runs unknown`: another session runs this roadmap, which is a stop (§15)."),
    LoopRule("l-expiry-read-task-list-with-listagents-then-one-read",
             "At each monitor expiry, read the task list with `ListAgents`, then make one read, in place of a full `status`",
             "references/run-loop.md",
             "At each monitor expiry, read the task list with `ListAgents`, then make one read, in place of a full `status`"),
    LoopRule("l-expiry-brief-live-with-this-sessions-lead-ids",
             "`STATE brief --live <this session's lead ids>` (the ids as the sweep below defines them)",
             "references/run-loop.md",
             "`roadmap_state.py brief --live <this session's lead ids>` (the ids as the sweep below defines them)"),
    LoopRule("l-expiry-brief-paused-line-is-what-probe-reads",
             "Its `paused:` line is what the probe reads (`due=true`; the probe itself is §11.3's)",
             "references/run-loop.md",
             "Its `paused:` line is what the probe reads (`due=true`; the probe itself is §11.3's)"),
    LoopRule("l-expiry-brief-slice-lines-carry-orphaned-flags",
             "its slice lines carry the `orphaned` flags the sweep reads",
             "references/run-loop.md",
             "its slice lines carry the `orphaned` flags the sweep reads"),
    LoopRule("l-expiry-brief-agents-line-shows-wait-until",
             "its `agents:` line shows each `wait_until`",
             "references/run-loop.md",
             "its `agents:` line shows each `wait_until`"),
    LoopRule("l-expiry-brief-cut-resolving-line-for-cut-sweep",
             "a slice line with `cut=resolving` is a row for the cut sweep below",
             "references/run-loop.md",
             "a slice line with `cut=resolving` is a row for the cut sweep below"),
    LoopRule("l-expiry-brief-waiting-line-names-cut-answers",
             "its `waiting:` line names each cut answer to apply (`cut answered`)",
             "references/run-loop.md",
             "its `waiting:` line names each cut answer to apply (`cut answered`)"),
    LoopRule("l-expiry-probe-paused-slices-before-rearm",
             "At each monitor expiry, before you re-arm, probe the paused slices (§11.3).",
             "references/run-loop.md",
             "At each monitor expiry, before you re-arm, probe the paused slices (§11.3)."),
    LoopRule("l-expiry-sweep-cuts-resolving-with-no-live-cut-agent",
             "Sweep the cuts there too: a `cut: resolving` row with no live `cut-<id>` agent of this session enters the loop of §6 step 2 again, at step 1",
             "references/run-loop.md",
             "Sweep the cuts there too: a `cut: resolving` row with no live `cut-<id>` agent of this session enters the loop of §6 step 2 again, at step 1"),
    # §9 The PM loop: sweep for lost leads
    LoopRule("l-sweep-at-expiry-before-rearm-reads-brief-slice-lines",
             "**Sweep for lost leads.** At each monitor expiry, before you re-arm, read the slice lines of that expiry's `brief --live <this session's lead ids>`",
             "references/run-loop.md",
             "**Sweep for lost leads.** At each monitor expiry, before you re-arm, read the slice lines of that expiry's `brief --live <this session's lead ids>`"),
    LoopRule("l-sweep-runs-no-status-live-of-its-own",
             "the sweep runs no `status --live` of its own",
             "references/run-loop.md",
             "the sweep runs no `status --live` of its own"),
    LoopRule("l-sweep-lead-ids-are-running-lead-names",
             "This session's lead ids are the `lead-<id>` names, comma-separated, of the leads this session launched that its task list shows as running",
             "references/run-loop.md",
             "This session's lead ids are the `lead-<id>` names, comma-separated, of the leads this session launched that its task list shows as running"),
    LoopRule("l-sweep-lead-ids-read-with-listagents-never-memory",
             "read at that moment with `ListAgents`, never from memory and also right after a compaction",
             "references/run-loop.md",
             "read at that moment with `ListAgents`, never from memory and also right after a compaction"),
    LoopRule("l-sweep-ended-agent-lead-not-a-lead-id",
             "an agent lead whose task has ended or failed without a report is not one of them",
             "references/run-loop.md",
             "an agent lead whose task has ended or failed without a report is not one of them"),
    LoopRule("l-sweep-messaged-lead-is-a-lead-id-while-running",
             "a lead you sent a message and wait on is, while its task runs",
             "references/run-loop.md",
             "a lead you sent a message and wait on is, while its task runs"),
    LoopRule("l-sweep-lead-ids-include-headless-leads-resume-waits-for",
             "plus every headless lead the resume chose to wait for (§11.2)",
             "references/run-loop.md",
             "plus every headless lead the resume chose to wait for (§11.2)"),
    LoopRule("l-sweep-headless-lead-stays-until-dead-line-or-pr",
             "this session cannot see its process, so it stays in the list until its `dead` line or its PR",
             "references/run-loop.md",
             "this session cannot see its process, so it stays in the list until its `dead` line or its PR"),
    LoopRule("l-sweep-own-headless-lead-counts-while-task-runs",
             "a headless lead this session launched itself counts while its background task runs",
             "references/run-loop.md",
             "a headless lead this session launched itself counts while its background task runs"),
    LoopRule("l-sweep-live-empty-when-no-lead",
             '`--live ""` when there are none',
             "references/run-loop.md",
             '`--live ""` when there are none'),
    LoopRule("l-sweep-orphaned-building-row-lost-its-lead",
             "A `building` row that comes back `orphaned` lost its lead without a notification",
             "references/run-loop.md",
             "A `building` row that comes back `orphaned` lost its lead without a notification"),
    LoopRule("l-sweep-orphaned-causes-limit-or-launch-never-happened",
             "(a lead that died on a usage limit can end that way, and so does a launch that never happened after its lease commit, §7)",
             "references/run-loop.md",
             "(a lead that died on a usage limit can end that way, and so does a launch that never happened after its lease commit, §7)"),
    LoopRule("l-sweep-orphaned-relaunch-at-once-session-end",
             "Relaunch it at once: `STATE relaunch <id> --cause session-end` (uncounted; nothing to `TaskStop`",
             "references/run-loop.md",
             "Relaunch it at once: `roadmap_state.py relaunch <id> --cause session-end` (uncounted; nothing to `TaskStop`"),
    LoopRule("l-sweep-add-ended-when-listagents-shows-task-ended",
             "add `--ended` when that `ListAgents` list shows its `lead-<id>` task ended, or no longer holds it",
             "references/run-loop.md",
             "add `--ended` when that `ListAgents` list shows its `lead-<id>` task ended, or no longer holds it"),
    LoopRule("l-sweep-then-launched-commit-fresh-lead",
             'then `STATE launched <id>`, the bookkeeping commit, and a fresh `lead-<id>` with the "you replace a stalled lead" paragraph (§11.1 step 4)',
             "references/run-loop.md",
             'then `roadmap_state.py launched <id>`, the bookkeeping commit, and a fresh `lead-<id>` with the "you replace a stalled lead" paragraph (§11.1 step 4)'),
    LoopRule("l-sweep-rearm-takes-forget",
             "the watchdog you re-arm now takes `--forget <id>`",
             "references/run-loop.md",
             "the watchdog you re-arm now takes `--forget <id>`"),
    LoopRule("l-sweep-forget-several-as-one-comma-separated-value",
             "(several relaunched: one comma-separated value, `--forget <id>,<id>`)",
             "references/run-loop.md",
             "(several relaunched: one comma-separated value, `--forget <id>,<id>`)"),
    LoopRule("l-sweep-relaunch-refuses-own-lead-without-ended",
             "The relaunch refuses, and changes nothing, when this session launched the lead and `--ended` is absent",
             "references/run-loop.md",
             "The relaunch refuses, and changes nothing, when this session launched the lead and `--ended` is absent"),
    LoopRule("l-sweep-reread-listagents-pass-ended-only-when-ended",
             "(read `ListAgents` again, and pass `--ended` only when it shows the task ended)",
             "references/run-loop.md",
             "(read `ListAgents` again, and pass `--ended` only when it shows the task ended)"),
    LoopRule("l-sweep-relaunch-refuses-lead-of-another-live-session",
             "when another session that still runs started it",
             "references/run-loop.md",
             "when another session that still runs started it"),
    LoopRule("l-sweep-relaunch-refuses-live-process-in-worktree",
             "when a Claude Code process whose command line names the worktree still runs (a headless lead that is alive",
             "references/run-loop.md",
             "when a Claude Code process whose command line names the worktree still runs (a headless lead that is alive"),
    LoopRule("l-sweep-cause-limit-refuses-live-process-too",
             "`--cause limit` refuses on this one too",
             "references/run-loop.md",
             "`--cause limit` refuses on this one too"),
    LoopRule("l-sweep-on-refusal-leave-to-ladder-no-second-lead",
             "On each, leave the lead to the watchdog's ladder (§11.1) and never start a second lead.",
             "references/run-loop.md",
             "On each, leave the lead to the watchdog's ladder (§11.1) and never start a second lead."),
    LoopRule("l-sweep-lead-dying-at-launch-not-uncounted-forever",
             "A lead that dies at launch is not relaunched uncounted for ever",
             "references/run-loop.md",
             "A lead that dies at launch is not relaunched uncounted for ever"),
    LoopRule("l-sweep-dies-at-launch-when-last-relaunch-uncounted",
             "when the state file's Log shows that this slice's last relaunch was already an uncounted one (`relaunch <id> cause=session-end` or `cause=limit`)",
             "references/run-loop.md",
             "when the state file's Log shows that this slice's last relaunch was already an uncounted one (`relaunch <id> cause=session-end` or `cause=limit`)"),
    LoopRule("l-sweep-dies-at-launch-no-sign-of-life-no-uncounted-again",
             "the row shows no sign of life since (its age in `status` equals the minutes since its `started`), do not relaunch it uncounted again",
             "references/run-loop.md",
             "the row shows no sign of life since (its age in `status` equals the minutes since its `started`), do not relaunch it uncounted again"),
    LoopRule("l-sweep-dies-at-launch-ask-cause-stalled",
             "Ask `STATE relaunch <id> --cause stalled` instead (§11.1 step 1)",
             "references/run-loop.md",
             "Ask `roadmap_state.py relaunch <id> --cause stalled` instead (§11.1 step 1)"),
    LoopRule("l-sweep-stalled-done-already-until-stale-after",
             "it answers `done_already` until `stale-after` has passed since `started`, then counts",
             "references/run-loop.md",
             "it answers `done_already` until `stale-after` has passed since `started`, then counts"),
    LoopRule("l-sweep-stalled-third-is-a-stop",
             "then counts, and the third is a stop",
             "references/run-loop.md",
             "then counts, and the third is a stop"),
    LoopRule("l-sweep-back-from-limit-pause-instead",
             "When you yourself have just come back from a usage limit, pause it instead with `STATE relaunch <id> --pause limit` (§11.3)",
             "references/run-loop.md",
             "When you yourself have just come back from a usage limit, pause it instead with `roadmap_state.py relaunch <id> --pause limit` (§11.3)"),
    LoopRule("l-sweep-limit-back-once-before-anything-else",
             "Run `STATE limit back` once, at that moment, before anything else (§11.3).",
             "references/run-loop.md",
             "Run `roadmap_state.py limit back` once, at that moment, before anything else (§11.3)."),
    LoopRule("l-sweep-gone-or-no-base-sha-row-is-a-stop",
             "A row flagged `gone` or `no-base-sha` is a stop whatever else it says (§15).",
             "references/run-loop.md",
             "A row flagged `gone` or `no-base-sha` is a stop whatever else it says (§15)."),
    # §9 The PM loop: the loop
    LoopRule("l-loop-until-wave-merged-then-12-and-13",
             "Loop until the wave is merged, then §12 and §13 (or §14 after the last wave)",
             "skills/run/SKILL.md",
             "Loop until the wave is merged, then §12 and §13 (or §14 after the last wave)"),
    LoopRule("l-loop-until-quiescent",
             "or until the run is quiescent (§15)",
             "skills/run/SKILL.md",
             "or until the run is quiescent (§15)"),
    LoopRule("l-dispatch-auto-tick-then-dispatch",
             "**Dispatch.** `gates auto-tick` (§5), then `roadmap_state.py dispatch`",
             "skills/run/SKILL.md",
             "**Dispatch.** `gates auto-tick` (§5), then `roadmap_state.py dispatch`"),
    LoopRule("l-dispatch-each-entry-section-6-then-7",
             "for each entry in `dispatch`: §6 then §7",
             "skills/run/SKILL.md",
             "for each entry in `dispatch`: §6 then §7"),
    LoopRule("l-dispatch-never-more-leads-than-concurrency",
             "Never more leads than `concurrency` (`dispatch` already counts the free `slots`",
             "skills/run/SKILL.md",
             "Never more leads than `concurrency` (`dispatch` already counts the free `slots`"),
    LoopRule("l-dispatch-paused-slice-holds-no-slot",
             "a paused slice holds none and is listed under `waiting` with its `paused:` text",
             "skills/run/SKILL.md",
             "a paused slice holds none and is listed under `waiting` with its `paused:` text"),
    LoopRule("l-dispatch-no-new-lead-while-limit-pause-waits",
             "While a usage-limit pause waits, dispatch no new lead (§11.3: until the first lead relaunched out of it shows a sign of life)",
             "skills/run/SKILL.md",
             "While a usage-limit pause waits, dispatch no new lead (§11.3: until the first lead relaunched out of it shows a sign of life)"),
    LoopRule("l-on-a-leads-completion-notification",
             "**On a lead's completion notification:** the notification names the agent (`lead-<id>`)",
             "references/run-loop.md",
             "**On a lead's completion notification:** the notification names the agent (`lead-<id>`)"),
    LoopRule("l-completion-slice-id-from-notification-name",
             "the notification names the agent (`lead-<id>`); that `<id>` is the slice, whatever the report says",
             "references/run-loop.md",
             "the notification names the agent (`lead-<id>`); that `<id>` is the slice, whatever the report says"),
    LoopRule("l-completion-report-naming-another-slice-is-blocked",
             "Parse the report; a `slice` value that differs from `<id>` is treated as `blocked` with `concerns: report names another slice`",
             "references/run-loop.md",
             "Parse the report; a `slice` value that differs from `<id>` is treated as `blocked` with `concerns: report names another slice`"),
    LoopRule("l-completion-usage-limit-idle-is-a-pause",
             "No lead report but a failed idle notification that names a usage limit → §11.3, a pause, never a block or a relaunch",
             "references/run-loop.md",
             "No lead report but a failed idle notification that names a usage limit → §11.3, a pause, never a block or a relaunch"),
    LoopRule("l-completion-blocked-set-log-go-on",
             '`status: blocked` → write its `concerns` with the Write tool to `<scratchpad>/blocked-<id>.txt` and run'
             ' `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"` (rule 9 of `rules.md`; `set` logs it),'
             ' go on with other slices',
             "references/run-loop.md",
             '`status: blocked` → `set slice <id> blocked="<concerns>"`, log it, go on with other slices'),
    LoopRule("l-completion-done-runs-pr-check",
             "`status: done` → `STATE pr-check <id>`",
             "references/run-loop.md",
             "`status: done` → `roadmap_state.py pr-check <id>`"),
    LoopRule("l-pr-check-fetches-and-returns-fields",
             "It fetches and returns `ok, number, url, head_oid, problems, dirty_paths` (a fetch that failed is itself a problem)",
             "references/run-loop.md",
             "It fetches and returns `ok, number, url, head_oid, problems, dirty_paths` (a fetch that failed is itself a problem)"),
    LoopRule("l-pr-check-only-approved-pr-may-merge",
             "the only PR this run may ever merge for `<id>` is the one it approves",
             "references/run-loop.md",
             "the only PR this run may ever merge for `<id>` is the one it approves"),
    LoopRule("l-pr-check-open-head-base-not-a-fork",
             "OPEN, head `feature/<id>`, base `<trunk>`, from this repository (not a fork)",
             "references/run-loop.md",
             "OPEN, head `feature/<id>`, base `<trunk>`, from this repository (not a fork)"),
    LoopRule("l-pr-check-head-equals-origin-and-worktree-clean",
             "its head commit equal to `origin/feature/<id>` as just fetched, and the slice worktree clean",
             "references/run-loop.md",
             "its head commit equal to `origin/feature/<id>` as just fetched, and the slice worktree clean"),
    LoopRule("l-clean-tree-dirty-paths-message-once",
             "**Clean tree.** A non-empty `dirty_paths` means the lead left work outside its commits, so the PR is not what it tested. Send it once",
             "references/run-loop.md",
             "**Clean tree.** A non-empty `dirty_paths` means the lead left work outside its commits, so the PR is not what it tested. Send it once"),
    LoopRule("l-clean-tree-message-to-the-lead",
             'SendMessage({to: "lead-<id>", message: "Roadmap PM: your worktree is dirty: <paths>.',
             "references/run-loop.md",
             'SendMessage({to: "lead-<id>", message: "Roadmap PM: your worktree is dirty: <paths>.'),
    LoopRule("l-clean-tree-message-text",
             "Commit tasks/roadmap/<id>.md and anything that belongs to a finished task, revert the rest, then reply.",
             "references/run-loop.md",
             "Commit tasks/roadmap/<id>.md and anything that belongs to a finished task, revert the rest, then reply."),
    LoopRule("l-clean-tree-reply-parse-and-pr-check-again",
             "Its reply arrives as a new completion notification: parse it and run `pr-check` again.",
             "references/run-loop.md",
             "Its reply arrives as a new completion notification: parse it and run `pr-check` again."),
    LoopRule("l-clean-tree-no-clean-check-within-stale-after-relaunch",
             "When no clean `pr-check` follows within `stale_after`, relaunch the slice by the §11.1 relaunch steps (`relaunch <id> --cause stalled`, which counts it)",
             "references/run-loop.md",
             "When no clean `pr-check` follows within `stale_after`, relaunch the slice by the §11.1 relaunch steps (`relaunch <id> --cause stalled`, which counts it)"),
    LoopRule("l-clean-tree-headless-lead-relaunch-at-once",
             "A headless lead has exited and cannot read a message: relaunch it at once the same way",
             "references/run-loop.md",
             "A headless lead has exited and cannot read a message: relaunch it at once the same way"),
    LoopRule("l-clean-tree-done-already-ask-again-after-stale-after",
             "when the script answers `done_already` (the lead ran less than `stale-after`), ask again once `stale-after` has passed since its `started`",
             "references/run-loop.md",
             "when the script answers `done_already` (the lead ran less than `stale-after`), ask again once `stale-after` has passed since its `started`"),
    LoopRule("l-pr-check-other-false-blocked-with-problems",
             "Any other `ok: false` → treat as blocked with the `problems` list",
             "references/run-loop.md",
             "Any other `ok: false` → treat as blocked with the `problems` list"),
    LoopRule("l-pr-check-never-fall-back-to-report-url",
             "never fall back to the URL in the report",
             "references/run-loop.md",
             "never fall back to the URL in the report"),
    LoopRule("l-pr-check-ok-runs-gh-pr-view",
             "`ok: true` → `gh pr view <number> --json mergeStateStatus,statusCheckRollup`",
             "references/run-loop.md",
             "`ok: true` → `gh pr view <number> --json mergeStateStatus,statusCheckRollup`"),
    LoopRule("l-pr-number-from-pr-check-never-from-report",
             "(the number from `pr-check`, never from the report)",
             "references/run-loop.md",
             "(the number from `pr-check`, never from the report)"),
    LoopRule("l-pr-ok-then-ci-rule-then-merge-policy",
             "then the CI rule, then per `merge-policy`",
             "references/run-loop.md",
             "then the CI rule, then per `merge-policy`"),
    LoopRule("l-other-repo-slice-per-slice-whatever-policy",
             "An other-repo slice takes the `per-slice` path whatever the policy (§10)",
             "references/run-loop.md",
             "An other-repo slice takes the `per-slice` path whatever the policy (§10)"),
    LoopRule("l-other-repo-pr-check-judges-its-trunk",
             "`pr-check` already judges it against that repository's trunk",
             "references/run-loop.md",
             "`pr-check` already judges it against that repository's trunk"),
    LoopRule("l-other-repo-ci-and-merge-in-its-home",
             "its CI rule and merge run in that repository's home",
             "references/run-loop.md",
             "its CI rule and merge run in that repository's home"),
    LoopRule("l-ci-red-rollup-always-blocks-a-merge",
             "**CI rule: a red rollup always blocks a merge**, a known flake or not",
             "references/run-loop.md",
             "**CI rule: a red rollup always blocks a merge**, a known flake or not"),
    LoopRule("l-ci-known-flake-cannot-be-checked",
             'Local test ids and CI job names are different namespaces, so "known" cannot be checked here',
             "references/run-loop.md",
             'Local test ids and CI job names are different namespaces, so "known" cannot be checked here'),
    LoopRule("l-ci-pending-watch-in-background",
             'Checks pending → Bash `run_in_background`: `cd "<home>" && gh pr checks <number> --watch --interval 30`',
             "references/run-loop.md",
             'Checks pending → Bash `run_in_background`: `cd "<home>" && gh pr checks <number> --watch --interval 30`'),
    LoopRule("l-ci-pending-notification-ends-the-wait",
             "its completion notification ends the wait",
             "references/run-loop.md",
             "its completion notification ends the wait"),
    LoopRule("l-ci-empty-rollup-lead-verify-stands",
             "Still empty: the repository runs no checks on this pull request, so the CI rule passes and counts"
             " the checks green; the lead's verify stands.",
             "references/run-loop.md",
             "An empty `statusCheckRollup` means the repo runs no checks; the lead's verify stands."),
    LoopRule("l-ci-failing-rerun-failed-jobs-once",
             "Failing → find the failed run of the PR's head and re-run its failed jobs once",
             "references/run-loop.md",
             "Failing → find the failed run of the PR's head and re-run its failed jobs once"),
    LoopRule("l-ci-rerun-gh-run-list",
             'cd "<home>" && gh run list --branch <branch> --json databaseId,conclusion,headSha --limit 10',
             "references/run-loop.md",
             'cd "<home>" && gh run list --branch <branch> --json databaseId,conclusion,headSha --limit 10'),
    LoopRule("l-ci-rerun-gh-run-rerun-failed",
             'cd "<home>" && gh run rerun <databaseId> --failed',
             "references/run-loop.md",
             'cd "<home>" && gh run rerun <databaseId> --failed'),
    LoopRule("l-ci-rerun-the-run-whose-head-sha-is-head-oid",
             "`<databaseId>` is the failed run whose `headSha` is the PR's `head_oid`",
             "references/run-loop.md",
             "`<databaseId>` is the failed run whose `headSha` is the PR's `head_oid`"),
    LoopRule("l-ci-rerun-log-and-watch-again",
             "Log `CI rerun <id> run <databaseId>` and watch again",
             "references/run-loop.md",
             "Log `CI rerun <id> run <databaseId>` and watch again"),
    LoopRule("l-ci-still-red-block-log-continue",
             'Still red: write `CI red after rerun: <job names>` with the Write tool to `<scratchpad>/blocked-<id>.txt`,'
             ' run `set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"` (`set` logs it), and continue with'
             ' the others',
             "references/run-loop.md",
             'Still red: `set slice <id> blocked="CI red after rerun: <job names>"`, log it, and continue with the others'),
    LoopRule("l-per-slice-policy-branch",
             "`per-slice`: - `BEHIND` or `DIRTY` → dispatch a merge-forward lead",
             "references/run-loop.md",
             "- `per-slice`:"),
    LoopRule("l-per-slice-behind-or-dirty-merge-forward",
             "`BEHIND` or `DIRTY` → dispatch a merge-forward lead",
             "references/run-loop.md",
             "`BEHIND` or `DIRTY` → dispatch a merge-forward lead"),
    LoopRule("l-mf-agent-start-first",
             "first `STATE agent start mf-<id> --role merge-forward --subject <id>`",
             "references/run-loop.md",
             "first `roadmap_state.py agent start mf-<id> --role merge-forward --subject <id>`"),
    LoopRule("l-mf-kickoff-prompt-to-runfiles",
             "`STATE kickoff merge-forward <id> --prompt-to <runfiles>/mf-<id>.md`",
             "references/run-loop.md",
             "`roadmap_state.py kickoff merge-forward <id> --prompt-to <runfiles>/mf-<id>.md`"),
    LoopRule("l-mf-agent-call",
             'then `Agent({name: "mf-<id>", prompt: <its prompt>})`',
             "references/run-loop.md",
             'then `Agent({name: "mf-<id>", prompt: <its prompt>})`'),
    LoopRule("l-mf-model-from-models-show-none-when-null",
             "pass `model: <roles.merge-forward from models show>` on this Agent call, none when it is null",
             "references/run-loop.md",
             "pass `model: <roles.merge-forward from models show>` on this Agent call, none when it is null"),
    LoopRule("l-mf-wait-and-parse-the-same-way",
             "wait for its report, parse it the same way",
             "references/run-loop.md",
             "wait for its report, parse it the same way"),
    LoopRule("l-mf-agent-end-then-recheck",
             "then `STATE agent end mf-<id> --outcome done|blocked|no-report [--from <reply>]` (§9), re-check",
             "references/run-loop.md",
             "then `roadmap_state.py agent end mf-<id> --outcome done|blocked|no-report [--from <reply>]` (§9), re-check"),
    LoopRule("l-merge-when-green-and-deps-merged-pr-check-once-more",
             "Checks green and every `depends-on` slice `merged` → run `pr-check <id>` once more and merge only on `ok: true`",
             "references/run-loop.md",
             "Checks green and every `depends-on` slice `merged` → run `pr-check <id>` once more and merge only on `ok: true`"),
    LoopRule("l-merge-command-match-head-commit",
             "`gh pr merge <number> --merge --match-head-commit <head_oid>`",
             "references/run-loop.md",
             "`gh pr merge <number> --merge --match-head-commit <head_oid>`"),
    LoopRule("l-merge-number-and-head-from-the-fresh-pr-check",
             "with the `number` and `head_oid` that `pr-check` just returned",
             "references/run-loop.md",
             "with the `number` and `head_oid` that `pr-check` just returned"),
    LoopRule("l-merge-head-moved-is-blocked-and-recheck",
             "GitHub refuses the merge if the head moved since; treat that as blocked and re-check",
             "references/run-loop.md",
             "GitHub refuses the merge if the head moved since; treat that as blocked and re-check"),
    LoopRule("l-merge-never-squash-rebase-delete-branch",
             "treat that as blocked and re-check). Never `--squash`, `--rebase`, `--delete-branch`.",
             "references/run-loop.md",
             "treat that as blocked and re-check). Never `--squash`, `--rebase`, `--delete-branch`."),
    LoopRule("l-merge-then-pull-ff-only-in-home",
             'Then `cd "<home>" && git pull --ff-only`',
             "references/run-loop.md",
             'Then `cd "<home>" && git pull --ff-only`'),
    LoopRule("l-merge-log-merged-pr",
             "log `merged <id> PR #<n>`",
             "references/run-loop.md",
             "log `merged <id> PR #<n>`"),
    LoopRule("l-merge-then-gates-ready-printing-lines",
             "and `STATE gates ready` (§5), printing each returned line",
             "references/run-loop.md",
             "and `roadmap_state.py gates ready` (§5), printing each returned line"),
    LoopRule("l-merged-raw-notes-left-for-the-librarian",
             "A merged slice's raw wiki notes are now in home's `docs/wiki/raw/`; leave them: the librarian compiles them once the wave is merged (§12)",
             "references/run-loop.md",
             "A merged slice's raw wiki notes are now in home's `docs/wiki/raw/`; leave them: the librarian compiles them once the wave is merged (§12)"),
    LoopRule("l-deps-not-merged-leave-pr-open",
             "Dependencies not merged yet → leave the PR open and come back after they merge.",
             "references/run-loop.md",
             "Dependencies not merged yet → leave the PR open and come back after they merge."),
    LoopRule("l-integrate-leave-owning-prs-open-never-merge",
             "`integrate`: leave every owning-repo slice PR open (never merge one; the matrix says they conflict)",
             "references/run-loop.md",
             "`integrate`: leave every owning-repo slice PR open (never merge one; the matrix says they conflict)"),
    LoopRule("l-integrate-once-last-lead-reported-and-all-pass",
             "Once the wave's last owning-repo lead has reported and every owning-repo slice PR of the wave passes `pr-check` and the CI rule, integrate (§10)",
             "references/run-loop.md",
             "Once the wave's last owning-repo lead has reported and every owning-repo slice PR of the wave passes `pr-check` and the CI rule, integrate (§10)"),
    LoopRule("l-integrate-other-repo-slices-not-waited-for",
             "the wave's other-repo slices are not waited for (§10)",
             "references/run-loop.md",
             "the wave's other-repo slices are not waited for (§10)"),
    LoopRule("l-integrate-dependent-dispatched-once-deps-prs-open",
             "Dependencies under this policy: a dependent is dispatched once every dependency's PR is open",
             "references/run-loop.md",
             "Dependencies under this policy: a dependent is dispatched once every dependency's PR is open"),
    LoopRule("l-integrate-dependent-cut-from-first-open-dep-head",
             "cut from the first open dependency's head (`base_ref`), so the stack merges in order without re-resolving",
             "references/run-loop.md",
             "cut from the first open dependency's head (`base_ref`), so the stack merges in order without re-resolving"),
    LoopRule("l-integrate-cross-repo-dep-counts-only-when-merged",
             "A cross-repository dependency counts only when merged (no open-PR relaxation)",
             "references/run-loop.md",
             "A cross-repository dependency counts only when merged (no open-PR relaxation)"),
    LoopRule("l-integrate-cross-repo-dependent-cut-from-trunk-never-stacked",
             "its dependent is cut from the trunk after that merge, never stacked on a branch of another repository",
             "references/run-loop.md",
             "its dependent is cut from the trunk after that merge, never stacked on a branch of another repository"),
    LoopRule("l-integrate-merged-by-git-rule-once-integration-pr-lands",
             "A slice counts as `merged` by the git rule once the integration PR lands",
             "references/run-loop.md",
             "A slice counts as `merged` by the git rule once the integration PR lands"),
    LoopRule("l-integrate-git-rule-ancestor-past-base-sha",
             "its branch becomes an ancestor of the trunk `<trunk>` with its head past `base-sha`",
             "references/run-loop.md",
             "its branch becomes an ancestor of the trunk `<trunk>` with its head past `base-sha`"),
    LoopRule("l-integrate-status-sees-wave-merged-without-pr-state",
             "so `status` sees the wave merged without any PR state",
             "references/run-loop.md",
             "so `status` sees the wave merged without any PR state"),
    LoopRule("l-on-a-watchdog-line-11-1",
             "**On a watchdog line:** §11.1.",
             "skills/run/SKILL.md",
             "**On a watchdog line:** §11.1."),
    LoopRule("l-redispatch-after-every-merge-from-fresh-trunk",
             "**Re-dispatch** after every merge: a slice whose dependencies just merged is cut from the freshly fetched trunk (§6 does `git fetch origin` first)",
             "skills/run/SKILL.md",
             "**Re-dispatch** after every merge: a slice whose dependencies just merged is cut from the freshly fetched trunk (§6 does `git fetch origin` first)"),
    # §9 The PM loop: red local check
    LoopRule("l-red-check-save-output-to-scratchpad",
             "**Red local check.** Wherever the run itself runs `setup-checks` or a Success criteria line (integration, §10; the tail), save the output to a scratchpad file",
             "references/run-loop.md",
             "**Red local check.** Wherever the run itself runs `setup-checks` or a Success criteria line (integration, §10; the tail), save the output to a scratchpad file"),
    LoopRule("l-red-check-exit-status-in-same-bash-call",
             'and its exit status in the same Bash call (`... 2>&1; echo "exit $?"`)',
             "references/run-loop.md",
             'and its exit status in the same Bash call (`... 2>&1; echo "exit $?"`)'),
    LoopRule("l-red-check-nonzero-runs-baseline-compare-record",
             "On a non-zero exit run `STATE baseline compare --from <file> --exit <code> --record`",
             "references/run-loop.md",
             "On a non-zero exit run `roadmap_state.py baseline compare --from <file> --exit <code> --record`"),
    LoopRule("l-red-check-returns-new-not-in-baseline",
             "It returns `new`, the failing ids the wave's baseline does not hold, and `known`",
             "references/run-loop.md",
             "It returns `new`, the failing ids the wave's baseline does not hold, and `known`"),
    LoopRule("l-red-check-record-lists-known-under-flaky-commit",
             "which `--record` lists under `## Flaky` (make the bookkeeping commit)",
             "references/run-loop.md",
             "which `--record` lists under `## Flaky` (make the bookkeeping commit)"),
    LoopRule("l-red-check-only-new-minus-reported-flaky-are-red",
             "Only the `new` ids, minus any the slice's lead report named flaky, are red: they stop that slice or that merge (§15)",
             "references/run-loop.md",
             "Only the `new` ids, minus any the slice's lead report named flaky, are red: they stop that slice or that merge (§15)"),
    LoopRule("l-red-check-reported-flaky-read-from-status",
             "Read those from `flaky` in `status` (the slice's ids, which `report` stored from the report's `- flaky:` line)",
             "references/run-loop.md",
             "Read those from `flaky` in `status` (the slice's ids, which `report` stored from the report's `- flaky:` line)"),
    LoopRule("l-red-check-report-without-flaky-line",
             "a report without that line names them in its `verification` or `concerns`",
             "references/run-loop.md",
             "a report without that line names them in its `verification` or `concerns`"),
    LoopRule("l-red-check-known-logged-run-continues",
             "Known ones are logged and the run continues.",
             "references/run-loop.md",
             "Known ones are logged and the run continues."),
    LoopRule("l-red-check-no-failing-id-counts-as-new",
             "A non-zero exit whose output yields no failing id at all (a collection or import error) counts as new.",
             "references/run-loop.md",
             "A non-zero exit whose output yields no failing id at all (a collection or import error) counts as new."),
    LoopRule("l-red-check-could-not-start-is-no-failure",
             "An `error` that the check command could not start is no failure and never goes to the integrator",
             "references/run-loop.md",
             "An `error` that the check command could not start is no failure and never goes to the integrator"),
    LoopRule("l-red-check-could-not-start-stops-with-section-3-line",
             "it stops that slice or that merge (§15) with the §3 line, naming that command",
             "references/run-loop.md",
             "it stops that slice or that merge (§15) with the §3 line, naming that command"),
    # §15 Stops and quiescence
    LoopRule("s-only-these-stop-anything",
             "Only these stop anything, and each stops one slice, gate or wave",
             "skills/run/SKILL.md",
             "Only these stop anything, and each stops one slice, gate or wave"),
    LoopRule("s-a-stop-never-stops-the-run",
             "each stops one slice, gate or wave, never the run",
             "skills/run/SKILL.md",
             "each stops one slice, gate or wave, never the run"),
    LoopRule("s-stop-untickable-slice-gate",
             "a `slice` gate that `gates auto-tick` cannot tick (a manual step, a key nobody has set)",
             "skills/run/SKILL.md",
             "a `slice` gate that `gates auto-tick` cannot tick (a manual step, a key nobody has set)"),
    LoopRule("s-stop-build-autonomy-stop-list",
             "a planner or lead on the Build autonomy stop list (`rules.md`)",
             "skills/run/SKILL.md",
             "a planner or lead on the Build autonomy stop list (`rules.md`)"),
    LoopRule("s-stop-spec-contradiction-three-fixes-defect",
             "a spec that contradicts the slice's Context, three failed fix attempts on one bug, a load-bearing defect with no clean fix",
             "skills/run/SKILL.md",
             "a spec that contradicts the slice's Context, three failed fix attempts on one bug, a load-bearing defect with no clean fix"),
    LoopRule("s-stop-integration-conflict-or-post-merge-failure",
             "a non-mechanical integration conflict or post-merge failure the integrator reports (§10)",
             "skills/run/SKILL.md",
             "a non-mechanical integration conflict or post-merge failure the integrator reports (§10)"),
    LoopRule("s-stop-unsettled-cut-conflict",
             "a cut conflict the cut agent could not settle: the row's `cut conflict:` text, with the question for the owner (§6.1)",
             "skills/run/SKILL.md",
             "a cut conflict the cut agent could not settle: the row's `cut conflict:` text, with the question for the owner (§6.1)"),
    LoopRule("s-stop-cut-stopped",
             "a cut that `cut-check` finds not `ok` for a reason no agent can fix: the row's `cut stopped:` text, written by `cut <id> --stop` (§6 step 2)",
             "skills/run/SKILL.md",
             "a cut that `cut-check` finds not `ok` for a reason no agent can fix: the row's `cut stopped:` text, written by `cut <id> --stop` (§6 step 2)"),
    LoopRule("s-stop-third-relaunch",
             "a third relaunch of one slice (§11.1)",
             "skills/run/SKILL.md",
             "a third relaunch of one slice (§11.1)"),
    LoopRule("s-stop-process-past-three-times-stale-after",
             "a process that still runs in the worktree of a lead whose age is past three times `stale-after`",
             "skills/run/SKILL.md",
             "a process that still runs in the worktree of a lead whose age is past three times `stale-after`"),
    LoopRule("s-stop-process-blocked-text",
             'the script writes `blocked="process <name> pid <pid> still runs in the worktree"`',
             "skills/run/SKILL.md",
             'the script writes `blocked="process <name> pid <pid> still runs in the worktree"`'),
    LoopRule("s-stop-gone-or-mismatch-worktree-not-created",
             "a `gone` or `mismatch` worktree the run did not create (§6, §11.1)",
             "skills/run/SKILL.md",
             "a `gone` or `mismatch` worktree the run did not create (§6, §11.1)"),
    LoopRule("s-stop-new-red-local-check",
             "a new red local check (§9 red-check rule)",
             "skills/run/SKILL.md",
             "a new red local check (§9 red-check rule)"),
    LoopRule("s-stop-ci-red-after-one-rerun",
             "or a CI rollup still red after one rerun",
             "skills/run/SKILL.md",
             "or a CI rollup still red after one rerun"),
    LoopRule("s-stop-check-command-could-not-start",
             "a check command that could not start (§3 for the wave, §9 red-check rule for a slice or merge)",
             "skills/run/SKILL.md",
             "a check command that could not start (§3 for the wave, §9 red-check rule for a slice or merge)"),
    LoopRule("s-stop-sit-in-later-wave-slice-at-boundary",
             'a later-wave slice the user marked "I\'ll sit in", at its wave boundary (§13)',
             "skills/run/SKILL.md",
             'a later-wave slice the user marked "I\'ll sit in", at its wave boundary (§13)'),
    LoopRule("s-smoke-failing-halts-dispatch",
             "The one-slice smoke failing (§8) halts dispatch the same way; nothing else is live then.",
             "skills/run/SKILL.md",
             "The one-slice smoke failing (§8) halts dispatch the same way; nothing else is live then."),
    LoopRule("s-second-watcher-not-runs-mine-stops-whole-run",
             "A second watcher refused while the `watcher:` line does not read `runs mine` (§9) is the one stop of this session's whole run",
             "skills/run/SKILL.md",
             "A second watcher refused while the `watcher:` line does not read `runs mine` (§9) is the one stop of this session's whole run"),
    LoopRule("s-second-watcher-start-arm-relaunch-commit-nothing",
             "Start no lead, arm nothing, relaunch and commit nothing",
             "skills/run/SKILL.md",
             "Start no lead, arm nothing, relaunch and commit nothing"),
    LoopRule("s-second-watcher-tell-user-close-one-end-turn",
             "tell the user so, and to close one of the two sessions; end the turn",
             "skills/run/SKILL.md",
             "tell the user so, and to close one of the two sessions; end the turn"),
    LoopRule("s-outlived-monitor-stops-the-same-way-with-9-line",
             "a watcher of this session's own that outlived its monitor stops the run the same way, with §9's line to the user instead",
             "skills/run/SKILL.md",
             "a watcher of this session's own that outlived its monitor stops the run the same way, with §9's line to the user instead"),
    LoopRule("s-pause-is-not-a-stop",
             "A pause (§11.3) is not a stop: the run relaunches a paused slice by itself.",
             "skills/run/SKILL.md",
             "A pause (§11.3) is not a stop: the run relaunches a paused slice by itself."),
    LoopRule("s-cut-resolving-is-not-a-stop",
             "Neither is a `cut: resolving` row: its agent is working, and the run handles it (§6 step 2)",
             "skills/run/SKILL.md",
             "Neither is a `cut: resolving` row: its agent is working, and the run handles it (§6 step 2)"),
    LoopRule("s-stop-marks-blocked-at-once",
             "A stop marks its slice, gate or wave `blocked` at once, in the state file and so on the board",
             "skills/run/SKILL.md",
             "A stop marks its slice, gate or wave `blocked` at once, in the state file and so on the board"),
    LoopRule("s-stop-slice-set-blocked-reason",
             '`set slice <id> --blocked-from "<file>"` for a slice',
             "skills/run/SKILL.md",
             '`set slice <id> blocked="<reason>"` for a slice'),
    LoopRule("s-stop-gate-or-wave-log-line-owner-line-to-type",
             "a `log` line naming the gate or the wave otherwise, each with its owner and the line to type",
             "skills/run/SKILL.md",
             "a `log` line naming the gate or the wave otherwise, each with its owner and the line to type"),
    LoopRule("s-stop-then-keep-merging-watching-dispatching",
             "Then the run keeps merging, watching and dispatching whatever can still move.",
             "skills/run/SKILL.md",
             "Then the run keeps merging, watching and dispatching whatever can still move."),
    LoopRule("s-quiescence-no-lead-planner-integrator-librarian-cut-live",
             "**Quiescence.** The turn ends only when no lead, planner, integrator or librarian is live, no cut agent is live",
             "skills/run/SKILL.md",
             "**Quiescence.** The turn ends only when no lead, planner, integrator or librarian is live, no cut agent is live"),
    LoopRule("s-quiescence-no-cut-resolving-row-no-paused-slice",
             "no row is `cut: resolving`, no slice is paused",
             "skills/run/SKILL.md",
             "no row is `cut: resolving`, no slice is paused"),
    LoopRule("s-quiescence-nothing-dispatchable-without-a-human",
             "and nothing can be dispatched without a human",
             "skills/run/SKILL.md",
             "and nothing can be dispatched without a human"),
    LoopRule("s-quiescence-open-agent-record-is-live",
             "An open agent record (an entry of `status`'s `agents` that is no lead, §9), merge-forward's included, is a live agent.",
             "skills/run/SKILL.md",
             "An open agent record (an entry of `status`'s `agents` that is no lead, §9), merge-forward's included, is a live agent."),
    LoopRule("s-quiescence-paused-slice-keeps-run-awake",
             "A paused slice keeps the run awake: a run whose every lead is paused on a usage limit waits and retries",
             "skills/run/SKILL.md",
             "A paused slice keeps the run awake: a run whose every lead is paused on a usage limit waits and retries"),
    LoopRule("s-quiescence-paused-run-watchdog-armed-probing-does-not-end",
             "a run whose every lead is paused on a usage limit waits and retries, with the watchdog armed and each"
             " monitor expiry probing again (§11.3); it does not end. Then the closing steps (stop the watchdog, write"
             " the map, print what waits and the report, `Next:`)",
             "skills/run/SKILL.md",
             "with the watchdog armed and each monitor expiry probing again (§11.3); it does not end. Then:"),
    LoopRule("s-quiescence-taskstop-the-watchdog",
             "`TaskStop` the watchdog. A sit-in Monitor",
             "references/run-loop.md",
             "`TaskStop` the watchdog. A sit-in Monitor"),
    LoopRule("s-quiescence-sit-in-monitor-stays-armed",
             "A sit-in Monitor for a slice still waiting on its plan stays armed: its `planned <id>` line resumes this session",
             "references/run-loop.md",
             "A sit-in Monitor for a slice still waiting on its plan stays armed: its `planned <id>` line resumes this session"),
    LoopRule("s-quiescence-no-background-agent-left-unwatched",
             "Background agents are never left running unwatched.",
             "references/run-loop.md",
             "Background agents are never left running unwatched."),
    LoopRule("s-quiescence-status-write-map-and-commit",
             "`STATE status --write-map` and the bookkeeping commit",
             "references/run-loop.md",
             "`roadmap_state.py status --write-map` and the bookkeeping commit"),
    LoopRule("s-quiescence-waiting-on-user-only-ready-gates",
             "`waiting_on_user` holds only the gates that are `ready` now",
             "references/run-loop.md",
             "`waiting_on_user` holds only the gates that are `ready` now"),
    LoopRule("s-quiescence-print-one-block-per-waiting-item",
             "When it is non-empty, print one block per item",
             "references/run-loop.md",
             "When it is non-empty, print one block per item"),
    LoopRule("s-quiescence-waiting-block-format",
             "Waiting on you: <id> — <done_when> Look at: <look_at> When done, reply: <reply>",
             "references/run-loop.md",
             "Waiting on you: <id> — <done_when> Look at: <look_at> When done, reply: <reply>"),
    LoopRule("s-quiescence-look-at-only-when-not-empty",
             "The `Look at:` line is printed only when the item's `look_at` is not empty",
             "references/run-loop.md",
             "The `Look at:` line is printed only when the item's `look_at` is not empty"),
    LoopRule("s-quiescence-look-at-holds-path-url-or-sentence",
             "it holds the absolute path or the URL the slice's lead named, or the sentence that the slice named no file",
             "references/run-loop.md",
             "it holds the absolute path or the URL the slice's lead named, or the sentence that the slice named no file"),
    LoopRule("s-quiescence-later-line-when-waiting-later",
             "When `waiting_later` is non-empty, one line after them names the gates not ready yet, each with what it waits for",
             "references/run-loop.md",
             "When `waiting_later` is non-empty, one line after them names the gates not ready yet, each with what it waits for"),
    LoopRule("s-quiescence-later-line-format",
             "`Later: <title> (waits for <waits_for>), <title> (waits for <waits_for>)`",
             "references/run-loop.md",
             "`Later: <title> (waits for <waits_for>), <title> (waits for <waits_for>)`"),
    LoopRule("s-quiescence-instructions-line-when-either-list",
             "Then, when either list is non-empty, one line, `Instructions: <you_path>` (the status payload's `you_path`)",
             "references/run-loop.md",
             "Then, when either list is non-empty, one line, `Instructions: <you_path>` (the status payload's `you_path`)"),
    LoopRule("s-quiescence-you-file-lists-do-now-and-later",
             "the generated `docs/roadmap/<slug>.you.md` lists them under `Do now` and `Later` and walks the user through each step",
             "references/run-loop.md",
             "the generated `docs/roadmap/<slug>.you.md` lists them under `Do now` and `Later` and walks the user through each step"),
    LoopRule("s-report-merged-slices-with-prs",
             "One chat report: the slices merged with their PR numbers and the integration PR",
             "references/run-loop.md",
             "One chat report: the slices merged with their PR numbers and the integration PR"),
    LoopRule("s-report-blocked-slices-owner-line-not-paused",
             "the slices blocked, each with its owner and the line to type (a paused slice is never one of them)",
             "references/run-loop.md",
             "the slices blocked, each with its owner and the line to type (a paused slice is never one of them)"),
    LoopRule("s-report-cut-resolving-row-not-blocked",
             "a `cut: resolving` row is none either",
             "references/run-loop.md",
             "a `cut: resolving` row is none either"),
    LoopRule("s-report-cut-conflict-row-with-6-1-block",
             "a `cut conflict:` row is listed with the block of §6.1, reply lines included",
             "references/run-loop.md",
             "a `cut conflict:` row is listed with the block of §6.1, reply lines included"),
    LoopRule("s-report-relaunches-per-slice",
             "reply lines included; relaunches per slice",
             "references/run-loop.md",
             "reply lines included; relaunches per slice"),
    LoopRule("s-report-worktrees-kept-reason-processes-stopped",
             "worktrees kept, with their reason, and the processes stopped to remove them",
             "references/run-loop.md",
             "worktrees kept, with their reason, and the processes stopped to remove them"),
    LoopRule("s-report-gates-by-kind-and-state",
             "gates by kind (advisory listed, slice with the slices it holds, release with its done-when) and state",
             "references/run-loop.md",
             "gates by kind (advisory listed, slice with the slices it holds, release with its done-when) and state"),
    LoopRule("s-report-flaky-ids-recorded",
             "flaky ids recorded this run",
             "references/run-loop.md",
             "flaky ids recorded this run"),
    LoopRule("s-report-raw-notes-skipped-line-per-skipped",
             "one `Raw notes skipped: <note> (<reason>)` line per `skipped` entry of this session's librarian reports (§12)",
             "references/run-loop.md",
             "one `Raw notes skipped: <note> (<reason>)` line per `skipped` entry of this session's librarian reports (§12)"),
    LoopRule("s-report-board-url",
             "and `Board: <board_url>`",
             "references/run-loop.md",
             "and `Board: <board_url>`"),
    LoopRule("s-report-blocked-wiki-notes-line",
             "A blocked slice whose `wiki_notes` is above 0 adds `N raw notes on its branch, unmerged`",
             "references/run-loop.md",
             "A blocked slice whose `wiki_notes` is above 0 adds `N raw notes on its branch, unmerged`"),
    LoopRule("s-report-decided-for-you-when-took-in-run",
             "When `STATE go show` lists answers taken (`took`, after the last `go: on`) and its `section_of_took` is `run`",
             "references/run-loop.md",
             "When `roadmap_state.py go show` lists answers taken (`took`, after the last `go: on`) and its `section_of_took` is `run`"),
    LoopRule("s-report-decided-for-you-printed-last",
             "print them last, under `Decided for you:`, one line each starting `- `",
             "references/run-loop.md",
             "print them last, under `Decided for you:`, one line each starting `- `"),
    LoopRule("s-report-took-in-planning-print-nothing",
             "when it is `planning`, those answers were printed at the manifest's approval line: print nothing",
             "references/run-loop.md",
             "when it is `planning`, those answers were printed at the manifest's approval line: print nothing"),
    LoopRule("s-close-with-kickoff-next-text",
             "Close with the `text` of `STATE kickoff next` under `Next:`",
             "references/run-loop.md",
             "Close with the `text` of `roadmap_state.py kickoff next` under `Next:`"),
    LoopRule("s-close-at-rest-first-line-offers-clean-session",
             "The run is at rest here, so its first line offers a clean session",
             "references/run-loop.md",
             "The run is at rest here, so its first line offers a clean session"),
    LoopRule("s-close-lead-live-turn-does-not-end",
             "while a lead is live the turn does not end, and nothing suggests one",
             "references/run-loop.md",
             "while a lead is live the turn does not end, and nothing suggests one"),
    LoopRule("s-reply-done-or-tick-runs-tick",
             "A reply in this session that starts with `done <gate>` or `tick <gate>` (several ids allowed) runs `STATE tick <gate>...`",
             "references/run-loop.md",
             "A reply in this session that starts with `done <gate>` or `tick <gate>` (several ids allowed) runs `roadmap_state.py tick <gate>...`"),
    LoopRule("s-reply-tick-commit-and-reenter-9-step-1",
             "the bookkeeping commit, and re-enters §9 step 1",
             "references/run-loop.md",
             "the bookkeeping commit, and re-enters §9 step 1"),
    LoopRule("s-reply-go-reenters-9-step-1",
             "A reply `go` re-enters §9 step 1 (for `<KEY> in .env` gates, which auto-tick)",
             "references/run-loop.md",
             "A reply `go` re-enters §9 step 1 (for `<KEY> in .env` gates, which auto-tick)"),
    LoopRule("s-fresh-session-run-tick-does-the-same",
             "`/roadmap:run tick <gate>...` in a fresh session does the same",
             "references/run-loop.md",
             "`/roadmap:run tick <gate>...` in a fresh session does the same"),
    LoopRule("s-reply-cut-follows-6-1",
             "A reply that starts with `cut <id>` follows §6.1, here and as `/roadmap:run cut <id> ...` in a fresh session",
             "references/run-loop.md",
             "A reply that starts with `cut <id>` follows §6.1, here and as `/roadmap:run cut <id> ...` in a fresh session"),
    LoopRule("s-spoken-go-counts-tunes-carried-go",
             'A go the user gave in plain words for this run (`rules.md`, "The standing go"; tune\'s, carried into the run, included)',
             "references/run-loop.md",
             'A go the user gave in plain words for this run (`rules.md`, "The standing go"; tune\'s, carried into the run, included)'),
    LoopRule("s-spoken-go-written-at-once",
             "is written at once with `STATE go spoken`, so a compaction keeps it",
             "references/run-loop.md",
             "is written at once with `roadmap_state.py go spoken`, so a compaction keeps it"),
    LoopRule("s-spoken-go-status-flag-while-it-holds",
             "`standing_go.spoken` in `status` is true while it holds for this session",
             "references/run-loop.md",
             "`standing_go.spoken` in `status` is true while it holds for this session"),
    LoopRule("s-spoken-go-ends-with-the-command-not-the-turn",
             "It ends where the run's command ends, not where a turn ends",
             "references/run-loop.md",
             "It ends where the run's command ends, not where a turn ends"),
    LoopRule("s-spoken-go-end-beside-board-stop",
             "when `standing_go.spoken` is true, run `STATE go spoken --end` at §14 step 3",
             "references/run-loop.md",
             "when `standing_go.spoken` is true, run `roadmap_state.py go spoken --end` beside §14 step 3's `board stop`"),
    LoopRule("s-spoken-go-end-before-approval-line-turn-end",
             "and before §1 or §2 ends the turn on an approval line for the next `/roadmap:run`",
             "references/run-loop.md",
             "and before §1 or §2 ends the turn on an approval line for the next `/roadmap:run`"),
    LoopRule("s-spoken-go-holds-at-quiescence",
             "At the quiescence it still holds: the run goes on in this session when the user answers.",
             "references/run-loop.md",
             "At the quiescence it still holds: the run goes on in this session when the user answers."),
    LoopRule("s-spoken-go-second-watcher-stop-writes-nothing",
             "The stop of a second watcher writes nothing for it: the line is this process's alone and ends with this session.",
             "references/run-loop.md",
             "The stop of a second watcher writes nothing for it: the line is this process's alone and ends with this session."),
    LoopRule("s-spoken-go-is-not-roadmap-go",
             "It is not the go of `/roadmap:go` and never turns it on.",
             "references/run-loop.md",
             "It is not the go of `/roadmap:go` and never turns it on."),
    # §16 Never
    LoopRule("n-write-or-review-code",
             "Write or review code.",
             "skills/run/SKILL.md",
             "Write or review code."),
    LoopRule("n-edit-a-file-in-a-worktree",
             "Edit a file in a worktree.",
             "skills/run/SKILL.md",
             "Edit a file in a worktree."),
    LoopRule("n-resolve-a-merge-conflict-yourself",
             "Resolve a merge conflict yourself.",
             "skills/run/SKILL.md",
             "Resolve a merge conflict yourself."),
    LoopRule("n-answer-a-leads-question-with-a-design-decision",
             "Answer a lead's question yourself with a design decision the plan does not contain",
             "skills/run/SKILL.md",
             "Answer a lead's question yourself with a design decision the plan does not contain"),
    LoopRule("n-relay-take-the-recommended-option",
             '(relay it as "take the Recommended option")',
             "skills/run/SKILL.md",
             '(relay it as "take the Recommended option")'),
    LoopRule("n-enter-worktree-or-agent-isolation",
             "`EnterWorktree`, Agent `isolation`",
             "skills/run/SKILL.md",
             "`EnterWorktree`, Agent `isolation`"),
    LoopRule("n-worktree-inside-the-repo",
             "a worktree inside the repo",
             "skills/run/SKILL.md",
             "a worktree inside the repo"),
    LoopRule("n-worktree-path-not-in-state-file",
             "a worktree path not in the state file (to create, adopt or remove)",
             "skills/run/SKILL.md",
             "a worktree path not in the state file (to create, adopt or remove)"),
    LoopRule("n-merge-pr-whose-base-is-not-trunk",
             "Merge a PR whose base is not the trunk (`<trunk>`) of its repository",
             "skills/run/SKILL.md",
             "Merge a PR whose base is not the trunk (`<trunk>`) of its repository"),
    LoopRule("n-merge-pr-pr-check-did-not-approve",
             "or one `pr-check` did not approve",
             "skills/run/SKILL.md",
             "or one `pr-check` did not approve"),
    LoopRule("n-merge-or-push-main-when-trunk-not-main",
             "Merge into or push main when the trunk `<trunk>` is not main.",
             "skills/run/SKILL.md",
             "Merge into or push main when the trunk `<trunk>` is not main."),
    LoopRule("n-merge-without-green-checks-or-unmerged-dependency",
             "Merge before the CI rule passes or with an unmerged dependency.",
             "skills/run/SKILL.md",
             "Merge without green checks or with an unmerged dependency."),
    LoopRule("n-never-squash-rebase-delete-branch",
             "unmerged dependency. Never `--squash`, `--rebase`, `--delete-branch`.",
             "skills/run/SKILL.md",
             "unmerged dependency. Never `--squash`, `--rebase`, `--delete-branch`."),
    LoopRule("n-git-reset-hard",
             "`git reset --hard`, `git checkout -- <file>`",
             "skills/run/SKILL.md",
             "`git reset --hard`, `git checkout -- <file>`"),
    LoopRule("n-git-checkout-file",
             "`git checkout -- <file>`, `git clean`",
             "skills/run/SKILL.md",
             "`git checkout -- <file>`, `git clean`"),
    LoopRule("n-git-clean-or-stash",
             "`git clean`, `git stash`",
             "skills/run/SKILL.md",
             "`git clean`, `git stash`"),
    LoopRule("n-git-worktree-remove-outside-worktrees-remove",
             "`git worktree remove` outside `worktrees remove`",
             "skills/run/SKILL.md",
             "`git worktree remove` outside `worktrees remove`"),
    LoopRule("n-git-worktree-prune",
             "`git worktree prune`, `git branch -d`",
             "skills/run/SKILL.md",
             "`git worktree prune`, `git branch -d`"),
    LoopRule("n-git-branch-delete",
             "`git branch -d`, any force-push",
             "skills/run/SKILL.md",
             "`git branch -d`, any force-push"),
    LoopRule("n-force-push-or-rebase",
             "any force-push (`--force`, `--force-with-lease`), a rebase",
             "skills/run/SKILL.md",
             "any force-push (`--force`, `--force-with-lease`), a rebase"),
    LoopRule("n-delete-worktree-folder-or-stop-process-yourself",
             "Delete a worktree folder or stop a process yourself",
             "skills/run/SKILL.md",
             "Delete a worktree folder or stop a process yourself"),
    LoopRule("n-only-worktrees-remove-by-stored-list-and-guards",
             "only `worktrees remove` does either, by the stored list and under its guards",
             "skills/run/SKILL.md",
             "only `worktrees remove` does either, by the stored list and under its guards"),
    LoopRule("n-preflight-ask-fix-without-yes",
             "Run a preflight `ask` fix without the user's `yes`",
             "skills/run/SKILL.md",
             "Run a preflight `ask` fix without the user's `yes`"),
    LoopRule("n-preflight-user-fix-at-all",
             "or a `user` fix at all",
             "skills/run/SKILL.md",
             "or a `user` fix at all"),
    LoopRule("n-invoke-roadgit",
             "Invoke `/roadgit`, `/roadgit:*`",
             "skills/run/SKILL.md",
             "Invoke `/roadgit`, `/roadgit:*`"),
    LoopRule("n-invoke-roadwiki",
             "`/roadwiki:compile`, `/roadwiki:check` or `/roadwiki:init`",
             "skills/run/SKILL.md",
             "`/roadwiki:compile`, `/roadwiki:check` or `/roadwiki:init`"),
    LoopRule("n-memory-show-is-the-one-memory-step",
             "The memory command (`memory show`) is the one memory step run takes (§13, the tail).",
             "skills/run/SKILL.md",
             "The memory command (`memory show`) is the one memory step run takes (§13, the tail)."),
    LoopRule("n-start-lead-or-arm-watchdog-under-other-live-lease",
             "Start a lead or arm a watchdog while another session's watcher holds a live lease (`mine` not true, §11.2)",
             "skills/run/SKILL.md",
             "Start a lead or arm a watchdog while another session's watcher holds a live lease (`mine` not true, §11.2)"),
    LoopRule("n-count-lead-lost-with-session-as-stall",
             "Count a lead lost with its session as a stall: it goes by `--cause session-end` (§9, §11.2)",
             "skills/run/SKILL.md",
             "Count a lead lost with its session as a stall: it goes by `--cause session-end` (§9, §11.2)"),
    LoopRule("n-exception-lead-dying-at-launch-asked-stalled",
             "The one exception is a lead that dies at launch (§9): its last relaunch was already uncounted and it has shown no sign of life since, so it is asked with `--cause stalled`",
             "skills/run/SKILL.md",
             "The one exception is a lead that dies at launch (§9): its last relaunch was already uncounted and it has shown no sign of life since, so it is asked with `--cause stalled`"),
    LoopRule("n-more-leads-than-concurrency",
             "Run more leads than `concurrency`.",
             "skills/run/SKILL.md",
             "Run more leads than `concurrency`."),
    LoopRule("n-relaunch-a-slice-a-third-time",
             "Relaunch a slice a third time",
             "skills/run/SKILL.md",
             "Relaunch a slice a third time"),
    LoopRule("n-relaunch-other-than-through-relaunch",
             "or other than through `relaunch`",
             "skills/run/SKILL.md",
             "or other than through `relaunch`"),
    LoopRule("n-set-relaunches-started-or-paused-by-hand",
             "set `relaunches`, a relaunch's `started` or a `paused:` text by hand",
             "skills/run/SKILL.md",
             "set `relaunches`, a relaunch's `started` or a `paused:` text by hand"),
    LoopRule("n-run-contract-yourself",
             "Run `/contract` yourself; only a `contract: yes` slice's lead does.",
             "skills/run/SKILL.md",
             "Run `/contract` yourself; only a `contract: yes` slice's lead does."),
    LoopRule("n-agent-on-a-model-other-than-its-roles",
             "Start an agent on a model other than its role's in `models show` (`references/models.md`)",
             "skills/run/SKILL.md",
             "Start an agent on a model other than its role's in `models show` (`references/models.md`)"),
    LoopRule("n-write-agent-or-integration-log-line",
             "Write an `agent` or `integration ` Log line",
             "skills/run/SKILL.md",
             "Write an `agent` or `integration ` Log line"),
    LoopRule("n-type-report-text-into-a-shell-line",
             "type an agent's report text into a shell line",
             "skills/run/SKILL.md",
             "type an agent's report text into a shell line"),
    LoopRule("n-script-writes-agent-lines-from-report-file",
             "the script writes them (`agent start|end`, from the report file)",
             "skills/run/SKILL.md",
             "the script writes them (`agent start|end`, from the report file)"),
    LoopRule("n-cut-text-only-through-cut",
             "Write or clear a cut text (`cut: resolving`, `cut conflict:`, `cut stopped:`) other than through `cut`",
             "skills/run/SKILL.md",
             "Write or clear a cut text (`cut: resolving`, `cut conflict:`, `cut stopped:`) other than through `cut`"),
    LoopRule("n-lead-in-worktree-whose-cut-check-not-ok",
             "Start a lead in a worktree whose `cut-check` is not `ok`",
             "skills/run/SKILL.md",
             "Start a lead in a worktree whose `cut-check` is not `ok`"),
    LoopRule("n-write-under-docs-wiki-yourself",
             "Write under `docs/wiki/` yourself: the librarian writes the pages",
             "skills/run/SKILL.md",
             "Write under `docs/wiki/` yourself: the librarian writes the pages"),
    LoopRule("n-tail-raw-note-through-newnote",
             "the tail's raw note goes through `newnote`",
             "skills/run/SKILL.md",
             "the tail's raw note goes through `newnote`"),
    LoopRule("n-write-state-todos-changelog-wiki-in-other-repo",
             "Write a state file, `TODOS.md`, the repo's changelog or `docs/wiki/` in another repository.",
             "skills/run/SKILL.md",
             "Write a state file, `TODOS.md`, the repo's changelog or `docs/wiki/` in another repository."),
    LoopRule("n-commit-on-another-repositorys-trunk",
             "Commit on another repository's trunk.",
             "skills/run/SKILL.md",
             "Commit on another repository's trunk."),
)

# the paragraphs and list items of those sections that hold no rule: (a phrase that locates it, why it holds none)
LOOP_NOT_RULES = (
    ("## 5. Gates", "the section's heading"),
    ("## 9. The PM loop", "the section's heading"),
    ("## 15. Stops and quiescence", "the section's heading"),
    ("## 16. Never", "the section's heading"),
)

# added by the shortening (task 12): the rules the shortened core states that the move commit did not hold, in the
# same record (`source` is the phrase itself: tools/check_run_split.py --rules-cover reads LOOP_RULES only)
LOOP_RULES_ADDED = (
    LoopRule("l-read-a-reference-file-when-its-event-comes-not-again-while-in-view",
             "Read a reference file when its event comes, and not again while its text is still in view.",
             "skills/run/SKILL.md",
             "Read a reference file when its event comes, and not again while its text is still in view."),
    LoopRule("l-in-doubt-run-brief-and-read-what-it-names",
             "When in doubt (after a compaction, a cleared context, or about where the run stands), run"
             " `roadmap_state.py brief` and read what it names.",
             "skills/run/SKILL.md",
             "When in doubt (after a compaction, a cleared context, or about where the run stands), run"
             " `roadmap_state.py brief` and read what it names."),
    LoopRule("l-typed-run-starts-at-section-1-in-run-start",
             "A typed `/roadmap:run`, or one `/roadmap:next` or `/roadmap:tune` carries in, starts at §1 in `references/run-start.md`.",
             "skills/run/SKILL.md",
             "A typed `/roadmap:run`, or one `/roadmap:next` or `/roadmap:tune` carries in, starts at §1 in `references/run-start.md`."),
    LoopRule("s-thrashing-stop-claude-code-ends-the-session-nothing-lost",
             "The thrashing stop: Claude Code ends the session with its own message \"Autocompact is thrashing\"."
             " Nothing in the run is lost: the state file holds it.",
             "skills/run/SKILL.md",
             "The thrashing stop: Claude Code ends the session with its own message \"Autocompact is thrashing\"."
             " Nothing in the run is lost: the state file holds it."),
    LoopRule("s-thrashing-stop-owner-user-raises-the-window-or-loads-fewer-tools",
             "Its owner is the user: raise the compaction window (`autoCompactWindow`, which this run's preflight"
             " wrote for the session's model into `<home>/.claude/settings.local.json`, or the option"
             " `compact_window` before that), or start the session with fewer tools and skills loaded; then type"
             " `/roadmap:run` again.",
             "skills/run/SKILL.md",
             "Its owner is the user: raise the compaction window (`autoCompactWindow`, which this run's preflight"
             " wrote for the session's model into `<home>/.claude/settings.local.json`, or the option"
             " `compact_window` before that), or start the session with fewer tools and skills loaded; then type"
             " `/roadmap:run` again."),
    LoopRule("g-readiness-after-every-merge-and-at-the-tail-read-run-loop",
             "**Readiness** of the user's gates, after every merge and at the tail: `run-loop.md`, \"Readiness\".",
             "skills/run/SKILL.md",
             "**Readiness** of the user's gates, after every merge and at the tail: `run-loop.md`, \"Readiness\"."),
    LoopRule("l-agent-restart-and-limit-death-read-run-loop",
             "A restart, and an agent dead on a usage limit: `run-loop.md`, \"Restarts\".",
             "skills/run/SKILL.md",
             "A restart, and an agent dead on a usage limit: `run-loop.md`, \"Restarts\"."),
    LoopRule("l-arm-watchdog-before-first-dispatch-then-read-run-loop",
             "- before the loop's first dispatch, arm the watchdog, once per run; then at each monitor expiry, and when a second watcher is refused: `run-loop.md`, \"The watchdog\", then \"The lost-lead sweep\";",
             "skills/run/SKILL.md",
             "- before the loop's first dispatch, arm the watchdog, once per run; then at each monitor expiry, and when a second watcher is refused: `run-loop.md`, \"The watchdog\", then \"The lost-lead sweep\";"),
    LoopRule("l-red-check-the-tip-run-is-judged-by-integrate-tip-and-a-probe-by-integrate-probe",
             "The integration's one run at the tip is judged by `STATE integrate tip`",
             "references/run-loop.md",
             "The integration's one run at the tip is judged by `STATE integrate tip`"),
    LoopRule("l-event-red-local-check-read-run-loop",
             "- a red local check: `run-loop.md`, \"The red local check\".",
             "skills/run/SKILL.md",
             "- a red local check: `run-loop.md`, \"The red local check\"."),
    LoopRule("l-event-lead-completion-and-merge-read-run-loop",
             "2. **On a lead's completion notification**, and its PR's merge: `run-loop.md`, \"A lead's report\", with \"The dirty tree\" and \"The CI rerun\".",
             "skills/run/SKILL.md",
             "2. **On a lead's completion notification**, and its PR's merge: `run-loop.md`, \"A lead's report\", with \"The dirty tree\" and \"The CI rerun\"."),
    LoopRule("s-quiescence-closing-steps-and-replies-read-run-loop",
             "and every reply (`done <gate>`, `tick <gate>`, `go`, `cut <id>`, here or in a fresh session) or go given in plain words: `run-loop.md`, \"Quiescence and replies\".",
             "skills/run/SKILL.md",
             "and every reply (`done <gate>`, `tick <gate>`, `go`, `cut <id>`, here or in a fresh session) or go given in plain words: `run-loop.md`, \"Quiescence and replies\"."),
    LoopRule("l-early-planning-read-from-section-9-step-1-after-the-leads",
             "- Early planning (part of §9 step 1, after the leads): references/planning.md",
             "skills/run/SKILL.md",
             "- Early planning (part of §9 step 1, after the leads): references/planning.md"),
    LoopRule("l-ci-empty-rollup-waits-once-in-the-background-then-reads-again",
             "An empty `statusCheckRollup` can mean the checks have not registered yet. Wait once: Bash"
             " `run_in_background`: `sleep 60`, never in the foreground; its completion notification ends the wait."
             " Then read `cd \"<home>\" && gh pr view <number> --json statusCheckRollup` once more.",
             "references/run-loop.md",
             "An empty `statusCheckRollup` can mean the checks have not registered yet. Wait once: Bash"
             " `run_in_background`: `sleep 60`, never in the foreground; its completion notification ends the wait."
             " Then read `cd \"<home>\" && gh pr view <number> --json statusCheckRollup` once more."),
    LoopRule("l-ci-empty-rollup-logs-no-checks-for-the-slice",
             "Log it in the bookkeeping commit: `STATE log \"no checks <id>: PR #<number> had none after one wait\"`"
             " (the integration PR: `wave <N>` for `<id>`).",
             "references/run-loop.md",
             "Log it in the bookkeeping commit: `STATE log \"no checks <id>: PR #<number> had none after one wait\"`"
             " (the integration PR: `wave <N>` for `<id>`)."),
    LoopRule("l-nudge-reply-is-recorded-as-an-extension",
             'Not blocked: run `STATE agent extend <name> --for <minutes>`',
             "references/run-watchdog.md",
             'Not blocked: run `STATE agent extend <name> --for <minutes>`'),
    LoopRule("l-first-stale-after-an-extension-is-nudged-again",
             'The first `stale` line after an extension ended is nudged like a first one.',
             "references/run-watchdog.md",
             'The first `stale` line after an extension ended is nudged like a first one.'),
    LoopRule("l-extended-relaunch-answer-changes-nothing",
             '`extended: true`: the lead has more time',
             "references/run-watchdog.md",
             '`extended: true`: the lead has more time'),
    LoopRule("l-agent-check-before-a-dead-agents-taskstop",
             'Only `stop` goes on to the `TaskStop`; `extended` and `alive` do nothing',
             "references/run-watchdog.md",
             'Only `stop` goes on to the `TaskStop`; `extended` and `alive` do nothing'),
    LoopRule("l-watch-extended-agent-draws-no-line",
             'An extended agent (§11.1) draws no line until its extension ends',
             "references/run-loop.md",
             'An extended agent (§11.1) draws no line until its extension ends'),
    LoopRule("l-a-repeated-report-gets-no-action-and-no-chat-line",
             "A notification from an agent whose report of the same launch was already parsed, that carries nothing"
             " new (the same report again, or a note that nothing changed), gets no action and no chat line.",
             "references/run-loop.md",
             "A notification from an agent whose report of the same launch was already parsed, that carries nothing"
             " new (the same report again, or a note that nothing changed), gets no action and no chat line."),
    LoopRule("l-a-differing-report-from-an-ended-agent-or-a-merged-lead-gets-one-log-line",
             "Such a report gets no `agent end` and no `pr-check` (the first is refused, the second fails on a merged PR)",
             "references/run-loop.md",
             "Such a report gets no `agent end` and no `pr-check` (the first is refused, the second fails on a merged PR)"),
    LoopRule("l-a-reply-to-the-orchestrators-message-is-never-a-repeat",
             "The reply to a message the orchestrator sent that agent (the dirty tree, a nudge) is never a repeat",
             "references/run-loop.md",
             "The reply to a message the orchestrator sent that agent (the dirty tree, a nudge) is never a repeat"),
    LoopRule("l-slice-counts-in-chat-come-from-brief",
             "Every number of slices written in chat (merged, building, planned, left) is read from `STATE brief`,"
             " run at that moment",
             "references/run-loop.md",
             "Every number of slices written in chat (merged, building, planned, left) is read from `STATE brief`,"
             " run at that moment"),
    LoopRule("l-event-users-answer-for-a-live-agent-read-run-loop",
             '- the user\'s answer for a live agent: `run-loop.md`, "Quiescence and replies", "An answer for a live agent";',
             "skills/run/SKILL.md",
             '- the user\'s answer for a live agent: `run-loop.md`, "Quiescence and replies", "An answer for a live agent";'),
    LoopRule("s-an-answer-for-a-live-agent-is-written-before-it-is-sent",
             "first write it to `<runfiles>/answers-<name>.md` (`<name>` is the agent's name: `lead-<id>` for a lead),"
             " and only then send it with `SendMessage`.",
             "references/run-loop.md",
             "first write it to `<runfiles>/answers-<name>.md` (`<name>` is the agent's name: `lead-<id>` for a lead),"
             " and only then send it with `SendMessage`."),
)


def test_run_keeps_every_loop_rule() -> None:
    ids = [rule.id for rule in LOOP_RULES + LOOP_RULES_ADDED]
    assert len(ids) == len(set(ids)), sorted({i for i in ids if ids.count(i) > 1})
    unprefixed = [i for i in ids if not re.fullmatch(r"[glsn]-[a-z0-9]+(-[a-z0-9]+)*", i)]
    assert not unprefixed, f"an id without its section's prefix (g-, l-, s-, n-): {unprefixed}"
    texts: Dict[str, str] = {}
    missing = []
    for rule in LOOP_RULES + LOOP_RULES_ADDED:
        assert rule.file in RUN_FILES, (rule.id, rule.file)
        assert len(rule.phrase.strip()) >= 12 and len(rule.source.strip()) >= 12, rule.id
        if rule.file not in texts:
            texts[rule.file] = flat_text((ROOT / rule.file).read_text(encoding="utf-8"))
        if flat_text(rule.phrase) not in texts[rule.file]:
            missing.append(f"{rule.id}: {rule.phrase[:80]!r} is not in {rule.file}")
    assert not missing, missing
    assert all(phrase.strip() and reason.strip() for phrase, reason in LOOP_NOT_RULES), LOOP_NOT_RULES
    assert len(LOOP_RULES) >= 336, f"{len(LOOP_RULES)} rules: an entry was dropped"


# ---------------------------------------------------------------- the shortened core (step 5, task 12)

RUN_CORE_LIMIT = 18000  # after a compaction Claude Code gives an invoked skill back cut at 20,000 characters
PLUGIN_PATH_LENGTH = 120  # a long plugin folder, as the variables are filled when the skill is loaded
# what left the core for references/run-loop.md: the words of each part's heading -> a phrase the part holds
RUN_LOOP_BRANCHES = {
    "The red local check (part of section 9)": "`STATE baseline compare --from <file> --exit <code> --record`",
    "The dirty tree (part of section 9)": "A non-empty `dirty_paths` means the lead left work outside its commits",
    "The CI rerun (part of section 9)": 'cd "<home>" && gh run rerun <databaseId> --failed',
    "The lost-lead sweep (part of section 9)": "**Sweep for lost leads.** At each monitor expiry, before you re-arm",
}


def loaded_size(text: str) -> int:
    """The characters of a skill file as it is loaded: each plugin variable filled with a long path."""
    return len(re.sub(r"\$\{CLAUDE_PLUGIN_(?:ROOT|DATA)\}", "x" * PLUGIN_PATH_LENGTH, text))


def core_section(number: str) -> str:
    """The core's `## <number>.` section, whatever its title."""
    core = skill_text("run")
    heading = next(line for line in core.splitlines() if line.startswith(f"## {number}. "))
    return section(core, heading)


def test_run_core_fits_after_compaction() -> None:
    core = (ROOT / RUN_CORE).read_text(encoding="utf-8")
    assert core.startswith("---\n") and "${CLAUDE_PLUGIN_ROOT}" in core and "${CLAUDE_PLUGIN_DATA}" in core
    size = loaded_size(core)
    assert size <= RUN_CORE_LIMIT, f"the core is {size} characters as loaded, over {RUN_CORE_LIMIT}"
    # the count is the limit's: a variable counts as its path, and one character more than the limit fails
    assert loaded_size("${CLAUDE_PLUGIN_ROOT}${CLAUDE_PLUGIN_DATA}") == 2 * PLUGIN_PATH_LENGTH
    assert loaded_size("x" * (RUN_CORE_LIMIT + 1)) > RUN_CORE_LIMIT >= loaded_size("x" * RUN_CORE_LIMIT)


def test_run_index_names_early_planning() -> None:
    """E7: the core's index sends §9 step 1 to planning.md's "Early planning", read after the leads, which starts
    a planner for each `plan_now` entry as step 3 does and picks it up by step 5."""
    index = section(skill_text("run"), "## Index").splitlines()
    assert "- Early planning (part of §9 step 1, after the leads): references/planning.md" in index
    planning = (ROOT / "references" / "planning.md").read_text(encoding="utf-8")
    heading = "## Early planning (part of section 9)"
    assert heading in planning.splitlines()
    part = flat_text(section(planning, heading))
    assert "Run §9 step 1 reads this section after it has launched the leads of `dispatch`." in part
    assert "each entry of the `plan_now` list of `STATE dispatch`" in part
    assert "start none then" in part
    assert "start its planner exactly as step 3 does" in part
    for command in ("`STATE set slice <id> lead-id=plan-<id>`", "`STATE agent start plan-<id> --role planner --subject <id>`",
                    "`STATE kickoff planner <id> --prompt-to <runfiles>/plan-<id>.md`"):
        assert command in part, command
    assert "Never stop a running planner for a lead." in part
    assert "Pick the planner up by step 5 when it reports." in part
    assert "nothing dispatches it before its wave and its re-check" in part
    assert "At the wave boundary, step 3 re-checks it first." in part


def test_run_lead_report_records_built_under_integrate() -> None:
    """Under `integrate` nothing is built for early planning until the run writes `built`: "A lead's report" runs
    it after `pr-check` and the CI rule, and again after each later clean `pr-check` (the evaluator's risk 2)."""
    loop = (ROOT / "references" / "run-loop.md").read_text(encoding="utf-8")
    part = flat_text(section(loop, "## A lead's report (part of section 9)"))
    assert "Once the slice's PR passes `pr-check` and the CI rule, run `cd \"<home>\" && STATE built <id>`;" in part
    assert "run it again after each later clean `pr-check`" in part
    assert "A refusal is not a stop" in part


def test_planning_boundary_rechecks_and_waits_for_a_running_planner() -> None:
    """E7: planning step 3 at the boundary waits for an early planner still running (never a second one), re-checks
    before the candidates are spawned, starts an agent only when `stands` is false, ends it without `report`."""
    planning = (ROOT / "references" / "planning.md").read_text(encoding="utf-8")
    step3 = flat_text(planning[planning.index("3. **Spawn planners.**"):planning.index("4. **Sit-in slices.**")])
    start = step3.index("At a wave boundary, before the candidates are spawned, in this order:")
    boundary = step3[start:step3.index("The candidates are")]
    assert "All of this comes before step 6." in boundary
    wait = boundary.index("1. A slice whose early planner still runs")
    check = boundary.index("2. For each slice whose `early_plan` in `STATE screens` has a `verdict` of null")
    assert wait < check
    first, second = boundary[wait:check], boundary[check:]
    assert "an open `plan-<id>` record in the `agents` of `STATE status`, or `lead-id=plan-<id>` on a `triaged` row" in first
    assert "wait for its report and pick it up by step 5; never start a second planner for it" in first
    assert "leave its record open" in first
    assert "and whose plan is picked up, run `STATE recheck <id>`." in second
    assert "`stands: true` wrote `early plan <id>: stands`: nothing more." in second
    assert "`stands: false` wrote nothing" in second
    order = [second.index(p) for p in (
        "`stands: false`", "`STATE agent start plan-<id> --role planner --subject <id>`",
        "`STATE kickoff recheck <id> --prompt-to <runfiles>/recheck-<id>.md`",
        "`STATE agent end plan-<id> --outcome done|blocked --from <reply file>`", "`STATE plan-check <id>`",
        "`STATE recheck <id> --verdict rechecked`", "`STATE set slice <id> lead-id= --blocked-from \"<scratchpad>/blocked-<id>.txt\"`",
        "`STATE recheck <id> --verdict blocked`", "then make the bookkeeping commit, as step 5.5")]
    assert order == sorted(order), order
    assert ("and nothing else: never `STATE report --kind planner`, which would write `codex <id>: off` over the"
            " slice's real review result") in second
    assert "commit and push the changed spec and plan as step 5.3 does, then" in second
    assert "is not a stop: the wave has not landed; re-check after it lands." in second
    pickup = flat_text(planning[planning.index("5. **Pick up**"):planning.index("6. **Manifest.**")])
    assert ("After the commit, when `STATE screens` gives the slice an `early_plan` whose `verdict` is null,"
            " re-check it as step 3 does at the boundary") in pickup
    assert "is not a stop: step 3 re-checks it at the boundary" in pickup
    assert ("When its `verdict` is `blocked`, the plan was made again after the block:"
            " run `STATE recheck <id> --verdict rechecked`.") in pickup
    wave = flat_text(run_file("run-wave.md"))
    assert ("5. Follow `references/planning.md` from step 3 for the new wave: step 3 re-checks the early plans first"
            " and waits for an early planner still running.") in wave


def test_run_loop_file_holds_the_rare_branches() -> None:
    loop = run_file("run-loop.md")
    core = skill_text("run")
    headings = [line[3:] for line in loop.splitlines() if line.startswith("## ")]
    index = section(core, "## Index").splitlines()
    for words, phrase in RUN_LOOP_BRANCHES.items():
        assert words in headings, words
        assert not re.search(r"§\d|^\d", words), words
        assert flat_text(phrase) in flat_text(loop_part(words)), (words, phrase)
        assert flat_text(phrase) not in flat_text(core), f"{words}: still in the core"
        number = re.search(r"\(part of section (\d+)\)$", words).group(1)
        name = words[:words.index(" (part of")]
        lines = [line for line in core_section(number).splitlines() if f'"{name}"' in line]
        assert len(lines) == 1 and "run-loop.md" in lines[0], (words, lines)
        assert f"- {words.replace('(part of section ', '(part of §')}: references/run-loop.md" in index, words
    assert "run-loop.md" in RUN_REFERENCES and loop in run_text()


def test_ci_rule_empty_rollup_waits_once_and_agrees_with_never() -> None:
    """Right after `gh pr create` the checks may not have registered: an empty list gets one wait in the background
    and one more read before it means "no checks", and the Never list says the same thing as the CI rule."""
    rule = flat_text(loop_part("The CI rerun (part of section 9)"))
    never = flat_text(core_section("16"))
    assert "An empty `statusCheckRollup` means the repo runs no checks" not in rule, "an empty list is read twice"
    assert rule.index("Wait once: Bash `run_in_background`: `sleep 60`, never in the foreground") < rule.index(
        "--json statusCheckRollup` once more") < rule.index("Still empty: the repository runs no checks")
    assert "Not empty now: the branch above or below applies." in rule
    assert '`STATE log "no checks <id>: PR #<number> had none after one wait"`' in rule
    assert "Merge without green checks" not in never, "no checks after the wait is no red check"
    assert "Merge before the CI rule passes or with an unmerged dependency." in never
    assert "so the CI rule passes and counts the checks green" in rule
    assert ("A later empty read of a PR the Log already names in that line passes at once: no second wait, no second"
            " line.") in rule


def test_pr_check_approval_names_the_state_file_refusal() -> None:
    """`pr-check` refuses a slice branch that changes the roadmap's own state file: the list of what it approves
    says so."""
    report = flat_text(loop_part("A lead's report (part of section 9)"))
    assert ("and the slice worktree clean; its branch changes neither the roadmap's state file"
            " `docs/roadmap/<slug>.md` nor `docs/roadmap/<slug>.you.md`.") in report


def test_worktrees_remove_skip_reasons_in_the_script_order() -> None:
    """The skip reasons `worktrees remove` logs, in its order, and what the user does about a worktree outside the
    worktree folder (never touched)."""
    wave = flat_text(run_file("run-wave.md"))
    reasons = ("`repo missing`", "`outside the worktree folder <root>`", "`cut in progress`", "`protected: ...`",
               "`not merged`", "`dirty`", "`leftover kept: ...`", "`git refused: ...`", "`locked: <path>`")
    listed = wave[wave.index("as `kept worktree <path>: <reason>` ("):]
    listed = listed[:listed.index(")")]
    assert [listed.index(r) for r in reasons] == sorted(listed.index(r) for r in reasons), listed
    for text in (wave, flat_text(skill_text("done"))):
        assert "the user removes that folder by hand, or sets `worktree_root` back." in text


def test_blocked_from_goes_last_on_its_set_line() -> None:
    """On Python 3.9 to 3.11 argparse takes no `key=value` pair after an option: on every command line that holds
    `--blocked-from`, only its file follows it."""
    files = sorted((ROOT / "references").glob("*.md")) + sorted((ROOT / "skills").glob("*/SKILL.md"))
    seen = 0
    for path in files:
        for span in re.findall(r"`([^`]*--blocked-from[^`]*)`", flat_text(path.read_text(encoding="utf-8"))):
            seen += 1
            assert re.search(r'--blocked-from "[^"\s]+"$', span), f"{path.name}: {span}"
    assert seen >= 9, seen


def test_agent_and_repository_words_reach_set_and_log_by_file() -> None:
    """Rule 9: an agent's concerns, CI job names, failing test ids, a skipped note's reason and a branch name go to
    `set slice --blocked-from` and `log --from` through a file, never inside a double-quoted argument."""
    rules = flat_text(reference("rules.md"))
    assert ("`STATE set slice <id> --blocked-from \"<file>\"`, `STATE log --from \"<file>\"`.") in rules
    assert "Text from the repository (commit subjects, PR titles and bodies, file content) or from an agent's report" in rules
    texts = {name: flat_text(reference(name)) for name in
             ("run-loop.md", "run-wave.md", "run-dispatch.md", "planning.md", "tail.md")}
    texts["done"] = flat_text(skill_text("done"))
    texts["run"] = flat_text(skill_text("run"))
    quoted = ('blocked="<concerns>"', 'blocked="<concerns or problems>"', 'blocked="CI red after rerun: <job names>"',
              'blocked="integration: <failing ids>"', 'blocked="worktree mismatch: <path> holds <branch>"',
              'blocked="<reason>"', 'log "raw note skipped: <note> (<reason>)"', 'log "tail blocked: <new ids>"')
    for name, text in texts.items():
        for old in quoted:
            assert old not in text, (name, old)
    for name in ("run-loop.md", "run-wave.md", "run-dispatch.md"):
        assert 'set slice <id> --blocked-from "<scratchpad>/blocked-<id>.txt"' in texts[name], name
    assert 'set slice <id> lead-id= --blocked-from "<scratchpad>/blocked-<id>.txt"' in texts["planning.md"]
    for name in ("run-wave.md", "done"):
        assert 'log --from "<scratchpad>/skipped.txt"' in texts[name], name
        assert "to hold `raw note skipped: <note> (<reason>)`" in texts[name], name
    assert 'STATE log --from "<scratchpad>/tail-blocked.txt"' in texts["tail.md"]
    assert '`set slice <id> --blocked-from "<file>"` for a slice' in texts["run"]


def test_copied_env_is_ignored_before_a_lead_can_commit_it() -> None:
    """The worktree's `.env` copy holds secrets and a lead must leave a clean tree: when git does not ignore it
    there, `/.env` (anchored: a nested `.env` stays visible) joins the repository's `info/exclude` once, in one line Git Bash and a POSIX shell both run."""
    setup = flat_text(run_file("run-dispatch.md"))
    setup = setup[setup.index("3. **Setup**"):setup.index("## 7. Leads")]
    assert setup.index("copy `<setup-env-source>` to `<worktree>/.env`") < setup.index("git check-ignore --no-index -q .env")
    assert ("`cd \"<worktree>\" && { git check-ignore --no-index -q .env || { f=\"$(git rev-parse --git-path info/exclude)\";"
            " mkdir -p \"$(dirname \"$f\")\" && printf '\\n/.env\\n' >> \"$f\"; }; }`") in setup
    assert "add the line `/.env` (anchored: only the root copy)" in setup
    assert "the `.env` copy and its `info/exclude` line" in flat_text(run_file("run-wave.md"))


def test_agent_text_stays_off_the_shell_line_where_a_report_file_holds_it() -> None:
    """`rules.md`: text an agent wrote is never put inside a double-quoted shell argument. Where `agent end --from`
    already stores it from the report file (the integrator's concerns, the librarian's collisions), no `set` or `log`
    line repeats it."""
    wave = flat_text(run_file("run-wave.md"))
    done = flat_text(skill_text("done"))
    for name, text in (("run-wave.md", wave), ("done", done)):
        assert 'log "compile note: <text>"' not in text, name
        # the `agent end` line is cut at 300 characters: each collision gets its own line, by file
        assert 'log --from "<scratchpad>/compile-note.txt"` per collision it lists' in text, name
        assert "`compile note: <text>`" in text, name
    assert 'blocked="integration: <concerns>"' not in wave
    assert "write `integration: ` and its `concerns` with the Write tool to `<scratchpad>/blocked-<id>.txt`" in wave
    assert "`STATE agent end integrator-w<N> --outcome blocked --from <reply>`" in wave


def test_run_core_opening_rules_for_brief_and_reference_files() -> None:
    core = skill_text("run")
    opening = flat_text(core[:core.index("## Index")])
    assert "Every subcommand prints JSON except `brief`, which prints plain text" in opening
    assert "Read a reference file when its event comes, and not again while its text is still in view." in opening
    assert ("When in doubt (after a compaction, a cleared context, or about where the run stands), run"
            " `roadmap_state.py brief` and read what it names.") in opening
    # a typed run starts at §1, which no `next:` line of `brief` names: said once, right before the rule for doubt
    assert ("A typed `/roadmap:run`, or one `/roadmap:next` or `/roadmap:tune` carries in, starts at §1 in `references/run-start.md`. When in doubt") in opening


def test_run_stop_list_names_the_thrashing_stop() -> None:
    stops = flat_text(core_section("15"))
    assert "The thrashing stop: Claude Code ends the session with its own message \"Autocompact is thrashing\"." in stops
    assert "Nothing in the run is lost: the state file holds it." in stops
    assert "Its owner is the user: raise the compaction window" in stops
    assert ("`autoCompactWindow`, which this run's preflight wrote for the session's model into"
            " `<home>/.claude/settings.local.json`") in stops
    assert "or the option `compact_window` before that" in stops
    assert "or start the session with fewer tools and skills loaded; then type `/roadmap:run` again." in stops
    # the stop list and the never list stand in the core whole
    assert len([line for line in core_section("15").splitlines() if line.startswith("- a")]) == 12, "the stop list"
    never = core_section("16")
    assert len([line for line in never.splitlines() if line.startswith("- ")]) == 12, never


def test_next_and_tune_open_the_core_and_name_run_start() -> None:
    for name in ("next", "tune"):
        text = flat_text(skill_text(name))
        assert "the run skill's core, an index and the loop's standing rules" in text, name
        assert "its §1 is in `references/run-start.md` (the core's index names the file of every section)" in text, name
        assert "a reference file's state commands are run as `STATE <subcommand>`" in text, name
    assert "## 1. Where are we" in run_file("run-start.md").splitlines()
    assert "- §1 Where are we: references/run-start.md" in section(skill_text("run"), "## Index").splitlines()


def test_run_preflight_describes_the_compact_window_row() -> None:
    """W6: run-start.md §2 tells the orchestrator to pass its own model id to every preflight call, and the
    `compact window` row's text says what the window changes, for whom, from when, and what is left alone."""
    preflight = section(run_file("run-start.md"), "## 2. Preflight, from the repo at this moment")
    flat = flat_text(preflight)
    calls = re.findall(r"STATE preflight[^`\n]*", preflight)
    assert [c for c in calls if "--model" in c] == [
        "STATE preflight --model '<model id>'", "STATE preflight --fix auto --model '<model id>'",
        "STATE preflight --fix ask --model '<model id>'"], calls
    # the only calls without it: the `STATE preflight` the model-id sentence names, and the two after a no to the window
    assert [c for c in calls if "--model" not in c] == ["STATE preflight", "STATE preflight", "STATE preflight --fix ask"], calls
    assert ("`<model id>` is your own model's id, as your system prompt names it, in single quotes; every"
            " `STATE preflight` call of this section passes it, the `--fix` ones too, until the user declines the"
            " window (step 4).") in flat
    row = flat[flat.index("- `compact window`"):]
    row = row[:row.index("Every failing row carries a `fix`")]
    for phrase in (
        "`modelSettings.<model id>.autoCompactWindow`", "the plugin option `compact_window`'s value",
        "(250000 by default)", "into the home's `.claude/settings.local.json`, every other key kept",
        "adds that file to the repository's `info/exclude`, so git sees nothing",
        "every session started in that folder on that model compacts near the value less 33k (217k at the default)",
        "a session started in a lead's worktree is not touched",
        "a model whose own window is not larger than the value is not affected (at the default, a model with a"
        " 200k window)",
        "the value holds from the next start of a session there (a running session keeps its window: observed)",
        "An agent the session starts on another model keeps its own window; one on the session's model shares the"
        " window (the planners by default; the leads when both tiers are alike or pass no model).",
        "A value the user already set, in either settings file or by the environment variable"
        " `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, is left alone and reported",
        "The plugin option `compact_window` changes the value or switches the offer off (`off`",
        "makes it a `user` row: its note is the fix.",
        "`STATE settings set 'compact_window=<a whole number of at least 100000, or off>'`, and"
        " `/roadmap:install` shows it.",
    ):
        assert phrase in row, phrase
    # declining the window is not a stop: the rest of the run's preflight goes without --model
    assert "The `compact window` row is proposed on its own line, after the others, so it can be declined alone." in flat
    step4 = flat[flat.index("4. **Stop or go on.**"):]
    for phrase in (
        "One exception to the stop below: a reply that says no to the window, alone or beside a yes to the rest"
        " (`yes, but not the window`), is not a stop for that row.",
        "Every remaining preflight call of this run, the rerun of §2 included, goes without `--model`"
        " (`STATE preflight`, and after that yes `STATE preflight --fix ask`), so the row is absent",
        "the window is offered again at the next run's preflight, and the option set to `off` ends the offer.",
    ):
        assert phrase in step4, phrase
    assert step4.index("is not a stop for that row") < step4.index("Any other reply runs nothing, and the run stops here.")
    # the file's style: the alias, never the script's path
    assert "${CLAUDE_PLUGIN" not in preflight and "roadmap_state.py" not in preflight
    # the order the fix steps test pins still holds
    assert preflight.index("preflight --fix auto") < preflight.index("Reply yes to run it.") < preflight.index(
        "preflight --fix ask")


def test_agent_definitions_follow_the_window_check() -> None:
    """W7: check 10(a) showed that an agent definition's `autoCompactWindow` cannot raise the window it
    inherits, and the owner chose a window per model: no agent definition carries the key, and the
    README's guide says which agents share the orchestrator's window and which do not."""
    agents = sorted((ROOT / "agents").glob("*.md"))
    assert agents, "the plugin's agent definitions"
    for path in agents:
        assert "autoCompactWindow" not in path.read_text(encoding="utf-8"), path.name
    readme = " ".join((REPO / "README.md").read_text(encoding="utf-8").split())
    for phrase in (
        "The window is per model.",
        "An agent the orchestrator starts on another model keeps its own window;",
        "one on the session's model shares the orchestrator's window: the planners by default,"
        " and the leads when both tiers are the same or the builder tier is `inherit`.",
        "A lead started in its own worktree session is not touched.",
    ):
        assert phrase in readme, f"the README does not say who shares the window: {phrase}"


def test_tail_ends_a_spoken_go_and_leaves_the_board_up() -> None:
    """The tail path (§14, references/tail.md) never reaches the core's quiescence part, where the spoken go's end
    stands: §14 step 3 says it. The board stays up until `/roadmap:done` freezes it: neither the run's tail nor
    done's orphaned tail stops it."""
    tail = flat_text(section(run_file("run-wave.md"), "## 14. Tail"))
    step3 = tail[tail.index("3. When `standing_go.spoken` is true"):tail.index("4. Print the release stop")]
    assert ("3. When `standing_go.spoken` is true, run `STATE go spoken --end` and the bookkeeping commit."
            " The board stays up: `/roadmap:done` freezes it at the close.") == step3.strip()
    assert "at §14 step 3, and before §1 or §2 ends the turn" in flat_text(
        loop_part("Quiescence and replies (part of section 15)"))
    assert "board stop" not in tail and "outlives" not in tail
    assert "board stop" not in flat_text(section(skill_text("done"), "## 2. The orphaned tail"))
    assert "board stop" not in run_text(), "no run file stops the board"


def test_done_freezes_the_board_after_the_status_and_before_anything_is_removed() -> None:
    """§4 keeps its step numbers: step 1 says the board stays up, step 3 freezes it once the status is `released`
    and its Log lines are written, before `kickoff next` keeps message 3 (whose dashboard line needs the frozen
    board) and before step 4 deletes the instruction file, step 5 commits and step 8 removes home. A board that
    does not freeze is stopped, so none is left that never stops by itself."""
    close = flat_text(section(skill_text("done"), "## 4. Close"))
    assert "1. **Board.** It stays up through the close; step 3 freezes it." in close
    freeze = ("Then the board, with its own check, so a resume runs it too: `board_url` (in the `locate` payload and"
              " the status payload) is set: `roadmap_state.py board freeze`.")
    stop = ("It prints `\"frozen\": false`: run `roadmap_state.py board stop`, which stops a board that still answers"
            " and clears both board header keys. Neither stops the close. `board_url` empty: skip.")
    assert freeze in close and stop in close
    order = [close.index(part) for part in (
        "3. **Status.**", '`roadmap_state.py log "task <id> moved to TODOS.md"`', "Already `released`: skip.",
        freeze, stop, "kickoff next` once and keep its `text`", "4. **Instruction file,**",
        "`roadmap_state.py you delete`", "5. **Closing commit,**", "8. **Home.**")]
    assert order == sorted(order), order
    assert close.count("board freeze") == 1 and close.count("board stop") == 1
    assert "board-pid" not in skill_text("done")


def test_run_reference_pointers_name_the_part_that_left_the_core() -> None:
    """A pointer into §9 whose text left the core names the part of run-loop.md, unless a line of the core's §9
    names it already."""
    integrate = flat_text(section(run_file("run-wave.md"), "## 10. Integrate policy, in its own worktree"))
    assert 'Its checks follow the CI rule (§9, "The CI rerun" in `run-loop.md`)' in integrate
    assert "the CI rule (§9) with" not in integrate
    assert "CI rule" in flat_text(loop_part("The CI rerun (part of section 9)"))


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_codex_wording_limit_grace_and_one_pass() -> None:
    plan = _flat(section((ROOT / "skills" / "plan" / "SKILL.md").read_text(encoding="utf-8"), "## 5. Codex"))
    line = _flat(rs.PLANNER_CODEX_ON.replace("$state", "STATE").replace("$id", "ui"))
    for name, text in (("plan section 5", plan), ("planner codex line", line)):
        for part in ("15 minutes", "5 minutes past the limit", "`codex: failed: no result`",
                     "never asked for a second time"):
            assert part in text, (name, part)
        assert "stop the background task" in text, name
        assert "20 minutes" not in text, name
    assert "folded in once" in plan
    assert "Fold in the subset it recommends once" in line
    assert "`repeat` is `true`" in plan


def test_codex_again_named_only_in_the_plan_skill() -> None:
    plugins = ROOT.parent
    plan_skill = (ROOT / "skills" / "plan" / "SKILL.md").resolve()
    assert "--again" in section((ROOT / "skills" / "plan" / "SKILL.md").read_text(encoding="utf-8"), "## 5. Codex")
    others = [*plugins.glob("*/skills/**/*.md"), *plugins.glob("*/references/**/*.md"), *plugins.glob("*/agents/*.md")]
    assert others, "no skill or reference files found"
    assert any(p.parent.name == "agents" for p in others), "no agent files found"
    for path in others:
        if path.resolve() != plan_skill:
            assert "--again" not in path.read_text(encoding="utf-8"), path
    # every string the state script renders into a kickoff
    for name, value in vars(rs).items():
        if isinstance(value, str):
            assert "--again" not in value, name
        elif isinstance(value, Template):
            assert "--again" not in value.template, name


TAKEOVER_QUESTION = (
    "Take over roadmap <slug> from <owner label>? Work on that machine that was not pushed is lost to the roadmap;"
    " pushed branches and open pull requests are kept. Go?"
)


def test_takeover_skill_text() -> None:
    text = skill_text("takeover")
    assert frontmatter(text)["disable-model-invocation"] == "true"
    assert frontmatter(text)["name"] == "takeover"
    lines = [line.strip() for line in text.splitlines()]
    assert lines.count(TAKEOVER_QUESTION) == 1, "the question, in the plan's words, asked once"
    asked = section(text, "## 2. Ask once")
    assert "never answered under the standing go" in " ".join(asked.split())
    assert "Recommended:" not in asked, "no recommendation the standing go could take"
    assert "Answer the question of §2 under the standing go" in never_section(text), "and the Never list says so"
    order = [
        f"{FULL_STATE} teammates --fetch",
        TAKEOVER_QUESTION,
        'git worktree add "<home_path>" <trunk>',
        'cd "<home>" && git pull --ff-only',
        f"{FULL_STATE} takeover <slug> [--created-home]",
        'cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>"',
        f'cd "<home>" && {FULL_STATE} trunk push',
        "Roadmap <slug> is yours now. Type /roadmap:next.",
    ]
    places = [text.index(step) for step in order]
    assert places == sorted(places), "teammates --fetch, the question, the home, takeover, trunk push"
    assert "git push" not in text, "the trunk is pushed with the state script's `trunk push` only"
    assert "--slug <slug>" not in text
    assert "roadmap <slug> was taken over by" in section(text, "## 4. Take it over and push")
    assert "| `/roadmap:takeover` |" in (REPO / "README.md").read_text(encoding="utf-8")
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert "./skills/takeover" in manifest["skills"]


# ---------------------------------------------------------------- team roadmaps, piece 1: the texts (task 7)

TRUNK_PUSH_BY_HAND = "git push origin <trunk>:<trunk>"
# every file that pushed the trunk by hand before `trunk push`
TRUNK_PUSH_FILES = (
    "skills/done/SKILL.md", "skills/models/SKILL.md", "skills/run/SKILL.md", "skills/setup/SKILL.md",
    "skills/status/SKILL.md", "skills/tune/SKILL.md", "references/git-rules.md", "references/planning.md",
    "references/run-wave.md", "references/tail.md",
)
TAKEN_OVER_START = "roadmap <slug> was taken over"
SKILL_TRUNK_PUSH = re.compile(r'(?:' + re.escape(FULL_STATE) + r'|roadmap_state\.py) trunk push')


def test_no_text_pushes_the_trunk_by_hand() -> None:
    """The trunk is pushed with the state script's `trunk push` only: no skill or reference text writes
    `git push origin <trunk>:<trunk>` (in any quoting), and each file that did now runs `trunk push`, in the
    form that file writes its state commands: `STATE trunk push` in a reference file and in the run core, the
    full command or `roadmap_state.py trunk push` in another skill."""
    by_hand = re.compile(r"git push\s+origin\s+\S*<trunk>")
    for path in skill_files() + reference_files():
        text = path.read_text(encoding="utf-8")
        where = path.relative_to(ROOT).as_posix()
        assert TRUNK_PUSH_BY_HAND not in text and not by_hand.search(text), f"{where} pushes the trunk by hand"
    for name in TRUNK_PUSH_FILES:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "trunk push" in text, f"{name} lost its push"
        for number, line in enumerate(text.splitlines(), 1):
            for match in re.finditer(r"\S+ trunk push", line):
                written = line[:match.end()]
                if name.startswith("references/") or name == RUN_CORE:  # the run core writes `STATE <subcommand>`
                    assert written.endswith("STATE trunk push"), f"{name}:{number}: {line.strip()}"
                elif not written.endswith("`trunk push"):  # a prose mention, not a command
                    assert SKILL_TRUNK_PUSH.search(written), f"{name}:{number}: {line.strip()}"
    # the bookkeeping commits keep `git add docs/roadmap` before the push
    assert 'git add docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push' in reference("tail.md")
    assert 'git add docs/roadmap && git commit -m "Update roadmap <slug>" && STATE trunk push' in skill_text("run")
    assert (f'cd "<home>" && git add docs/roadmap && git commit -m "Update roadmap <slug>" && {FULL_STATE} trunk push'
            in skill_text("status"))
    # where a text says what a failed push means, the taken-over message is a stop that starts nothing more
    for flat in (flat_text(reference("git-rules.md")), flat_text(section(skill_text("done"), "## 4. Close"))):
        assert f"An error that starts `{TAKEN_OVER_START}` is a stop: say the message, start nothing more." in flat
    assert rs.TAKEN_OVER.startswith(TAKEN_OVER_START.replace("<slug>", "{slug}"))
    # the trunk push asks for no new wiki compile: no text names `recompile`
    for path in skill_files() + reference_files():
        assert "recompile" not in path.read_text(encoding="utf-8"), path.name
    # the tail's rules retire removes this roadmap's line only, by the slug of its state file
    tail = flat_text(reference("tail.md"))
    assert ("Run `STATE rules retire`. It passes this roadmap's slug, the one of its state file, and removes only"
            " this roadmap's line") in tail
    assert "a teammate's roadmap line stays" in tail


INTAKE_OPEN_HERE = "Open here: <slug> (<owner label>, <status words>)[; ...]. Yours runs beside them."
INTAKE_UNREADABLE = "Roadmap <slug> cannot be read by this version: update the plugin."
INTAKE_ONE_TRUNK = (
    "Roadmap <slug> (<owner label>) is open on <other_trunk>, and this clone builds on <trunk>. One repository has"
    " one trunk: run git config roadmap.trunk <other_trunk>, then /roadmap:intake again."
)
INTAKE_TEAMMATES_TRUNK = "Trunk is <trunk>, where roadmap <slug> (<owner label>) is open; home is <home_path>."


def test_intake_reads_teammates_and_takes_their_trunk() -> None:
    intake = skill_text("intake")
    lines = [line.strip() for line in intake.splitlines()]
    flat = flat_text(intake)
    # §1: after locate, before the triage, the teammates' roadmaps are read from a fresh fetch
    where = section(intake, "## 1. Where are we")
    teammates = f"{FULL_STATE} teammates --fetch"
    assert intake.count(teammates) == 1 and teammates in where
    assert where.index(f"{FULL_STATE} locate") < where.index(teammates)
    assert intake.index(teammates) < intake.index("1. **Triage draft (subagent).**")
    # the three lines, in the plan's words; the two stops come before the line that goes on
    for line in (INTAKE_OPEN_HERE, INTAKE_UNREADABLE, INTAKE_ONE_TRUNK):
        assert lines.count(f"`{line}`") == 1, line
    stops = flat_text(where)
    one_trunk = ("`other_trunk` set: stop with this line, its `<slug>` and `<owner label>` from the first entry of"
                 f" `other_roadmaps` (the open roadmaps on that branch): `{INTAKE_ONE_TRUNK}`")
    assert (stops.index(f"stop with `{INTAKE_UNREADABLE}`") < stops.index(one_trunk)
            < stops.index(f"say this line and go on: `{INTAKE_OPEN_HERE}`"))
    assert "`unreadable` true on an open one" in stops
    assert "only the roadmaps of `roadmaps` with `open` true count" in stops
    # the refusals of a roadmap of this installation stay, and fire only for one
    for refusal in ("Roadmap <slug> is <status words>; finish it: /roadmap:next",
                    "Roadmaps <names> are open in this repo; finish them first."):
        assert refusal in where, refusal
    assert "`locate` finds only this installation's roadmaps: the refusals above never fire for a teammate's." in stops
    assert "Start another anyway?" in where
    # §4: a teammate's trunk is taken without a question, before case 1
    home = flat_text(section(intake, "## 4. Home"))
    case = home.index("First, a teammate's trunk: `trunk_configured` is false and §1's `teammates` gave a `trunk`.")
    first = home.index("1. `trunk_configured` is true: no question.")
    assert case < first
    taken = home[case:first]
    assert "No question: run `git config roadmap.trunk <teammates.trunk>`, run the probe again" in taken
    assert f"`{INTAKE_TEAMMATES_TRUNK}`" in taken and f"`{INTAKE_TEAMMATES_TRUNK}`" in lines
    # §5: the triage gets the ids in use; an init refused for one is run again with another id, once, unasked
    project = flat_text(section(intake, "## 5. Project-wide pass"))
    triage = project[project.index("1. **Triage draft (subagent).**"):project.index("Its instruction:")]
    assert "the line `Slice ids already in use: <ids>`" in triage and "non-empty `ids`" in triage
    write = project[project.index("4. **Write.**"):project.index("5. **Header values.**")]
    assert "An error that starts `slice id <id> is used by roadmap`" in write
    assert "Without asking, give the slice another id in `triage.json`" in write
    assert "then run `init` again, once. A second refusal: show it and stop." in write
    # the words the text names are the script's
    source = Path(rs.__file__).read_text(encoding="utf-8")
    assert "f\"slice id {row['id']} is used by roadmap {item['slug']}\"" in source
    assert "--fetch" in source and "unreadable" in source and 'payload["other_roadmaps"] = ' in source
    assert "teammates --fetch" in flat


def test_run_stops_when_the_roadmap_was_taken_over_and_stays_under_its_limit() -> None:
    core = (ROOT / RUN_CORE).read_text(encoding="utf-8")
    stops = flat_text(core_section("15"))
    assert f"An error that starts `{TAKEN_OVER_START}` stops the whole run: say it, start nothing more." in stops
    assert "is the one stop of this session's whole run" in stops, "the second-watcher stop stays as it was"
    assert rs.TAKEN_OVER.startswith(TAKEN_OVER_START.replace("<slug>", "{slug}"))
    size = loaded_size(core)
    assert size < RUN_CORE_LIMIT, f"the core is {size} characters as loaded, not under {RUN_CORE_LIMIT}"


TEAMS_VERSION_RULE = ("Several people on one repository: each needs this version of the plugin or a newer one."
                      " An older one refuses to start beside another roadmap.")


def test_readme_names_the_version_rule_for_teams() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    needs = section(readme, "## What you need")
    assert needs, "the README lists its requirements under ## What you need"
    assert f"- {TEAMS_VERSION_RULE}" in needs.splitlines(), "one item of the requirements list, word for word"
    assert readme.count(TEAMS_VERSION_RULE) == 1


def test_takeover_skill_redoes_a_takeover_that_lost_to_the_old_machine() -> None:
    """A takeover commit that loses to the old machine's row change cannot be pushed again: §4 undoes that one
    commit and takes over again on top of origin, once; a second loss undoes and stops. Nothing forces."""
    text = skill_text("takeover")
    step = flat_text(section(text, "## 4. Take it over and push"))
    conflict = "The error `cannot replay onto origin/<trunk>: conflict in docs/roadmap/<slug>.md`"
    assert conflict in step and "the old machine wrote the roadmap after your pull" in step
    order = [
        conflict,
        '`cd "<home>" && git log -1 --format=%s` prints `Update roadmap <slug>`',
        '`cd "<home>" && git rev-list --count origin/<trunk>..HEAD` prints `1`',
        '`cd "<home>" && git reset --keep HEAD~1`',
        '`cd "<home>" && git pull --ff-only`',
        "Run this section again from `takeover <slug>`, with `--created-home` when you passed it the first time",
        "That error a second time: undo the commit with steps 1 and 2, so nothing unpushed stays",
        "`The old machine is still writing roadmap <slug>. Stop its run there, then type /roadmap:takeover <slug>"
        " again.` and stop.",
        "Any other error: show it and stop.",
    ]
    places = [step.index(phrase) for phrase in order]
    assert places == sorted(places), "the check, the undo, the pull, the takeover again; then the second loss"
    assert "take it over again on top of origin, once" in step
    lines = [line.strip() for line in text.splitlines()]
    assert ("`The old machine is still writing roadmap <slug>. Stop its run there, then type /roadmap:takeover <slug>"
            " again.`") in lines
    again = flat_text(section(text, "## Re-entry"))
    assert "When that push stops with `conflict in docs/roadmap/<slug>.md`, follow §4's undo" in again
    assert "reset --hard" not in text and "--force" not in text and "push -f" not in text
    assert "Push the trunk any other way than with `trunk push`; force a push; rebase a slice branch." in never_section(text)


def test_setup_brings_the_trunk_up_to_origin_before_rules_install() -> None:
    """A teammate's setup commit may have reached origin since this home's last pull: setup step 2, and the run's
    tune round, bring the trunk up to origin (fetch, then a fast-forward; a refusal for commits origin lacks is a
    `trunk push`) before `rules install` writes the CLAUDE.md section."""
    setup = section(skill_text("setup"), "## 3. Fix, ask once, write")
    fetch = 'cd "<home>" && git fetch origin && git merge --ff-only origin/<trunk>'
    push = f'cd "<home>" && {FULL_STATE} trunk push'
    install = "`roadmap_state.py rules install`"
    assert setup.index("2. First bring home's trunk up to origin") < setup.index(fetch) < setup.index(push) \
        < setup.index(install) < setup.index("3. Env template")
    assert "When the merge refuses because the trunk `<trunk>` holds commits origin lacks" in flat_text(setup)
    tuning = flat_text(run_file("run-start.md"))
    tuning = tuning[tuning.index("- `tuning`: a tune round from `/roadmap:tune`."):]
    assert tuning.index(fetch) < tuning.index('cd "<home>" && STATE trunk push') < tuning.index("Then `STATE rules install`")


def test_takeover_skill_stops_off_the_trunk_and_when_nothing_was_pushed() -> None:
    """A takeover from a checkout off the trunk would commit on that branch and push nothing: §3 stops before it, the
    script refuses it, and §4 reads `pushed: false` after the takeover commit as a stop. The takeover also switches
    a standing go off."""
    text = skill_text("takeover")
    home = flat_text(section(text, "## 3. Home"))
    assert "`git branch --show-current` prints another branch there" in home
    lines = [line.strip() for line in text.splitlines()]
    assert "`This checkout is on <branch>. Switch it to <trunk>, then type /roadmap:takeover <slug> again.`" in lines
    step = flat_text(section(text, "## 4. Take it over and push"))
    assert "a checkout that is not on the trunk `<trunk>`" in step
    assert "A payload with `pushed: false` right after the takeover commit is not a success" in step
    assert "Both ways it switches a standing go off: it was given for the old machine's run." in step
    source = Path(rs.__file__).read_text(encoding="utf-8")
    assert 'f"takeover runs on the trunk {trunk}: this checkout is on {branch or \'a detached HEAD\'}"' in source


def test_intake_brings_the_trunk_up_to_origin_beside_teammates() -> None:
    """Beside a teammate's open roadmap, intake brings home's trunk up to origin once home is known or made in §4 and
    before anything of the new roadmap is written (`init` in §5, `todo add` in §7); alone it skips that."""
    intake = skill_text("intake")
    merge = 'cd "<home>" && git merge --ff-only origin/<trunk>'
    assert intake.count(merge) == 1
    home = section(intake, "## 4. Home")
    assert merge in home
    assert home.index('git worktree add "<home_path>" <trunk>') < home.index(merge)
    assert home.index("From here on, every shell command of this session starts with") < home.index(merge)
    assert intake.index(merge) < intake.index(" init <slug> --home <home>") < intake.index(" todo add --from")
    flat = flat_text(home)
    paragraph = flat[flat.index("**Beside teammates' roadmaps.**"):flat.index("**Models for this roadmap.**")]
    assert paragraph.startswith("**Beside teammates' roadmaps.** When §1's `teammates` gave at least one open roadmap,")
    assert "With no open teammate's roadmap, skip this paragraph." in paragraph
    assert ("`Bring the trunk <trunk> in home (<home>) up to origin first, then type /roadmap:intake again.` and stop;"
            " nothing of the new roadmap is written yet.") in paragraph
    for text in (flat_text(skill_text("setup")), flat_text(run_file("run-start.md"))):
        assert "because a local change is in the way" in text and "show git's line and go on" in text
