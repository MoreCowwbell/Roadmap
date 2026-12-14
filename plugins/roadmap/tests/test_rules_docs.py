"""The rules roadmap carries itself: rules.md, wording.md and the per-repo CLAUDE.md section."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / "references"
REPO = ROOT.parents[1]


def flat(text: str) -> str:
    return " ".join(text.split())


def rules() -> str:
    return (REFERENCES / "rules.md").read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    lines = text.splitlines()
    start = lines.index(heading)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start:end])


def test_rules_has_the_three_sections() -> None:
    headings = [line for line in rules().splitlines() if line.startswith("## ")]
    assert headings == ["## The standing go", "## Build autonomy", "## Superpowers inside a roadmap"]


def test_stop_list_has_its_three_clauses() -> None:
    autonomy = flat(section(rules(), "## Build autonomy"))
    for clause in (
        "(a) the spec, plan or contract looks wrong in a way that changes behaviour or scope",
        "(b) the same bug survives three distinct fix attempts, or a load-bearing defect has no clean fix",
        "(c) an action is destructive or irreversible beyond the working branch, other than merging this run's"
        " own PRs: data deletion, force-push, external services, credentials, money",
    ):
        assert clause in autonomy, clause
    for step in ("one code-review subagent", "full test suite", "push", "open the PR", "green checkpoint",
                 "`feature/` or `fix/` branch", "log them and continue"):
        assert step in autonomy, step


def test_always_asked_holds_release_and_failing_check() -> None:
    go = section(rules(), "## The standing go")
    always = go[go.index("Always asked"):]
    assert "release to main" in always and "failing check" in always
    assert "asked every time" in flat(always)


def test_standing_go_carries_the_run_approval() -> None:
    go = flat(section(rules(), "## The standing go"))
    assert "into the trunks the manifest's approval line names" in go
    assert "`Recommended:`" in go and "No progress check-ins" in go
    assert "Never type `/roadmap:run` for the user" in go
    assert "Never remove a worktree a roadmap run did not create." in go
    assert "finish everything that does not depend on it, then ask one batched question" in go


def test_a_go_in_plain_words_is_written_at_once_and_ended_with_its_command() -> None:
    go = flat(section(rules(), "## The standing go"))
    # what it covers stays as it is
    assert ("It holds until that command ends, and carries into a command this one starts in the same session"
            " (intake's `go` into setup, tune's `go` into run).") in go
    for sentence in (
        "Write it at once with `STATE go spoken` (in intake, once `init` has made the state file), so a compaction"
        " keeps it: `standing_go.spoken` in the status payload says it holds for this session.",
        "End it with `STATE go spoken --end` where that command ends or, when it carried, where the last command it"
        " carried into ends.",
        "It is not the go of `/roadmap:go`: it writes no `go: on` line and does not last for the section.",
        "A `/roadmap:run` the user types anew, with no go carried into it in that turn, ends one it finds before"
        " anything else: a cleared context keeps the process that wrote it.",
    ):
        assert sentence in go, sentence


def test_contract_runs_inside_a_roadmap_only_by_the_manifest() -> None:
    autonomy = flat(section(rules(), "## Build autonomy"))
    assert "No `/contract` unless the user typed it or the manifest set `contract: yes`" in autonomy
    assert "slice-lead level only" in autonomy and "`contract:evaluator`" in autonomy


def test_superpowers_overrides() -> None:
    sp = flat(section(rules(), "## Superpowers inside a roadmap"))
    for phrase in ("`superpowers:brainstorming`", "`superpowers:writing-plans`", "one question at a time",
                   "`Recommended:`", "no execution menu", "\"which approach?\"", "deliverable"):
        assert phrase in sp, phrase


def test_wording_rules() -> None:
    wording = flat((REFERENCES / "wording.md").read_text(encoding="utf-8"))
    for phrase in ("Recommended:", "one question per message", "the one command to type next",
                   "`Public API (api)`", "`home (<home path>)`", "`the trunk <trunk>`", "Never write either word alone"):
        assert phrase in wording, phrase


def test_claude_md_section_is_neutral() -> None:
    text = (REFERENCES / "claude-md-section.md").read_text(encoding="utf-8")
    assert "`git config roadmap.trunk`" in text
    assert "Worktrees live under $worktrees" in text, "the worktree location comes from the settings"
    assert "`/roadwiki:compile`" in text
    owner = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["owner"]["name"]
    assert owner not in text, "no author name in a section written into the user's repository"
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text), "no email address"


def test_the_team_rule_line_follows_the_wording_rules() -> None:
    """The line the section ends with while two or more roadmaps are open is shipped text: plain words,
    short sentences, no question, one bullet line, and the one command it names is a real skill."""
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import roadmap_state as rs

    line = rs.TEAM_RULE_LINE
    assert line.startswith("- ") and "\n" not in line and "(permanent)" not in line
    assert "?" not in line, "a rule asks nothing (wording rule 4)"
    sentences = [s for s in re.split(r"(?<=[.;])\s+", line[2:]) if s]
    assert all(len(s.split()) <= 15 for s in sentences), sentences
    commands = re.findall(r"`(/[a-z]+:[a-z-]+)`", line)
    assert commands == ["/roadmap:next"]
    assert all((ROOT / "skills" / command.split(":")[1]).is_dir() for command in commands)
    assert line.isascii() and "—" not in line
    assert rs.ROADMAP_LINE_RE.match("- " + "Roadmap alpha: state in docs/roadmap/alpha.md; home is /h.")
    assert not rs.ROADMAP_LINE_RE.match(line), "the team line is never read as a roadmap's line"
    template = (REFERENCES / "claude-md-section.md").read_text(encoding="utf-8")
    assert line not in template, "the template stays one roadmap's section"
