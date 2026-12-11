"""Tests for the /roadmap state script."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "roadmap_state.py"
sys.path.insert(0, str(SCRIPT.parent))

import roadmap_state as rs  # noqa: E402

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")

TRIAGE: dict[str, Any] = {
    "concurrency": 2,
    "slices": [
        {"id": "api", "title": "Public API", "lane": "repo", "depends_on": [], "plan_after": "", "size": "M", "lead": "agent"},
        {"id": "ui", "title": "Dashboard UI", "lane": "repo", "depends_on": ["api"], "plan_after": "", "size": "L", "lead": "agent"},
        {"id": "docs", "title": "Docs site", "lane": "parked", "depends_on": [], "plan_after": "", "size": "S", "lead": "agent"},
    ],
    "gates": [
        {"id": "keys", "title": "Second API key", "lane": "manual", "owner": "user", "blocks": ["api"], "done_when": "key in .env",
         "kind": "slice"},
        {"id": "infra", "title": "Infra repo trunk", "lane": "manual", "owner": "user", "blocks": [], "done_when": "infra on dev"},
    ],
}


def make_state(tmp_path: Path, slug: str = "demo") -> rs.State:
    state = rs.init_state(slug, tmp_path, TRIAGE)
    state.path = tmp_path / rs.STATE_DIR / f"{slug}.md"
    rs.save_state(state)
    return state


def run_cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, encoding="utf-8"
    )


def _table_cells(line: str) -> list[str]:
    return line.strip().strip("|").split("|")


def _drop_column(text: str, column: str) -> str:
    """Remove one column (header cell, separator cell, every row cell) from the table holding it."""
    out: list[str] = []
    index: int | None = None
    done = False
    for line in text.split("\n"):
        if not done and line.startswith("|"):
            cells = _table_cells(line)
            if index is None and column in [cell.strip() for cell in cells]:
                index = [cell.strip() for cell in cells].index(column)
            if index is not None:
                del cells[index]
                line = "|" + "|".join(cells) + "|"
        elif index is not None:
            done = True
        out.append(line)
    assert index is not None, column
    return "\n".join(out)


def _set_cell(text: str, row_id: str, column: str, value: str) -> str:
    """Set one cell of the row whose id is row_id, in whichever table holds that row."""
    out: list[str] = []
    header: list[str] | None = None
    hit = False
    for line in text.split("\n"):
        if not line.startswith("|"):
            header = None
        elif header is None:
            header = [cell.strip() for cell in _table_cells(line)]
        else:
            cells = _table_cells(line)
            if cells[0].strip() == row_id and column in header:
                cells[header.index(column)] = f" {value} "
                line = "|" + "|".join(cells) + "|"
                hit = True
        out.append(line)
    assert hit, (row_id, column)
    return "\n".join(out)


def test_bridge_exposes_required_gitstate_api() -> None:
    # the prerequisite: the bridge needs these from gitstate; an older gitstate lacks them
    for name in ("detect_trunk", "resolve_trunk_ref", "resolve_main_ref", "_origin_pair", "parse_worktrees",
                 "fetch_pr", "normalise_pr", "gh_available", "has_origin", "_same_path", "_is_ancestor",
                 "_ref_exists", "_count", "_left_right", "dirty_paths", "untracked_paths", "_env_off"):
        assert hasattr(rs.gs, name), f"gitstate.{name} missing: update gitstate first"


def test_init_round_trips_through_render_and_parse(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    text = state.path.read_text(encoding="utf-8")
    again = rs.parse_state(text, str(state.path))
    assert again.header == state.header
    assert again.slices == state.slices
    assert again.gates == state.gates
    assert rs.render_state(again) == text


def test_init_sets_defaults_and_status_setup(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    assert state.header["status"] == "setup"
    assert state.header["merge-policy"] == "per-slice"
    assert state.header["stale-after"] == "45m"
    assert state.header["implementers-per-lead"] == "2"
    assert state.header["concurrency"] == "2"
    assert state.header["wave"] == "1"
    assert [row["id"] for row in state.slices] == ["api", "ui", "docs"]
    assert rs.slice_row(state, "ui")["depends-on"] == "api"
    assert rs.slice_row(state, "docs")["lane"] == "parked"
    assert rs.gate_row(state, "keys")["blocks"] == "api"
    assert rs.gate_row(state, "infra")["blocks"] == ""
    assert state.sections["Log"].startswith("- ")


def test_parse_reports_line_of_bad_row(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    lines = state.path.read_text(encoding="utf-8").splitlines()
    bad = next(i for i, line in enumerate(lines) if line.startswith("| ui "))
    lines[bad] = "| ui | Dashboard UI | repo |"
    with pytest.raises(rs.RoadmapError) as exc:
        rs.parse_state("\n".join(lines) + "\n", "demo.md")
    assert f"demo.md:{bad + 1}" in str(exc.value)
    assert f"{len(rs.SLICE_COLUMNS)} cells" in str(exc.value)


def test_parse_reads_indented_row_and_refuses_row_without_leading_pipe(tmp_path: Path) -> None:
    # a hand-edited row is read or refused by line, never dropped
    state = make_state(tmp_path)
    lines = state.path.read_text(encoding="utf-8").splitlines()
    bad = next(i for i, line in enumerate(lines) if line.startswith("| ui "))
    indented = list(lines)
    indented[bad] = "  " + lines[bad]
    again = rs.parse_state("\n".join(indented) + "\n", "demo.md")
    assert [r["id"] for r in again.slices] == ["api", "ui", "docs"]
    no_pipe = list(lines)
    no_pipe[bad] = lines[bad][2:]  # "ui | Dashboard UI | ..."
    with pytest.raises(rs.RoadmapError, match=re.escape(f"demo.md:{bad + 1}: not a table row")):
        rs.parse_state("\n".join(no_pipe) + "\n", "demo.md")


def test_load_state_reads_a_bom(tmp_path: Path) -> None:
    # PowerShell's Out-File writes a UTF-8 BOM; reading must not choke, writing must not add one
    state = make_state(tmp_path)
    state.path.write_bytes(b"\xef\xbb\xbf" + state.path.read_bytes())
    loaded = rs.load_state(tmp_path, None)
    assert loaded.slug == "demo"
    rs.save_state(loaded)
    assert not state.path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_parse_rejects_unknown_column(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    text = state.path.read_text(encoding="utf-8").replace("| lead-id |", "| leadid |")
    with pytest.raises(rs.RoadmapError, match="leadid"):
        rs.parse_state(text, "demo.md")


def test_parse_rejects_unknown_header_key(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    text = state.path.read_text(encoding="utf-8").replace("wave: 1", "waves: 1")
    with pytest.raises(rs.RoadmapError, match="waves"):
        rs.parse_state(text, "demo.md")


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda s: s.replace("## Gates\n", "## Gates (old)\n"), "missing sections"),
        (lambda s: s.replace("| id | title | lane | owner |", "| notes |"), "missing columns"),
        (lambda s: s + "\n## Log\n- dup\n", "appears twice"),
        (lambda s: s.replace("| ui | Dashboard UI", "| api | Dashboard UI"), "appears twice"),
        (lambda s: s.replace("wave: 1\n", "wave: 1\nwave: 2\n"), "appears twice"),
        (lambda s: s.replace("concurrency: 2\n", ""), "header missing"),
        (lambda s: s.replace("| api | Public API | repo |", "| api | Public API | lunar |"), "lane"),
        (lambda s: _set_cell(s, "api", "contract", "maybe"), "contract"),
        (lambda s: _set_cell(s, "api", "codex", "perhaps"), "codex"),
        (lambda s: _set_cell(s, "keys", "kind", "blocking"), "kind"),
        (lambda s: s.replace("| api |\n", "| ghost |\n", 1) if "| api |\n" in s else s.replace(" api ", " ghost ", 1), "unknown slice"),
        (lambda s: s.replace("merge-policy: per-slice", "merge-policy: yolo"), "merge-policy"),
    ],
)
def test_parse_rejects_schema_loss(tmp_path: Path, mutate: Any, message: str) -> None:
    state = make_state(tmp_path)
    text = mutate(state.path.read_text(encoding="utf-8"))
    with pytest.raises(rs.RoadmapError, match=message):
        rs.parse_state(text, "demo.md")


def test_new_schema_round_trips(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    text = state.path.read_text(encoding="utf-8")
    assert "codex: on\n" in text and "preview-url: \n" in text and "integration-worktree: \n" in text
    assert "| contract | codex |" in text and "| owner | kind |" in text
    assert rs.gate_row(state, "keys")["kind"] == "slice" and rs.gate_row(state, "infra")["kind"] == "advisory"
    assert rs.parse_state(text).header == state.header


def test_lane_other_round_trips_and_repos_section(tmp_path: Path) -> None:
    triage = {"slices": [*TRIAGE["slices"], {"id": "reader", "title": "Reader", "lane": "other:svc", "depends_on": ["api"], "plan_after": "", "size": "M", "lead": "agent"}], "gates": TRIAGE["gates"]}
    state = rs.init_state("demo", tmp_path, triage)
    state.repos.append({c: "" for c in rs.REPO_COLUMNS} | {"name": "svc", "path": "/x/svc", "trunk": "dev", "home": "/w/svc-dev"})
    text = rs.render_state(state)
    assert "## Repos" in text and "| svc | /x/svc | dev |" in text
    assert text.index("## Gates") < text.index("## Repos") < text.index("## Context")
    assert len(rs.REPO_COLUMNS) == 8
    assert "| " + " | ".join(rs.REPO_COLUMNS) + " |" in text.splitlines()
    back = rs.parse_state(text)
    assert rs.slice_repo(rs.slice_row(back, "reader")) == "svc"
    assert rs.repo_row(back, "svc")["home"] == "/w/svc-dev"
    assert back.header["approved-repos"] == ""


def test_gate_lane_other_repo_is_refused(tmp_path: Path) -> None:
    # nothing writes an `other:<repo>` gate lane: init, set and the reader all refuse it
    triage = {"slices": [], "gates": [{"id": "infra", "title": "Infra", "lane": "other:infra", "done_when": "x"}]}
    with pytest.raises(rs.RoadmapError, match="other:<repo> is a slice lane; give the gate another lane"):
        rs.init_state("demo", tmp_path, triage)
    state = make_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="other:<repo> is a slice lane"):
        rs.apply_set(state, "gate", "keys", ["lane=other:infra"])
    assert rs.gate_row(state, "keys")["lane"] == "manual"
    text = rs.render_state(state).replace("| keys | Second API key | manual |", "| keys | Second API key | other:infra |")
    assert "other:infra" in text
    with pytest.raises(rs.RoadmapError, match=r"gate keys: gate lane='other:infra'"):
        rs.parse_state(text, "demo.md")
    rs.parse_state(text.replace("other:infra", "ops"), "demo.md")  # another gate lane still reads


def test_lane_rejects_garbage(tmp_path: Path) -> None:
    with pytest.raises(rs.RoadmapError, match="lane"):
        rs.init_state("demo", tmp_path, {"slices": [{"id": "x", "title": "X", "lane": "elsewhere"}], "gates": []})


def test_file_without_repos_section_is_refused(tmp_path: Path) -> None:
    text = rs.render_state(make_state(tmp_path))
    assert rs.parse_state(text).repos == []
    with pytest.raises(rs.RoadmapError, match=r"missing sections \['Repos'\]"):
        rs.parse_state(text.replace("## Repos\n\n", ""))


def test_init_refuses_advisory_gate_that_blocks(tmp_path: Path) -> None:
    gates = [{"id": "sql", "title": "SQL", "lane": "manual", "owner": "user", "kind": "advisory", "blocks": ["api"], "done_when": "ran it"}]
    with pytest.raises(rs.RoadmapError, match="advisory gates hold nothing"):
        rs.init_state("demo", tmp_path, {"slices": TRIAGE["slices"], "gates": gates})


def test_set_gate_kind_advisory_refused_when_it_blocks(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="advisory gates hold nothing"):
        rs.apply_set(state, "gate", "keys", ["kind=advisory"])


def test_hand_edited_advisory_gate_with_blocks_still_parses(tmp_path: Path) -> None:
    text = rs.render_state(make_state(tmp_path))
    text = _set_cell(text, "keys", "kind", "advisory")
    assert rs.gate_row(rs.parse_state(text), "keys")["kind"] == "advisory"


def test_set_repo_row(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.repos.append({c: "" for c in rs.REPO_COLUMNS} | {"name": "svc"})
    rs.apply_set(state, "repo", "svc", ["setup-port-base=5500"])
    assert rs.repo_row(state, "svc")["setup-port-base"] == "5500"
    with pytest.raises(rs.RoadmapError):
        rs.apply_set(state, "repo", "nope", ["trunk=dev"])


@needs_git
def test_cli_set_repo_refuses_unknown_name(tmp_path: Path) -> None:
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    state.repos.append({c: "" for c in rs.REPO_COLUMNS} | {"name": "svc"})
    rs.save_state(state)
    before = state.path.read_bytes()
    out = run_cli(home, "set", "repo", "nope", "trunk=dev")
    assert out.returncode == 1 and "repos add nope" in json.loads(out.stdout)["error"]
    assert state.path.read_bytes() == before
    assert run_cli(home, "set", "repo", "svc", "setup-port-base=5500").returncode == 0
    assert rs.repo_row(rs.load_state(home, None), "svc")["setup-port-base"] == "5500"


def test_file_missing_a_header_key_or_column_is_refused(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    text = state.path.read_text(encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match=r"header missing \['board-pid'\]"):
        rs.parse_state(re.sub(r"^board-pid: .*\n", "", text, flags=re.M), "demo.md")
    for column in ("codex", "kind"):
        with pytest.raises(rs.RoadmapError, match="unknown or missing columns"):
            rs.parse_state(_drop_column(text, column), "demo.md")
    assert "codex: on" in rs.render_state(rs.parse_state(text, "demo.md"))


@pytest.mark.parametrize("old,new,message", [
    ("codex: on\n", "codex: maybe\n", "codex"),
    ("concurrency: 2\n", "concurrency: lots\n", "concurrency"),
    ("board-pid: \n", "board-pid: abc\n", "board-pid"),
])
def test_parse_rejects_bad_new_header_values(tmp_path: Path, old: str, new: str, message: str) -> None:
    text = make_state(tmp_path).path.read_text(encoding="utf-8").replace(old, new)
    with pytest.raises(rs.RoadmapError, match=message):
        rs.parse_state(text, "demo.md")


def test_apply_set_validates_new_values(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "header", "-", ["codex=off", "concurrency=auto"])
    rs.apply_set(state, "gate", "keys", ["kind=release"])
    rs.apply_set(state, "slice", "api", ["codex=yes", "contract="])
    for kind, ident, pair in (("header", "-", "codex=x"), ("gate", "keys", "kind=x"),
                              ("slice", "api", "codex=x"), ("header", "-", "concurrency=0")):
        with pytest.raises(rs.RoadmapError):
            rs.apply_set(state, kind, ident, [pair])


def test_init_concurrency_auto_and_gate_kind_default(tmp_path: Path) -> None:
    triage = {"slices": TRIAGE["slices"], "gates": [TRIAGE["gates"][1]]}
    state = rs.init_state("demo", tmp_path, triage)
    assert state.header["concurrency"] == "auto" and state.gates[0]["kind"] == "advisory"
    # auto derives: api is independent in wave 1, ui depends on api in the same wave
    assert rs.effective_concurrency(state) == 1


BLOCK = ("Settled: list view first, detail view second.\nOut: theming (slice `theme`).\n"
         "Open questions:\n  1. Paging: cursor or offset? Recommended: cursor.\n"
         "  2. Keep filters across a reload? Recommended: yes, in local storage.")


def test_context_round_trips_after_gates(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.context["ui"] = BLOCK
    rs.save_state(state)
    text = state.path.read_text(encoding="utf-8")
    assert text.index("## Gates") < text.index("## Context\n\n### ui\n") < text.index("## Dependency table")
    assert text.index("## Success criteria") < text.index("## Flaky") < text.index("## Map")
    assert rs.load_state(tmp_path, None).context == {"ui": BLOCK}


def test_parse_context_block() -> None:
    parsed = rs.parse_context_block(BLOCK + "\nAnswers:\n  1. cursor\n  2. yes\nSit-in: yes")
    assert parsed["settled"] == "list view first, detail view second."
    assert parsed["out"] == "theming (slice `theme`)."
    assert parsed["open_questions"] == ["Paging: cursor or offset? Recommended: cursor.",
                                        "Keep filters across a reload? Recommended: yes, in local storage."]
    assert parsed["answers"] == ["cursor", "yes"] and parsed["sit_in"] is True
    assert rs.parse_context_block("Settled: x\nOpen questions: none. I have everything.")["open_questions"] == []


@pytest.mark.parametrize("body,message", [("Settled: x\n## Gates", "heading"),
                                          ("\n".join(["Settled: x"] * 9), "8 lines")])
def test_check_context_refuses(body: str, message: str) -> None:
    with pytest.raises(rs.RoadmapError, match=message):
        rs.check_context(body)


def test_context_cap_skips_the_open_questions_block() -> None:
    eight = "\n".join(["Settled: x", *(f"Out: y{n}" for n in range(7))])
    for questions in ([], ["a?", "b?", "c?"]):
        body = rs.triage_context([{"id": "ui", "context": eight, "open_questions": questions}])["ui"]
        assert body.startswith(eight) and "Open questions:" in body
    with pytest.raises(rs.RoadmapError, match="^slice ui: context holds 9 lines"):
        rs.triage_context([{"id": "ui", "context": eight + "\nOut: z", "open_questions": ["a?"]}])


def test_parse_refuses_context_for_unknown_slice_or_twice(tmp_path: Path) -> None:
    text = make_state(tmp_path).path.read_text(encoding="utf-8")
    for insert, message in (("### ghost\n\nSettled: x\n", "ghost"),
                            ("### ui\n\nSettled: x\n\n### ui\n\nSettled: y\n", "twice"),
                            ("stray prose\n\n### ui\n\nSettled: x\n", "before the first")):
        bad = text.replace("## Context\n", "## Context\n\n" + insert)
        lines = bad.splitlines()
        context_at = lines.index("## Context")
        culprit = {"ghost": "### ghost", "twice": "### ui", "before the first": "stray prose"}[message]
        number = max(i for i, line in enumerate(lines) if line == culprit and i > context_at) + 1
        with pytest.raises(rs.RoadmapError, match=message) as exc:
            rs.parse_state(bad, "demo.md")
        assert f"demo.md:{number}:" in str(exc.value)


def test_file_without_context_or_flaky_is_refused(tmp_path: Path) -> None:
    text = make_state(tmp_path).path.read_text(encoding="utf-8")
    assert "## Context\n" in text and "## Flaky\n" in text, "every save writes both sections"
    for name in ("Context", "Flaky"):
        with pytest.raises(rs.RoadmapError, match=rf"missing sections \['{name}'\]"):
            rs.parse_state(text.replace(f"## {name}\n\n", ""), "demo.md")


@needs_git
def test_cli_context_get_set_answer(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    block = tmp_path / "block.txt"
    block.write_text(BLOCK + "\n", encoding="utf-8")
    answers = tmp_path / "answers.txt"
    answers.write_text("cursor\n", encoding="utf-8")
    assert run_cli(home, "context", "set", "ui", "--from", str(block)).returncode == 0
    assert run_cli(home, "context", "answer", "ui", "--from", str(answers), "--sit-in").returncode == 0
    got = json.loads(run_cli(home, "context", "get", "ui").stdout)
    assert got["id"] == "ui" and got["body"].startswith("Settled: list view")
    assert got["answers"] == ["cursor"] and got["sit_in"] is True
    assert got["open_questions"][0].startswith("Paging")
    assert run_cli(home, "context", "get", "ghost").returncode == 1
    log = rs.load_state(home, None).sections["Log"]
    assert "context ui set" in log and "context ui answered" in log
    # a second answer adds to the same Answers group and keeps one Sit-in line, last; a numbered
    # line starts a new answer (an unnumbered one would continue the last)
    answers.write_text("2. yes\n", encoding="utf-8")
    assert run_cli(home, "context", "answer", "ui", "--from", str(answers), "--sit-in").returncode == 0
    body = rs.load_state(home, None).context["ui"]
    assert body.count("Answers:") == 1 and body.count("Sit-in: yes") == 1 and body.endswith("Sit-in: yes")
    assert rs.parse_context_block(body)["answers"] == ["cursor", "yes"]


@needs_git
def test_cli_context_set_refusal_leaves_file(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    path = home / rs.STATE_DIR / "demo.md"
    before = path.read_bytes()
    heading = tmp_path / "heading.txt"
    heading.write_text("Settled: x\n# not a heading\n", encoding="utf-8")
    good = tmp_path / "good.txt"
    good.write_text("Settled: x\n", encoding="utf-8")
    for args in (("context", "set", "ui", "--from", str(heading)),
                 ("context", "set", "ghost", "--from", str(good))):
        out = run_cli(home, *args)
        assert out.returncode == 1, args
        assert "error" in json.loads(out.stdout)
        assert path.read_bytes() == before, args


def test_init_writes_context_blocks(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0].update(context="Settled: REST only.\nOut: auth (later).", open_questions=[])
    triage["slices"][1].update(context="Settled: one page.", open_questions=["Tabs or pills? Recommended: tabs."])
    state = rs.init_state("demo", tmp_path, triage)
    assert state.context["api"] == "Settled: REST only.\nOut: auth (later).\nOpen questions: none. I have everything."
    assert state.context["ui"] == "Settled: one page.\nOpen questions:\n  1. Tabs or pills? Recommended: tabs."
    assert "docs" not in state.context


def test_init_refuses_context_without_settled(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0].update(context="Out: auth (later).", open_questions=[])
    with pytest.raises(rs.RoadmapError, match="Settled"):
        rs.init_state("demo", tmp_path, triage)


def test_derive_waves_from_plan_after(tmp_path: Path) -> None:
    triage = {"slices": [
        {"id": "a", "title": "A"}, {"id": "b", "title": "B", "plan_after": "a"},
        {"id": "c", "title": "C", "plan_after": "b"}, {"id": "d", "title": "D", "plan_after": "a, c"}], "gates": []}
    state = rs.init_state("w", tmp_path, triage)
    assert {r["id"]: r["wave"] for r in state.slices} == {"a": "1", "b": "2", "c": "3", "d": "4"}
    assert state.header["wave"] == "1"


def test_derive_waves_refuses_a_cycle(tmp_path: Path) -> None:
    triage = {"slices": [{"id": "a", "title": "A", "plan_after": "b"}, {"id": "b", "title": "B", "plan_after": "a"}],
              "gates": []}
    with pytest.raises(rs.RoadmapError, match="cycle"):
        rs.init_state("w", tmp_path, triage)


@needs_git
def test_cli_waves_derive_refuses_while_running(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    assert run_cli(home, "set", "header", "status=planning").returncode == 0
    out = run_cli(home, "waves", "derive")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout)["waves"] == {"api": 1, "ui": 1, "docs": 1}
    assert "waves derived: api=1, ui=1, docs=1" in rs.load_state(home, None).sections["Log"]
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    path = home / rs.STATE_DIR / "demo.md"
    before = path.read_bytes()
    out = run_cli(home, "waves", "derive")
    assert out.returncode == 1 and "fixed once run starts" in json.loads(out.stdout)["error"]
    assert path.read_bytes() == before


def test_screens_text_matches_spec_shape(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.context["api"] = ("Settled: shared order list; empty rows hidden.\nOut: theming (its own slice).\n"
                            "Open questions: none. I have everything.")
    state.context["ui"] = BLOCK
    assert rs.screens_text(rs.slice_screens(state)) == (
        "### Public API (api, M)\nSettled: shared order list; empty rows hidden.\nOut: theming (its own slice).\n"
        "Open questions: none. I have everything.\n\n"
        "### Dashboard UI (ui, L)\nSettled: list view first, detail view second.\nOut: theming (slice `theme`).\n"
        "Open questions:\n  1. Paging: cursor or offset? Recommended: cursor.\n"
        "  2. Keep filters across a reload? Recommended: yes, in local storage.\n")


def test_screens_text_answered_slice_says_settled_with_description(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "slice", "api", ["description=A read-only JSON API over the orders table."])
    state.context["api"] = (
        "Settled: REST only.\nOpen questions:\n  1. Cursor or page? Recommended: cursor.\nAnswers:\n  1. cursor"
    )
    items = rs.slice_screens(state)
    text = rs.screens_text(items)
    assert text.startswith(
        "### Public API (api, M)\nSettled: REST only.\nSettled. A read-only JSON API over the orders table.\n\n"
    ), text
    assert "Open questions: answered." not in text
    assert items[0]["description"] == "A read-only JSON API over the orders table."


@pytest.mark.parametrize("header,row_codex,size,contract,expected", [
    ("on", "", "L", "", True), ("on", "", "M", "", False), ("on", "", "M", "yes", True),
    ("on", "no", "L", "", False), ("on", "yes", "S", "", True), ("off", "yes", "L", "yes", False)])
def test_effective_codex(tmp_path: Path, header: str, row_codex: str, size: str, contract: str, expected: bool) -> None:
    state = make_state(tmp_path)
    state.header["codex"] = header
    row = {**rs.slice_row(state, "api"), "codex": row_codex, "size": size, "contract": contract}
    assert rs.effective_codex(state, row) is expected


def test_screens_wave_order_and_parked_excluded(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "slice", "api", ["plan-after=ui", "size="])
    rs.derive_waves(state)
    state.context["ui"] = BLOCK + "\nAnswers:\n  1. cursor"
    items = rs.slice_screens(state)
    assert [item["id"] for item in items] == ["ui", "api"]
    assert items[1]["wave"] == 2 and items[0]["codex"] is True and items[1]["codex"] is False
    assert items[0]["answers"] == ["cursor"] and items[0]["sit_in"] is False
    text = rs.screens_text(items)
    assert text.endswith("### Public API (api, ?) · wave 2\nSettled: (no Context block)\nOpen questions: none. I have everything.\n")
    assert "\nSettled.\n\n" in text and "Out:" not in text.split("### Public API")[1]
    assert [item for item in items if item["id"] == "api"] == [items[1]]
    assert all(item["id"] != "docs" for item in items)


@needs_git
def test_cli_screens(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    state = make_state(home)
    state.context["ui"] = BLOCK
    rs.save_state(state)
    out = run_cli(home, "screens", "--text", "--id", "ui")
    assert out.returncode == 0, out.stdout
    payload = json.loads(out.stdout)
    assert [item["id"] for item in payload["slices"]] == ["ui"] and payload["text"].startswith("### Dashboard UI (ui, L)\n")
    assert "text" not in json.loads(run_cli(home, "screens").stdout)
    assert run_cli(home, "screens", "--id", "ghost").returncode == 1


TODO_ITEMS: list[dict[str, Any]] = [
    {"id": "api", "title": "Public API", "todo_match": "Public API"},
    {"id": "ui", "title": "Dashboard UI", "todo_new": True},
    {"id": "docs", "title": "Docs site", "todo_match": "Nope"},
]


def test_todo_add_new_matched_and_unmatched() -> None:
    text = "# TODOS\n\n- [x] Public API\n- [ ] Public API\n- [x] Done thing\n"
    new, result = rs.todo_add(text, "demo", TODO_ITEMS)
    assert rs.todo_marker("demo", "api") == "(roadmap demo: api)"
    assert new.splitlines()[2:4] == ["- [x] Public API", "- [ ] Public API (roadmap demo: api)"]
    assert new.endswith("- [x] Done thing\n\n## Roadmap demo\n- [ ] Dashboard UI (roadmap demo: ui)\n")
    assert result == {"added": ["ui"], "marked": ["api"], "unmatched": ["docs"]}


def test_todo_add_is_idempotent() -> None:
    text = "- [ ] Public API\n- [x] Done thing\n"
    once, _ = rs.todo_add(text, "demo", TODO_ITEMS)
    twice, result = rs.todo_add(once, "demo", TODO_ITEMS)
    assert twice == once
    assert result["added"] == [] and result["marked"] == []


def test_todo_add_appends_under_an_existing_heading() -> None:
    text = "## Roadmap demo\n- [ ] Old (roadmap demo: old)\n\n## Later\n- [ ] Other\n"
    new, result = rs.todo_add(text, "demo", [TODO_ITEMS[1]])
    assert new == ("## Roadmap demo\n- [ ] Old (roadmap demo: old)\n- [ ] Dashboard UI (roadmap demo: ui)\n"
                   "\n## Later\n- [ ] Other\n")
    assert result["added"] == ["ui"]


def test_todo_tick() -> None:
    text = ("- [ ] Public API (roadmap demo: api)\n- [ ] Dashboard UI (roadmap demo: ui)\n"
            "- [x] Old API (roadmap demo: api)\n  * [ ] API docs (roadmap demo: api)\n- [ ] API v2 (roadmap demo: api-r2)\n")
    new, lines = rs.todo_tick(text, "demo", "api")
    assert lines == [1, 4]
    assert new == ("- [x] Public API (roadmap demo: api)\n- [ ] Dashboard UI (roadmap demo: ui)\n"
                   "- [x] Old API (roadmap demo: api)\n  * [x] API docs (roadmap demo: api)\n"
                   "- [ ] API v2 (roadmap demo: api-r2)\n")
    assert rs.todo_tick(new, "demo", "api") == (new, [])


@needs_git
def test_cli_todo_keeps_crlf(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    assert json.loads(run_cli(home, "todo", "tick", "api").stdout) == {"ticked": []}
    assert not (home / "TODOS.md").exists()
    (home / "TODOS.md").write_bytes(b"- [ ] Public API\r\n- [x] Done thing\r\n")
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps({"slices": TODO_ITEMS, "gates": []}), encoding="utf-8")
    out = run_cli(home, "todo", "add", "--from", str(triage))
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout)["unmatched"] == ["docs"]
    raw = (home / "TODOS.md").read_bytes()
    assert b"- [ ] Public API (roadmap demo: api)\r\n" in raw and raw.count(b"\n") == raw.count(b"\r\n")
    out = run_cli(home, "todo", "tick", "api")
    assert json.loads(out.stdout) == {"ticked": [1]}
    raw = (home / "TODOS.md").read_bytes()
    assert raw.startswith(b"- [x] Public API (roadmap demo: api)\r\n") and raw.count(b"\n") == raw.count(b"\r\n")
    assert run_cli(home, "todo", "tick", "ghost").returncode == 1
    log = rs.load_state(home, None).sections["Log"]
    assert "todo: 1 added, 1 marked" in log and "todo api ticked" in log


@needs_git
def test_collisions_rename_everywhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)  # the remote branch check fetches
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    state.context["ui"] = "Settled: x\nOpen questions: none. I have everything."
    rs.save_state(state)
    (home / "TODOS.md").write_text("- [ ] Public API (roadmap demo: api)\n", encoding="utf-8")
    git(home, "branch", "feature/api")
    git(home, "branch", "feature/api-r2")
    git(home, "push", "-q", "origin", "dev:feature/ui")
    out = run_cli(home, "collisions")
    assert json.loads(out.stdout) == {"renamed": {"api": "api-r3", "ui": "ui-r2"}, "remote_checked": True}
    saved = rs.load_state(home, None)
    assert rs.slice_row(saved, "ui-r2")["depends-on"] == "api-r3"
    assert rs.gate_row(saved, "keys")["blocks"] == "api-r3" and "ui-r2" in saved.context
    assert "(roadmap demo: api-r3)" in (home / "TODOS.md").read_text(encoding="utf-8")
    assert "renamed api -> api-r3 (branch exists)" in saved.sections["Log"]


@needs_git
def test_collisions_skip_dispatched_and_no_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.apply_set(state, "slice", "api", ["base-sha=" + git(home, "rev-parse", "HEAD")])
    rs.save_state(state)
    git(home, "branch", "feature/api")
    git(home, "push", "-q", "origin", "main:feature/ui")
    assert rs.branch_taken("ui", home, remote=False) is False and rs.branch_taken("ui", home, remote=True) is True
    path = home / rs.STATE_DIR / "demo.md"
    before = path.read_bytes()
    out = run_cli(home, "collisions")
    assert json.loads(out.stdout) == {"renamed": {}, "remote_checked": False}
    assert path.read_bytes() == before


def test_rename_slice_updates_every_reference(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "slice", "ui", ["plan-after=api"])
    rs.apply_set(state, "gate", "infra", ["kind=slice", "handoff-blocks=api, ui"])
    state.context["api"] = "Settled: x"
    state.context["ui"] = "Settled: y"
    rs.rename_slice(state, "api", "api-r2")
    assert [row["id"] for row in state.slices] == ["api-r2", "ui", "docs"]
    ui = rs.slice_row(state, "ui")
    assert ui["depends-on"] == "api-r2" and ui["plan-after"] == "api-r2"
    assert rs.gate_row(state, "keys")["blocks"] == "api-r2"
    assert rs.gate_row(state, "infra")["handoff-blocks"] == "api-r2, ui"
    assert list(state.context) == ["api-r2", "ui"]
    for bad in ("Bad_Id", "ui", "keys"):
        with pytest.raises(rs.RoadmapError):
            rs.rename_slice(state, "ui", bad)


def test_parse_accepts_empty_tables_with_headers() -> None:
    state = rs.init_state("empty", Path("."), {"slices": [], "gates": []})
    again = rs.parse_state(rs.render_state(state), "empty.md")
    assert again.slices == [] and again.gates == []


@pytest.mark.parametrize("bad", ["Api", "my slice", "feature/x", "", "-x", "a" * 41])
def test_init_rejects_bad_id(tmp_path: Path, bad: str) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0]["id"] = bad
    with pytest.raises(rs.RoadmapError, match=re.escape(repr(bad))):
        rs.init_state("demo", tmp_path, triage)


def test_init_rejects_unknown_dependency(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][1]["depends_on"] = ["ghost"]
    with pytest.raises(rs.RoadmapError, match="ghost"):
        rs.init_state("demo", tmp_path, triage)


def test_init_rejects_dependency_on_parked_slice(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][1]["depends_on"] = ["api", "docs"]
    with pytest.raises(rs.RoadmapError, match="slice ui depends on parked slice 'docs'"):
        rs.init_state("demo", tmp_path, triage)
    triage["slices"][1]["lane"] = "parked"  # parking the dependent too is fine
    assert rs.slice_row(rs.init_state("demo", tmp_path, triage), "ui")["lane"] == "parked"


@pytest.mark.parametrize("where", ["title", "done_when"])
def test_init_rejects_pipe_in_cell(tmp_path: Path, where: str) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    if where == "title":
        triage["slices"][0]["title"] = "API | v2"
    else:
        triage["gates"][0]["done_when"] = "key in .env\nsecond line"
    with pytest.raises(rs.RoadmapError, match="may not hold"):
        rs.init_state("demo", tmp_path, triage)


def test_find_state_file_ambiguous(tmp_path: Path) -> None:
    make_state(tmp_path, "one")
    make_state(tmp_path, "two")
    with pytest.raises(rs.RoadmapError) as exc:
        rs.find_state_file(tmp_path, None)
    assert "one" in str(exc.value) and "two" in str(exc.value) and "--slug" in str(exc.value)
    assert rs.find_state_file(tmp_path, "two").name == "two.md"


def test_find_state_file_none(tmp_path: Path) -> None:
    with pytest.raises(rs.RoadmapError, match="no roadmap"):
        rs.find_state_file(tmp_path, None)


@pytest.mark.parametrize(
    "value,expected",
    [("", []), ("none", []), ("a", ["a"]), ("a, b", ["a", "b"]), ("a,b ,c", ["a", "b", "c"])],
)
def test_split_list(value: str, expected: list[str]) -> None:
    assert rs.split_list(value) == expected


@pytest.mark.parametrize("value,minutes", [("45m", 45), ("2h", 120), ("90", 90), ("1h30m", 90)])
def test_parse_duration(value: str, minutes: int) -> None:
    assert rs.parse_duration(value) == minutes


def test_parse_duration_rejects_garbage() -> None:
    with pytest.raises(rs.RoadmapError, match="soon"):
        rs.parse_duration("soon")


def test_apply_set_and_log(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/2026-10-12-api.md", "size=L"])
    rs.apply_set(state, "gate", "keys", ["ticked=yes"])
    rs.apply_set(state, "header", "-", ["status=planning"])
    assert rs.slice_row(state, "api")["plan"] == "docs/plans/2026-10-12-api.md"
    assert rs.slice_row(state, "api")["size"] == "L"
    assert rs.gate_row(state, "keys")["ticked"] == "yes"
    assert state.header["status"] == "planning"
    rs.append_log(state, "plan api approved", now=datetime(2026, 10, 12, 9, 5))
    assert state.sections["Log"].rstrip().endswith("- 2026-10-12 09:05 plan api approved")


def test_apply_set_rejects_unknown_key(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="colour"):
        rs.apply_set(state, "slice", "api", ["colour=red"])
    with pytest.raises(rs.RoadmapError, match="flying"):
        rs.apply_set(state, "header", "-", ["status=flying"])


def test_apply_set_rejects_pipe_and_line_break(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match=re.escape("slice blocked='lint | test'")):
        rs.apply_set(state, "slice", "api", ["blocked=lint | test"])
    with pytest.raises(rs.RoadmapError, match="kickoff"):
        rs.apply_set(state, "gate", "keys", ["kickoff=line one\nline two"])
    with pytest.raises(rs.RoadmapError, match="setup-checks"):
        rs.apply_set(state, "header", "-", ["setup-checks=npm test\nnpm run lint"])
    rs.apply_set(state, "header", "-", ["setup-checks=npm test | tee out.log"])  # a header is no table


def test_save_state_refuses_what_it_cannot_read_back(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    before = state.path.read_bytes()
    for key, value in (("concurrency", "two"), ("wave", "0"), ("merge-policy", "yolo")):
        loaded = rs.load_state(tmp_path, None)
        loaded.header[key] = value
        with pytest.raises(rs.RoadmapError, match=key):
            rs.save_state(loaded)
        assert state.path.read_bytes() == before
    loaded = rs.load_state(tmp_path, None)
    rs.slice_row(loaded, "ui")["depends-on"] = "ghost"
    with pytest.raises(rs.RoadmapError, match="ghost"):
        rs.save_state(loaded)
    assert state.path.read_bytes() == before


@needs_git
def test_cli_set_refuses_unreadable_values_and_leaves_file(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    make_state(tmp_path)
    path = tmp_path / rs.STATE_DIR / "demo.md"
    before = path.read_bytes()
    for args in (
        ("set", "slice", "api", "blocked=lint | test"),
        ("set", "header", "concurrency=two"),
        ("set", "slice", "ui", "depends-on=ghost"),
        ("set", "slice", "api", "lane=parked"),  # ui depends on api
    ):
        out = run_cli(tmp_path, *args)
        assert out.returncode == 1, args
        assert "error" in json.loads(out.stdout)
        assert path.read_bytes() == before, args
    assert "lint | test" in json.loads(run_cli(tmp_path, "set", "slice", "api", "blocked=lint | test").stdout)["error"]


@needs_git
def test_cli_init_set_log(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    out = run_cli(tmp_path, "init", "demo", "--home", str(tmp_path), "--from", str(triage))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["path"].endswith("demo.md")
    assert run_cli(tmp_path, "init", "demo", "--home", str(tmp_path), "--from", str(triage)).returncode == 1
    assert run_cli(tmp_path, "set", "slice", "api", "size=S").returncode == 0
    assert run_cli(tmp_path, "log", "hello").returncode == 0
    text = (tmp_path / rs.STATE_DIR / "demo.md").read_text(encoding="utf-8")
    assert "| S |" in text and "hello" in text


@needs_git
def test_cli_set_header_takes_no_id(tmp_path: Path) -> None:
    # the SKILL texts write `set header k=v k2=v2`: every pair lands, none is eaten as an id
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    make_state(tmp_path)
    out = run_cli(tmp_path, "set", "header", "status=planning")
    assert out.returncode == 0, out.stdout + out.stderr
    out = run_cli(tmp_path, "set", "header", "setup-install=npm ci", "setup-checks=npm test")
    assert out.returncode == 0, out.stdout + out.stderr
    assert run_cli(tmp_path, "set", "header", "-", "setup-port-base=3100").returncode == 0
    text = (tmp_path / rs.STATE_DIR / "demo.md").read_text(encoding="utf-8")
    for line in ("status: planning", "setup-install: npm ci", "setup-checks: npm test", "setup-port-base: 3100"):
        assert line in text, line
    out = run_cli(tmp_path, "set", "slice", "api")
    assert out.returncode == 1 and "no key=value" in json.loads(out.stdout)["error"]


@needs_git
def test_cli_slug_after_subcommand(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    make_state(tmp_path, "one")
    make_state(tmp_path, "two")
    assert run_cli(tmp_path, "log", "x").returncode == 1                       # ambiguous
    assert run_cli(tmp_path, "log", "--slug", "two", "hello two").returncode == 0
    assert run_cli(tmp_path, "set", "--slug", "one", "slice", "api", "size=S").returncode == 0
    assert "hello two" in (tmp_path / rs.STATE_DIR / "two.md").read_text(encoding="utf-8")
    assert "| S |" in (tmp_path / rs.STATE_DIR / "one.md").read_text(encoding="utf-8")


@needs_git
@pytest.mark.parametrize("position", ["before", "after"])
def test_cli_slug_before_or_after_subcommand(tmp_path: Path, position: str) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    make_state(tmp_path, "one")
    make_state(tmp_path, "two")
    args = ["--slug", "two", "log", "hi"] if position == "before" else ["log", "--slug", "two", "hi"]
    out = run_cli(tmp_path, *args)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "hi" in (tmp_path / rs.STATE_DIR / "two.md").read_text(encoding="utf-8")
    assert rs.build_parser().parse_args(["--slug", "demo", "status"]).slug == "demo"
    assert rs.build_parser().parse_args(["status", "--slug", "demo"]).slug == "demo"
    assert rs.build_parser().parse_args(["status"]).slug is None


HANDOFF = """# Some plan

Body text.

## Roadmap handoff
- id: api
- depends-on: none
- files-owned: src/api/**, tests/api/**
- gates: keys
- out-of-scope: rate limiting (slice `limits`)
- provides: GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN
- size: M
- verify: `python -m pytest tests/api -q`
- lead: agent
"""


def test_parse_handoff_full_block() -> None:
    assert rs.parse_handoff(HANDOFF, "api.md") == {
        "id": "api",
        "depends_on": [],
        "files_owned": ["src/api/**", "tests/api/**"],
        "gates": ["keys"],
        "out_of_scope": "rate limiting (slice `limits`)",
        "provides": "GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN",
        "size": "M",
        "verify": "python -m pytest tests/api -q",
        "lead": "agent",
        "external": "none",
        "repo": ".",
    }


def test_parse_handoff_missing_key_names_it() -> None:
    text = HANDOFF.replace("- verify: `python -m pytest tests/api -q`\n", "")
    with pytest.raises(rs.RoadmapError, match="verify"):
        rs.parse_handoff(text, "api.md")


def test_parse_handoff_no_block() -> None:
    with pytest.raises(rs.RoadmapError, match="Roadmap handoff"):
        rs.parse_handoff("# plan\n\nno block here\n", "api.md")


@pytest.mark.parametrize("key,value", [("size", "XL"), ("lead", "robot"), ("id", "Api")])
def test_parse_handoff_rejects_bad_values(key: str, value: str) -> None:
    text = re.sub(rf"- {key}: .*", f"- {key}: {value}", HANDOFF)
    with pytest.raises(rs.RoadmapError, match=re.escape(value)):
        rs.parse_handoff(text, "api.md")


def test_parse_handoff_requires_provides() -> None:
    block = rs.parse_handoff(HANDOFF)
    assert block["provides"] == "GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN"
    legacy = HANDOFF.replace("- provides: GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN\n", "")
    with pytest.raises(rs.RoadmapError, match=r"missing \['provides'\]") as err:
        rs.parse_handoff(legacy)
    assert "add `- provides:" in str(err.value), "the only-provides-missing error names the fix"
    no_size = HANDOFF.replace("- size: M\n", "")
    with pytest.raises(rs.RoadmapError) as err:
        rs.parse_handoff(no_size)
    assert "add `- provides:" not in str(err.value), "other missing keys keep the generic message"


def test_load_handoffs_reads_each_plan(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    plan = tmp_path / "docs" / "plans" / "api.md"
    plan.parent.mkdir(parents=True)
    plan.write_text(HANDOFF, encoding="utf-8")
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    handoffs = rs.load_handoffs(state, tmp_path)
    assert list(handoffs) == ["api"]
    assert handoffs["api"]["files_owned"] == ["src/api/**", "tests/api/**"]


def test_load_handoffs_rejects_id_mismatch(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    plan = tmp_path / "docs" / "plans" / "ui.md"
    plan.parent.mkdir(parents=True)
    plan.write_text(HANDOFF, encoding="utf-8")
    rs.apply_set(state, "slice", "ui", ["plan=docs/plans/ui.md"])
    with pytest.raises(rs.RoadmapError, match="ui.*api"):
        rs.load_handoffs(state, tmp_path)


def test_cli_handoff_outside_repo(tmp_path: Path) -> None:
    (tmp_path / "api.md").write_text(HANDOFF, encoding="utf-8")
    done = run_cli(tmp_path, "handoff", "api.md")
    assert done.returncode == 0, done.stdout
    assert json.loads(done.stdout)["files_owned"] == ["src/api/**", "tests/api/**"]
    missing = run_cli(tmp_path, "handoff", "nope.md")
    assert missing.returncode == 1
    assert "error" in json.loads(missing.stdout)


def test_parse_handoff_external_optional() -> None:
    assert rs.parse_handoff(HANDOFF)["external"] == "none"
    text = HANDOFF.replace("- size: M", "- external: webhook /hooks/x\n- size: M")
    assert rs.parse_handoff(text)["external"] == "webhook /hooks/x"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_plan_check_ignores_longer_ids(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    _write(tmp_path, "docs/plans/2026-10-31-x-api.md", HANDOFF)
    result = rs.plan_check(state, tmp_path, "api")
    assert result["ok"] is False and result["plan"] is None
    assert "no plan docs/plans/<date>-api.md" in result["problems"]
    _write(tmp_path, "docs/plans/2026-10-30-api.md", HANDOFF)
    _write(tmp_path, "docs/plans/2026-10-31-api.md", HANDOFF)
    assert rs.plan_check(state, tmp_path, "api")["plan"] == "docs/plans/2026-10-31-api.md"
    assert rs.find_slice_doc(tmp_path, "docs/plans", "x-api", "") == tmp_path / "docs/plans/2026-10-31-x-api.md"


def test_plan_check_reports_spec_and_handoff_problems(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    _write(tmp_path, "docs/plans/2026-10-31-api.md", UI_HANDOFF)
    result = rs.plan_check(state, tmp_path, "api")
    assert result["ok"] is False
    assert result["problems"] == ["no spec docs/specs/<date>-api-design.md", "handoff id ui != api"]
    _write(tmp_path, "docs/specs/2026-10-31-api-design.md", "# spec\n")
    _write(tmp_path, "docs/plans/2026-10-31-api.md", HANDOFF.replace("- verify: `python -m pytest tests/api -q`\n", ""))
    assert "verify" in rs.plan_check(state, tmp_path, "api")["problems"][0]
    _write(tmp_path, "docs/plans/2026-10-31-api.md", HANDOFF)
    assert rs.plan_check(state, tmp_path, "api") == {
        "ok": True, "plan": "docs/plans/2026-10-31-api.md", "spec": "docs/specs/2026-10-31-api-design.md",
        "size": "M", "lead": "agent", "provides": "GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN",
        "files_owned": ["src/api/**", "tests/api/**"], "external": "none", "problems": [],
    }
    with pytest.raises(rs.RoadmapError, match="nope"):
        rs.plan_check(state, tmp_path, "nope")


@needs_git
def test_cli_plan_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    before = (home / rs.STATE_DIR / "demo.md").read_bytes()
    out = run_cli(home, "plan-check", "api")
    assert out.returncode == 0 and json.loads(out.stdout)["ok"] is False
    assert run_cli(home, "plan-check", "nope").returncode == 1
    assert (home / rs.STATE_DIR / "demo.md").read_bytes() == before, "plan-check is read-only"


def facts(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_in_trunk": False, "worktree_registered": False, "worktree_exists": False,
        "pr": None, "merged": False, "deps_merged": True, "in_wave": True, "age_min": None,
    }
    base.update(over)
    return base


def row(**over: str) -> dict[str, str]:
    base = rs._blank_slice(id="api", title="API")
    base.update(over)
    return base


@pytest.mark.parametrize(
    "the_row,the_facts,expected",
    [
        (row(lane="parked"), facts(), "parked"),
        (row(), facts(), "triaged"),
        (row(plan="p.md"), facts(plan_in_trunk=False), "triaged"),
        (row(plan="p.md"), facts(plan_in_trunk=True), "planned"),
        (row(plan="p.md"), facts(plan_in_trunk=True, deps_merged=False), "queued"),
        (row(plan="p.md"), facts(plan_in_trunk=True, in_wave=False), "queued"),
        (row(plan="p.md", **{"lead-id": "lead-api"}), facts(plan_in_trunk=True, worktree_registered=True), "building"),
        (row(plan="p.md"), facts(plan_in_trunk=True, worktree_registered=True), "planned"),
        (row(plan="p.md", **{"lead-id": "lead-api"}), facts(plan_in_trunk=True, worktree_registered=True, pr={"state": "OPEN"}), "pr-open"),
        (row(plan="p.md"), facts(plan_in_trunk=True, merged=True), "merged"),
        (row(plan="p.md", blocked="tests red"), facts(plan_in_trunk=True, worktree_registered=True), "blocked"),
        (row(plan="p.md", blocked="x"), facts(merged=True), "merged"),
    ],
)
def test_derive_status(the_row: dict[str, str], the_facts: dict[str, Any], expected: str) -> None:
    assert rs.derive_status(the_row, the_facts) == expected


def test_pr_merged_into_requires_trunk_base() -> None:
    assert rs.pr_merged_into({"merged_at": "2026-10-12T10:00:00Z", "base": "dev"}, "dev") is True
    assert rs.pr_merged_into({"merged_at": "2026-10-12T10:00:00Z", "base": "main"}, "dev") is False
    assert rs.pr_merged_into({"merged_at": None, "base": "dev"}, "dev") is False
    assert rs.pr_merged_into("unknown", "dev") is False and rs.pr_merged_into(None, "dev") is False


def test_derive_flags() -> None:
    building = row(plan="p.md", **{"lead-id": "lead-api"})
    base = facts(plan_in_trunk=True, worktree_registered=True, worktree_exists=True, age_min=10)
    assert rs.derive_flags(building, dict(base, no_base_sha=True), 45, None) == ["no-base-sha"]
    assert rs.derive_flags(building, base, 45, None) == []
    assert rs.derive_flags(building, dict(base, age_min=46), 45, None) == ["stale"]
    assert rs.derive_flags(building, base, 45, ["lead-ui"]) == ["orphaned"]
    assert rs.derive_flags(building, base, 45, ["lead-api"]) == []
    # with the watcher's lease looked at: an orphaned agent lead with no live watcher is gone
    assert rs.derive_flags(building, base, 45, [], watcher_live=False) == ["orphaned", "lead-lost"]
    assert rs.derive_flags(building, base, 45, [], watcher_live=True) == ["orphaned"]
    assert rs.derive_flags(building, base, 45, ["lead-api"], watcher_live=False) == []
    assert rs.derive_flags(dict(building, lead="headless"), base, 45, [], watcher_live=False) == ["orphaned"]
    assert rs.derive_flags(building, dict(base, worktree_exists=False), 45, None) == ["gone"]
    assert rs.derive_flags(row(), base, 45, None) == []


def test_next_command(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    # run is the re-entry for every phase before done: setup, planning and manifest all give run
    assert rs.next_command(state, {"api": "triaged", "ui": "triaged", "docs": "parked"}) == "/roadmap:run"
    state.header["status"] = "planning"
    assert rs.next_command(state, {"api": "planned", "ui": "triaged", "docs": "parked"}) == "/roadmap:run"
    assert rs.next_command(state, {"api": "planned", "ui": "planned", "docs": "parked"}) == "/roadmap:run"
    state.header["status"] = "manifest"
    assert rs.next_command(state, {}) == "/roadmap:run"
    state.header["status"] = "running"
    assert rs.next_command(state, {"api": "merged", "ui": "pr-open", "docs": "parked"}) == "/roadmap:run"
    assert rs.next_command(state, {"api": "merged", "ui": "merged", "docs": "parked"}) == "/roadmap:done"
    # a parked-lane slice never holds the roadmap open, whatever status it reads
    assert rs.next_command(state, {"api": "merged", "ui": "merged", "docs": "triaged"}) == "/roadmap:done"
    state.header["status"] = "released"
    assert rs.next_command(state, {}) == "none"


def test_next_command_runs_later_waves(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.slices.append(rs._blank_slice(id="jobs", title="Background jobs", wave="2"))
    state.header["status"] = "running"
    statuses = {"api": "merged", "ui": "merged", "docs": "parked", "jobs": "triaged"}
    assert rs.next_command(state, statuses) == "/roadmap:run"
    assert rs.next_command(state, dict(statuses, jobs="merged")) == "/roadmap:done"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", check=True
    ).stdout.strip()


def make_repo(tmp_path: Path, trunk: str = "main", name: str = "home") -> Path:
    """A clone `<tmp_path>/<name>` with a bare origin, one commit on main, optionally a trunk branch."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    home = tmp_path / name
    subprocess.run(["git", "clone", "-q", str(origin), str(home)], check=True, capture_output=True)
    git(home, "config", "user.email", "t@example.com")
    git(home, "config", "user.name", "t")
    git(home, "checkout", "-q", "-b", "main")
    (home / "README.md").write_text("hi\n", encoding="utf-8")
    git(home, "add", "README.md")
    git(home, "commit", "-q", "-m", "init")
    git(home, "push", "-q", "-u", "origin", "main")
    if trunk != "main":
        git(home, "checkout", "-q", "-b", trunk)
        git(home, "push", "-q", "-u", "origin", trunk)
        git(home, "config", "roadmap.trunk", trunk)
    return home


@needs_git
def test_status_in_a_real_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    plan = home / "docs" / "plans" / "api.md"
    plan.parent.mkdir(parents=True)
    plan.write_text(HANDOFF, encoding="utf-8")
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert payload["home_ok"] is True
    assert payload["trunk"] == "dev" and payload["gh"] == "unavailable" and payload["concurrency"] == 2
    by_id = {item["id"]: item for item in payload["slices"]}
    assert by_id["api"]["status"] == "planned"
    assert by_id["ui"]["status"] == "triaged"
    assert by_id["docs"]["status"] == "parked"
    assert payload["next_command"] == "/roadmap:run"
    # dispatch api into a worktree, as /roadmap:run would
    wt = tmp_path / "worktrees" / "home-api"
    base_sha = git(home, "rev-parse", "origin/dev")
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "origin/dev")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=True)
    api = next(item for item in payload["slices"] if item["id"] == "api")
    assert api["status"] == "building" and api["flags"] == []
    assert api["pr"] == "unknown"
    payload = rs.gather_status(home, None, ["lead-ui"], use_gh=True)
    api = next(item for item in payload["slices"] if item["id"] == "api")
    assert api["flags"] == ["orphaned", "lead-lost"], "an agent lead, and no watcher's lease for this repository"
    # merge the slice into the trunk: status becomes merged without gh
    git(wt, "commit", "-q", "--allow-empty", "-m", "work")
    git(home, "merge", "-q", "--no-ff", "feature/api", "-m", "merge api")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=True)
    api = next(item for item in payload["slices"] if item["id"] == "api")
    assert api["status"] == "merged"


@needs_git
def test_status_idle_branch_without_base_sha_is_not_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "origin/dev")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api"])
    rs.save_state(state)
    git(home, "commit", "-q", "--allow-empty", "-m", "trunk moves on")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=True)
    api = next(item for item in payload["slices"] if item["id"] == "api")
    assert api["status"] == "building" and "no-base-sha" in api["flags"]


@needs_git
def test_status_without_gh_marks_pr_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert payload["gh"] == "unavailable"
    assert all(item["pr"] == "unknown" for item in payload["slices"])
    assert all(item["pr_number"] is None for item in payload["slices"])


def _spy_on_subprocesses(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every command the bridge runs; gh itself is answered with a failure, never run."""
    calls: list[list[str]] = []
    real_run = rs.gs._run

    def spy(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        if args[0] == "gh":
            return subprocess.CompletedProcess(args, 1, "", "gh stubbed in tests")
        return real_run(args, cwd, timeout)

    monkeypatch.setattr(rs.gs, "_run", spy)
    return calls


def _gh_or_fetch(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[0] == "gh" or (c[:2] == ["git", "fetch"])]


@needs_git
def test_roadmap_switches_stop_gh_and_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # ROADMAP_NO_GH / ROADMAP_NO_FETCH must work on their own, without the GITSTATE_* names
    monkeypatch.delenv("GITSTATE_NO_GH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    monkeypatch.delenv("ROADMAP_NO_GH", raising=False)  # the control needs both switches off
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.apply_set(state, "slice", "api", ["branch=feature/api"])
    rs.save_state(state)
    calls = _spy_on_subprocesses(monkeypatch)
    # control: with the switches off, the spy sees the fetch and the gh probe
    rs.gather_status(home, None, None, use_gh=True)
    assert any(c[:2] == ["git", "fetch"] for c in calls) and any(c[0] == "gh" for c in calls)
    calls.clear()
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert _gh_or_fetch(calls) == [] and payload["gh"] == "unavailable"


@needs_git
def test_cli_no_gh_flag_makes_no_gh_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("ROADMAP_NO_GH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_GH", raising=False)
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.apply_set(state, "slice", "api", ["branch=feature/api"])
    rs.save_state(state)
    calls = _spy_on_subprocesses(monkeypatch)
    monkeypatch.chdir(home)
    assert rs.main(["status", "--no-gh"]) == 0
    assert _gh_or_fetch(calls) == []
    out = json.loads(capsys.readouterr().out)
    assert out["gh"] == "unavailable" and all(item["pr"] == "unknown" for item in out["slices"])


@needs_git
def test_status_flags_missing_worktree_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api"])
    rs.save_state(state)
    shutil.rmtree(wt)
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=True)
    api = next(item for item in payload["slices"] if item["id"] == "api")
    assert api["status"] == "building" and "gone" in api["flags"]
    assert "feature/api" in git(home, "branch", "--list", "feature/api")  # never pruned


@needs_git
def test_status_counts_raw_notes_stranded_on_a_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    raw = home / "docs" / "wiki" / "raw"
    raw.mkdir(parents=True)
    (home / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    (raw / "README.md").write_text("mailbox\n", encoding="utf-8")
    git(home, "add", "docs/wiki")
    git(home, "commit", "-q", "-m", "Add repo wiki scaffold")
    git(home, "push", "-q", "origin", "dev:dev")
    base = git(home, "rev-parse", "HEAD")
    state = make_state(home)
    git(home, "checkout", "-q", "-b", "feature/api")
    (raw / "2026-10-13-api-pipeline.md").write_text("note\n", encoding="utf-8")
    (raw / ".gitkeep").write_text("", encoding="utf-8")
    (raw / "archive").mkdir()
    (raw / "archive" / "2026-10-01-old.md").write_text("old\n", encoding="utf-8")
    (home / "src.py").write_text("x = 1\n", encoding="utf-8")
    git(home, "add", "docs/wiki/raw", "src.py")
    git(home, "commit", "-q", "-m", "Add pipeline")
    git(home, "checkout", "-q", "dev")
    rs.apply_set(state, "slice", "api", [f"worktree={(home / 'wt-api').as_posix()}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=True)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["api"]["wiki_notes"] == 1
    assert by_id["ui"]["wiki_notes"] == 0, "no branch, no notes"
    git(home, "merge", "-q", "--no-ff", "-m", "Merge api", "feature/api")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, None, use_gh=True)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["api"]["status"] == "merged" and by_id["api"]["wiki_notes"] == 0
    assert payload["wiki"]["raw_notes"] == 1, "the merged note now waits for compile in home"


@needs_git
def test_status_reports_not_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    state.header["home"] = (tmp_path / "elsewhere").as_posix()
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert payload["home_ok"] is False
    with pytest.raises(rs.RoadmapError, match="not home"):
        rs.require_home(state, home)


@needs_git
def test_cli_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    out = run_cli(home, "tick", "keys")
    assert out.returncode == 0, out.stdout
    assert rs.load_state(home, None).gates[0]["ticked"] == "yes"
    assert run_cli(home, "tick", "nope").returncode == 1
    git(home, "add", "docs")
    git(home, "commit", "-q", "-m", "state")
    state_file = home / "docs" / "roadmap" / "demo.md"
    before = state_file.read_text(encoding="utf-8")
    out = run_cli(home, "status")
    assert out.returncode == 0, out.stdout
    assert "map_written" not in json.loads(out.stdout)
    assert git(home, "status", "--porcelain") == ""  # plain status writes nothing
    assert state_file.read_text(encoding="utf-8") == before
    out = run_cli(home, "status", "--write-map")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout)["map_written"] is True
    assert rs.load_state(home, None).sections["Map"].startswith("```mermaid")
    out = run_cli(home, "status", "--write-map")
    assert json.loads(out.stdout)["map_written"] is False


def test_heartbeat_age_none_without_signals(tmp_path: Path) -> None:
    assert rs.heartbeat_age(tmp_path / "missing", "api") is None
    assert rs.heartbeat_age(tmp_path / "missing", "api", started="2020-01-01T00:00") > 60
    assert rs.heartbeat_age(tmp_path / "missing", "api", started=datetime.now().strftime("%Y-%m-%dT%H:%M")) <= 1


OLD_GIT_DATES = {"GIT_AUTHOR_DATE": "2020-01-01T00:00:00", "GIT_COMMITTER_DATE": "2020-01-01T00:00:00"}


def set_mtime(path: Path, stamp: float) -> None:
    os.utime(path, (stamp, stamp))


def backdate_tree(top: Path, stamp: float) -> None:
    """Every file and folder under `top` (and `top` itself), outside `.git`, gets mtime `stamp`."""
    for folder, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            set_mtime(Path(folder) / name, stamp)
        set_mtime(Path(folder), stamp)


def mtimes_under(top: Path) -> dict[str, int]:
    """mtime_ns of every file and folder under `top`, `.git` included."""
    found = {".": top.stat().st_mtime_ns}
    for folder, dirs, files in os.walk(top):
        for name in dirs + files:
            path = Path(folder) / name
            found[path.relative_to(top).as_posix()] = path.stat().st_mtime_ns
    return found


def idle_worktree(tmp_path: Path) -> tuple[Path, float]:
    """A repository whose every sign of life is 600 minutes old at the returned `now`
    (minute-aligned): one 2020 commit, an old checklist, tracked files under folders, and a
    committed `.gitignore` for `*.log` and `build/`."""
    now = float(int(time.time()) // 60 * 60)
    wt = tmp_path / "wt"
    wt.mkdir()
    git(wt, "init", "-q")
    git(wt, "config", "user.email", "t@example.com")
    git(wt, "config", "user.name", "t")
    git(wt, "config", "core.autocrlf", "false")
    tracked = {
        "src/app.py": "print(1)\n", "src/name.py": "x = 1\n", "src/deep/old.py": "y = 2\n",
        "a b é.txt": "hi\n", ".gitignore": "*.log\nbuild/\n",
    }
    for rel, text in tracked.items():
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text(text, encoding="utf-8")
    git(wt, "add", "-A")
    subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("model: test\n- [ ] task 1\n", encoding="utf-8")
    backdate_tree(wt, now - 600 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 600
    return wt, now


@needs_git
def test_heartbeat_age_counts_untracked_file(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    notes = wt / "notes.txt"
    notes.write_text("draft\n", encoding="utf-8")
    set_mtime(notes, now - 7 * 60)
    set_mtime(wt, now - 600 * 60)  # the folder's own change time is not what counts
    assert rs.heartbeat_age(wt, "api", now) == 7


@needs_git
def test_heartbeat_age_counts_file_in_untracked_folder(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    module = wt / "newpkg" / "sub" / "mod.py"
    module.parent.mkdir(parents=True)
    module.write_text("z = 3\n", encoding="utf-8")
    set_mtime(module, now - 5 * 60)
    for folder in (wt / "newpkg" / "sub", wt / "newpkg", wt):  # editing a nested file leaves its folders old
        set_mtime(folder, now - 600 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 5


@needs_git
def test_heartbeat_age_counts_modified_tracked_file(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    app = wt / "src" / "app.py"
    app.write_text("print(2)\n", encoding="utf-8")
    set_mtime(app, now - 3 * 60)
    assert git(wt, "ls-files", "-m") == "src/app.py"
    assert rs.heartbeat_age(wt, "api", now) == 3


@needs_git
def test_heartbeat_age_counts_a_path_with_a_space_and_a_non_ascii_letter(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    tracked = wt / "a b é.txt"
    tracked.write_text("changed\n", encoding="utf-8")
    set_mtime(tracked, now - 9 * 60)
    assert git(wt, "-c", "core.quotePath=true", "ls-files", "-m") =='"a b \\303\\251.txt"', "git quotes the name in its plain output"
    assert rs.heartbeat_age(wt, "api", now) == 9
    untracked = wt / "dossier é" / "note ü.txt"
    untracked.parent.mkdir()
    untracked.write_text("new\n", encoding="utf-8")
    set_mtime(untracked, now - 4 * 60)
    set_mtime(untracked.parent, now - 600 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 4


@needs_git
def test_heartbeat_age_counts_deleted_tracked_file(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    shutil.rmtree(wt / "src" / "deep")  # the listed path and its own folder are gone: src is the nearest
    set_mtime(wt / "src", now - 6 * 60)
    set_mtime(wt, now - 600 * 60)
    assert "src/deep/old.py" in git(wt, "ls-files", "-m").splitlines()
    assert rs.heartbeat_age(wt, "api", now) == 6
    (wt / "src" / "app.py").unlink()
    set_mtime(wt / "src", now - 2 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 2


@needs_git
def test_heartbeat_age_counts_rename(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    (wt / "src" / "name.py").rename(wt / "src" / "renamed.py")
    assert (wt / "src" / "renamed.py").stat().st_mtime == now - 600 * 60, "a rename keeps the file's old mtime"
    set_mtime(wt / "src", now - 8 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 8


@needs_git
def test_heartbeat_age_ignores_ignored_file(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    log = wt / "debug.log"
    log.write_text("noise\n", encoding="utf-8")
    out = wt / "build" / "out.bin"
    out.parent.mkdir()
    out.write_bytes(b"\0")
    for path in (log, out, out.parent):
        set_mtime(path, now - 60)
    assert rs.heartbeat_age(wt, "api", now) == 600
    kept = wt / "debug.txt"  # the same fresh change on a file git does not ignore moves the age
    kept.write_text("noise\n", encoding="utf-8")
    set_mtime(kept, now - 60)
    assert rs.heartbeat_age(wt, "api", now) == 1


def unstaged_listing(wt: Path) -> str:
    """What `git ls-files -m -o` alone shows: a staged change is not in it."""
    return git(wt, "ls-files", "-m", "-o", "--exclude-standard")


@needs_git
def test_heartbeat_age_counts_a_staged_new_file(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    fresh = wt / "src" / "fresh.py"
    fresh.write_text("w = 4\n", encoding="utf-8")
    set_mtime(fresh, now - 6 * 60)
    set_mtime(wt / "src", now - 600 * 60)
    git(wt, "add", "src/fresh.py")
    assert "src/fresh.py" not in unstaged_listing(wt), "staged: no longer untracked"
    assert rs.heartbeat_age(wt, "api", now) == 6


@needs_git
def test_heartbeat_age_does_not_jump_when_an_edit_is_staged(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    app = wt / "src" / "app.py"
    app.write_text("print(3)\n", encoding="utf-8")
    set_mtime(app, now - 5 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 5
    git(wt, "add", "src/app.py")
    assert "src/app.py" not in unstaged_listing(wt), "staged: no longer modified"
    assert rs.heartbeat_age(wt, "api", now) == 5


@needs_git
def test_heartbeat_age_counts_git_mv_and_git_rm(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    git(wt, "mv", "src/name.py", "src/moved.py")
    set_mtime(wt / "src" / "moved.py", now - 4 * 60)  # the new name's own time
    set_mtime(wt / "src", now - 600 * 60)
    assert unstaged_listing(wt).splitlines() == ["tasks/roadmap/api.md"], "only the checklist is unstaged"
    assert rs.heartbeat_age(wt, "api", now) == 4
    git(wt, "rm", "-q", "src/deep/old.py")  # git removes the emptied folder too: src is the nearest
    assert not (wt / "src" / "deep").exists()
    set_mtime(wt / "src", now - 2 * 60)
    assert unstaged_listing(wt).splitlines() == ["tasks/roadmap/api.md"]
    assert rs.heartbeat_age(wt, "api", now) == 2


@needs_git
def test_heartbeat_probe_never_writes_the_worktree_index(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    (wt / "src").mkdir()
    for name in ("a.py", "b.py"):
        (wt / "src" / name).write_text("x = 1\n", encoding="utf-8")
    git(wt, "add", "src")
    subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    (wt / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    git(wt, "add", "src/a.py")  # staged
    (wt / "src" / "b.py").write_text("x = 3\n", encoding="utf-8")  # modified
    (wt / "notes.txt").write_text("draft\n", encoding="utf-8")  # untracked
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("model: test\n", encoding="utf-8")
    start = float(int(time.time()) // 60 * 60)
    backdate_tree(wt, start - 30 * 60)  # every stat now differs from the index: a refresh would rewrite it
    index = Path(git(wt, "rev-parse", "--git-path", "index"))
    index = (index if index.is_absolute() else wt / index).resolve()
    assert index.is_file() and wt.resolve() not in index.parents, "a linked worktree's index lives in the main repo"
    content, written = index.read_bytes(), index.stat().st_mtime_ns
    ages = [rs.heartbeat_age(wt, "api", start + poll * 60) for poll in range(20)]
    assert ages == list(range(30, 50)), ages
    assert index.read_bytes() == content and index.stat().st_mtime_ns == written


@needs_git
def test_heartbeat_age_keeps_growing_over_twenty_polls_of_an_idle_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    base_sha = git(home, "rev-parse", "origin/main")
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    rs.save_state(state)
    (wt / "src").mkdir()
    (wt / "src" / "gone.py").write_text("x = 1\n", encoding="utf-8")
    git(wt, "add", "src/gone.py")
    subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    # something for the probe to stat: an untracked file, a modified tracked file, a deleted one
    (wt / "src" / "gone.py").unlink()
    (wt / "README.md").write_text("edited\n", encoding="utf-8")
    (wt / "scratch").mkdir()
    (wt / "scratch" / "notes.txt").write_text("draft\n", encoding="utf-8")
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("model: test\n- [ ] task 1\n", encoding="utf-8")
    start = float(int(time.time()) // 60 * 60)
    backdate_tree(wt, start - 50 * 60)
    assert sorted(rs.gs.dirty_paths(wt)) == ["README.md", "scratch/notes.txt", "src/gone.py", "tasks/roadmap/api.md"]
    before = mtimes_under(wt)
    slices: dict[str, dict[str, Any]] = {}
    ages: list[int] = []
    for poll in range(20):
        now = start + poll * 60
        rs.watch_once(home, None, slices, now=now)
        item = next(s for s in rs.gather_status(home, None, None, use_gh=False, now=now)["slices"] if s["id"] == "api")
        rs.gs.dirty_paths(wt)  # pr-check's `git status --porcelain --untracked-files=all`
        ages.append(item["age_min"])
    assert ages == list(range(50, 70)), ages
    assert mtimes_under(wt) == before, "looking changed a file or folder under the worktree"


def write_checklist(wt: Path, text: str, written: float) -> Path:
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.write_text(text, encoding="utf-8")
    set_mtime(checklist, written)
    return checklist


def iso_minute(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%dT%H:%M")


@needs_git
def test_busy_until_holds_the_age_at_zero(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    write_checklist(wt, "model: test\n- [ ] task 1\n", now - 10 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 10
    write_checklist(wt, f"model: test\n- [ ] task 1\nbusy-until: {iso_minute(now + 30 * 60)}\n", now - 10 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 0
    assert rs.heartbeat_age(wt, "api", now + 29 * 60) == 0


@needs_git
def test_busy_until_end_counts_as_a_sign_of_life(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    write_checklist(wt, f"model: test\nbusy-until: {iso_minute(now - 5 * 60)}\n", now - 20 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 5, "the hold ended 5 minutes ago"
    write_checklist(wt, f"model: test\nbusy-until: {iso_minute(now + 30 * 60)}\n", now - 10 * 60)
    assert rs.heartbeat_age(wt, "api", now + 29 * 60) == 0
    assert rs.heartbeat_age(wt, "api", now + 30 * 60) == 0
    assert rs.heartbeat_age(wt, "api", now + 31 * 60) == 1, "past the minute, counted from the hold's end"
    write_checklist(wt, "model: test\nbusy-until: soon\n", now - 10 * 60)  # malformed: no hold, no stamp, no error
    assert rs.heartbeat_age(wt, "api", now) == 10
    # a real sign of life newer than the hold's end wins over it
    write_checklist(wt, f"model: test\nbusy-until: {iso_minute(now - 30 * 60)}\n", now - 40 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 30
    edit_file(wt, now - 12 * 60)
    assert rs.heartbeat_age(wt, "api", now) == 12


@needs_git
def test_busy_until_capped_at_120_minutes_after_the_checklist_write(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    written = now - 130 * 60
    write_checklist(wt, f"model: test\nbusy-until: {iso_minute(now + 60 * 60)}\n", written)
    assert rs.heartbeat_age(wt, "api", written + 119 * 60) == 0
    assert rs.heartbeat_age(wt, "api", written + 121 * 60) == 1, "the hold ended at the cap, not at its minute"
    assert rs.heartbeat_age(wt, "api", now) == 10


@needs_git
def test_busy_until_is_read_with_markdown_around_it(tmp_path: Path) -> None:
    wt, now = idle_worktree(tmp_path)
    until = iso_minute(now + 30 * 60)
    held = [
        f"busy-until: {until}",
        f"`busy-until: {until}`",
        f"busy-until: `{until}`",
        f"- busy-until: {until}",
        f"* busy-until: {until}",
        f"1. busy-until: {until}",
        f"- [ ] busy-until: {until}",
        f"- [x] busy-until: {until}",
        f"- [ ] `busy-until: {until}`",
        f"**busy-until:** {until}",
        f"- **busy-until**: `{until}`",
        f"busy-until: {until} (full suite, about 25 minutes)",
        f"busy-until: {until}:00",
        f"busy-until: {until}:00.000",
        f"busy-until: {until}.",
        f"busy-until: {until}, then the docs",
        f"busy-until: {until} - pytest plugins",
        f"   busy-until:{until}   ",
        f"Busy-Until: {until}",
    ]
    for line in held:
        write_checklist(wt, f"model: test\n- [ ] task 1\n{line}\n", now - 10 * 60)
        assert rs.heartbeat_age(wt, "api", now) == 0, line
    # not the line: prose that mentions it, and a minute in any other form (an offset without
    # its colon, a lowercase `z`, a fraction of a minute, a space for the `T`, no minute)
    not_held = [
        f"- [ ] task 2: write busy-until: {until} before the suite",
        f"busy-until: {until}+0100",
        f"busy-until: {until}z",
        f"busy-until: {until}+01:00:00",
        f"busy-until: {until}.5",
        f"busy-until: {until.replace('T', ' ')}",
        f"busy-until: {until[:-3]}",
        "busy-until: soon",
    ]
    for line in not_held:
        write_checklist(wt, f"model: test\n- [ ] task 1\n{line}\n", now - 10 * 60)
        assert rs.heartbeat_age(wt, "api", now) == 10, line
    # one fixed form, read as local time, the same on every Python version (no fromisoformat)
    assert rs._minute_stamp(until) == datetime.strptime(until, "%Y-%m-%dT%H:%M").timestamp()
    assert rs._minute_stamp(f"{until}:00") is None and rs._minute_stamp(f"{until}Z") is None
    assert rs.BUSY_UNTIL_RE.match(f"busy-until: {until}:59").group(1) == until, "seconds are dropped"
    # a UTC or offset minute, written right, holds until that instant, whatever this machine's zone
    target = now + 30 * 60

    def written_in(offset_min: int, suffix: str, seconds: str = "") -> str:
        zone = timezone(timedelta(minutes=offset_min))
        return datetime.fromtimestamp(target, zone).strftime("%Y-%m-%dT%H:%M") + seconds + suffix

    zoned = [
        written_in(0, "Z"), written_in(0, "Z", ":00"), written_in(60, "+01:00"),
        written_in(-300, "-05:00", ":00"), written_in(330, "+05:30"), written_in(0, "+00:00"),
    ]
    for value in zoned:
        match = rs.BUSY_UNTIL_RE.match(f"- [ ] busy-until: `{value}`")
        assert match is not None, value
        assert rs._minute_stamp(match.group(1), match.group(2) or "") == target, value
        write_checklist(wt, f"model: test\n- [ ] task 1\nbusy-until: {value}\n", now - 10 * 60)
        assert rs.heartbeat_age(wt, "api", now) == 0, value
        assert rs.heartbeat_age(wt, "api", target - 60) == 0, value
        assert rs.heartbeat_age(wt, "api", target + 60) == 1, value  # past the instant: counted from it
    assert rs._minute_stamp("2026-11-27T15:30", "Z") == datetime(2026, 11, 27, 15, 30, tzinfo=timezone.utc).timestamp()
    assert rs._minute_stamp("2026-11-27T15:30", "+24:00") is None and rs._minute_stamp("2026-11-27T15:30", "+01:60") is None


ODD_YEARS = ("1900-01-01T00:00", "0226-11-27T15:30", "1969-12-31T23:00", "9999-12-31T23:59")


@needs_git
def test_a_stamp_the_platform_cannot_convert_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Windows refuses to convert these years to epoch seconds (OSError); POSIX converts them.
    # Either way no stamp raises, and the age follows from whether the platform converted it.
    for stamp in ODD_YEARS:
        rs._iso_stamp(stamp)
        rs._minute_stamp(stamp)
    wt, now = idle_worktree(tmp_path)
    written = now - 600 * 60
    for stamp in ODD_YEARS:
        # a busy-until on a checklist written 600 minutes ago: past its cap, no hold anywhere.
        # A converted minute's hold ended at its cap (9999: 480 minutes ago) or before the
        # write (the past years); an unconverted one is no hold and no stamp.
        write_checklist(wt, f"model: test\nbusy-until: {stamp}\n", written)
        converted = rs._minute_stamp(stamp)
        end = None if converted is None else min(converted, written + rs.BUSY_UNTIL_CAP_S)
        expected = 600 if end is None or end <= written else int((now - end) // 60)
        assert rs.heartbeat_age(wt, "api", now) == expected, stamp
        # a `started` stamp: never an error; a past one never lowers the age
        assert isinstance(rs.heartbeat_age(wt, "api", now, started=stamp), int), stamp
    for stamp in ODD_YEARS[:3]:
        write_checklist(wt, f"model: test\nbusy-until: {stamp}\n", written)
        assert rs.heartbeat_age(wt, "api", now, started=stamp) == 600, stamp
    # through status, watch and dispatch: the row's `started` and the checklist line both odd
    private_temp(tmp_path, monkeypatch)
    home, swt, _state, _t0 = watched_slice(tmp_path / "status", monkeypatch, "45m")
    checklist = swt / "tasks" / "roadmap" / "api.md"
    for stamp in ("1900-01-01T00:00", "9999-12-31T23:59"):
        _set(home, "api", f"started={stamp}")
        checklist.write_text(f"model: test\n- [ ] task 1\nbusy-until: {stamp}\n", encoding="utf-8")
        assert isinstance(rs.heartbeat_age(swt, "api", time.time(), started=stamp), int), stamp
        out = run_cli(home, "status", "--no-gh")
        assert out.returncode == 0, out.stdout + out.stderr
        assert _api(json.loads(out.stdout))["status"] == "building", stamp
        watched = run_cli(home, "watch", "--interval", "1", "--once", "--reset")
        assert watched.returncode == 0 and "error" not in watched.stdout, watched.stdout + watched.stderr
        plan = rs.next_dispatch(rs.load_state(home, None), rs.gather_status(home, None, None, use_gh=False), home)
        assert plan["building"] == ["api"], stamp


# --------------------------------------------------------------------------
# maps
# --------------------------------------------------------------------------


def status_payload(**over: Any) -> dict[str, Any]:
    base = {
        "slug": "demo", "status": "running", "trunk": "dev", "home": "/h",
        "merge_policy": "per-slice", "integration_branch": "none",
        "slices": [
            {"id": "api", "status": "building", "flags": [], "age_min": 12, "branch": "feature/api",
             "pr_number": 12, "depends-on": "", "lane": "repo", "deps_merged": True},
            {"id": "ui", "status": "queued", "flags": [], "age_min": None, "branch": "",
             "pr_number": None, "depends-on": "api", "lane": "repo", "deps_merged": False},
            {"id": "docs", "status": "parked", "flags": [], "age_min": None, "branch": "",
             "pr_number": None, "depends-on": "", "lane": "parked", "deps_merged": True},
        ],
        "gates": [
            {"id": "keys", "lane": "manual", "blocks": "api", "open": True},
            {"id": "infra", "lane": "other:infra", "blocks": "", "open": True},
        ],
    }
    base.update(over)
    return base


def test_render_ascii_map() -> None:
    text = rs.render_ascii_map(status_payload())
    assert text.splitlines()[0] == "main (deploys)"
    assert text.splitlines()[1] == "└─ dev (trunk)"
    assert "├─ api      building 12m    feature/api  PR #12" in text
    assert "├─ ui       queued          waits: api" in text
    assert "└─ docs     parked" in text
    assert text.splitlines()[-1] == "gates: keys [ ] manual -> api · infra [ ] other:infra"


def test_render_ascii_map_trunk_is_main_and_integrate() -> None:
    text = rs.render_ascii_map(status_payload(trunk="main"))
    assert text.splitlines()[0] == "main (trunk, deploys)"
    text = rs.render_ascii_map(status_payload(merge_policy="integrate", integration_branch="feature/integrate-demo"))
    assert "feature/integrate-demo (integration)" in text


def test_render_ascii_map_flags_waits_and_gate_union() -> None:
    payload = status_payload()
    payload["slices"][0]["flags"] = ["stale"]
    payload["slices"][1]["deps_merged"] = True  # waiting on concurrency, not on a dependency
    payload["gates"][0] = {"id": "keys", "lane": "manual", "blocks": "api", "handoff-blocks": "ui", "open": False}
    text = rs.render_ascii_map(payload)
    assert "├─ api      building 12m stale feature/api  PR #12" in text
    assert "   ├─ ui       queued" in text.splitlines() and "waits" not in text
    assert "keys [x] manual -> api, ui" in text


def test_render_mermaid_map() -> None:
    text = rs.render_mermaid_map(status_payload())
    assert text.startswith("```mermaid\nflowchart LR\n")
    assert '  api["api · building · 12m"]' in text
    assert "  trunk -->|cut| api" in text and "  api -->|PR| trunk" in text
    assert "  api -.->|dep| ui" in text
    assert "  keys -.->|blocks| api" in text
    assert '  docs["docs · parked"]' in text and "trunk -->|cut| docs" not in text
    assert text.rstrip().endswith("```")
    payload = status_payload()
    payload["trunk"] = "dev"
    text = rs.render_mermaid_map(payload)
    assert '  trunk -->|"/roadmap:done"| main' in text, "one command closes a roadmap"


def test_render_mermaid_map_safe_node_ids() -> None:
    payload = status_payload()
    payload["slices"][0]["id"] = "end"
    payload["slices"][1]["id"] = "my-ui"
    payload["slices"][1]["depends-on"] = "end"
    payload["gates"][0]["blocks"] = "end"
    text = rs.render_mermaid_map(payload)
    assert '  n_end["end · building · 12m"]' in text
    assert '  my_ui["my-ui · queued"]' in text
    assert "  n_end -.->|dep| my_ui" in text
    assert "  keys -.->|blocks| n_end" in text


def test_write_map_section(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.write_map_section(state, status_payload())
    assert state.sections["Map"].startswith("```mermaid")
    assert rs.parse_state(rs.render_state(state)).sections["Map"] == state.sections["Map"]


@needs_git
def test_cli_map(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    make_state(home)
    out = run_cli(home, "map")
    assert out.returncode == 0, out.stdout
    maps = json.loads(out.stdout)
    assert maps["ascii"].splitlines()[:2] == ["main (deploys)", "└─ dev (trunk)"]
    assert maps["mermaid"].startswith("```mermaid")
    assert list(json.loads(run_cli(home, "map", "--ascii").stdout)) == ["ascii"]
    assert list(json.loads(run_cli(home, "map", "--mermaid").stdout)) == ["mermaid"]
    payload = json.loads(run_cli(home, "status").stdout)
    assert payload["merge_policy"] == "per-slice" and payload["integration_branch"] == "none"
    assert payload["map_ascii"] == maps["ascii"]


CLAUDE_MD = """# Project

## Build
- run the tests

## Roadmap sessions
- (permanent) The trunk is the branch `git config roadmap.trunk` names, main when unset. When the trunk is not main, never push, merge, or PR into main; `/roadgit:release`, or `/roadmap:done` by its rules, is the only path, and only on the user's own go.
- (permanent) Worktrees live under ~/worktrees, each at the path the state file names, one branch feature/<slice> each; never `EnterWorktree`, never Agent `isolation`.
- (permanent) Never print a secret value anywhere — not in a prompt, a transcript, a log, a raw note or a report. Check a key by name only: `grep -c '^KEY=' .env`.
- Roadmap demo: state in docs/roadmap/demo.md; home is /h.
- Slice leads open PRs against the trunk and never merge; the roadmap orchestrator merges.
- Under `docs/wiki/`, worktree and feature-branch sessions write raw notes only; pages are written by `/roadwiki:compile`, from the trunk checkout.
- Leads never edit TODOS.md or the repo's changelog, never touch another worktree or home, never ask the user. Blocked after three attempts: report.

## Other
- stays
"""


def test_rules_render_fills_placeholders() -> None:
    text = rs.rules_render("demo", "/h")
    assert text.startswith("## Roadmap sessions\n")
    assert "- Roadmap demo: state in docs/roadmap/demo.md; home is /h." in text
    assert "$" not in text


def test_rules_check_clean_and_drift() -> None:
    assert rs.rules_check(CLAUDE_MD, "demo", "/h") == {
        "present": True, "permanent_ok": True, "missing": [], "extra": [], "drift": []
    }
    drifted = CLAUDE_MD.replace("never ask the user.", "ask the user when unsure.")
    report = rs.rules_check(drifted, "demo", "/h")
    assert report["present"] and report["permanent_ok"]
    assert len(report["missing"]) == 1 and len(report["extra"]) == 1 and report["drift"]
    broken = CLAUDE_MD.replace("never push, merge, or PR into main", "push to main when green")
    assert rs.rules_check(broken, "demo", "/h")["permanent_ok"] is False
    assert rs.rules_check("# nothing\n", "demo", "/h")["present"] is False


def test_rules_install_replaces_or_appends() -> None:
    installed = rs.rules_install("# Project\n\n## Build\n- x\n", "demo", "/h")
    assert installed.count("## Roadmap sessions") == 1 and installed.endswith("report.\n")
    replaced = rs.rules_install(CLAUDE_MD.replace("home is /h", "home is /old"), "demo", "/h")
    assert "home is /h." in replaced and "/old" not in replaced
    assert "## Other\n- stays" in replaced and replaced.count("## Roadmap sessions") == 1


def test_rules_retire_keeps_permanent_lines_only() -> None:
    retired = rs.rules_retire(CLAUDE_MD)
    section = retired[retired.index("## Roadmap sessions"):retired.index("## Other")]
    lines = [line for line in section.splitlines() if line.startswith("- ")]
    assert len(lines) == 3 and all("(permanent)" in line for line in lines)
    assert any("grep -c '^KEY=' .env" in line for line in lines), "the secrets rule outlives the roadmap"
    assert "## Other\n- stays" in retired
    assert rs.rules_retire("# none\n") == "# none\n"


def test_permanent_rules_are_the_three_template_lines() -> None:
    rules = rs.permanent_rules("demo", "/h")
    template = (rs.REFERENCES / "claude-md-section.md").read_text(encoding="utf-8")
    # the worktree line carries the configured location in place of its placeholder
    template = template.replace("$worktrees", rs.display_path(rs.worktrees_dir()))
    assert len(rules) == 3 and all(rule.startswith("(permanent)") and rule in template for rule in rules)
    assert "grep -c '^KEY=' .env" in rules[2] and "secret" in rules[2]
    assert rs.LEAD_REPO_BLOCK.template.count("the three permanent lines") == 1


@needs_git
def test_cli_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    assert json.loads(run_cli(home, "rules", "check").stdout)["present"] is False
    assert run_cli(home, "rules", "install").returncode == 0
    assert json.loads(run_cli(home, "rules", "check").stdout)["drift"] == []
    assert run_cli(home, "rules", "retire").returncode == 0
    text = (home / "CLAUDE.md").read_text(encoding="utf-8")
    assert text.count("(permanent)") == 3 and "Roadmap demo:" not in text


@needs_git
def test_cli_rules_keeps_crlf_and_needs_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    claude_md = home / "CLAUDE.md"
    claude_md.write_bytes(b"# Project\r\n\r\n## Build\r\n- x\r\n")
    assert run_cli(home, "rules", "install").returncode == 0
    raw = claude_md.read_bytes()
    assert b"## Roadmap sessions\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    assert json.loads(run_cli(home, "rules", "check").stdout)["drift"] == []
    assert json.loads(run_cli(home, "rules", "render").stdout)["section"].startswith("## Roadmap sessions\n")
    assert "rules install" in rs.load_state(home, None).sections["Log"]
    git(home, "add", "docs", "CLAUDE.md")
    git(home, "commit", "-q", "-m", "state")
    git(home, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "feature/x")
    out = run_cli(tmp_path / "wt", "rules", "install")
    assert out.returncode == 1 and "not home" in out.stdout


# --------------------------------------------------------------------------
# probe
# --------------------------------------------------------------------------

TODO_MD = """# TODOS

- [ ] Add public API
- [x] Old done item
- [ ] Move infra repo to a dev trunk (repo: example-org/infra)
- [ ] Dashboard UI
"""


def test_read_todo_items() -> None:
    items = rs.read_todo_items(TODO_MD)
    assert [(i["line"], i["done"]) for i in items] == [(3, False), (4, True), (5, False), (6, False)]
    assert items[0]["text"] == "Add public API"


def test_other_repo_mentions() -> None:
    assert rs.other_repo_mentions(TODO_MD) == ["Move infra repo to a dev trunk (repo: example-org/infra)"]


def test_detect_commands_node_and_python(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "build": "x"}}), encoding="utf-8")
    assert rs.detect_commands(tmp_path) == {"install": "npm ci", "checks": "npm test"}
    (tmp_path / "package.json").unlink()
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert rs.detect_commands(tmp_path) == {"install": "pip install -e .", "checks": "python -m pytest -q"}
    (tmp_path / "pyproject.toml").unlink()
    (tmp_path / "requirements.txt").write_text("pytest\n", encoding="utf-8")
    assert rs.detect_commands(tmp_path) == {"install": "pip install -r requirements.txt", "checks": "python -m pytest -q"}
    (tmp_path / "requirements.txt").unlink()
    assert rs.detect_commands(tmp_path) == {"install": "", "checks": ""}


def test_env_template_keys(tmp_path: Path) -> None:
    assert rs.env_template_keys(tmp_path) == {"path": "", "keys": []}
    (tmp_path / ".env.example").write_text("# c\nAPI_KEY=\nexport DB_URL=x\n\n", encoding="utf-8")
    assert rs.env_template_keys(tmp_path) == {"path": ".env.example", "keys": ["API_KEY", "DB_URL"]}


@needs_git
def test_gather_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    (home / "TODOS.md").write_text(TODO_MD, encoding="utf-8")
    git(home, "commit", "-q", "--allow-empty", "-m", "dev work")
    git(home, "push", "-q", "origin", "dev:dev")
    configured = tmp_path / "configured" / "worktrees"
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({"worktree_root": configured.as_posix()}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(settings_file))
    payload = rs.gather_probe(home, None)
    assert payload["trunk"] == "dev" and payload["trunk_configured"] is True
    assert payload["trunk_ahead_of_main"] == 1 and payload["main_ahead_of_trunk"] == 0
    assert payload["rules"]["present"] is False
    assert payload["todo"]["path"] == "TODOS.md" and len(payload["todo"]["items"]) == 4
    assert payload["home_path"].endswith("/worktrees/home/dev") and payload["home_exists"] is False
    assert payload["home_path"] == (configured / "home" / "dev").as_posix(), "home sits under the configured worktree_root"
    assert payload["existing_roadmaps"] == []


@needs_git
def test_gather_probe_lists_a_feature_branch_shadowed_by_a_tag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    git(home, "branch", "feature/api")
    git(home, "tag", "feature/api")
    assert rs.gather_probe(home, None)["feature_branches"] == ["feature/api"]


@needs_git
def test_gather_probe_trunk_is_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    payload = rs.gather_probe(home, None)
    assert payload["trunk"] == "main" and payload["home_path"] == home.resolve().as_posix()
    assert payload["todo"]["items"] == [] and payload["todo"]["path"] == ""


@needs_git
def test_gather_probe_reads_crlf_rules_and_roadmaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    section = rs.rules_render("<slug>", "<home>").replace("\n", "\r\n")
    (home / "CLAUDE.md").write_bytes(("# Project\r\n\r\n" + section).encode("utf-8"))
    make_state(home)
    payload = rs.gather_probe(home, None)
    assert payload["rules"]["present"] is True and payload["rules"]["permanent_ok"] is True
    assert payload["existing_roadmaps"] == ["demo"]


@needs_git
def test_probe_cli_todo_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    (home / "notes").mkdir()
    (home / "notes" / "todo.md").write_text(TODO_MD, encoding="utf-8")
    result = run_cli(home, "probe", "--todo", "notes/todo.md")
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["todo"]["path"] == "notes/todo.md"
    assert payload["todo"]["other_repos"] == ["Move infra repo to a dev trunk (repo: example-org/infra)"]
    missing = run_cli(home, "probe", "--todo", "nope.md")
    assert missing.returncode == 1 and "todo file not found" in json.loads(missing.stdout)["error"]


# --------------------------------------------------------------------------
# manifest
# --------------------------------------------------------------------------


def test_topo_order_and_cycles() -> None:
    assert rs.topo_order({"ui": ["api"], "api": [], "docs": ["ui"]}) == ["api", "ui", "docs"]
    assert rs.topo_order({"b": [], "a": []}) == ["b", "a"]
    with pytest.raises(rs.RoadmapError, match="cycle: a -> b -> a"):
        rs.topo_order({"a": ["b"], "b": ["a"]})


def test_topo_order_cycle_names_only_the_loop_and_ignores_outside_needs() -> None:
    with pytest.raises(rs.RoadmapError, match=r"cycle: a -> b -> a$"):
        rs.topo_order({"c": ["a"], "a": ["b"], "b": ["a"]})
    assert rs.topo_order({"ui": ["api", "parked-thing"], "api": []}) == ["api", "ui"]


@pytest.mark.parametrize(
    "a,b,expected",
    [
        ("src/api/**", "src/api/routes.py", True),
        ("src/api/**", "src/ui/**", False),
        ("src/**", "src/api/**", True),
        ("README.md", "README.md", True),
        ("src/api.py", "src/api", False),
    ],
)
def test_paths_overlap(a: str, b: str, expected: bool) -> None:
    assert rs.paths_overlap(a, b) is expected


@pytest.mark.parametrize(
    "path,expected",
    [("tasks/roadmap/api.md", True), ("tasks", True), ("TODOS.md", True), ("AGENT_CHANGELOG.md", True), ("CHANGELOG.md", True), ("docs/CHANGELOG.md", False),
     ("docs/roadmap/demo.md", True), ("todos.md", False), ("docs/plans/api.md", False), ("src/tasks.py", False),
     ("docs/wiki/raw/2026-10-13-api-pipeline.md", True), ("docs/wiki", True),
    ],
)
def test_is_bookkeeping(path: str, expected: bool) -> None:
    assert rs.is_bookkeeping(path) is expected


def test_wiki_facts_counts_uncompiled_raw_notes(tmp_path: Path) -> None:
    assert rs.wiki_facts(tmp_path) == {"present": False, "raw_notes": 0}
    raw = tmp_path / "docs" / "wiki" / "raw"
    (raw / "archive").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    (raw / "README.md").write_text("mailbox\n", encoding="utf-8")
    (raw / "2026-10-13-api-pipeline.md").write_text("note\n", encoding="utf-8")
    (raw / "2026-10-13-ui-forms.md").write_text("note\n", encoding="utf-8")
    (raw / "archive" / "2026-10-01-api-old.md").write_text("filed\n", encoding="utf-8")
    assert rs.wiki_facts(tmp_path) == {"present": True, "raw_notes": 2}


def _roadwiki_at(monkeypatch: pytest.MonkeyPatch, folder: Path) -> Path:
    """The roadwiki plugin resolves to `folder` (created); its compile script is not written."""
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADWIKI", str(folder))
    return folder / "scripts" / "wiki_compile.py"


def test_wiki_script_path_reads_the_roadwiki_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _roadwiki_at(monkeypatch, tmp_path / "plugin")
    assert rs.wiki_script_path("wiki_compile.py") == plugin
    assert rs.wiki_compile_script() == ""
    plugin.parent.mkdir(parents=True)
    plugin.write_text("# stub\n", encoding="utf-8")
    assert rs.wiki_compile_script() == plugin.as_posix()
    assert rs.wiki_script_path("wiki_init.py") == plugin.parent / "wiki_init.py"
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADWIKI", str(tmp_path / "missing-plugin"))
    with pytest.raises(rs.PluginMissing, match="roadwiki plugin is not installed"):
        rs.wiki_compile_script()
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADWIKI", str(Path(__file__).resolve().parents[2] / "roadwiki"))
    assert Path(rs.wiki_compile_script()).is_file(), "this checkout's roadwiki has its compile script"


def test_build_file_matrix_excludes_bookkeeping() -> None:
    handoffs = {
        "api": {"files_owned": ["src/api/**", "tasks/roadmap/api.md", "TODOS.md", "src/shared.py"]},
        "ui": {"files_owned": ["src/ui/**", "docs/roadmap/demo.md", "src/shared.py"]},
    }
    matrix = rs.build_file_matrix(handoffs)
    assert matrix == {"src/api/**": ["api"], "src/shared.py": ["api", "ui"], "src/ui/**": ["ui"]}
    assert rs.choose_merge_policy(handoffs) == "integrate"
    assert rs.choose_merge_policy({"a": {"files_owned": ["x"]}, "b": {"files_owned": ["y"]}}) == "per-slice"


def _owns(**paths: str) -> dict[str, dict[str, Any]]:
    return {sid: {"files_owned": owned.split(", ")} for sid, owned in paths.items()}


def test_merge_policy_counts_only_unordered_overlaps() -> None:
    # every pair sharing a path ordered by depends-on: the edits are serial, each slice merges on its own
    assert rs.choose_merge_policy(_owns(a="src/x.py", b="src/x.py"), {}, {"b": ["a"]}) == "per-slice", "direct"
    chain = _owns(a="src/x.py", b="src/b.py", c="src/x.py")
    assert rs.choose_merge_policy(chain, {}, {"b": ["a"], "c": ["b"]}) == "per-slice", "A before B before C orders A and C"
    # one sharing pair the chain leaves unordered: b and c could build at the same time
    partly = _owns(a="src/x.py", b="src/x.py", c="src/x.py")
    assert rs.choose_merge_policy(partly, {}, {"b": ["a"], "c": ["a"]}) == "integrate"
    assert rs.choose_merge_policy(_owns(a="src/x.py", b="src/x.py"), {}, {}) == "integrate", "unchained"
    assert rs.choose_merge_policy(_owns(a="src/a/**", b="src/b/**"), {}, {}) == "per-slice", "no overlap"
    # a matrix row is not a pair: b and c both overlap a's glob, never each other
    fan = _owns(a="src/**", b="src/x.py", c="src/y.py")
    assert rs.choose_merge_policy(fan, {}, {"b": ["a"], "c": ["a"]}) == "per-slice"
    assert rs.overlap_pairs(fan) == [("a", "b"), ("a", "c")]
    # other-repo slices never count, as a sharer or as an unordered pair; they do order a chain
    assert rs.choose_merge_policy(_owns(a="src/x.py", o="src/x.py"), {"o": "oth"}, {}) == "per-slice"
    through = _owns(a="src/x.py", o="lib/y.py", c="src/x.py")
    assert rs.choose_merge_policy(through, {"o": "oth"}, {"o": ["a"], "c": ["o"]}) == "per-slice"
    assert rs.overlap_pairs(_owns(a="src/x.py, TODOS.md", b="TODOS.md")) == [], "bookkeeping files never count"


def test_build_file_matrix_glob_overlap_counts() -> None:
    matrix = rs.build_file_matrix({"api": {"files_owned": ["src/api/**"]}, "ui": {"files_owned": ["src/api/client.py"]}})
    assert matrix["src/api/client.py"] == ["api", "ui"]


# ---------------------------------------------------------------- the repo's changelog file


def test_changelog_file_detects_either_name_and_creates_none(tmp_path: Path) -> None:
    assert rs.changelog_file(tmp_path) is None
    (tmp_path / "changelog.md").write_text("x\n", encoding="utf-8")
    assert rs.changelog_file(tmp_path) is None, "only the exact spelling counts"
    (tmp_path / "changelog.md").unlink()
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    assert rs.changelog_file(tmp_path) == "CHANGELOG.md"
    (tmp_path / "AGENT_CHANGELOG.md").write_text("# Log\n", encoding="utf-8")
    assert rs.changelog_file(tmp_path) == "CHANGELOG.md", "both: CHANGELOG.md wins"
    (tmp_path / "CHANGELOG.md").unlink()
    assert rs.changelog_file(tmp_path) == "AGENT_CHANGELOG.md", "the only one present"
    (tmp_path / "AGENT_CHANGELOG.md").unlink()
    (tmp_path / "CHANGELOG.md").mkdir()
    assert rs.changelog_file(tmp_path) is None, "a folder is no changelog file"
    assert [p.name for p in tmp_path.iterdir()] == ["CHANGELOG.md"], "detection creates nothing"


def test_both_changelog_names_are_protected() -> None:
    matrix = rs.build_file_matrix({
        "api": {"files_owned": ["src/api/**", "CHANGELOG.md"]},
        "ui": {"files_owned": ["src/ui/**", "AGENT_CHANGELOG.md", "CHANGELOG.md"]},
    })
    assert matrix == {"src/api/**": ["api"], "src/ui/**": ["ui"]}, "neither name makes two slices collide"
    assert "TODOS.md or the repo's changelog, never touch" in rs.rules_render("demo", "/h")
    kickoff = (rs.REFERENCES / "lead-kickoff.md").read_text(encoding="utf-8")
    assert "the repo's changelog or" in kickoff and "CHANGELOG" not in kickoff


def _tail_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *changelogs: str) -> Path:
    """Home at tail step 7: CLAUDE.md, TODOS.md and the given changelog files committed, each
    then changed, and the state file changed, as steps 2 to 6 leave them."""
    home = _fix_home(tmp_path, monkeypatch)
    for name in ("CLAUDE.md", "TODOS.md", *changelogs):
        _write(home, name, f"# {name}\n")
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Add the project files")
    for name in ("CLAUDE.md", "TODOS.md", *changelogs):
        _write(home, name, f"# {name}\nchanged at the tail\n")
    assert run_cli(home, "log", "merged").returncode == 0
    return home


def _close(home: Path, payload: dict[str, Any]) -> list[str]:
    """Run the printed `git add` and the closing commit; the paths that commit carries."""
    argv = shlex.split(payload["command"])
    assert argv[:3] == ["git", "add", "--"] and argv[3:] == payload["paths"]
    subprocess.run(argv, cwd=home, check=True, capture_output=True)
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    assert git(home, "log", "-1", "--format=%s") == "Update roadmap demo"
    return git(home, "show", "--name-only", "--format=", "HEAD").splitlines()


def _tail_paths(home: Path, *args: str) -> dict[str, Any]:
    result = run_cli(home, "tail", "paths", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@needs_git
def test_tail_closes_a_repo_with_no_changelog_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _tail_home(tmp_path, monkeypatch)
    old = subprocess.run(
        ["git", "add", "CLAUDE.md", "TODOS.md", "AGENT_CHANGELOG.md", "docs/roadmap"], cwd=home, capture_output=True,
    )
    assert old.returncode != 0, "the fixed list fails on the missing changelog file"
    assert rs.gather_probe(home, None)["changelog"] is None
    assert rs.gather_status(home, None, None, use_gh=False)["changelog"] is None
    payload = _tail_paths(home)
    assert payload["changelog"] is None and payload["skipped"] == []
    assert payload["paths"] == ["CLAUDE.md", "TODOS.md", "docs/roadmap"]
    assert sorted(_close(home, payload)) == ["CLAUDE.md", "TODOS.md", "docs/roadmap/demo.md"]
    assert not (home / "CHANGELOG.md").exists() and not (home / "AGENT_CHANGELOG.md").exists()


@needs_git
def test_tail_adds_a_changelog_md(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _tail_home(tmp_path, monkeypatch, "CHANGELOG.md")
    assert rs.gather_probe(home, None)["changelog"] == "CHANGELOG.md"
    assert rs.gather_status(home, None, None, use_gh=False)["changelog"] == "CHANGELOG.md"
    assert rs.is_bookkeeping("CHANGELOG.md")
    payload = _tail_paths(home)
    assert payload["changelog"] == "CHANGELOG.md"
    assert payload["paths"] == ["CLAUDE.md", "TODOS.md", "CHANGELOG.md", "docs/roadmap"]
    assert "CHANGELOG.md" in _close(home, payload)


@needs_git
def test_tail_with_both_names_adds_the_changelog_md(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _tail_home(tmp_path, monkeypatch, "CHANGELOG.md", "AGENT_CHANGELOG.md")
    assert rs.gather_status(home, None, None, use_gh=False)["changelog"] == "CHANGELOG.md"
    payload = _tail_paths(home)
    assert payload["changelog"] == "CHANGELOG.md"
    assert payload["paths"] == ["CLAUDE.md", "TODOS.md", "CHANGELOG.md", "docs/roadmap"]
    committed = _close(home, payload)
    assert "CHANGELOG.md" in committed and "AGENT_CHANGELOG.md" not in committed
    assert git(home, "status", "--porcelain") == "M AGENT_CHANGELOG.md", "the other file is the user's: left as it is"


@needs_git
def test_tail_adds_the_agent_changelog_when_it_is_the_only_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _tail_home(tmp_path, monkeypatch, "AGENT_CHANGELOG.md")
    payload = _tail_paths(home)
    assert payload["changelog"] == "AGENT_CHANGELOG.md"
    assert payload["paths"] == ["CLAUDE.md", "TODOS.md", "AGENT_CHANGELOG.md", "docs/roadmap"]
    assert "AGENT_CHANGELOG.md" in _close(home, payload)


@needs_git
def test_tail_paths_keeps_only_what_git_can_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    _write(home, ".gitignore", "TODOS.md\n")
    _write(home, "CLAUDE.md", "# Project\n")
    _write(home, "TODOS.md", "- [ ] ignored by the user\n")
    note = home / "docs" / "wiki" / "raw" / "2026-11-14-roadmap-demo-closing-notes.md"
    _write(home, note.relative_to(home).as_posix(), "note\n")
    payload = _tail_paths(home, "--note", note.as_posix())
    assert payload["paths"] == ["CLAUDE.md", "docs/roadmap", "docs/wiki/raw/2026-11-14-roadmap-demo-closing-notes.md"]
    assert payload["skipped"] == [{"path": "TODOS.md", "reason": "ignored"}]
    assert sorted(_close(home, payload)) == ["CLAUDE.md", "docs/wiki/raw/2026-11-14-roadmap-demo-closing-notes.md"]
    gone = _tail_paths(home, "--note", "docs/wiki/raw/never-written.md")
    assert {"path": "docs/wiki/raw/never-written.md", "reason": "missing"} in gone["skipped"]
    assert "docs/wiki/raw/never-written.md" not in gone["paths"]
    outside = run_cli(home, "tail", "paths", "--note", (tmp_path / "elsewhere.md").as_posix())
    assert outside.returncode == 1 and "is outside" in json.loads(outside.stdout)["error"]


UI_HANDOFF = HANDOFF.replace("- id: api", "- id: ui").replace("- depends-on: none", "- depends-on: api").replace(
    "- files-owned: src/api/**, tests/api/**", "- files-owned: src/ui/**"
).replace("- size: M", "- size: L").replace("- gates: keys", "- gates: none")


# ui also edits api's client: an overlap between the two
OVERLAP_UI_HANDOFF = UI_HANDOFF.replace("src/ui/**", "src/ui/**, src/api/client.py")


def unordered_overlap(state: rs.State, tmp_path: Path) -> None:
    """ui shares api's client and no longer depends on api: the two could build at the same time."""
    rs.slice_row(state, "ui")["depends-on"] = ""
    (tmp_path / "docs" / "plans" / "ui.md").write_text(
        OVERLAP_UI_HANDOFF.replace("- depends-on: api", "- depends-on: none"), encoding="utf-8"
    )


def planned_state(tmp_path: Path) -> rs.State:
    state = make_state(tmp_path)
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    (plans / "api.md").write_text(HANDOFF, encoding="utf-8")
    (plans / "ui.md").write_text(UI_HANDOFF, encoding="utf-8")
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.apply_set(state, "slice", "ui", ["plan=docs/plans/ui.md"])
    state.header["setup-checks"] = "npm test"
    return state


def test_build_manifest_fills_sections(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    state.header["concurrency"] = "auto"  # the fixture's triage set 2; a user-set value would win
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path), {"trunk": "dev"})
    assert payload["policy"] == "per-slice" and payload["order"] == ["api", "ui"]
    assert payload["contract_recommended"] == ["ui"]
    assert payload["contract"] == {"api": "no", "ui": "yes"} and payload["concurrency"] == 1
    assert rs.slice_row(state, "api")["contract"] == "no" and rs.slice_row(state, "ui")["contract"] == "yes"
    assert payload["worktree_count"] == 2 and state.header["integration-branch"] == "none"
    assert state.sections["Success criteria"].splitlines()[-1].startswith("- ui: ")
    assert payload["approval_line"] == (
        "Type `/roadmap:run` to create 2 worktrees and launch. That is the standing approval for the "
        "slice PRs into `dev`, and removing these 2 worktrees when merged.")
    assert payload["gates_open"] == ["keys", "infra"] and payload["slices_without_plan"] == ["docs"]
    assert state.header["status"] == "manifest"
    assert rs.slice_row(state, "ui")["size"] == "L" and rs.slice_row(state, "ui")["depends-on"] == "api"
    assert "| ui | api | 2 |" in state.sections["Dependency table"]
    assert "| src/ui/** | ui |" in state.sections["Shared-file matrix"]
    assert state.sections["Lanes"].splitlines()[0] == "repo: api, ui"
    assert state.sections["Lanes"].splitlines()[1] == "manual: keys, infra"
    assert "- [ ] keys (user) blocks: api — done when: key in .env" in state.sections["Pre-flight checklist"]
    assert rs.gate_row(state, "keys")["blocks"] == "api" and rs.gate_row(state, "keys")["handoff-blocks"] == "api"
    assert "- [ ] infra (user) blocks: done only — done when: infra on dev" in state.sections["Pre-flight checklist"]
    assert state.sections["Success criteria"].splitlines()[0] == "- checks: npm test"
    assert "- api: python -m pytest tests/api -q" in state.sections["Success criteria"]
    assert "manual smoke" not in state.sections["Success criteria"]
    assert rs.parse_state(rs.render_state(state)).sections == state.sections


def test_build_manifest_drops_placeholder_smoke(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    state.sections["Success criteria"] = "- checks: npm test\n- manual smoke: (fill in)"
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert "manual smoke" not in state.sections["Success criteria"]


def test_build_manifest_integrate_line(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    unordered_overlap(state, tmp_path)
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path), {"trunk": "dev"}, wiki=True)
    assert payload["policy"] == "integrate" and payload["worktree_count"] == 3
    assert payload["approval_line"] == (
        "Type `/roadmap:run` to create 3 worktrees and launch. That is the standing approval for the "
        "slice PRs into `dev`, the integration PR, the wiki compile, and removing these 3 worktrees when merged.")


def test_build_manifest_keeps_explicit_contract_and_running_status(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    unordered_overlap(state, tmp_path)
    rs.apply_set(state, "slice", "ui", ["contract=no"])
    state.header["status"] = "running"
    state.header["wave"] = "2"
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.slice_row(state, "ui")["contract"] == "no" and payload["contract"]["ui"] == "no"
    assert state.header["status"] == "running"
    assert state.header["integration-branch"] == "feature/integrate-demo-w2"
    assert payload["integration_branch"] == "feature/integrate-demo-w2"


def test_build_manifest_contract_from_external(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    (tmp_path / "docs" / "plans" / "api.md").write_text(HANDOFF + "- external: webhook\n", encoding="utf-8")
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert payload["contract"]["api"] == "yes" and rs.slice_row(state, "api")["contract"] == "yes"


def test_derive_concurrency_caps_at_four(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.header["concurrency"] = "auto"
    state.slices = [rs._blank_slice(id=f"s{i}", title=f"Slice {i}") for i in range(6)]
    assert rs.derive_concurrency(state) == 4 and rs.effective_concurrency(state) == 4
    state.slices = []
    assert rs.derive_concurrency(state) == 1, "no independent slice still allows one"
    state.slices = [rs._blank_slice(id=f"s{i}", title=f"Slice {i}") for i in range(6)]
    state.header["concurrency"] = "3"
    assert rs.effective_concurrency(state) == 3
    assert rs.next_dispatch(state, status_payload(slices=[], gates=[]), tmp_path)["slots"] == 3


def test_build_manifest_overlap_sets_integrate(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    unordered_overlap(state, tmp_path)
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert payload["policy"] == "integrate" and payload["overlaps"]["src/api/client.py"] == ["api", "ui"]
    assert state.header["integration-branch"] == "feature/integrate-demo"
    assert "| src/api/client.py | api, ui | ! |" in state.sections["Shared-file matrix"]


def test_build_manifest_chained_overlap_merges_per_slice(tmp_path: Path) -> None:
    # ui depends on api (triage row and handoff) and shares api's client: the edits are serial
    state = planned_state(tmp_path)
    (tmp_path / "docs" / "plans" / "ui.md").write_text(OVERLAP_UI_HANDOFF, encoding="utf-8")
    state.header["wave"] = "2"
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path), {"trunk": "dev"}, wiki=True)
    assert payload["policy"] == "per-slice" and payload["overlaps"]["src/api/client.py"] == ["api", "ui"]
    assert "| src/api/client.py | api, ui | ! |" in state.sections["Shared-file matrix"], "the matrix still marks it"
    assert state.header["merge-policy"] == "per-slice" and state.header["integration-branch"] == "none"
    assert payload["integration_branch"] == "none" and payload["wave_moves"] == []
    assert payload["worktree_counts"] == {"": 0}, "wave 2 holds no slice, and no integration worktree"
    state.header["wave"] = "1"
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path), {"trunk": "dev"}, wiki=True)
    assert payload["worktree_count"] == 2 and payload["worktree_counts"] == {"": 2}, "no integration worktree"
    assert payload["approval_line"] == (
        "Type `/roadmap:run` to create 2 worktrees and launch. That is the standing approval for the "
        "slice PRs into `dev`, the wiki compile, and removing these 2 worktrees when merged.")
    assert "manifest: policy per-slice" in state.sections["Log"]
    # the same manifest with the dependency dropped: the two could build at once
    unordered_overlap(state, tmp_path)
    assert rs.build_manifest(state, rs.load_handoffs(state, tmp_path))["policy"] == "integrate"


@needs_git
def test_per_slice_dependent_waits_for_the_merge_and_is_cut_from_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the fact the chained per-slice policy rests on: a dependent slice is not dispatched while
    # the slice it depends on is unmerged, and is then cut from the trunk that holds that merge
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = planned_state(home)
    (home / "docs" / "plans" / "ui.md").write_text(OVERLAP_UI_HANDOFF, encoding="utf-8")
    assert rs.build_manifest(state, rs.load_handoffs(state, home))["policy"] == "per-slice"
    rs.gate_row(state, "keys")["ticked"] = "yes"
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    base_sha = git(home, "rev-parse", "origin/dev")
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "origin/dev")
    (wt / "src" / "api").mkdir(parents=True)
    (wt / "src" / "api" / "client.py").write_text("API = 1\n", encoding="utf-8")
    git(wt, "add", ".")
    git(wt, "commit", "-q", "-m", "api work")
    api_head = git(wt, "rev-parse", "HEAD")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=True)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["api"]["status"] == "building"
    assert by_id["ui"]["status"] == "queued" and by_id["ui"]["deps_merged"] is False
    plan = rs.next_dispatch(state, payload, home)
    assert plan["dispatch"] == [] and plan["waiting"]["ui"] == "depends on api"
    # api's PR merges into the trunk
    git(home, "merge", "-q", "--no-ff", "feature/api", "-m", "Merge pull request #1 from feature/api")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, [], use_gh=True)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["api"]["status"] == "merged" and by_id["ui"]["status"] == "planned"
    ui = next(d for d in rs.next_dispatch(state, payload, home)["dispatch"] if d["id"] == "ui")
    assert ui["base_ref"] == "origin/dev" and ui["merge_in"] == []
    assert ui["base_sha"] == git(home, "rev-parse", "origin/dev") != base_sha
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", api_head, ui["base_sha"]], cwd=home)
    assert ancestor.returncode == 0, "ui is cut from a trunk that holds api's work"


def test_build_manifest_reconciles_handoff_gates(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    (tmp_path / "docs" / "plans" / "ui.md").write_text(UI_HANDOFF.replace("- gates: none", "- gates: infra"), encoding="utf-8")
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.gate_row(state, "infra")["blocks"] == ""            # triage column untouched
    assert rs.gate_row(state, "infra")["handoff-blocks"] == "ui"  # derived column carries it
    assert rs.gate_blocks(rs.gate_row(state, "infra")) == ["ui"]
    assert "- [ ] infra (user) blocks: ui" in state.sections["Pre-flight checklist"]
    # the slice is re-planned without the gate: the derived blocker drops off on the next run
    (tmp_path / "docs" / "plans" / "ui.md").write_text(UI_HANDOFF, encoding="utf-8")
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.gate_row(state, "infra")["handoff-blocks"] == ""
    assert "- [ ] infra (user) blocks: done only" in state.sections["Pre-flight checklist"]
    # moved to another slice: it follows
    (tmp_path / "docs" / "plans" / "api.md").write_text(HANDOFF.replace("- gates: keys", "- gates: keys, infra"), encoding="utf-8")
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.gate_row(state, "infra")["handoff-blocks"] == "api"
    (tmp_path / "docs" / "plans" / "ui.md").write_text(UI_HANDOFF.replace("- gates: none", "- gates: ghost"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="ghost"):
        rs.build_manifest(state, rs.load_handoffs(state, tmp_path))


def test_build_manifest_rejects_cycle_and_unknown_dep(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    (tmp_path / "docs" / "plans" / "api.md").write_text(HANDOFF.replace("- depends-on: none", "- depends-on: ui"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="cycle"):
        rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    (tmp_path / "docs" / "plans" / "api.md").write_text(HANDOFF.replace("- depends-on: none", "- depends-on: ghost"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="ghost"):
        rs.build_manifest(state, rs.load_handoffs(state, tmp_path))


def test_build_manifest_rejects_dependency_on_parked_slice(tmp_path: Path) -> None:
    # topo_order would skip the parked need, but deps_merged never turns true: ui queued forever
    state = planned_state(tmp_path)
    before = rs.render_state(state)
    (tmp_path / "docs" / "plans" / "ui.md").write_text(UI_HANDOFF.replace("- depends-on: api", "- depends-on: api, docs"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="slice ui depends on parked slice 'docs'.*park ui too or unpark docs"):
        rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.render_state(state) == before


def test_build_manifest_refusal_leaves_state_untouched(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    before = rs.render_state(state)
    (tmp_path / "docs" / "plans" / "api.md").write_text(HANDOFF.replace("- depends-on: none", "- depends-on: ui"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="cycle"):
        rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.render_state(state) == before


def test_build_manifest_rerun_keeps_values(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    rs.apply_set(state, "slice", "ui", ["contract=yes"])
    state.sections["Success criteria"] += "\n- manual smoke: open /dashboard, see data"
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert rs.slice_row(state, "ui")["contract"] == "yes"
    assert state.sections["Success criteria"].endswith("- manual smoke: open /dashboard, see data")


def test_build_manifest_rerun_adds_new_slice(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    state.slices.append(rs._blank_slice(id="jobs", title="Background jobs", wave="2", **{"depends-on": "api"}))
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert payload["order"] == ["api", "ui", "jobs"] and "jobs" in payload["slices_without_plan"]
    assert "| jobs | api | 3 |" in state.sections["Dependency table"]
    assert rs.slice_row(state, "ui")["size"] == "L"


@needs_git
def test_cli_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = planned_state(home)
    state.header["concurrency"] = "auto"
    rs.save_state(state)
    (home / "docs" / "wiki").mkdir(parents=True)
    (home / "docs" / "wiki" / "index.md").write_text("# Wiki\n", encoding="utf-8")
    out = run_cli(home, "manifest")
    assert out.returncode == 0, out.stdout + out.stderr
    payload = json.loads(out.stdout)
    assert payload["policy"] == "per-slice" and payload["order"] == ["api", "ui"]
    assert payload["contract_recommended"] == ["ui"] and payload["contract"] == {"api": "no", "ui": "yes"}
    assert payload["concurrency"] == 1 and payload["worktree_count"] == 2
    assert ("slice PRs into `main` (its main branch: these merges land on `main` and may deploy a live site), the wiki"
            " compile, and removing these 2 worktrees") in payload["approval_line"]
    saved = rs.load_state(home, None)
    assert saved.header["status"] == "manifest" and "manifest: policy per-slice" in saved.sections["Log"]
    git(home, "add", "docs")
    git(home, "commit", "-q", "-m", "state")
    git(home, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "feature/x")
    away = run_cli(tmp_path / "wt", "manifest")
    assert away.returncode == 1 and "not home" in away.stdout


@needs_git
def test_preflight_and_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = planned_state(home)
    state.header["setup-port-base"] = "3100"
    rs.build_manifest(state, rs.load_handoffs(state, home))
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, None, use_gh=True)
    report = rs.preflight(home, state, payload)
    names = {c["name"]: c for c in report["checks"]}
    assert names["trunk"]["ok"] and names["home"]["ok"] and names["on_trunk"]["ok"]
    assert names["clean"]["ok"] and names["trunk_synced"]["ok"] and names["wave_planned"]["ok"]
    assert names["gates"]["ok"] is False and "keys" in names["gates"]["detail"] and "api" in names["gates"]["detail"]
    assert names["gh"]["ok"] is False
    assert report["ok"] is False
    rs.gate_row(state, "keys")["ticked"] = "yes"
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert {c["name"]: c["ok"] for c in rs.preflight(home, state, payload)["checks"]}["gates"] is True
    plan = rs.next_dispatch(state, payload, home)
    assert plan["slots"] == 2 and plan["building"] == []
    assert [d["id"] for d in plan["dispatch"]] == ["api"]
    assert plan["dispatch"][0]["branch"] == "feature/api"
    assert plan["dispatch"][0]["worktree"].endswith("/worktrees/home/api")
    assert plan["dispatch"][0]["port"] == "3100"
    assert plan["dispatch"][0]["base_sha"] == git(home, "rev-parse", "origin/dev")
    assert plan["dispatch"][0]["base_ref"] == "origin/dev" and plan["dispatch"][0]["merge_in"] == []
    assert plan["dispatch"][0]["existing"] == "none"
    assert plan["waiting"] == {"ui": "depends on api"}
    # a retry after an interrupted `git worktree add`: reserved (base-sha recorded), branch cut
    base_sha = plan["dispatch"][0]["base_sha"]
    git(home, "branch", "feature/api", "origin/dev")
    assert rs.next_dispatch(state, payload, home)["dispatch"][0]["existing"] == "mismatch"  # no base-sha yet
    rs.apply_set(state, "slice", "api", [f"base-sha={base_sha}"])
    assert rs.next_dispatch(state, payload, home)["dispatch"][0]["existing"] == "branch"
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "feature/api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api"])
    plan = rs.next_dispatch(state, payload, home)
    assert plan["dispatch"][0]["existing"] == "worktree"
    git(home, "worktree", "add", "-q", str(tmp_path / "worktrees" / "home-ui"), "-b", "feature/ui", "origin/dev")
    assert rs.existing_target(home, (tmp_path / "worktrees" / "home-ui").as_posix(), "feature/api", base_sha) == "mismatch"


def test_advisory_gate_never_holds_dispatch(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.gate_row(state, "keys")["kind"] = "advisory"
    assert rs._open_gate_for("api", state) is None
    rs.gate_row(state, "keys")["kind"] = "slice"
    assert rs._open_gate_for("api", state) == "keys"


@needs_git
def test_preflight_ignores_advisory_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = planned_state(home)
    rs.build_manifest(state, rs.load_handoffs(state, home))
    rs.gate_row(state, "keys")["kind"] = "advisory"
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, None, use_gh=True)
    gates = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}["gates"]
    assert gates["ok"] is True and rs.gate_row(state, "keys")["ticked"] == "no"
    assert [d["id"] for d in rs.next_dispatch(state, payload, home)["dispatch"]] == ["api"]


def test_auto_tick_gates(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.gate_row(state, "keys")["done-when"] = "API_KEY in .env"
    state.gates.append(rs._blank_gate(id="ads", title="Ad key", kind="advisory", **{"done-when": "API_KEY in .env"}))
    env = tmp_path / ".env"
    env.write_text("# keys\nAPI_KEY=\n", encoding="utf-8")
    assert rs.auto_tick_gates(state, env) == []
    assert rs.gate_row(state, "keys")["ticked"] == "no"
    env.write_text("OTHER=1\nAPI_KEY=abc\n", encoding="utf-8")
    assert rs.env_has_key(env, "API_KEY") and not rs.env_has_key(env, "MISSING")
    assert not rs.env_has_key(tmp_path / "absent.env", "API_KEY")
    assert rs.auto_tick_gates(state, env) == ["keys"]
    assert rs.gate_row(state, "keys")["ticked"] == "yes"
    assert rs.gate_row(state, "ads")["ticked"] == "no", "an advisory gate is never auto-ticked"
    assert "gate keys ticked (key in .env)" in state.sections["Log"]
    assert rs.auto_tick_gates(state, env) == [], "a ticked gate stays ticked, no second log line"
    assert "abc" not in rs.render_state(state)


@needs_git
def test_cli_gates_auto_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.gate_row(state, "keys")["done-when"] = "API_KEY in .env"
    rs.save_state(state)
    (home / ".env").write_text("API_KEY=abc\n", encoding="utf-8")
    secret = tmp_path / "secret.env"
    secret.write_text("API_KEY=\n", encoding="utf-8")
    run_cli(home, "set", "header", f"setup-env-source={secret.as_posix()}")
    out = run_cli(home, "gates", "auto-tick")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout) == {"ticked": []}, "setup-env-source wins over <root>/.env"
    run_cli(home, "set", "header", "setup-env-source=")
    out = run_cli(home, "gates", "auto-tick")
    assert json.loads(out.stdout) == {"ticked": ["keys"]} and "abc" not in out.stdout
    assert rs.gate_row(rs.load_state(home, None), "keys")["ticked"] == "yes"


@needs_git
def test_preflight_fails_dirty_and_off_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    (home / "junk.txt").write_text("x", encoding="utf-8")
    git(home, "checkout", "-q", "-b", "feature/elsewhere")
    payload = rs.gather_status(home, None, None, use_gh=True)
    names = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert names["clean"]["ok"] is False and "junk.txt" in names["clean"]["detail"]
    assert names["on_trunk"]["ok"] is False and "feature/elsewhere" in names["on_trunk"]["detail"]
    assert names["wave_planned"]["ok"] is False and "api" in names["wave_planned"]["detail"]


@needs_git
def test_preflight_wiki_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    script = _roadwiki_at(monkeypatch, tmp_path / "plugin")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert payload["wiki"] == {"present": False, "raw_notes": 0}
    names = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert names["wiki"]["ok"] is True and names["wiki"]["detail"] == "no repo wiki"
    (home / "docs" / "wiki").mkdir(parents=True)
    (home / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert payload["wiki"]["present"] is True
    names = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert names["wiki"]["ok"] is False and "wiki_compile.py not found" in names["wiki"]["detail"]
    script.parent.mkdir()
    script.write_text("# stub, from before find\n", encoding="utf-8")
    names = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert names["wiki"]["ok"] is False and "has no find subcommand" in names["wiki"]["detail"]
    assert names["wiki"]["fix"]["kind"] == "user" and names["wiki"]["fix"]["commands"] == []
    script.write_text('# stub\nsub.add_parser("find", help="best pages")\n', encoding="utf-8")
    names = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert names["wiki"]["ok"] is True and script.as_posix() in names["wiki"]["detail"]
    real = Path(__file__).resolve().parents[2] / "roadwiki" / "scripts" / "wiki_compile.py"
    assert rs._script_has_find(real.as_posix()), "the roadwiki plugin's script has find"
    probe = rs.gather_probe(home, None)
    assert probe["wiki"] == {"present": True, "raw_notes": 0}


@needs_git
def test_integrate_policy_dispatches_dependent_from_dependency_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = planned_state(home)
    rs.build_manifest(state, rs.load_handoffs(state, home))
    state.header["merge-policy"] = "integrate"
    state.header["integration-branch"] = "feature/integrate-demo"
    rs.gate_row(state, "keys")["ticked"] = "yes"
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    wt = tmp_path / "worktrees" / "home-api"
    base_sha = git(home, "rev-parse", "origin/dev")
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "origin/dev")
    git(wt, "commit", "-q", "--allow-empty", "-m", "api work")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    rs.save_state(state)
    # gh is off, so simulate "api's PR is open" at the facts level: ui must still be queued without it
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=True)
    assert {s["id"]: s["status"] for s in payload["slices"]}["ui"] == "queued"
    api_head = git(home, "rev-parse", "feature/api")
    fake = payload["slices"]
    for s in fake:
        if s["id"] == "api":
            s["status"], s["pr"] = "pr-open", {"state": "OPEN", "number": 7, "base": "dev", "head": "feature/api"}
        if s["id"] == "ui":
            s["status"], s["deps_merged"] = "planned", True
    plan = rs.next_dispatch(state, payload, home)
    ui = next(d for d in plan["dispatch"] if d["id"] == "ui")
    assert ui["base_ref"] == "feature/api" and ui["base_sha"] == api_head and ui["merge_in"] == []


def test_pr_problems() -> None:
    good = {"state": "OPEN", "number": 7, "url": "u", "base": "dev", "head": "feature/api", "head_oid": "abc", "cross_repo": False}
    assert rs.pr_problems(good, "feature/api", "dev", "abc") == []
    assert rs.pr_problems(dict(good, base="main"), "feature/api", "dev", "abc") == ["base main != trunk dev"]
    assert rs.pr_problems(dict(good, head="feature/ui"), "feature/api", "dev", "abc") == ["head feature/ui != feature/api"]
    assert rs.pr_problems(dict(good, state="MERGED"), "feature/api", "dev", "abc") == ["state MERGED != OPEN"]
    assert rs.pr_problems(dict(good, cross_repo=True), "feature/api", "dev", "abc") == ["head is in a fork, not this repository"]
    assert rs.pr_problems(dict(good, head_oid="zzz"), "feature/api", "dev", "abc") == ["head oid zzz != local feature/api abc"]
    assert rs.pr_problems(good, "feature/api", "dev", None) == ["local branch feature/api not found"]
    assert rs.pr_problems("unknown", "feature/api", "dev", "abc") == ["gh unavailable"]
    assert rs.pr_problems(None, "feature/api", "dev", "abc") == ["no PR for feature/api"]


@needs_git
def test_pr_check_without_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.apply_set(state, "slice", "api", ["branch=feature/api"])
    assert rs.pr_check(state, home, "api", "main") == {
        "ok": False, "number": None, "url": None, "head_oid": None,
        "problems": ["git fetch origin failed or was skipped: origin's head is not fresh", "gh unavailable"],
        "dirty_paths": [],
    }


@needs_git
def test_pr_check_flags_dirty_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    worktree = tmp_path / "wt-api"
    git(home, "worktree", "add", "-q", str(worktree), "-b", "feature/api")
    rs.apply_set(state, "slice", "api", ["branch=feature/api", f"worktree={worktree.as_posix()}"])
    assert rs.worktree_dirty_paths(worktree) == []
    (worktree / "tasks" / "roadmap").mkdir(parents=True)
    (worktree / "tasks" / "roadmap" / "api.md").write_text("- [ ] step\n", encoding="utf-8")
    result = rs.pr_check(state, home, "api", "main")
    assert result["dirty_paths"] == ["tasks/roadmap/api.md"] and result["ok"] is False
    assert result["problems"][-1] == "worktree dirty: tasks/roadmap/api.md"
    assert rs.worktree_dirty_paths(tmp_path / "gone") == []
    for i in range(11):
        (worktree / f"f{i:02}.txt").write_text("x\n", encoding="utf-8")
    result = rs.pr_check(state, home, "api", "main")
    assert len(result["dirty_paths"]) == 12
    assert len(result["problems"][-1].removeprefix("worktree dirty: ").split(", ")) == 10


def test_next_dispatch_respects_concurrency(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.header["concurrency"] = "1"
    state.sections["Dependency table"] = "| id | depends-on | order |\n|---|---|---|\n| api | none | 1 |\n| ui | api | 2 |"
    payload = status_payload(slices=[
        {"id": "api", "status": "building", "flags": [], "depends-on": "", "lane": "repo", "deps_merged": True, "wave": "1"},
        {"id": "ui", "status": "planned", "flags": [], "depends-on": "", "lane": "repo", "deps_merged": True, "wave": "1"},
    ], gates=[])
    plan = rs.next_dispatch(state, payload, tmp_path)
    assert plan["slots"] == 0 and plan["dispatch"] == [] and plan["building"] == ["api"]
    assert plan["waiting"] == {"ui": "no free slot"}


def test_next_dispatch_integrate_skips_merged_dependency(tmp_path: Path) -> None:
    # a dependency already merged into the trunk is in origin/<trunk>: no stacking on its stale branch
    state = make_state(tmp_path)
    state.header["merge-policy"] = "integrate"
    state.header["integration-branch"] = "feature/integrate-demo"
    rs.gate_row(state, "keys")["ticked"] = "yes"
    payload = status_payload(trunk_ref="origin/dev", slices=[
        {"id": "api", "status": "merged", "flags": [], "depends-on": "", "lane": "repo", "deps_merged": True,
         "wave": "1", "branch": "feature/api"},
        {"id": "ui", "status": "planned", "flags": [], "depends-on": "api", "lane": "repo", "deps_merged": True,
         "wave": "1", "branch": ""},
    ], gates=[])
    ui = rs.next_dispatch(state, payload, tmp_path)["dispatch"][0]
    assert ui["id"] == "ui" and ui["base_ref"] == "origin/dev" and ui["merge_in"] == []


@needs_git
def test_cli_preflight_dispatch_pr_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = planned_state(home)
    rs.build_manifest(state, rs.load_handoffs(state, home))
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    out = run_cli(home, "preflight")
    assert out.returncode == 0, out.stdout + out.stderr
    report = json.loads(out.stdout)
    failing = sorted(c["name"] for c in report["checks"] if not c["ok"])
    assert report["ok"] is False and failing == ["gates", "gh"]
    assert run_cli(home, "tick", "keys").returncode == 0
    plan = json.loads(run_cli(home, "dispatch").stdout)
    assert [d["id"] for d in plan["dispatch"]] == ["api"] and plan["waiting"] == {"ui": "depends on api"}
    check = json.loads(run_cli(home, "pr-check", "api").stdout)
    assert check["ok"] is False and check["head_oid"] is None and check["problems"][-1] == "gh unavailable"
    git(home, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "feature/x")
    away = run_cli(tmp_path / "wt", "dispatch")
    assert away.returncode == 1 and "not home" in away.stdout


def _fake_gh(monkeypatch: pytest.MonkeyPatch, records: list[dict[str, Any]]) -> None:
    """gh installed and authenticated; `gh pr list` answers `records`; git runs for real."""
    monkeypatch.delenv("ROADMAP_NO_GH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_GH", raising=False)
    real_run = rs.gs._run

    def fake(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        if args == ["gh", "auth", "status", "--hostname", "github.com"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(records), "")
        if args[0] == "gh":
            return subprocess.CompletedProcess(args, 1, "", "gh stubbed in tests")
        return real_run(args, cwd, timeout)

    monkeypatch.setattr(rs.gs, "_run", fake)


def _pr_record(number: int, state: str, head_oid: str, cross: bool = False) -> dict[str, Any]:
    return {
        "number": number, "url": f"https://example.invalid/pull/{number}", "state": state,
        "mergedAt": "2026-10-01T10:00:00Z" if state == "MERGED" else None, "baseRefName": "dev",
        "headRefName": "feature/api", "headRefOid": head_oid, "isCrossRepository": cross,
        "statusCheckRollup": [],
    }


def _repo_with_old_merged_api(tmp_path: Path) -> tuple[Path, rs.State, str]:
    """An earlier feature/api was merged into dev (and kept: roadgit never deletes a feature branch); then
    a new roadmap plans a slice that reuses the id api, its gate ticked."""
    home = make_repo(tmp_path, trunk="dev")
    old = tmp_path / "old-api"
    git(home, "worktree", "add", "-q", str(old), "-b", "feature/api", "origin/dev")
    git(old, "commit", "-q", "--allow-empty", "-m", "old api work")
    old_head = git(old, "rev-parse", "HEAD")
    git(home, "worktree", "remove", str(old))
    git(home, "merge", "-q", "--no-ff", "feature/api", "-m", "merge old api")
    state = planned_state(home)
    rs.build_manifest(state, rs.load_handoffs(state, home))
    rs.gate_row(state, "keys")["ticked"] = "yes"
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    return home, state, old_head


@needs_git
def test_old_merged_feature_branch_is_not_adopted_nor_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home, state, _ = _repo_with_old_merged_api(tmp_path)
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert {s["id"]: s["status"] for s in payload["slices"]}["api"] == "planned"
    entry = rs.next_dispatch(state, payload, home)["dispatch"][0]
    assert entry["id"] == "api" and entry["existing"] == "mismatch"  # never `branch`: no adoption
    # run reserves the row before it acts, then stops on the mismatch: the git rule must not
    # read the old branch (an ancestor of dev, head past the new base-sha) as this slice merged
    wt = (tmp_path / "worktrees" / "home-api").as_posix()
    rs.apply_set(state, "slice", "api", [f"worktree={wt}", "branch=feature/api", f"base-sha={entry['base_sha']}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert {s["id"]: s["status"] for s in payload["slices"]}["api"] == "planned"
    assert rs.existing_target(home, wt, "feature/api", entry["base_sha"]) == "mismatch"


@needs_git
def test_old_merged_pr_is_not_the_slices_pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home, state, old_head = _repo_with_old_merged_api(tmp_path)
    base_sha = git(home, "rev-parse", "origin/dev")
    wt = (tmp_path / "worktrees" / "home-api").as_posix()
    rs.apply_set(state, "slice", "api", [f"worktree={wt}", "branch=feature/api", f"base-sha={base_sha}"])
    rs.save_state(state)
    _fake_gh(monkeypatch, [_pr_record(3, "MERGED", old_head)])
    payload = rs.gather_status(home, None, None, use_gh=True)
    api = next(s for s in payload["slices"] if s["id"] == "api")
    assert payload["gh"] == "ok" and api["pr"] is None and api["status"] == "planned"
    assert rs.pr_check(state, home, "api", "dev")["problems"][-1] == "no PR for feature/api"


@needs_git
def test_fork_pr_on_the_same_head_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    base_sha = git(home, "rev-parse", "origin/dev")
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", base_sha)
    git(wt, "commit", "-q", "--allow-empty", "-m", "api work")
    head = git(wt, "rev-parse", "HEAD")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    rs.save_state(state)
    for fork_state in ("OPEN", "MERGED"):
        _fake_gh(monkeypatch, [_pr_record(9, fork_state, head, cross=True)])
        api = next(s for s in rs.gather_status(home, None, ["lead-api"], use_gh=True)["slices"] if s["id"] == "api")
        assert api["pr"] is None and api["status"] == "building", fork_state
    _fake_gh(monkeypatch, [_pr_record(9, "OPEN", head, cross=True), _pr_record(10, "OPEN", head)])
    api = next(s for s in rs.gather_status(home, None, ["lead-api"], use_gh=True)["slices"] if s["id"] == "api")
    assert api["status"] == "pr-open" and api["pr_number"] == 10


@needs_git
def test_pr_check_returns_head_oid_and_needs_a_fresh_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    base_sha = git(home, "rev-parse", "origin/dev")
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", base_sha)
    git(wt, "commit", "-q", "--allow-empty", "-m", "api work")
    git(wt, "push", "-q", "origin", "feature/api")
    head = git(wt, "rev-parse", "HEAD")
    rs.apply_set(state, "slice", "api", ["branch=feature/api", f"base-sha={base_sha}"])
    _fake_gh(monkeypatch, [_pr_record(11, "OPEN", head)])
    assert rs.pr_check(state, home, "api", "dev") == {
        "ok": True, "number": 11, "url": "https://example.invalid/pull/11", "head_oid": head, "problems": [],
        "dirty_paths": [],
    }
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    check = rs.pr_check(state, home, "api", "dev")
    assert check["ok"] is False and check["problems"] == ["git fetch origin failed or was skipped: origin's head is not fresh"]


@needs_git
def test_pr_check_refuses_a_branch_that_changes_the_state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the orchestrator writes the state file, on the trunk: the trunk's own updates after the cut never
    count, a slice branch that changes the file (or the user's file) is refused."""
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    _commit_state(home)
    base_sha = git(home, "rev-parse", "origin/dev")
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", base_sha)
    rs.apply_set(state, "slice", "api", ["branch=feature/api", f"base-sha={base_sha}"])
    rs.append_log(state, "the orchestrator moves on")
    rs.save_state(state)
    _commit_state(home)  # the trunk's own update of the file, after the cut
    (wt / "api.txt").write_text("api\n", encoding="utf-8")
    git(wt, "add", "api.txt"); git(wt, "commit", "-q", "-m", "api work"); git(wt, "push", "-q", "origin", "feature/api")
    _fake_gh(monkeypatch, [_pr_record(11, "OPEN", git(wt, "rev-parse", "HEAD"))])
    assert rs.pr_check(state, home, "api", "dev")["problems"] == []
    # another case of the same path is the same file once checked out on Windows or macOS (added by plumbing:
    # the working tree there cannot hold both)
    loose = tmp_path / "blob.txt"
    loose.write_text("x\n", encoding="utf-8")
    blob = git(wt, "hash-object", "-w", str(loose))
    git(wt, "update-index", "--add", "--cacheinfo", f"100644,{blob},Docs/Roadmap/demo.md")
    git(wt, "commit", "-q", "-m", "case variant"); git(wt, "push", "-q", "origin", "feature/api")
    _fake_gh(monkeypatch, [_pr_record(11, "OPEN", git(wt, "rev-parse", "HEAD"))])
    assert rs.pr_check(state, home, "api", "dev")["problems"] == [
        "the branch changes the roadmap's state file: Docs/Roadmap/demo.md"
    ]
    git(wt, "rm", "-q", "--cached", "Docs/Roadmap/demo.md")
    git(wt, "commit", "-q", "-m", "drop it"); git(wt, "push", "-q", "origin", "feature/api")
    for name in ("demo.md", "demo.you.md"):
        changed = wt / rs.STATE_DIR / name
        changed.parent.mkdir(parents=True, exist_ok=True)
        changed.write_text(changed.read_text(encoding="utf-8") + "x\n" if changed.is_file() else "x\n", encoding="utf-8")
        git(wt, "add", "docs"); git(wt, "commit", "-q", "-m", f"touch {name}"); git(wt, "push", "-q", "origin", "feature/api")
        _fake_gh(monkeypatch, [_pr_record(11, "OPEN", git(wt, "rev-parse", "HEAD"))])
        check = rs.pr_check(state, home, "api", "dev")
        assert check["ok"] is False and check["problems"][-1].startswith("the branch changes the roadmap's state file: "), check
        assert f"{rs.STATE_DIR}/{name}" in check["problems"][-1]


def test_slice_merges_never_hands_a_bad_base_sha_to_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    state.header["merge-policy"] = "integrate"
    rs.slice_row(state, "api")["base-sha"] = "--output=x"
    rs.slice_row(state, "ui")["base-sha"] = "abc1234"  # an abbreviated id is still resolved
    calls: list[list[str]] = []
    monkeypatch.setattr(rs.gs, "_git_out", lambda args, cwd, *a, **k: calls.append(list(args)) or "")
    assert rs._slice_merges(state, tmp_path, "origin/dev", "f" * 40, branch_heads={}) == []
    assert not [c for c in calls if any("--output" in arg for arg in c)], calls
    assert ["rev-parse", "-q", "--verify", "abc1234^{commit}"] in calls


def test_sha_and_branch_rules() -> None:
    for good in ("abc1234", "0123456789abcdef0123456789abcdef01234567", "a" * 64):
        assert rs.sha_ok(good), good
    for bad in ("", "abc", "--output=x", "ABC1234", "abc1234g", "a" * 65, "HEAD", "abc1234 "):
        assert not rs.sha_ok(bad), bad
    for good in ("feature/api", "fix/a-b_c.d", "feature/api-r2", "release/1.2", "feature/café", "feature/фича",
                 "feature/a+b=c,d@e", "v2"):
        assert rs.branch_ok(good), good
    # the cell also reaches shell lines: a name git takes is refused when it holds a shell character
    for bad in ("feature/$(id)", "feature/`id`", "a;b", "a&b", "a|b", "a<b", "a>b", "a(b", "a)b", "a{b", "a}b",
                "a!b", "a#b", "#a", "a'b", 'a"b', "a%b"):
        assert not rs.branch_ok(bad), bad
    for bad in (
        "", "-x", "--output=x", "feature/../x", "a..b", "feature/.hidden", ".x", "x.lock", "x.lock/y", "x/", "x.",
        "a//b", "/x", "a b", "a~1", "a^", "a:b", "a?", "a*", "a[b", "a\\b", "a@{1}", "@", "a\tb",
    ):
        assert not rs.branch_ok(bad), bad


def test_set_slice_refuses_a_branch_or_base_sha_git_would_misread(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match=r"^slice api: base-sha='--output=x' is not a commit id"):
        rs.apply_set(state, "slice", "api", ["branch=feature/api", "base-sha=--output=x"])
    with pytest.raises(rs.RoadmapError, match=r"^slice api: branch='--force' is not a branch name"):
        rs.apply_set(state, "slice", "api", ["branch=--force"])
    row = rs.slice_row(state, "api")
    assert row["branch"] == "" and row["base-sha"] == "", "a refusal writes nothing"
    rs.apply_set(state, "slice", "api", ["branch=feature/api", "base-sha=abc1234"])
    rs.apply_set(state, "slice", "api", ["branch=", "base-sha="])


@needs_git
def test_read_paths_take_a_bad_base_sha_or_branch_as_not_known(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The board's poll and `status` never hand a state value to git as an option, and never crash on one."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "origin/dev")
    assert rs.heartbeat_series(wt, "api", "--output=x", datetime.now().timestamp()) == [0] * 12
    assert not (wt / "x..HEAD").exists(), "git log never took the value as an option"
    row = rs.slice_row(state, "api")
    row.update({"worktree": wt.as_posix(), "branch": "--output=y", "base-sha": "--output=x"})  # as a hand edit leaves it
    rs.save_state(state)
    calls = _spy_on_subprocesses(monkeypatch)
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert next(s for s in payload["slices"] if s["id"] == "api")["heartbeat"] == [0] * 12
    assert calls and not [c for c in calls if any("--output" in arg for arg in c)], "neither cell reached git"
    out = run_cli(home, "status", "--no-gh")
    assert out.returncode == 0, out.stdout + out.stderr
    assert not any(p.name.startswith(("x", "y")) for p in (*wt.iterdir(), *home.iterdir()))


def test_commands_refuse_a_bad_base_sha_or_branch_naming_the_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rs, "fetch_origin", lambda root: pytest.fail("refused before any git call"))
    state = make_state(tmp_path)
    row = rs.slice_row(state, "api")
    row.update({"branch": "feature/api", "base-sha": "--output=x"})
    with pytest.raises(rs.RoadmapError, match=r"^slice api: base-sha='--output=x' is not a commit id"):
        rs.pr_check(state, tmp_path, "api", "dev")
    row.update({"branch": "-b", "base-sha": ""})
    with pytest.raises(rs.RoadmapError, match=r"^slice api: branch='-b' is not a branch name"):
        rs.pr_check(state, tmp_path, "api", "dev")
    wt = tmp_path / "wt"
    wt.mkdir()
    row.update({"branch": "feature/api", "base-sha": "--output=x", "worktree": wt.as_posix()})
    monkeypatch.setattr(rs.gs, "_git_out", lambda args, cwd, *a, **k: None)
    monkeypatch.setattr(rs, "_git_paths", lambda args, cwd: [])
    monkeypatch.setattr(rs, "worktree_dirty_paths", lambda worktree: [])
    monkeypatch.setattr(rs.gs, "_git", lambda args, cwd, *a, **k: pytest.fail(f"no git call with it: {args}"))
    with pytest.raises(rs.RoadmapError, match=r"^slice api: base-sha='--output=x' is not a commit id"):
        rs.cut_check(state, tmp_path, "api", by_id={})


def test_dispatch_kickoff_and_carried_refuse_a_bad_cell_naming_the_slice(tmp_path: Path) -> None:
    """Each hands the value to the orchestrator's or an agent's git commands: refused, naming slice and cell."""
    state = make_state(tmp_path)
    state.header["merge-policy"] = "integrate"
    rs.gate_row(state, "keys")["ticked"] = "yes"
    payload = status_payload(trunk_ref="origin/dev", slices=[
        {"id": "api", "status": "merged", "flags": [], "depends-on": "", "lane": "repo", "deps_merged": True,
         "wave": "1", "branch": "feature/api"},
        {"id": "ui", "status": "planned", "flags": [], "depends-on": "api", "lane": "repo", "deps_merged": True,
         "wave": "1", "branch": ""},
    ], gates=[])
    ui = rs.slice_row(state, "ui")
    ui["base-sha"] = "--output=x"
    with pytest.raises(rs.RoadmapError, match=r"^slice ui: base-sha='--output=x'"):
        rs.next_dispatch(state, payload, tmp_path)
    ui.update({"base-sha": "", "branch": "-b"})
    with pytest.raises(rs.RoadmapError, match=r"^slice ui: branch='-b'"):
        rs.next_dispatch(state, payload, tmp_path)
    ui["branch"] = ""
    # an open dependency's branch is the cut's base and a merge: refused, naming the dependency
    with pytest.raises(rs.RoadmapError, match=r"^slice api: branch='--x'"):
        rs.open_dependency_branches(state, ui, {"api": {"branch": "--x", "status": "building", "lane": "repo"}})
    with pytest.raises(rs.RoadmapError, match=r"^slice api: base-sha='--output=x'"):
        rs.slice_row(state, "api")["base-sha"] = "--output=x"
        rs.integrate_carried(state, tmp_path, "dev", "api")
    planned = planned_state(tmp_path / "p")
    rs.slice_row(planned, "api")["branch"] = "-b"
    with pytest.raises(rs.RoadmapError, match=r"^slice api: branch='-b'"):
        rs.render_kickoff("lead", planned, tmp_path / "p", "api", rs.load_handoffs(planned, tmp_path / "p"), "dev", "/roadmap:run")


@needs_git
def test_early_plan_and_recheck_refuse_a_bad_cell_of_a_waited_on_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    ui = rs.slice_row(state, "ui")
    ui.update({"wave": "2", "plan-after": "api"})
    api = rs.slice_row(state, "api")
    api["branch"] = "-b"
    with pytest.raises(rs.RoadmapError, match=r"^slice api: branch='-b'"):
        rs.early_plan_facts(state, home, "ui")
    api.update({"branch": "feature/api", "base-sha": "--output=x"})
    with pytest.raises(rs.RoadmapError, match=r"^slice api: base-sha='--output=x'"):
        rs.early_plan_facts(state, home, "ui")
    rs.append_log(state, f"early plan ui: trunk {'a' * 40}, api {'b' * 40}")
    with pytest.raises(rs.RoadmapError, match=r"^slice api: base-sha='--output=x'"):
        rs.recheck_facts(state, home, "ui", verdict_to_write="blocked")


@needs_git
def test_existing_target_registered_worktree_without_directory_is_mismatch(tmp_path: Path) -> None:
    home = make_repo(tmp_path, trunk="dev")
    base_sha = git(home, "rev-parse", "origin/dev")
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", base_sha)
    assert rs.existing_target(home, wt.as_posix(), "feature/api", base_sha) == "worktree"
    assert rs.existing_target(home, wt.as_posix(), "feature/api", "") == "mismatch"  # no base-sha
    shutil.rmtree(wt)  # still registered, now prunable
    assert rs.existing_target(home, wt.as_posix(), "feature/api", base_sha) == "mismatch"
    assert "feature/api" in git(home, "branch", "--list", "feature/api")  # nothing pruned


def watched_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stale_after: str = "30m"
) -> tuple[Path, Path, rs.State, float]:
    """Slice `api` building in a real worktree whose last commit dates from 2020 and whose
    checklist was written at the returned `t0` (minute-aligned): at `t0 + m` minutes its age is m."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    base_sha = git(home, "rev-parse", "origin/main")
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    state.header["stale-after"] = stale_after
    rs.save_state(state)
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "old"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    t0 = float(int(time.time()) // 60 * 60)
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("model: test\n- [ ] task 1\n", encoding="utf-8")
    set_mtime(checklist, t0)
    return home, wt, state, t0


def poll_lines(home: Path, slices: dict[str, dict[str, Any]], t0: float, minutes: range) -> list[tuple[int, str]]:
    """Every line `watch_once` prints over these minutes after `t0`, with its minute."""
    return [(m, line) for m in minutes for line in rs.watch_once(home, None, slices, now=t0 + m * 60)]


def edit_file(wt: Path, at: float, name: str = "work.py") -> None:
    """An implementer's uncommitted edit, dated `at`."""
    path = wt / name
    path.write_text(f"# edited at {at}\n", encoding="utf-8")
    set_mtime(path, at)


@needs_git
def test_watch_stale_then_dead_each_repeated_every_30_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "45m")
    lines = poll_lines(home, {}, t0, range(171))
    assert lines == [
        (46, "stale id=api age=46m"), (76, "stale id=api age=76m"),
        (91, "dead id=api age=91m"), (121, "dead id=api age=121m"), (151, "dead id=api age=151m"),
    ], lines
    assert not any("strikes=" in line for _m, line in lines)


@needs_git
def test_watch_two_hours_at_30m_prints_stale_once_then_dead_every_30_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, _wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "30m")
    lines = poll_lines(home, {}, t0, range(121))
    assert lines == [(31, "stale id=api age=31m"), (61, "dead id=api age=61m"), (91, "dead id=api age=91m")], lines


@needs_git
def test_watch_overrun_of_busy_until_prints_stale_before_dead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the commit dates from 2020 and the checklist was written at t0, 100 minutes before the
    # hold ends at T: overrunning T, the age counts from T, never from t0 (which is past 90)
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "45m")
    write_checklist(wt, f"model: test\n- [ ] task 1\nbusy-until: {iso_minute(t0 + 100 * 60)}\n", t0)
    slices: dict[str, dict[str, Any]] = {}
    assert poll_lines(home, slices, t0, range(0, 101)) == [], "nothing up to T"
    assert poll_lines(home, slices, t0, range(101, 146)) == [], "nothing for a stale-after past T"
    lines = poll_lines(home, slices, t0, range(146, 222))
    assert lines == [
        (146, "stale id=api age=46m"), (176, "stale id=api age=76m"),
        (191, "dead id=api age=91m"), (221, "dead id=api age=121m"),
    ], lines


@needs_git
def test_watch_working_slice_prints_nothing_over_twenty_polls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "30m")
    checklist = wt / "tasks" / "roadmap" / "api.md"
    head, written = git(wt, "rev-parse", "HEAD"), checklist.stat().st_mtime_ns
    slices: dict[str, dict[str, Any]] = {}
    for poll in range(20):  # every 10 minutes: 190 minutes, far past twice stale-after
        now = t0 + poll * 10 * 60
        edit_file(wt, now - 60)
        assert rs.watch_once(home, None, slices, now=now) == [], poll
    assert git(wt, "rev-parse", "HEAD") == head and checklist.stat().st_mtime_ns == written, "no commit, no checklist write"
    # the same slice once the edits stop: the next poll past stale-after speaks
    last_edit = t0 + 19 * 10 * 60 - 60
    assert rs.watch_once(home, None, slices, now=last_edit + 31 * 60) == ["stale id=api age=31m"]


@needs_git
def test_watch_edit_after_stale_prints_one_heartbeat_and_starts_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "30m")
    slices: dict[str, dict[str, Any]] = {}
    assert poll_lines(home, slices, t0, range(0, 20)) == []
    edit_file(wt, t0 + 20 * 60)
    assert rs.watch_once(home, None, slices, now=t0 + 20 * 60) == [], "no stage outstanding: no heartbeat"
    assert poll_lines(home, slices, t0, range(21, 60)) == [(51, "stale id=api age=31m")]
    edit_file(wt, t0 + 60 * 60)
    assert rs.watch_once(home, None, slices, now=t0 + 60 * 60) == ["heartbeat id=api age=0m"]
    assert poll_lines(home, slices, t0, range(61, 92)) == [(91, "stale id=api age=31m")], "a full stale-after later"


@needs_git
def test_watch_edit_after_dead_prints_one_heartbeat_and_starts_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "30m")
    slices: dict[str, dict[str, Any]] = {}
    assert poll_lines(home, slices, t0, range(0, 62)) == [(31, "stale id=api age=31m"), (61, "dead id=api age=61m")]
    assert poll_lines(home, slices, t0, range(62, 70)) == []
    edit_file(wt, t0 + 70 * 60)
    assert rs.watch_once(home, None, slices, now=t0 + 70 * 60) == ["heartbeat id=api age=0m"]
    assert poll_lines(home, slices, t0, range(71, 102)) == [(101, "stale id=api age=31m")], "stale first, not dead"


@needs_git
def test_watch_commit_and_checklist_write_end_a_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "30m")
    slices: dict[str, dict[str, Any]] = {}
    assert rs.watch_once(home, None, slices, now=t0 + 31 * 60) == ["stale id=api age=31m"]
    stamp = datetime.fromtimestamp(t0 + 40 * 60).strftime("%Y-%m-%dT%H:%M:%S")
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "fresh"], cwd=wt, check=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})
    assert rs.watch_once(home, None, slices, now=t0 + 40 * 60) == ["heartbeat id=api age=0m"]
    assert rs.watch_once(home, None, slices, now=t0 + 71 * 60) == ["stale id=api age=31m"]
    write_checklist(wt, "model: test\n- [x] task 1\n", t0 + 80 * 60)
    assert rs.watch_once(home, None, slices, now=t0 + 80 * 60) == ["heartbeat id=api age=0m"]
    assert rs.watch_once(home, None, slices, now=t0 + 81 * 60) == []


@needs_git
def test_watch_never_writes_the_state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, state, t0 = watched_slice(tmp_path, monkeypatch, "45m")
    before = state.path.read_bytes()
    written = state.path.stat().st_mtime_ns
    slices: dict[str, dict[str, Any]] = {}
    lines = poll_lines(home, slices, t0, range(0, 100, 5))
    assert [line for _m, line in lines] == ["stale id=api age=50m", "stale id=api age=80m", "dead id=api age=95m"]
    edit_file(wt, t0 + 100 * 60)
    assert rs.watch_once(home, None, slices, now=t0 + 100 * 60) == ["heartbeat id=api age=0m"]
    assert state.path.read_bytes() == before and state.path.stat().st_mtime_ns == written


@needs_git
def test_watch_once_emits_gone_and_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    base_sha = git(home, "rev-parse", "origin/main")
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}"])
    rs.save_state(state)
    slices: dict[str, dict[str, Any]] = {}
    assert rs.watch_once(home, None, slices) == [] and "api" in slices
    git(wt, "commit", "-q", "--allow-empty", "-m", "work")
    git(home, "merge", "-q", "--no-ff", "feature/api", "-m", "merge api")
    git(home, "push", "-q", "origin", "main:main")
    assert rs.watch_once(home, None, slices) == ["done id=api status=merged"]
    assert "api" not in slices
    # ui is cut from the trunk as it stands now; an older base-sha would read its fresh branch as merged
    ui_base = git(home, "rev-parse", "origin/main")
    rs.apply_set(state, "slice", "ui", [f"worktree={(tmp_path / 'nowhere').as_posix()}", "branch=feature/ui", "lead-id=lead-ui", f"base-sha={ui_base}"])
    rs.save_state(state)
    git(home, "worktree", "add", "-q", str(tmp_path / "nowhere"), "-b", "feature/ui")
    shutil.rmtree(tmp_path / "nowhere")
    assert rs.watch_once(home, None, slices) == ["gone id=ui"]
    assert rs.watch_once(home, None, slices) == ["gone id=ui"], "a gone line repeats every poll, as before"
    assert "feature/ui" in git(home, "branch", "--list", "feature/ui")  # never pruned
    # a poll that fails (here its watch file cannot be written: a folder holds the name) prints
    # one `error <text>` line after the poll's own lines and exits 1 with --once
    private_temp(tmp_path, monkeypatch)
    cli_watch_file(tmp_path, home).mkdir()
    before = state.path.read_bytes()
    failed = run_cli(home, "watch", "--interval", "1", "--once")
    lines = failed.stdout.splitlines()
    assert failed.returncode == 1 and lines[:-1] == ["gone id=ui"], failed.stdout + failed.stderr
    assert lines[-1].startswith("error ") and len(lines[-1]) > len("error "), lines
    assert state.path.read_bytes() == before


@needs_git
def test_watch_state_path_is_per_repository(tmp_path: Path) -> None:
    one = make_repo(tmp_path / "a")
    two = make_repo(tmp_path / "b")
    assert rs.watch_state_path(one, "demo") != rs.watch_state_path(two, "demo")
    assert rs.watch_state_path(one, "demo") == rs.watch_state_path(one, "demo")
    assert rs.watch_state_path(one, "demo").name.endswith("-demo.json")


def test_watch_state_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    assert rs.load_watch_state(path) == {}
    records = {"api": {"stage": "stale", "printed": 1764150000.0, "seen": "abc:12"},
               "ui": {"stage": "", "printed": 0.0, "seen": ""}}
    rs.save_watch_state(path, records)
    assert rs.load_watch_state(path) == records
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 2
    assert list(tmp_path.iterdir()) == [path]  # the temp file was renamed into place
    path.write_text(json.dumps({"version": 2, "slices": {"api": {"stage": "zombie", "printed": 5}}}), encoding="utf-8")
    assert rs.load_watch_state(path) == {"api": {"stage": "", "printed": 5.0, "seen": ""}}
    path.write_text("not json", encoding="utf-8")
    assert rs.load_watch_state(path) == {}
    path.write_text('["a list"]', encoding="utf-8")
    assert rs.load_watch_state(path) == {}


def test_watch_files_survive_a_reader_holding_them_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    me = os.getpid()
    real_replace = rs.os.replace
    refusals = {"left": 0}
    sources: list[str] = []
    slept: list[float] = []

    def refusing_replace(src: Any, dst: Any) -> None:
        # Windows refuses the move while a reader (status, the session hook, antivirus) has it open
        sources.append(Path(src).name)
        if refusals["left"] > 0:
            refusals["left"] -= 1
            raise PermissionError(13, "Access is denied", str(dst))
        real_replace(src, dst)

    monkeypatch.setattr(rs.os, "replace", refusing_replace)
    monkeypatch.setattr(rs, "_watch_replace_sleep", slept.append)
    watch = tmp_path / "roadmap-watch-abc-demo.json"
    lease = watch.with_suffix(".lease")
    records = {"api": {"stage": "stale", "printed": 5.0, "seen": ""}}
    writers = (
        (watch, lambda: rs.save_watch_state(watch, records), lambda: rs.load_watch_state(watch) == records),
        (lease, lambda: rs.write_watch_lease(lease, 100.0), lambda: rs.read_watch_lease(lease) == {"pid": me, "written": 100.0}),
    )
    for path, write, written in writers:
        refusals["left"], sources[:], slept[:] = 2, [], []
        write()  # refused twice, then it goes
        assert written(), path.name
        assert sources == [f"{path.name}.{me}.tmp"] * 3, sources
        assert slept == [rs.WATCH_REPLACE_PAUSE_S] * 2
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([watch.name, lease.name]), "no temp file left"
    # a reader that never lets go: raised as before, after about half a second of tries
    refusals["left"], slept[:] = 10**6, []
    with pytest.raises(PermissionError):
        rs.write_watch_lease(lease, 200.0)
    assert len(slept) == rs.WATCH_REPLACE_TRIES - 1 and 0.3 <= sum(slept) <= 0.6, slept
    assert rs.read_watch_lease(lease) == {"pid": me, "written": 100.0}, "the old lease stays whole"
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([watch.name, lease.name]), "no temp file left"
    # two writers never share a temp name: it carries the writing process's id
    refusals["left"], sources[:] = 0, []
    rs.write_watch_lease(lease, 300.0)
    monkeypatch.setattr(rs.os, "getpid", lambda: 424242)
    rs.write_watch_lease(lease, 400.0, pid=me)
    rs.save_watch_state(watch, records)
    monkeypatch.undo()
    assert sources == [f"{lease.name}.{me}.tmp", f"{lease.name}.424242.tmp", f"{watch.name}.424242.tmp"], sources
    assert rs.read_watch_lease(lease) == {"pid": me, "written": 400.0}
    if sys.platform != "win32":
        return
    # a real reader on Windows: the file held open refuses the move until the reader lets go
    handle = watch.open("r", encoding="utf-8")
    let_go: list[float] = []

    def close_reader(seconds: float) -> None:
        let_go.append(seconds)
        handle.close()

    monkeypatch.setattr(rs, "_watch_replace_sleep", close_reader)
    rs.save_watch_state(watch, {})
    assert handle.closed and let_go == [rs.WATCH_REPLACE_PAUSE_S], "refused once while held, then moved"
    assert rs.load_watch_state(watch) == {}


def cli_watch_file(tmp_path: Path, home: Path) -> Path:
    """Where a `watch` subprocess run with TMP/TEMP/TMPDIR set to `tmp_path` keeps its file."""
    return tmp_path / rs.watch_state_path(home, "demo").name


def private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(tmp_path))


def private_temp_here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`private_temp`, and the same for this process: `tempfile` caches its folder on first use."""
    private_temp(tmp_path, monkeypatch)
    monkeypatch.setattr(rs.tempfile, "tempdir", str(tmp_path))


class _StopWatching(Exception):
    """Ends a `watch` loop from its patched `sleep`."""


def _watch_turns(
    home: Path, monkeypatch: pytest.MonkeyPatch, turns: int, poll: Any, clock: dict[str, float],
) -> None:
    """`watch` (not `--once`) for `turns` loop turns: `poll` replaces `watch_once`, `clock["now"]`
    is the watcher's time, and the patched `sleep` ends the loop after the last turn."""
    slept: list[int] = []
    real_sleep = rs.time.sleep

    def sleep(seconds: float) -> None:
        # `rs.time` is the `time` module itself: `subprocess` waits on POSIX (the start's `ps`) in
        # sleeps under a second, so only the loop's own `sleep(max(1, interval))` is a turn
        if seconds < 1:
            real_sleep(seconds)
            return
        slept.append(1)
        if len(slept) == turns:
            raise _StopWatching

    monkeypatch.setattr(rs, "watch_once", poll)
    monkeypatch.setattr(rs.time, "sleep", sleep)
    with pytest.raises(_StopWatching):
        rs.watch(home, None, 60, False, True, [], False, clock=lambda: clock["now"])


@needs_git
def test_watch_writes_its_lease_before_a_poll_that_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path)
    make_state(home)
    lease = rs.watch_lease_path(home, "demo")
    assert lease.parent == rs.watch_state_path(home, "demo").parent == tmp_path, "beside the watch file"
    assert lease.name == rs.watch_state_path(home, "demo").name[: -len(".json")] + ".lease"
    assert not lease.exists()
    t0 = float(int(time.time()) // 60 * 60)
    clock = {"now": t0}
    seen: list[Any] = []
    replaced: list[tuple[Path, Path, Any]] = []
    real_replace = rs.os.replace

    def spy_replace(src: Any, dst: Any) -> None:
        # what a reader finds at the lease's path just before the swap: nothing, or a whole lease
        if Path(dst) == lease:
            replaced.append((Path(src), rs.read_watch_lease(lease), json.loads(Path(src).read_text(encoding="utf-8"))))
        real_replace(src, dst)

    def failing_poll(root: Path, slug: Any, slices: Any, use_gh: bool = False, now: Any = None) -> list[str]:
        seen.append(rs.read_watch_lease(lease))  # the lease as the poll starts
        clock["now"] += 25 * 60  # the poll runs long, then fails
        raise rs.RoadmapError("poll failed")

    monkeypatch.setattr(rs.os, "replace", spy_replace)
    _watch_turns(home, monkeypatch, 2, failing_poll, clock)
    me = os.getpid()
    # each turn wrote it before its poll, with this process and the time the turn began
    assert seen == [{"pid": me, "written": t0}, {"pid": me, "written": t0 + 25 * 60}], seen
    assert rs.read_watch_lease(lease) == {"pid": me, "written": t0 + 25 * 60}, "the failed poll left it fresh"
    assert capsys.readouterr().out.splitlines() == ["error poll failed", "error poll failed"]
    # replaced in one step from a temp file beside it: a reader sees the old lease or the new one
    assert [entry[1] for entry in replaced] == [None, {"pid": me, "written": t0}]
    assert all(src.parent == lease.parent and src != lease for src, _old, _new in replaced)
    assert [entry[2]["written"] for entry in replaced] == [t0, t0 + 25 * 60]
    assert not lease.with_name(lease.name + ".tmp").exists()
    assert not list(lease.parent.glob(lease.name + ".*.tmp")), "no temp file of any writer stays behind"
    # `--once` is one loop turn: the lease comes first there too
    clock["now"] = t0 + 90 * 60
    assert rs.watch(home, None, 60, True, False, [], False, clock=lambda: clock["now"]) == 1
    assert rs.read_watch_lease(lease) == {"pid": me, "written": t0 + 90 * 60}


@needs_git
def test_lease_that_cannot_be_parsed_is_no_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp_here(tmp_path, monkeypatch)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    _building(home, tmp_path)
    lease = rs.watch_lease_path(home, "demo")
    now = time.time()
    whole = json.dumps({"version": 1, "pid": os.getpid(), "written": now})
    lease.write_text(whole, encoding="utf-8")
    # the control: a whole lease of a running process is live, so no lead is gone
    assert rs.read_watch_lease(lease) == {"pid": os.getpid(), "written": now}
    payload = rs.gather_status(home, None, [], use_gh=False)
    api = next(item for item in payload["slices"] if item["id"] == "api")
    assert payload["watcher"]["live"] is True and api["flags"] == ["orphaned"]
    broken = [
        "", "{", whole[: len(whole) // 2], "not json", '["a list"]', "null",
        json.dumps({"version": 2, "pid": os.getpid(), "written": now}),
        json.dumps({"pid": os.getpid(), "written": now}),
        json.dumps({"version": 1, "pid": str(os.getpid()), "written": now}),
        json.dumps({"version": 1, "pid": -1, "written": now}),
        json.dumps({"version": 1, "pid": 0, "written": now}),
        json.dumps({"version": 1, "pid": True, "written": now}),
        json.dumps({"version": 1, "pid": os.getpid()}),
        json.dumps({"version": 1, "pid": os.getpid(), "written": "now"}),
    ]
    # values that parse but are absurd: a pid no platform has, a time that is no time
    absurd = [
        json.dumps({"version": 1, "pid": 2**31, "written": now}),
        json.dumps({"version": 1, "pid": 2**32, "written": now}),
        json.dumps({"version": 1, "pid": 2**64, "written": now}),
        '{"version": 1, "pid": %d, "written": NaN}' % os.getpid(),
        '{"version": 1, "pid": %d, "written": Infinity}' % os.getpid(),
        '{"version": 1, "pid": %d, "written": -Infinity}' % os.getpid(),
        '{"version": 1, "pid": %d, "written": 1e999}' % os.getpid(),
        '{"version": 1, "pid": %d, "written": %d}' % (os.getpid(), 10**400),
        json.dumps({"version": 1, "pid": os.getpid(), "written": -1.0}),
        json.dumps({"version": 1, "pid": os.getpid(), "written": -60}),
    ]
    for text in broken + absurd:
        lease.write_text(text, encoding="utf-8")
        assert rs.read_watch_lease(lease) is None, text
        assert rs.watch_lease_live(rs.read_watch_lease(lease), now, alive=lambda pid: True) is False, text
    # the largest pid any platform uses is still a lease
    lease.write_text(json.dumps({"version": 1, "pid": 2**31 - 1, "written": now}), encoding="utf-8")
    assert rs.read_watch_lease(lease) == {"pid": 2**31 - 1, "written": now}
    # status --live never fails because of a lease: an absurd one is no lease, exit 0 (a pid past
    # 2**32 once crashed the Windows process check; a huge integer `written` overflows a float)
    for text in (absurd[1], absurd[3], absurd[6], absurd[7]):
        lease.write_text(text, encoding="utf-8")
        payload = _status_live(home, "--live", "")
        assert payload["watcher"] == {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}, text
        assert _api(payload)["flags"] == ["orphaned", "lead-lost"], text
    # what status makes of it: a half-written lease and a corrupt pid, each no lease at all
    for text in (whole[: len(whole) // 2], json.dumps({"version": 1, "pid": -1, "written": now})):
        lease.write_text(text, encoding="utf-8")
        payload = rs.gather_status(home, None, [], use_gh=False)
        api = next(item for item in payload["slices"] if item["id"] == "api")
        assert payload["watcher"] == {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}, text
        assert api["flags"] == ["orphaned", "lead-lost"], text
    lease.write_bytes(b"\xff\xfe\x00garbage")
    assert rs.read_watch_lease(lease) is None


def test_lease_absent_is_not_live(tmp_path: Path) -> None:
    lease = tmp_path / "roadmap-watch-abc-demo.lease"
    now = time.time()
    rs.write_watch_lease(lease, now)  # this process: running
    assert rs.watch_lease_live(rs.read_watch_lease(lease), now) is True, "the control: a lease is live"
    lease.unlink()
    assert rs.read_watch_lease(lease) is None
    assert rs.watch_lease_live(rs.read_watch_lease(lease), now) is False
    # no lease is never live, whatever the process check or the age rule would say
    assert rs.watch_lease_live(None, now, alive=lambda pid: True) is False
    assert rs.watch_lease_live(None, now, alive=None) is False


def test_lease_of_a_gone_process_is_not_live(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    lease = tmp_path / "roadmap-watch-abc-demo.lease"
    now = time.time()
    rs.write_watch_lease(lease, now, pid=child.pid)
    record = rs.read_watch_lease(lease)
    assert record == {"pid": child.pid, "written": now}
    assert rs.watch_lease_live(record, now, alive=None) is True, "the age rule alone would call it live"
    # a deliberate change (step 4, 1c): a lease whose process is gone still counts for ten minutes after its
    # last write, since a watcher flickers between one monitor's expiry and the next
    assert rs.watch_lease_live(record, now) is True, "fresh: its process is gone, but it flickers"
    assert rs.watch_lease_live(record, now + 9 * 60 + 59) is True
    assert rs.watch_lease_live(record, now + 11 * 60) is False, "gone for 11 minutes: gone"


@needs_git
def test_lease_of_a_running_process_is_live_however_old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        lease = tmp_path / "roadmap-watch-abc-demo.lease"
        now = time.time()
        rs.write_watch_lease(lease, now - 6 * 3600, pid=child.pid)
        record = rs.read_watch_lease(lease)
        assert rs.watch_lease_live(record, now, alive=None) is False, "the age rule alone would call it dead"
        assert rs.watch_lease_live(record, now) is True, "six hours old, and its process runs"
        assert child.poll() is None, "checking never stops or signals the process"
        assert rs.watch_lease_live(record, now) is True and child.poll() is None, "nor does checking again"
    finally:
        child.kill()
        child.wait()
    # a slow poll: the watcher writes the lease, then polls for 25 minutes; its process still runs
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path / "repo")
    make_state(home)
    clock = {"now": time.time()}
    start = clock["now"]

    def slow_poll(root: Path, slug: Any, slices: Any, use_gh: bool = False, now: Any = None) -> list[str]:
        clock["now"] += 25 * 60
        return []

    _watch_turns(home, monkeypatch, 1, slow_poll, clock)
    after = rs.read_watch_lease(rs.watch_lease_path(home, "demo"))
    assert after == {"pid": os.getpid(), "written": start}
    assert rs.watch_lease_live(after, clock["now"], alive=None) is False, "25 minutes: past the age rule"
    assert rs.watch_lease_live(after, clock["now"]) is True, "a slow poll does not age it out"


@needs_git
def test_watch_turns_counts_only_the_loops_own_sleep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # a short sleep elsewhere (as `subprocess` does on POSIX while `ps` runs) is not a turn
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path)
    make_state(home)
    clock = {"now": time.time()}
    finished: list[bool] = []

    def napping_poll(root: Path, slug: Any, slices: Any, use_gh: bool = False, now: Any = None) -> list[str]:
        rs.time.sleep(0.001)
        rs.time.sleep(0.001)
        finished.append(True)
        return []

    _watch_turns(home, monkeypatch, 1, napping_poll, clock)
    assert finished == [True], "the poll ran to its end, once"
    assert rs.read_watch_lease(rs.watch_lease_path(home, "demo")) == {"pid": os.getpid(), "written": clock["now"]}


def test_lease_unverifiable_process_falls_back_to_ten_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lease = tmp_path / "roadmap-watch-abc-demo.lease"
    written = time.time()
    rs.write_watch_lease(lease, written, pid=4242)
    record = rs.read_watch_lease(lease)
    asked: list[int] = []

    def no_process_api(pid: int) -> bool:
        asked.append(pid)
        raise OSError("the process table cannot be read")

    assert rs.WATCH_LEASE_FALLBACK_MIN == 10
    for check in (no_process_api, None):
        assert rs.watch_lease_live(record, written + 9 * 60, alive=check) is True
        assert rs.watch_lease_live(record, written + 9 * 60 + 59, alive=check) is True
        assert rs.watch_lease_live(record, written + 10 * 60, alive=check) is False
        assert rs.watch_lease_live(record, written + 11 * 60, alive=check) is False
    assert asked and set(asked) == {4242}, "the check was tried first"
    # a process that runs is live whatever the age; one that is gone is live for ten minutes after the write
    assert rs.watch_lease_live(record, written + 60, alive=lambda pid: False) is True
    assert rs.watch_lease_live(record, written + 11 * 60, alive=lambda pid: False) is False
    assert rs.watch_lease_live(record, written + 11 * 60, alive=lambda pid: True) is True
    # a check that answers "cannot check" (None), or fails in any way at all, falls back to the age
    def odd_failure(pid: int) -> bool:
        raise RuntimeError("not an OSError")

    for check in (lambda pid: None, odd_failure):
        assert rs.watch_lease_live(record, written + 9 * 60, alive=check) is True
        assert rs.watch_lease_live(record, written + 11 * 60, alive=check) is False
    if sys.platform != "win32":
        return
    # running and gone stay apart from "cannot check": this process runs, a pid no process has is gone
    assert rs.doctor.pid_running(os.getpid()) is True
    assert rs.doctor.pid_running(rs.WATCH_LEASE_PID_MAX) is False
    # the real default checker, on a real process this user cannot open: pid 4, the System
    # process, refuses OpenProcess with access denied; it runs, but cannot be checked. An
    # elevated session (a CI runner) may open it: then only this leg is left out.
    if rs.doctor.pid_running(4) is None:
        assert rs.doctor.pid_alive(4) is False, "pid_alive keeps its meaning for its other callers"
        system = tmp_path / "system.lease"
        rs.write_watch_lease(system, written, pid=4)
        record = rs.read_watch_lease(system)
        assert record == {"pid": 4, "written": written}
        assert rs.watch_lease_live(record, written + 60) is True, "fresh: live by the age rule"
        assert rs.watch_lease_live(record, written + 9 * 60 + 59) is True
        assert rs.watch_lease_live(record, written + 11 * 60) is False, "11 minutes old: not live"
    # whatever the privileges: OpenProcess refused with access denied (5) cannot be checked, and
    # with ERROR_INVALID_PARAMETER (87) the process is gone; any other refusal cannot be checked
    for error, expected in ((5, None), (87, False), (6, None)):
        monkeypatch.setattr(rs.doctor, "_win_open_process", lambda kernel32, pid, e=error: (0, e))
        assert rs.doctor.pid_running(os.getpid()) is expected, error
        assert rs.doctor.pid_alive(os.getpid()) is False, error
        lease_of_me = {"pid": os.getpid(), "written": written}
        assert rs.watch_lease_live(lease_of_me, written + 60) is True, error  # 1c: a gone process flickers ten minutes
        assert rs.watch_lease_live(lease_of_me, written + 11 * 60) is False, error
    monkeypatch.undo()


def _status_live(home: Path, *extra: str) -> dict[str, Any]:
    """`status --no-gh` through the CLI, as a fresh session runs it."""
    out = run_cli(home, "status", "--no-gh", *extra)
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout)


def _api(payload: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in payload["slices"] if item["id"] == "api")


@needs_git
def test_status_flags_an_orphaned_agent_lead_without_a_live_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")  # age 0: not stale
    lease = cli_watch_file(tmp_path, home).with_suffix(".lease")
    assert _row(home)["lead"] == "agent" and not lease.exists()
    payload = _status_live(home, "--live", "")
    assert _api(payload)["status"] == "building"
    assert _api(payload)["flags"] == ["orphaned", "lead-lost"], "gone at once, without waiting out stale-after"
    assert payload["watcher"] == {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}
    # this session's own lead: not orphaned, so not gone
    assert _api(_status_live(home, "--live", "lead-api"))["flags"] == []
    # without --live nothing changes: no orphaned, no lead-lost, no watcher field
    plain = _status_live(home)
    assert _api(plain)["flags"] == [] and "watcher" not in plain
    # a lease whose process is gone is no live watcher once it is ten minutes old (1c: a fresh one flickers)
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    rs.write_watch_lease(lease, time.time() - 11 * 60, pid=child.pid)
    payload = _status_live(home, "--live", "")
    assert _api(payload)["flags"] == ["orphaned", "lead-lost"]
    assert payload["watcher"]["live"] is False and payload["watcher"]["pid"] == child.pid


@needs_git
def test_status_never_flags_a_headless_lead_as_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    assert _api(_status_live(home, "--live", ""))["flags"] == ["orphaned", "lead-lost"], "the control: an agent lead"
    _set(home, "api", "lead=headless")
    payload = _status_live(home, "--live", "")
    assert _api(payload)["status"] == "building" and payload["watcher"]["live"] is False
    assert _api(payload)["flags"] == ["orphaned"], "a headless lead can outlive its session"
    # stale too: still never gone, the ladder decides
    old = time.time() - 50 * 60
    set_mtime(wt / "tasks" / "roadmap" / "api.md", old)
    assert _api(_status_live(home, "--live", ""))["flags"] == ["orphaned", "stale"]


@needs_git
def test_status_reports_a_live_lease_and_flags_no_lead_as_gone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _second_lead(home, tmp_path)
    lease = cli_watch_file(tmp_path, home).with_suffix(".lease")
    before = _status_live(home, "--live", "")
    assert _api(before)["flags"] == ["orphaned", "lead-lost"], "the control: no lease"
    # another session's watcher: this test's own process, which runs; its lease three hours old
    rs.write_watch_lease(lease, time.time() - 3 * 3600, pid=os.getpid())
    payload = _status_live(home, "--live", "")
    watcher = payload["watcher"]
    assert watcher["live"] is True and watcher["pid"] == os.getpid() and 179 <= watcher["age_min"] <= 181, watcher
    building = [item for item in payload["slices"] if item["status"] == "building"]
    assert {item["id"] for item in building} == {"api", "ui"}
    for item in building:
        assert "orphaned" in item["flags"] and "lead-lost" not in item["flags"], item


@needs_git
def test_cli_watch_once_persists_stage_and_print_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, wt, state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    set_mtime(wt / "tasks" / "roadmap" / "api.md", time.time() - 100 * 3600)  # only the 2020 commit and this: dead
    path = cli_watch_file(tmp_path, home)
    first = run_cli(home, "watch", "--interval", "1", "--once", "--reset")
    assert first.returncode == 0 and re.fullmatch(r"dead id=api age=\d+m", first.stdout.strip()), first.stdout + first.stderr
    record = json.loads(path.read_text(encoding="utf-8"))["slices"]["api"]
    assert record["stage"] == "dead" and abs(record["printed"] - time.time()) < 120
    assert "strikes" not in path.read_text(encoding="utf-8")
    again = run_cli(home, "watch", "--interval", "1", "--once")  # a new process, inside the 30 minutes
    assert again.returncode == 0 and again.stdout == "", again.stdout

    def backdate_print(minutes: int) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["slices"]["api"]["printed"] -= minutes * 60
        path.write_text(json.dumps(data), encoding="utf-8")

    backdate_print(20)
    assert run_cli(home, "watch", "--interval", "1", "--once").stdout == "", "20 minutes: still inside"
    backdate_print(15)
    late = run_cli(home, "watch", "--interval", "1", "--once")
    assert re.fullmatch(r"dead id=api age=\d+m", late.stdout.strip()), late.stdout + late.stderr
    # a relaunch: forget the slice and restart its clock; the replacement gets a full grace period
    rs.apply_set(state, "slice", "api", [f"started={datetime.now().strftime('%Y-%m-%dT%H:%M')}"])
    rs.save_state(state)
    relaunched = run_cli(home, "watch", "--interval", "1", "--once", "--forget", "api")
    assert relaunched.returncode == 0 and relaunched.stdout == ""
    assert json.loads(path.read_text(encoding="utf-8"))["slices"]["api"]["stage"] == ""
    away = run_cli(wt, "watch", "--interval", "1", "--once")
    assert away.returncode == 1 and json.loads(away.stdout)["error"]  # JSON error, not an event line


@needs_git
def test_watch_state_in_the_old_format_loads_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    loose = tmp_path / "old.json"
    loose.write_text(json.dumps({"strikes": {"api": 3}, "seen": {"api": "abc:12"}}), encoding="utf-8")
    assert rs.load_watch_state(loose) == {}
    private_temp(tmp_path, monkeypatch)
    home, wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    set_mtime(wt / "tasks" / "roadmap" / "api.md", time.time() - 60 * 60)  # 60 minutes: stale, not dead
    path = cli_watch_file(tmp_path, home)
    path.write_text(json.dumps({"strikes": {"api": 7}, "seen": {"api": git(wt, "rev-parse", "HEAD")}}), encoding="utf-8")
    out = run_cli(home, "watch", "--interval", "1", "--once")  # no --reset: the old file is read
    assert out.returncode == 0 and re.fullmatch(r"stale id=api age=6[01]m", out.stdout.strip()), out.stdout + out.stderr
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 2 and "strikes" not in data and data["slices"]["api"]["stage"] == "stale"


# --- kickoffs and lead reports ---

REPORT = """Some chatter.

## Lead report
- slice: api
- pr: https://github.com/x/y/pull/12
- status: done
- verification: python -m pytest tests/api -q -> 12 passed
- concerns: none
"""


def test_parse_lead_report() -> None:
    assert rs.parse_lead_report(REPORT) == {
        "slice": "api", "pr": "https://github.com/x/y/pull/12", "status": "done",
        "verification": "python -m pytest tests/api -q -> 12 passed", "concerns": "none",
    }
    with pytest.raises(rs.RoadmapError, match="status"):
        rs.parse_lead_report(REPORT.replace("- status: done\n", ""))
    with pytest.raises(rs.RoadmapError, match="Lead report"):
        rs.parse_lead_report("nothing here")
    with pytest.raises(rs.RoadmapError, match="maybe"):
        rs.parse_lead_report(REPORT.replace("status: done", "status: maybe"))


def test_parse_lead_report_indented_and_last_block_wins() -> None:
    quoted = "I will end with:\n\n    ## Lead report\n    - slice: api\n    - pr: <url>\n    - status: done | blocked\n"
    final = "\n".join("    " + line for line in REPORT.splitlines()[2:])
    parsed = rs.parse_lead_report(quoted + "\nwork...\n\n" + final.replace("status: done", "status: blocked"))
    assert parsed["status"] == "blocked" and parsed["pr"] == "https://github.com/x/y/pull/12"


REPORTS: dict[str, str] = {
    "lead": REPORT,
    "planner": "## Planner report\n- slice: ui\n- spec: docs/specs/2026-10-31-ui-design.md\n"
               "- plan: docs/plans/2026-10-31-ui.md\n- size: L\n- calls-made: 4\n- codex: folded 2, rejected 1\n"
               "- status: done\n- concerns: none\n",
    "integrator": "## Integrator report\n- wave: 1\n- branch: feature/integrate-demo\n- status: done\n"
                  "- resolved: src/app.ts\n- concerns: none\n",
    "librarian": "## Librarian report\n- notes: 3\n- pages: 2\n- commits: 1\n- collisions: none\n- status: blocked\n",
}


@pytest.mark.parametrize("kind", ["lead", "planner", "integrator", "librarian"])
def test_parse_report_kinds(kind: str) -> None:
    heading, keys = rs.REPORT_SPECS[kind]
    text = "chatter\n\n" + REPORTS[kind]
    parsed = rs.parse_report(text, kind)
    assert list(parsed) == list(keys) and parsed["status"] in ("done", "blocked")
    missing = keys[0]
    with pytest.raises(rs.RoadmapError, match=rf"missing \['{missing}'\]"):
        rs.parse_report(re.sub(rf"- {missing}: .*\n", "", text), kind)
    with pytest.raises(rs.RoadmapError, match="maybe"):
        rs.parse_report(re.sub(r"status: \w+", "status: maybe", text), kind)
    with pytest.raises(rs.RoadmapError, match=re.escape(heading)):
        rs.parse_report("nothing here", kind)
    other = "planner" if kind != "planner" else "lead"
    with pytest.raises(rs.RoadmapError, match=re.escape(heading)):
        rs.parse_report(REPORTS[other], kind)


def test_report_wiki_measure_is_optional() -> None:
    planner = REPORTS["planner"] + "- wiki: 3 searches, 2 cited\n"
    assert rs.parse_report(planner, "planner")["wiki"] == "3 searches, 2 cited"
    assert "wiki" not in rs.parse_report(REPORTS["planner"], "planner"), "a report without it still parses"
    lead = REPORT + "- wiki: 4 cited, 1 opened\n"
    assert rs.parse_report(lead, "lead")["wiki"] == "4 cited, 1 opened"
    assert "wiki" not in rs.parse_lead_report(REPORT)
    with pytest.raises(rs.RoadmapError, match=re.escape("`<n> cited, <n> opened`")):
        rs.parse_report(REPORT + "- wiki: lots\n", "lead")
    with pytest.raises(rs.RoadmapError, match=re.escape("`<n> searches, <n> cited`")):
        rs.parse_report(REPORTS["planner"] + "- wiki: 4 cited, 1 opened\n", "planner")
    for name, line in (("plan-kickoff.md", "    - wiki: <n> searches, <n> cited"), ("lead-kickoff.md", "    - wiki: <n> cited, <n> opened")):
        assert line in (rs.REFERENCES / name).read_text(encoding="utf-8"), name


def test_librarian_report_skipped_notes() -> None:
    base = REPORTS["librarian"]
    assert "skipped" not in rs.parse_report(base, "librarian"), "an old librarian report still parses as before"
    assert rs.parse_report(base + "- skipped: none\n", "librarian")["skipped"] == []
    parsed = rs.parse_report(
        base + "- skipped: `2026-11-09-api-thresholds.md` (no TLDR line); 2026-11-10-ui-x.md (bad as_of: soon); odd.md\n",
        "librarian",
    )
    assert parsed["skipped"] == [
        {"note": "2026-11-09-api-thresholds.md", "reason": "no TLDR line"},
        {"note": "2026-11-10-ui-x.md", "reason": "bad as_of: soon"},
        {"note": "odd.md", "reason": ""},
    ]
    assert "    - skipped: " in (rs.REFERENCES / "librarian-kickoff.md").read_text(encoding="utf-8")


@needs_git
def test_record_report_logs_the_wiki_measure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    report = tmp_path / "lead.md"
    report.write_text(REPORT + "- wiki: 2 cited, 1 opened\n", encoding="utf-8")
    out = run_cli(home, "report", str(report))
    assert out.returncode == 0 and json.loads(out.stdout)["wiki"] == "2 cited, 1 opened"
    planner = tmp_path / "planner.md"
    planner.write_text(REPORTS["planner"].replace("slice: ui", "slice: api") + "- wiki: 3 searches, 2 cited\n", encoding="utf-8")
    assert run_cli(home, "report", str(planner), "--kind", "planner").returncode == 0
    log = rs.load_state(home, None).sections["Log"]
    assert "wiki lead api: 2 cited, 1 opened" in log and "wiki planner api: 3 searches, 2 cited" in log
    report.write_text(REPORT, encoding="utf-8")
    before = rs.load_state(home, None).sections["Log"]
    assert run_cli(home, "report", str(report)).returncode == 0
    assert rs.load_state(home, None).sections["Log"] == before, "no wiki line, nothing logged"


def test_parse_report_refuses_unknown_kind_and_cli_kind(tmp_path: Path) -> None:
    with pytest.raises(rs.RoadmapError, match="report kind"):
        rs.parse_report(REPORT, "boss")
    report = tmp_path / "planner.md"
    report.write_text(REPORTS["planner"], encoding="utf-8")
    out = run_cli(tmp_path, "report", str(report), "--kind", "planner")
    assert out.returncode == 0 and json.loads(out.stdout)["calls-made"] == "4"
    assert run_cli(tmp_path, "report", str(report)).returncode == 1, "the default kind is lead"


def test_render_planner_kickoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = planned_state(tmp_path)
    rs.apply_set(state, "slice", "ui", ["plan="])
    state.context["ui"] = BLOCK
    text = rs.render_kickoff("planner", state, tmp_path, "ui", {}, "dev", "", today=date(2026, 10, 31))
    assert "$" not in text.replace("$HOME", ""), "only the shell's $HOME is left for the planner"
    assert text.startswith("1. You are the planner for slice `ui` (Dashboard UI, size L) of roadmap `demo`")
    for part in (
        "docs/plans/2026-10-31-ui.md", "docs/specs/2026-10-31-ui-design.md", "api: src/api/**, tests/api/**",
        "api: GET /api/orders", "Codex review: on.", "Paging", "No repo wiki in this repo.",
        f"{(rs.REFERENCES / 'handoff-block.md').as_posix()}", '"id": "ui"', "## Planner report\n    - slice: ui",
        "never edit `docs/roadmap/demo.md`",
    ):
        assert part in text, part
    assert text.index("1. You are") < text.index("2. Inputs") < text.index("8. End with")
    rs.gate_row(state, "keys")["blocks"] = "ui"
    state.gates.append(rs._blank_gate(id="memo", title="Memo", kind="advisory", blocks="ui", **{"done-when": "memo read"}))
    rs.apply_set(state, "slice", "ui", ["codex=no"])
    vars_ = rs.planner_vars(state, tmp_path, "ui", date(2026, 10, 31))
    assert vars_["blocking_gates"] == "keys — key in .env", "an advisory gate is not a blocking gate"
    assert vars_["codex_line"] == "Codex review: off for this slice."
    assert vars_["wiki_rule"] == f"No repo wiki in this repo. {rs.PLANNER_HOME_PATHS}"
    (tmp_path / "docs" / "wiki").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    script = _roadwiki_at(monkeypatch, tmp_path / "plugin")
    with pytest.raises(rs.RoadmapError, match="wiki_compile.py not found"):
        rs.planner_vars(state, tmp_path, "api", date(2026, 10, 31))
    script.parent.mkdir()
    script.write_text("# stub\n", encoding="utf-8")
    vars_ = rs.planner_vars(state, tmp_path, "api", date(2026, 10, 31))
    home = Path(state.header["home"]).as_posix()
    rule = vars_["wiki_rule"]
    assert rule.startswith("Repo wiki: do not read docs/wiki/index.md.")
    assert (f'`python3 "{script.as_posix()}" --wiki {home}/docs/wiki find <terms>` (`python` where `python3` is'
            ' not found), at most three times') in rule
    assert "at most six pages, only ones a hit names" in rule and "lead's read list" in rule
    assert rule.endswith("referred to by its home path, never a worktree path.")
    assert vars_["wiki_script"] == script.as_posix()
    text = rs.render_kickoff("planner", state, tmp_path, "ui", {}, "dev", "", today=date(2026, 10, 31))
    assert f"gates `keys — key in .env`. {rule}" in text, "the rule is prose, never wrapped in backticks"
    assert "    - wiki: <n> searches, <n> cited" in text
    assert vars_["context"] == "(no Context block)" and vars_["dep_provides"] == "none"
    assert vars_["owned_elsewhere"] == "none", "ui has no plan; api's own plan is not elsewhere"
    rs.apply_set(state, "slice", "api", ["plan="])
    assert rs.planner_vars(state, tmp_path, "ui", date(2026, 10, 31))["dep_provides"] == "api: (not planned yet)"


def test_render_planner_refuses_planned_or_parked(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="slice api already has a plan"):
        rs.render_kickoff("planner", state, tmp_path, "api", {}, "dev", "", today=date(2026, 10, 31))
    with pytest.raises(rs.RoadmapError, match="docs is parked"):
        rs.render_kickoff("planner", state, tmp_path, "docs", {}, "dev", "", today=date(2026, 10, 31))


def test_integration_target_wave_suffix(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    assert rs.integration_branch_name("demo", 1) == "feature/integrate-demo"
    assert rs.integration_branch_name("demo", 3) == "feature/integrate-demo-w3"
    target = rs.integration_target(state, tmp_path)
    assert target["branch"] == "feature/integrate-demo" and target["wave"] == 1
    assert target["worktree"].endswith("/integrate-demo") and "\\" not in target["worktree"]
    assert target["worktree"].startswith(rs.worktrees_dir().as_posix())
    state.header["wave"] = "2"
    target = rs.integration_target(state, tmp_path)
    assert target["branch"] == "feature/integrate-demo-w2" and target["wave"] == 2
    assert target["worktree"].endswith("/integrate-demo-w2")


def test_wave_order_keeps_the_header_wave_repo_slices(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    assert rs.wave_order(state) == ["api", "ui"], "docs is parked"
    rs.slice_row(state, "ui")["wave"] = "2"
    assert rs.wave_order(state) == ["api"]
    state.header["wave"] = "2"
    assert rs.wave_order(state) == ["ui"]


def test_render_integrator_kickoff(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    state.header["merge-policy"] = "integrate"
    problem = "Conflict between api and ui in src/api/client.py after merging ui."
    text = rs.render_kickoff("integrator", state, tmp_path, None, {}, "dev", "", problem=problem)
    assert "$" not in text
    target = rs.integration_target(state, tmp_path)
    assert text.startswith("You are the integrator for wave 1 of roadmap `demo`")
    for part in (
        f'cd "{target["worktree"]}" && ', "`feature/integrate-demo`", "`api, ui`", problem, "git merge --abort",
        "none (no repo wiki)", "Prove a fix with the failing tests the problem names", f"{(rs.REFERENCES / 'git-rules.md').as_posix()}",
        "## Integrator report\n    - wave: 1\n    - branch: feature/integrate-demo",
    ):
        assert part in text, part
    for key in rs.REPORT_SPECS["integrator"][1]:
        assert f"    - {key}: " in text, key
    with pytest.raises(rs.RoadmapError, match="kickoff integrator needs --problem-from <file>"):
        rs.render_kickoff("integrator", state, tmp_path, None, {}, "dev", "")
    (tmp_path / "docs" / "wiki").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    text = rs.render_kickoff("integrator", state, tmp_path, None, {}, "dev", "", problem=problem)
    assert "docs/wiki/raw/????-??-??-api-*.md, docs/wiki/raw/????-??-??-ui-*.md" in text


CUT_PROBLEM = "Merging `feature/ui` into `feature/api` stopped on src/app.py; $(rm -rf x) is quoted text, not a command."


def _cut_state(tmp_path: Path) -> rs.State:
    state = planned_state(tmp_path)
    state.header["setup-install"] = "npm ci"
    rs.apply_set(state, "slice", "api", ["worktree=" + (tmp_path / "wt" / "api").as_posix(), "branch=feature/api"])
    return state


def test_render_cut_kickoff(tmp_path: Path) -> None:
    state = _cut_state(tmp_path)
    text = rs.render_kickoff("cut", state, tmp_path, "api", {}, "dev", "", problem=CUT_PROBLEM + "\n")
    flat = " ".join(text.split())
    worktree = (tmp_path / "wt" / "api").as_posix()
    assert text.startswith("You are the cut agent for slice `api` (Public API) of roadmap `demo`")
    assert text.count("$") == 1 and "$(rm -rf x)" in text, "only the problem text may hold a dollar sign"
    for part in (
        f'cd "{worktree}" && ', "`feature/api`", CUT_PROBLEM, f'cd "{worktree}" && npm ci', f'cd "{worktree}" && npm test > ',
        "`dev`", tmp_path.as_posix(), (rs.REFERENCES / "git-rules.md").as_posix(), rs.state_command(),
        "baseline compare --from", "Never add `--record`.",
        "git add -A`, then `git merge --abort`, then `git status --porcelain`",
        "which must print nothing", "Never push", "applied as given",
        "both sides added different lines at the same place",
        "A conflict is mechanical when both sides' changes can stand together and no behaviour has to be chosen",
        "When unsure: not mechanical.", "fix it before you commit", "before the merge commit",
        # the probe of 2026-11-27: a side taken whole on a rule found in the repository is the owner's call
        "Taking one side's version of a file whole, and dropping a change the other side made there",
        "is never mechanical, even when a plan, a document or a comment in the repository says which side wins",
        "Only the problem text carries such a decision.",
    ):
        assert part in flat, part
    assert flat.index("npm ci") < flat.index("npm test >") < flat.index("git commit --no-edit")
    assert "## Cut report\n    - slice: api\n    - branch: <" in text
    for key in rs.REPORT_SPECS["cut"][1]:
        assert f"    - {key}: " in text, key
    with pytest.raises(rs.RoadmapError, match="kickoff cut needs --problem-from <file>"):
        rs.render_kickoff("cut", state, tmp_path, "api", {}, "dev", "", problem="  \n")
    with pytest.raises(rs.RoadmapError, match="kickoff cut needs a slice id"):
        rs.render_kickoff("cut", state, tmp_path, None, {}, "dev", "", problem="x")


def test_render_cut_kickoff_for_an_other_repo_slice(tmp_path: Path) -> None:
    triage = {"slices": [*TRIAGE["slices"], {"id": "reader", "title": "Reader", "lane": "other:svc", "depends_on": ["api"],
                                             "plan_after": "", "size": "M", "lead": "agent"}], "gates": TRIAGE["gates"]}
    state = rs.init_state("demo", tmp_path / "owner", triage)
    state.repos.append({c: "" for c in rs.REPO_COLUMNS} | {
        "name": "svc", "path": "/x/svc", "trunk": "release", "home": "/w/svc-release",
        "setup-install": "make deps", "setup-checks": "make test"})
    rs.apply_set(state, "slice", "reader", ["worktree=/w/trees/svc-reader", "branch=feature/reader"])
    text = rs.render_kickoff("cut", state, tmp_path, "reader", {}, "dev", "", problem="a conflict")
    assert "$" not in text
    assert 'cd "/w/trees/svc-reader" && make deps' in text and 'cd "/w/trees/svc-reader" && make test > ' in text
    assert "`release`" in text and "`/w/svc-release`" in text, "home and trunk are the repository's"
    owner = (tmp_path / "owner").as_posix()
    assert f'cd "{owner}" && ' in text, "the baseline is read where the roadmap file lives"


@needs_git
def test_cut_kickoff_cli_reads_the_problem_file(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    out = run_cli(home, "kickoff", "cut", "api")
    assert out.returncode == 1 and "kickoff cut needs --problem-from <file>" in json.loads(out.stdout)["error"]
    problem = tmp_path / "problem.txt"
    problem.write_text("src/app.py conflicts; $(echo hi) and `ls` stay text\n", encoding="utf-8")
    out = run_cli(home, "kickoff", "cut", "api", "--problem-from", str(problem), "--out", str(tmp_path / "kick.md"))
    assert out.returncode == 0, out.stdout
    text = json.loads(out.stdout)["text"]
    assert "src/app.py conflicts; $(echo hi) and `ls` stay text" in text
    assert (tmp_path / "kick.md").read_text(encoding="utf-8") == text


@needs_git
def test_cut_agent_baseline_compare_reads_home_and_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The kickoff's baseline command runs from home, whose roadmap file holds the current
    `baseline-failures`; a slice worktree's copy is older. Without `--record` nothing is written."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    state.header["setup-checks"] = "npm test"
    rs.apply_set(state, "slice", "api", ["branch=feature/api"])
    rs.save_state(state)
    git(home, "add", "-A")
    git(home, "commit", "-q", "-m", "Add the roadmap file")
    worktree = tmp_path / "trees" / "home-api"
    git(home, "worktree", "add", "-q", str(worktree), "-b", "feature/api", "main")
    state.header["baseline-failures"] = "tests/a.py::test_old"  # what home has now and the worktree has not
    rs.save_state(state)
    checks = tmp_path / "checks.txt"
    checks.write_text("FAILED tests/a.py::test_old - boom\nFAILED tests/b.py::test_new\n", encoding="utf-8")
    text = rs.render_kickoff("cut", state, home, "api", {}, "main", "", problem="a conflict")
    match = re.search(r'`cd "([^"]+)" && (.+?) baseline compare --from <scratchpad>/cut-api-checks\.txt', text)
    assert match, text
    folder, prefix = Path(match.group(1)), shlex.split(match.group(2))
    assert folder.resolve() == home.resolve() and "--slug" in prefix
    before = (home / "docs" / "roadmap" / "demo.md").read_bytes()
    stale = (worktree / "docs" / "roadmap" / "demo.md").read_bytes()
    args = [*prefix, "baseline", "compare", "--from", str(checks), "--exit", "1"]
    ran = subprocess.run(args, cwd=folder, capture_output=True, encoding="utf-8")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert json.loads(ran.stdout) == {"new": ["tests/b.py::test_new"], "known": ["tests/a.py::test_old"]}
    assert (home / "docs" / "roadmap" / "demo.md").read_bytes() == before, "no --record: nothing written"
    assert (worktree / "docs" / "roadmap" / "demo.md").read_bytes() == stale
    from_worktree = subprocess.run(args, cwd=worktree, capture_output=True, encoding="utf-8")
    assert json.loads(from_worktree.stdout)["new"] == ["tests/a.py::test_old", "tests/b.py::test_new"], \
        "run from the worktree it would read the stale copy: that is why the kickoff names home"


def test_render_librarian_kickoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = planned_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="no repo wiki: nothing to compile"):
        rs.render_kickoff("librarian", state, tmp_path, None, {}, "dev", "")
    (tmp_path / "docs" / "wiki" / "raw").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    for name in ("2026-10-30-api-orders.md", "2026-10-31-ui-picker.md", "README.md"):
        (tmp_path / "docs" / "wiki" / "raw" / name).write_text("x\n", encoding="utf-8")
    script = _roadwiki_at(monkeypatch, tmp_path / "plugin")
    with pytest.raises(rs.RoadmapError, match="compile skill not found"):
        rs.render_kickoff("librarian", state, tmp_path, None, {}, "dev", "")
    skill = tmp_path / "plugin" / "skills" / "compile" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# compile\n", encoding="utf-8")
    assert rs.compile_skill_path() == skill
    with pytest.raises(rs.RoadmapError, match="wiki_compile.py not found"):
        rs.render_kickoff("librarian", state, tmp_path, None, {}, "dev", "")
    script.parent.mkdir()
    script.write_text("# stub\n", encoding="utf-8")
    text = rs.render_kickoff("librarian", state, tmp_path, None, {}, "dev", "")
    assert "$" not in text
    assert text.startswith(f"You are the librarian for roadmap `demo`, in `{state.header['home']}` on `dev`")
    for part in (
        skill.as_posix(), script.as_posix(), "2 raw notes wait", "Never edit `docs/roadmap/demo.md`",
        "feature/wiki-compile-", "## Librarian report\n    - notes: ",
    ):
        assert part in text, part
    for key in rs.REPORT_SPECS["librarian"][1]:
        assert f"    - {key}: " in text, key


def test_compile_skill_points_at_the_roadwiki_compile_skill() -> None:
    assert rs.compile_skill_path().as_posix().endswith("roadwiki/skills/compile/SKILL.md")
    assert rs.compile_skill_path().is_file()


@needs_git
def test_cli_kickoff_integrator_problem_from(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    bad = run_cli(home, "kickoff", "integrator")
    assert bad.returncode == 1 and "needs --problem-from <file>" in json.loads(bad.stdout)["error"]
    problem = tmp_path / "problem.md"
    problem.write_text("tests/api/test_x.py fails after merging ui\n", encoding="utf-8")
    out = run_cli(home, "kickoff", "integrator", "--problem-from", str(problem))
    assert out.returncode == 0, out.stdout
    text = json.loads(out.stdout)["text"]
    assert "tests/api/test_x.py fails after merging ui" in text and "`api, ui`" in text


def _template_placeholders() -> set[str]:
    names: set[str] = set()
    for name in ("lead-kickoff.md", "merge-forward-kickoff.md", "lead-wiki.md", "plan-kickoff.md",
                 "integrator-kickoff.md", "librarian-kickoff.md", "cut-kickoff.md", "recheck-kickoff.md"):
        text = (rs.REFERENCES / name).read_text(encoding="utf-8")
        names |= set(re.findall(r"\$([_a-z][_a-z0-9]*)", text))
    return names


def test_kickoff_keys_cover_every_template_placeholder(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    assert _template_placeholders() <= set(rs.KICKOFF_KEYS)
    assert set(rs.kickoff_vars(state, tmp_path, "api", None, "dev")) == set(rs.KICKOFF_KEYS)
    assert set(rs.kickoff_vars(state, tmp_path, "", None, "dev")) == set(rs.KICKOFF_KEYS)


def test_render_lead_kickoff_fills_every_placeholder(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    state.header.update({"setup-install": "npm ci", "setup-env-source": "/x/.env", "setup-port-base": "3100"})
    rs.apply_set(state, "slice", "api", [f"worktree={(tmp_path / 'wt').as_posix()}", "branch=feature/api", "port=3100"])
    handoffs = rs.load_handoffs(state, tmp_path)
    text = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run")
    assert "$" not in text
    assert text.startswith("You are the slice lead for roadmap `demo`, slice `api`")
    assert f'cd "{(tmp_path / "wt").as_posix()}" && ' in text
    assert "PR into `dev`, and never into main either" in text
    assert "`python -m pytest tests/api -q`" in text and "src/api/**, tests/api/**" in text
    assert "/contract" not in text
    assert "Repo wiki" not in text and "newnote" not in text, "no wiki, no wiki paragraph"
    assert "provides `GET /api/orders (JSON list); api.client.fetch_orders(); env API_TOKEN`" in text
    rs.apply_set(state, "slice", "api", ["contract=yes"])
    text = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run")
    assert text.startswith("/contract — derive contract.md from docs/plans/api.md")
    wt = (tmp_path / "wt").as_posix()
    assert f"{wt}/.harness/" in text and "rev-parse --git-path info/exclude" in text
    assert "SendMessage the orchestrator" in text
    assert "tasks/roadmap/api.md and progress.md" in text
    assert "Codex" not in text.splitlines()[0], "Codex on: the contract skill's own rule stands"
    # the user's "no Codex at all" reaches the contract skill, which uses Codex when available
    rs.apply_set(state, "header", "", ["codex=off"])
    line = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run").splitlines()[0]
    assert "Codex is off for this slice: wherever the contract skill would use Codex, take its fallback" in line
    assert line.startswith("/contract — derive contract.md") and "on each evaluator Agent call" in line
    # a row's codex=no counts as well: the user switched Codex off for this slice
    rs.apply_set(state, "header", "", ["codex=on"])
    rs.apply_set(state, "slice", "api", ["codex=no"])
    line = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run").splitlines()[0]
    assert "Codex is off for this slice" in line
    rs.apply_set(state, "slice", "api", ["codex="])
    line = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run").splitlines()[0]
    assert "Codex" not in line, "a contract slice gets Codex by the rule"


def test_render_lead_kickoff_with_repo_wiki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = planned_state(tmp_path)
    rs.apply_set(state, "slice", "api", [f"worktree={(tmp_path / 'wt').as_posix()}", "branch=feature/api"])
    handoffs = rs.load_handoffs(state, tmp_path)
    (tmp_path / "docs" / "wiki").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    script = _roadwiki_at(monkeypatch, tmp_path / "plugin")
    with pytest.raises(rs.RoadmapError, match="wiki_compile.py not found"):
        rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run")
    merge = rs.render_kickoff("merge-forward", state, tmp_path, "api", handoffs, "dev", "")
    assert "Repo wiki" not in merge, "merge-forward leads read no wiki and need no script"
    script.parent.mkdir()
    script.write_text("# stub\n", encoding="utf-8")
    (tmp_path / "docs" / "wiki" / "entities").mkdir()
    (tmp_path / "docs" / "wiki" / "entities" / "auth-service.md").write_text("---\ntitle: x\n---\nTLDR: y\n", encoding="utf-8")
    (tmp_path / "docs" / "wiki" / "concepts").mkdir()
    (tmp_path / "docs" / "wiki" / "concepts" / "spec-only.md").write_text("# Spec only\n\nTLDR: from the spec.\n", encoding="utf-8")
    (tmp_path / "docs" / "plans" / "api.md").write_text(
        "See [[auth-service]] and [[billing]]; [[auth-service]] again.\n\n" + HANDOFF, encoding="utf-8")
    _write(tmp_path, "docs/specs/2026-10-31-api-design.md", "Settled by [[spec-only]] and [[billing]].\n")
    text = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run")
    wt = (tmp_path / "wt").as_posix()
    assert "$" not in text
    assert f"`{wt}/docs/wiki/index.md`" not in text and "Do not read\n  `docs/wiki/index.md`" in text
    # the spec's links first, then the plan's new ones, each once, with the TLDR inline
    assert (
        "  - [[spec-only]] — from the spec. (`docs/wiki/concepts/spec-only.md`)\n"
        "  - [[billing]] (not in the wiki yet)\n"
        "  - [[auth-service]] — y (`docs/wiki/entities/auth-service.md`)\n"
    ) in text, text
    assert f'python3 "{script.as_posix()}" --wiki "{wt}/docs/wiki" newnote --author api --slug' in text
    assert f'python3 "{script.as_posix()}" --wiki "{wt}/docs/wiki" validate <file>' in text and "`0 error(s)`" in text
    assert "never run compile" in " ".join(text.split()).lower(), "the template wraps the phrase across lines"
    assert text.index("Repo wiki") < text.index("Finish"), "the wiki paragraph sits before Finish"
    ui = rs.render_kickoff("lead", state, tmp_path, "ui", handoffs, "dev", "/roadmap:run")
    assert "docs/wiki/raw/????-??-??-api-*.md" in ui, "ui depends on api: its raw notes are on the read list"
    assert "(none cited)" in ui
    assert "none (skip this item)" in text, "api has no dependencies"


def test_lead_read_list_resolves_pages_in_order(tmp_path: Path) -> None:
    row = {"id": "p", "plan": "docs/plans/missing.md"}
    assert rs.lead_read_list(tmp_path, row) == []
    _write(tmp_path, "docs/plans/2026-11-01-p.md", "[[b-page]] then [[a-page]] then [[b-page]]; not [[Bad Link]].\n")
    _write(tmp_path, "docs/specs/2026-11-01-p-design.md", "[[c-page]] and [[a-page]].\n")
    _write(tmp_path, "docs/specs/2026-11-05-p-design.md", "[[newer-spec]]\n")  # not the plan's date
    _write(tmp_path, "docs/wiki/concepts/a-page.md", "---\ntags: [x]\n---\n# A\n\nTLDR: " + "w" * 250 + "\n")
    _write(tmp_path, "docs/wiki/sources/c-page.md", "no tldr here\n")
    row = {"id": "p", "plan": "docs/plans/2026-11-01-p.md"}
    assert rs.slice_spec_rel(tmp_path, row) == "docs/specs/2026-11-01-p-design.md"
    lines = rs.lead_read_list(tmp_path, row)
    assert lines == [
        "  - [[c-page]] — (no TLDR) (`docs/wiki/sources/c-page.md`)",
        f"  - [[a-page]] — {'w' * 199}… (`docs/wiki/concepts/a-page.md`)",
        "  - [[b-page]] (not in the wiki yet)",
    ]
    # a plan not named by date: the newest spec of the slice
    assert rs.slice_spec_rel(tmp_path, {"id": "p", "plan": "docs/plans/p.md"}) == "docs/specs/2026-11-05-p-design.md"
    assert rs.page_tldr(tmp_path / "docs" / "wiki" / "missing.md") == ""


# ---------------------------------------------------------------- lean agents in the kickoffs

LEAN_KEYS = ("implementer_agent", "implementer_tools_clause", "tools_line")
LEAN_LEAD_LINES = (
    "A plan task may carry a `tools:` line.",
    "An implementer all of whose tasks say `tools: standard`: on its Agent call, also pass"
    ' `subagent_type: "roadmap:implementer"`, which starts it with a short tool list.',
    "An implementer with a task that says `tools: full` or has no `tools:` line: pass no `subagent_type`.",
    "An implementer started with `subagent_type` that stops because it lacks a tool: start it again with"
    " no `subagent_type`.",
)
LEAN_CLAUSE = "If you need a tool you do not have, stop and say which one; do not work around it."
# always on, whatever lean_agents says: the implementer gets its task, and the advisor rule
ALWAYS_READ_RULE = ("Read a file over 400 lines with `offset` and `limit` after a search, never whole and never"
                    " through `cat` or `sed`.")
ALWAYS_TASK_ONLY = ("Each implementer's prompt carries the plan's absolute path and the line range of its task, or of each of"
                    " its tasks (or the task's text itself when it is short): never the spec and never the whole plan.")
ALWAYS_IMPLEMENTER_ADVISOR = "If an advisor tool is offered to you, do not call it: your lead reviews your work."


def _lean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    store = tmp_path / "lean-settings.json"
    store.write_text(json.dumps({**rs.settings.DEFAULTS, "lean_agents": value}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(store))


def _without_lean(kind: str, state: rs.State, root: Path, ident: str, handoff: Any, today: date) -> str:
    """The kickoff as it read before lean_agents: the template with its three placeholders cut."""
    name = "plan-kickoff.md" if kind == "planner" else "lead-kickoff.md"
    raw = (rs.REFERENCES / name).read_text(encoding="utf-8")
    for key in LEAN_KEYS:
        raw = raw.replace(f"${key}", "")
    variables = rs.kickoff_vars(state, root, ident, handoff, "dev", kind)
    if kind == "planner":
        variables.update(rs.planner_vars(state, root, ident, today))
    return rs._tidy(rs.Template(raw).substitute(variables)).lstrip("\n")


def _implementer_md_tools() -> list[str]:
    """The `tools:` line of agents/implementer.md, read here on its own (not through the state tool)."""
    text = (SCRIPT.parents[1] / "agents" / "implementer.md").read_text(encoding="utf-8")
    line = re.search(r"(?m)^tools:(.*)$", text.split("---\n", 2)[1])
    assert line, "implementer.md has a tools: line"
    return [name.strip() for name in line.group(1).split(",")]


def test_lead_kickoff_lean_agents_off_is_todays_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _lean(tmp_path, monkeypatch, "off")
    state = planned_state(tmp_path)
    handoffs = rs.load_handoffs(state, tmp_path)
    text = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run")
    assert text == _without_lean("lead", state, tmp_path, "api", handoffs.get("api"), date.today())
    for gone in ("subagent_type", "tools:", LEAN_CLAUSE, "roadmap:implementer"):
        assert gone not in text, gone
    assert rs.lean_agent_vars() == {key: "" for key in LEAN_KEYS}
    flat = " ".join(text.split())
    for kept in (ALWAYS_READ_RULE, ALWAYS_TASK_ONLY, ALWAYS_IMPLEMENTER_ADVISOR):
        assert kept in flat, "the always-on lines are part of the off text"


def test_lead_kickoff_lean_agents_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _lean(tmp_path, monkeypatch, "on")
    state = planned_state(tmp_path)
    handoffs = rs.load_handoffs(state, tmp_path)
    text = rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run")
    assert "$" not in text
    flat = " ".join(text.split())
    subagents = flat[flat.index("- Subagents for implementation at your discretion"):flat.index("- Commit at every green")]
    for line in LEAN_LEAD_LINES:
        assert line in subagents, line
    assert f'`subagent_type: "{rs.settings.AGENT_TYPES["implementer"]}"`' in subagents
    clause = re.search(r"Put this line in each implementer's prompt: \"([^\"]+)\"", subagents)
    assert clause and clause.group(1).endswith(f"after that write. {LEAN_CLAUSE}")
    assert subagents.index(LEAN_LEAD_LINES[-1]) < subagents.index("Put this line"), "the rule, then the clause"
    # nothing else moves: cut the three additions and the rest is the kickoff without them
    for added in (" " + " ".join(LEAN_LEAD_LINES), " " + LEAN_CLAUSE):
        flat = flat.replace(added, "", 1)
    assert flat == " ".join(_without_lean("lead", state, tmp_path, "api", handoffs.get("api"), date.today()).split())
    for kind in ("merge-forward",):
        other = rs.render_kickoff(kind, state, tmp_path, "api", handoffs, "dev", "")
        assert "subagent_type" not in other and LEAN_CLAUSE not in other, kind


@pytest.mark.parametrize("lean", ["off", "on"])
def test_lead_kickoff_renders_the_implementer_clause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     lean: str) -> None:
    """The rendered lead kickoff, either setting: the lead hands each implementer its one task,
    and the line it puts in each implementer's prompt opens with the reading and advisor rules."""
    _lean(tmp_path, monkeypatch, lean)
    state = planned_state(tmp_path)
    handoffs = rs.load_handoffs(state, tmp_path)
    flat = " ".join(rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run").split())
    subagents = flat[flat.index("- Subagents for implementation at your discretion"):flat.index("- Commit at every green")]
    assert ALWAYS_TASK_ONLY in subagents
    assert subagents.index(ALWAYS_TASK_ONLY) < subagents.index("Put this line"), "the rule, then the clause"
    clause = re.search(r"Put this line in each implementer's prompt: \"([^\"]+)\"", subagents)
    assert clause, "the lead is given a line to pass to its implementers"
    assert clause.group(1).startswith(f"{ALWAYS_READ_RULE} {ALWAYS_IMPLEMENTER_ADVISOR} Before a command")
    assert clause.group(1).endswith("after that write." + (f" {LEAN_CLAUSE}" if lean == "on" else ""))
    assert (f"The code-review subagent: on its Agent call, {rs.agent_model_clause('reviewer')}. Put this line in"
            " its prompt: \"If an advisor tool is offered to you, do not call it: you are the review.\"") in flat
    assert ("If an advisor tool is offered to you, call it at two moments only: when you are stuck on a"
            " stop-list case, and before your lead report.") in flat[flat.index("Stop list"):]


def test_planner_kickoff_lean_agents_off_and_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = planned_state(tmp_path)
    rs.apply_set(state, "slice", "ui", ["plan="])
    state.context["ui"] = BLOCK
    today = date(2026, 10, 31)
    _lean(tmp_path, monkeypatch, "off")
    off = rs.render_kickoff("planner", state, tmp_path, "ui", {}, "dev", "", today=today)
    assert off == _without_lean("planner", state, tmp_path, "ui", None, today)
    assert "tools:" not in off and "subagent_type" not in off
    _lean(tmp_path, monkeypatch, "on")
    on = rs.render_kickoff("planner", state, tmp_path, "ui", {}, "dev", "", today=today)
    assert "$" not in on.replace("$HOME", "")
    step4 = next(line for line in on.splitlines() if line.startswith("4. "))
    assert step4.startswith("4. Run `superpowers:writing-plans`")
    for part in ("Give every task of the plan one line, `tools: standard` or `tools: full (<what it needs>)`.",
                 "`full` when the task needs an MCP tool, a skill, a browser, or any tool outside that list.",
                 "When unsure, `full`."):
        assert part in step4, part
    printed = re.search(r"`standard` means the task needs only these tools: (.+?)\. `full`", step4)
    assert printed, step4
    assert [name.strip() for name in printed.group(1).split(",")] == _implementer_md_tools()
    assert on.replace(" " + rs.lean_agent_vars()["tools_line"], "", 1) == off


def test_implementer_tools_read_from_the_definition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert rs.implementer_tools() == _implementer_md_tools()
    monkeypatch.setattr(rs, "AGENTS_DIR", tmp_path)
    with pytest.raises(rs.RoadmapError, match="cannot read"):
        rs.implementer_tools()
    (tmp_path / "implementer.md").write_text("---\nname: implementer\n---\nbody tools: Read\n", encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="has no tools: line"):
        rs.implementer_tools()
    (tmp_path / "implementer.md").write_text("---\nname: implementer\ntools: Read,  Bash\n---\n", encoding="utf-8")
    assert rs.implementer_tools() == ["Read", "Bash"]


def test_render_lead_kickoff_refuses_slice_without_plan(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="docs has no plan"):
        rs.render_kickoff("lead", state, tmp_path, "docs", {}, "dev", "")
    with pytest.raises(rs.RoadmapError, match="needs a slice id"):
        rs.render_kickoff("merge-forward", state, tmp_path, None, {}, "dev", "")


def test_render_merge_forward(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    rs.apply_set(state, "slice", "api", [f"worktree={(tmp_path / 'wt').as_posix()}", "branch=feature/api"])
    handoffs = rs.load_handoffs(state, tmp_path)
    text = rs.render_kickoff("merge-forward", state, tmp_path, "api", handoffs, "dev", "")
    assert "$" not in text and "git merge origin/dev" in text and "never rebase" in text


CLOSE_NOTE = "a clean session there: /clear if this session is already in it, else a new session"


def _close_block(home: str, done_from: str, trunk: str, main: str = "main") -> list[str]:
    """The hand-off at merged, as the owner reads it: one opening line, then tune or done, each
    with what it does, a `Folder` line ending in its folder and a `Type:` line."""
    def folder(path: str) -> str:
        return f"  Folder ({CLOSE_NOTE}): {path}"

    done_what = (
        f"Or release and close: asks once, then releases the trunk {trunk} to {main}"
        " (this may deploy your live site) and closes the roadmap."
        if trunk != main else f"Or close: {main} already holds the work, so this only closes the roadmap."
    )
    return [
        f"The work is merged into the trunk {trunk}. Choose one of these two:",
        "Either improve it: one more round of fixes to what this roadmap built, on the same board, ending back here.",
        folder(home), "  Type: /roadmap:tune",
        "",
        done_what,
        folder(done_from), "  Type: /roadmap:done",
    ]


def test_render_next_kickoff(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    home = Path(state.header["home"]).as_posix()
    you = f"{home}/docs/roadmap/demo.you.md"
    head = f"Next, in a clean session: /clear here, or a new session in {home}"

    def block(status: str, **payload: Any) -> str:
        state.header["status"] = status
        return rs.render_kickoff("next", state, tmp_path, None, {}, "dev", "", payload={"you_path": you, **payload})

    assert block("intake", next_command="/roadmap:setup") == f"{head}\n  /roadmap:setup demo"
    assert block("intake", next_command="/roadmap:intake") == f"{head}\n  /roadmap:intake"
    for status in ("setup", "planning", "manifest", "tuning"):
        assert block(status, next_command="/roadmap:run") == f"{head}\n  /roadmap:run", status
    # running: ready slice gates ride on the run line; every ready user gate gets a Yours first line
    assert block("running", next_command="/roadmap:run", gates_ready=["keys", "infra"]) == (
        f"{head}\n  /roadmap:run tick keys\nYours first: Second API key — {you}\nYours first: Infra repo trunk — {you}"
    )
    merged = block("merged", next_command="/roadmap:done", trunk="dev", main_branch="main", main_checkout="C:/main")
    assert merged == "\n".join(_close_block(home, home, "dev")), merged
    state.header["home-created"] = "yes"
    merged = block("merged", next_command="/roadmap:done", trunk="dev", main_branch="main", main_checkout="C:/main")
    assert merged == "\n".join(_close_block(home, "C:/main", "dev")), merged
    # a running roadmap with nothing open: one command, done, which finishes the tail and stops
    # at merged; never tune, which refuses at running. From the main checkout when intake made home.
    running = block("running", next_command="/roadmap:done", trunk="main", main_branch="main", main_checkout="C:/main")
    assert running == (
        "Next, in a new session in C:/main\n"
        "  /roadmap:done   (finishes the run's last steps and stops at merged, where you choose: tune or close)"
    ), running
    state.header["home-created"] = "no"
    assert block("running", next_command="/roadmap:done") == f"{head}\n  {rs.DONE_FINISH}"
    assert block("released", next_command="none", gates_ready=["infra"]) == f"{head}\n  /roadmap:intake   (new work)"
    # the CLI's old call shape: next_command alone still renders
    state.header["status"] = "planning"
    assert rs.render_kickoff("next", state, tmp_path, None, {}, "dev", "/roadmap:run").endswith("\n  /roadmap:run")


@needs_git
def test_cli_kickoff_and_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    out = run_cli(home, "kickoff", "next")
    assert out.returncode == 0, out.stdout
    next_text = json.loads(out.stdout)["text"]
    posix = Path(home).resolve().as_posix()
    assert next_text.splitlines()[:2] == [f"Next, in a clean session: /clear here, or a new session in {posix}", "  /roadmap:run"]
    assert f"Yours first: Second API key — {posix}/docs/roadmap/demo.you.md" in next_text
    assert set(json.loads(out.stdout)) == {"kind", "text", "out"}
    report = tmp_path / "report.md"
    report.write_text(REPORT, encoding="utf-8")
    assert json.loads(run_cli(home, "report", str(report)).stdout)["status"] == "done"
    # --out writes the prompt byte for byte: shell metacharacters survive untouched
    (home / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (home / "docs" / "plans" / "api.md").write_text(
        HANDOFF.replace("- out-of-scope: rate limiting (slice `limits`)", "- out-of-scope: `$(touch pwned)` \"quotes\" $HOME\nsecond line"), encoding="utf-8")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.save_state(state)
    out_file = tmp_path / "lead-api.md"
    out = run_cli(home, "kickoff", "lead", "api", "--out", str(out_file))
    assert out.returncode == 0, out.stdout
    written = out_file.read_text(encoding="utf-8")
    assert "`$(touch pwned)` \"quotes\" $HOME" in written and not (home / "pwned").exists()
    assert written == json.loads(out.stdout)["text"]
    assert out_file.read_bytes().count(b"\r") == 0
    bad = run_cli(home, "kickoff", "lead")
    assert bad.returncode == 1 and "needs a slice id" in json.loads(bad.stdout)["error"]


# ---------------------------------------------------------------- the run's files: kickoffs and reports by path


def _runfiles_key(home: Path, slug: str) -> str:
    """`<key>-<slug>` of the watch file `watch_state_path` names for this home."""
    name = rs.watch_state_path(home, slug).name
    assert name.startswith("roadmap-watch-") and name.endswith(".json"), name
    return name[len("roadmap-watch-"):-len(".json")]


@needs_git
def test_runfiles_dir_is_keyed_like_the_watch_file_and_creates_nothing(tmp_path: Path) -> None:
    one, two = make_repo(tmp_path / "a"), make_repo(tmp_path / "b")
    data = tmp_path / "data"
    first, second = rs.runfiles_dir(data, one, "demo"), rs.runfiles_dir(data, two, "demo")
    assert first.parent == second.parent == data / "runfiles"
    assert first.name == _runfiles_key(one, "demo") and second.name == _runfiles_key(two, "demo")
    assert first != second, "two homes with one slug get two folders"
    assert rs.runfiles_dir(data, one, "other") != first and rs.runfiles_dir(data, one, "demo") == first
    assert not data.exists(), "runfiles_dir only names the folder"


@needs_git
def test_cli_runfiles_creates_the_folder_and_clear_removes_only_it(tmp_path: Path, _private_data: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    expected = rs.runfiles_dir(_private_data, home, "demo")
    out = run_cli(home, "runfiles")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"dir": expected.as_posix()} and expected.is_dir()
    (expected / "lead-api.md").write_text("kickoff\n", encoding="utf-8")
    (expected / "sub").mkdir()
    (expected / "sub" / "x.md").write_text("x\n", encoding="utf-8")
    other = rs.runfiles_dir(_private_data, home, "other")
    other.mkdir(parents=True)
    (other / "keep.md").write_text("keep\n", encoding="utf-8")
    beside = _private_data / "settings.json"
    beside.write_text("{}\n", encoding="utf-8")
    cleared = run_cli(home, "runfiles", "--clear")
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    assert json.loads(cleared.stdout) == {"dir": expected.as_posix(), "removed": True}
    assert not expected.exists()
    assert (other / "keep.md").is_file() and beside.is_file(), "only this roadmap's folder goes"
    again = run_cli(home, "runfiles", "--clear")
    assert again.returncode == 0 and json.loads(again.stdout) == {"dir": expected.as_posix(), "removed": False}
    assert not expected.exists(), "a clear creates nothing"


def test_runfiles_clear_refuses_a_folder_outside_the_runfiles_root(tmp_path: Path) -> None:
    data = tmp_path / "data"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(rs.RoadmapError, match="not inside"):
        rs.runfiles_clear(data, outside)
    with pytest.raises(rs.RoadmapError, match="not inside"):
        rs.runfiles_clear(data, data / "runfiles")
    assert outside.is_dir()


@needs_git
def test_kickoff_prompt_to_writes_the_text_and_prints_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    (home / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (home / "docs" / "plans" / "api.md").write_text(
        HANDOFF.replace("- out-of-scope: rate limiting (slice `limits`)", "- out-of-scope: `$(touch pwned)` \"quotes\" $HOME"),
        encoding="utf-8")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.save_state(state)
    plain = run_cli(home, "kickoff", "lead", "api")
    assert plain.returncode == 0, plain.stdout
    assert set(json.loads(plain.stdout)) == {"kind", "text", "out"}, "the plain call prints what it prints today"
    text = json.loads(plain.stdout)["text"]
    out_file = tmp_path / "out.md"
    via_out = run_cli(home, "kickoff", "lead", "api", "--out", str(out_file))
    assert json.loads(via_out.stdout) == {"kind": "lead", "text": text, "out": str(out_file)}, "--out as today"
    target = tmp_path / "run" / "files" / "lead-api.md"  # parents created
    out = run_cli(home, "kickoff", "lead", "api", "--prompt-to", str(target))
    assert out.returncode == 0, out.stdout + out.stderr
    result = json.loads(out.stdout)
    posix = target.resolve().as_posix()
    assert result == {
        "kind": "lead", "prompt": f"Read {posix} and follow it: it is your whole instruction.", "prompt_to": posix,
    }
    assert "text" not in result
    assert target.read_bytes() == text.encode("utf-8"), "byte for byte, no CR added"
    assert not (home / "pwned").exists()
    both = run_cli(home, "kickoff", "lead", "api", "--out", str(out_file), "--prompt-to", str(target))
    assert both.returncode != 0 and "--prompt-to" in both.stdout + both.stderr
    relative = run_cli(home, "kickoff", "lead", "api", "--prompt-to", "kick.md")
    assert json.loads(relative.stdout)["prompt_to"] == (home / "kick.md").resolve().as_posix()


@needs_git
def test_rendering_a_kickoff_removes_the_report_an_earlier_agent_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _private_data: Path,
) -> None:
    """A render is a launch: the report file of the agent's name is removed in each call form, nothing else is.
    The state is one the released version writes (none of this step's Log lines)."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    (home / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (home / "docs" / "plans" / "api.md").write_text(HANDOFF, encoding="utf-8")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.save_state(state)
    folder = rs.runfiles_dir(_private_data, home, "demo")
    folder.mkdir(parents=True)
    report, other, kickoff = folder / "report-lead-api.md", folder / "report-lead-ui.md", folder / "lead-api.md"
    other.write_text(REPORT, encoding="utf-8")
    for form in ((), ("--out", str(tmp_path / "out.md")), ("--prompt-to", str(kickoff))):
        report.write_text(REPORT, encoding="utf-8")
        out = run_cli(home, "kickoff", "lead", "api", *form)
        assert out.returncode == 0, (form, out.stdout + out.stderr)
        assert not report.exists(), form
        assert other.read_text(encoding="utf-8") == REPORT, "another agent's report stays"
    assert kickoff.is_file()
    reply = tmp_path / "reply.md"
    reply.write_text(_pointer(report), encoding="utf-8")
    refused = run_cli(home, "report", str(reply))
    assert refused.returncode == 1 and json.loads(refused.stdout)["error"] == "no '## Lead report' block in the lead's reply"
    assert run_cli(home, "kickoff", "lead", "api").returncode == 0, "no leftover file: nothing to remove, no error"


def test_a_report_file_that_cannot_be_removed_does_not_stop_the_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _private_data: Path,
) -> None:
    state = planned_state(tmp_path)
    report = rs.runfiles_dir(_private_data, tmp_path, "demo") / "report-lead-api.md"
    report.parent.mkdir(parents=True)
    report.write_text(REPORT, encoding="utf-8")

    def locked(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", locked)
    text = rs.render_kickoff("lead", state, tmp_path, "api", rs.load_handoffs(state, tmp_path), "dev", "")
    assert report.as_posix() in text and report.is_file()


def _all_kickoffs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[rs.State, dict[str, str]]:
    """The six agent kickoffs of one roadmap, by agent name."""
    state = _cut_state(tmp_path)
    state.header["merge-policy"] = "integrate"
    handoffs = rs.load_handoffs(state, tmp_path)
    texts = {
        "lead-api": rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", ""),
        "mf-api": rs.render_kickoff("merge-forward", state, tmp_path, "api", handoffs, "dev", ""),
        "cut-api": rs.render_kickoff("cut", state, tmp_path, "api", {}, "dev", "", problem="a conflict"),
        "integrator-w1": rs.render_kickoff("integrator", state, tmp_path, None, {}, "dev", "", problem="a conflict"),
    }
    rs.apply_set(state, "slice", "docs", ["lane=repo"])
    texts["plan-docs"] = rs.render_kickoff("planner", state, tmp_path, "docs", handoffs, "dev", "")
    (tmp_path / "docs" / "wiki" / "raw").mkdir(parents=True)
    (tmp_path / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    script = _roadwiki_at(monkeypatch, tmp_path / "plugin")
    skill = tmp_path / "plugin" / "skills" / "compile" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# compile\n", encoding="utf-8")
    script.parent.mkdir()
    script.write_text("# stub\n", encoding="utf-8")
    texts["librarian-w1"] = rs.render_kickoff("librarian", state, tmp_path, None, {}, "dev", "")
    return state, texts


def test_each_kickoff_names_its_report_path_and_the_two_line_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _private_data: Path,
) -> None:
    folder = rs.runfiles_dir(_private_data, tmp_path, "demo")
    assert not folder.exists()
    state, texts = _all_kickoffs(tmp_path, monkeypatch)
    assert folder.is_dir(), "rendering a kickoff creates the folder its agent writes to"
    for name, text in texts.items():
        path = (folder / f"report-{name}.md").as_posix()
        flat = " ".join(text.split())
        assert "$" not in text, name
        assert f"with the Write tool to `{path}`" in flat, name
        assert f"reply with exactly two lines as the last thing you say: `report: {path}` and" in flat, name
        assert "`status: <the block's status>`" in flat, name
        assert "If that file cannot be written, reply with the block itself instead" in flat, name
    for kind, name in (("lead", "lead-api"), ("planner", "plan-docs"), ("cut", "cut-api"),
                       ("merge-forward", "mf-api"), ("integrator", "integrator-w1"), ("librarian", "librarian-w1")):
        heading = rs.REPORT_SPECS[rs.AGENT_REPORT_KINDS.get(kind, kind)][0]
        assert texts[name].index((folder / f"report-{name}.md").as_posix()) < texts[name].rindex(heading), name
    values = rs.kickoff_vars(state, tmp_path, "api", None, "dev")
    assert values["report_path"] == (folder / "report-lead-api.md").as_posix()
    assert rs.kickoff_vars(state, tmp_path, "", None, "dev")["report_path"] == "", "no slice, no lead name"


def test_lead_kickoff_look_at_check_runs_on_the_report_path(tmp_path: Path, _private_data: Path) -> None:
    state = _look_state(tmp_path, LOOK_GATE)
    text = _lead_kickoff(state, tmp_path)
    flat = " ".join(text.split())
    path = (rs.runfiles_dir(_private_data, tmp_path, "demo") / "report-lead-api.md").as_posix()
    assert f'{rs.state_command()} look-at-check "{path}" review' in flat
    assert "scratchpad folder, run" not in flat and "then reply with that block" not in flat


def _pointer(path: Path | str) -> str:
    return f"report: {Path(path).as_posix() if isinstance(path, Path) else path}\nstatus: done\n"


@needs_git
def test_report_follows_a_report_line_into_this_roadmaps_runfiles(tmp_path: Path, _private_data: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    folder = Path(json.loads(run_cli(home, "runfiles").stdout)["dir"])
    real = folder / "report-lead-api.md"
    real.write_text(REPORT, encoding="utf-8")
    reply = tmp_path / "reply.md"
    reply.write_text(_pointer(real), encoding="utf-8")
    out = run_cli(home, "report", str(reply))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == json.loads(run_cli(home, "report", str(real)).stdout)
    assert json.loads(out.stdout)["status"] == "done"
    no_block = tmp_path / "chatter.md"
    no_block.write_text("all went well\n", encoding="utf-8")
    refusal = json.loads(run_cli(home, "report", str(no_block)).stdout)["error"]
    assert refusal == "no '## Lead report' block in the lead's reply"
    outside = tmp_path / "outside.md"
    outside.write_text(REPORT, encoding="utf-8")
    elsewhere = rs.runfiles_dir(_private_data, home, "other")
    elsewhere.mkdir(parents=True)
    (elsewhere / "report-lead-api.md").write_text(REPORT, encoding="utf-8")
    pointer_file = folder / "pointer.md"
    pointer_file.write_text(_pointer(real), encoding="utf-8")
    for target in (
        outside,  # outside every runfiles folder
        folder / "missing.md",  # inside, but not there
        elsewhere / "report-lead-api.md",  # another roadmap's folder
        f"{folder.as_posix()}/../{elsewhere.name}/report-lead-api.md",  # out through `..`
        pointer_file,  # a pointer to a pointer: one level only
        "report-lead-api.md",  # relative
    ):
        reply.write_text(_pointer(target), encoding="utf-8")
        out = run_cli(home, "report", str(reply))
        assert out.returncode == 1 and json.loads(out.stdout)["error"] == refusal, (target, out.stdout)
    reply.write_text(REPORT.replace("- concerns: none", "- concerns: in the reply itself"), encoding="utf-8")
    assert json.loads(run_cli(home, "report", str(reply)).stdout)["concerns"] == "in the reply itself", "a block is parsed as today"
    reply.write_text(_pointer(real), encoding="utf-8")
    away = tmp_path / "away"
    away.mkdir()
    lost = run_cli(away, "report", str(reply))
    assert lost.returncode == 1 and json.loads(lost.stdout)["error"] == refusal, "no roadmap here: no folder to follow into"


@needs_git
def test_agent_end_from_follows_a_report_line_one_level(tmp_path: Path, _private_data: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    folder = Path(json.loads(run_cli(home, "runfiles").stdout)["dir"])
    real = folder / "report-integrator-w1.md"
    real.write_text(_integrator_report("one seam fixed"), encoding="utf-8")
    reply = tmp_path / "integrator-w1.md"
    reply.write_text(_pointer(real), encoding="utf-8")
    assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
    out = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "blocked", "--from", str(reply))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["log"].endswith("report: one seam fixed")
    assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
    outside = tmp_path / "outside.md"
    outside.write_text(_integrator_report("x"), encoding="utf-8")
    no_block = tmp_path / "chatter.md"
    no_block.write_text("all went well\n", encoding="utf-8")
    refusal = json.loads(run_cli(home, "agent", "end", "integrator-w1", "--outcome", "done", "--from", str(no_block)).stdout)
    for target in (outside, folder / "missing.md"):
        reply.write_text(_pointer(target), encoding="utf-8")
        out = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "done", "--from", str(reply))
        assert out.returncode == 1 and json.loads(out.stdout) == refusal, target
    assert run_cli(home, "agent", "end", "integrator-w1", "--outcome", "no-report").returncode == 0, "the fallback still runs"


@needs_git
def test_cut_question_and_clear_follow_a_report_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)
    folder = Path(json.loads(run_cli(home, "runfiles").stdout)["dir"])
    real = folder / "report-cut-gamma.md"
    real.write_text(_cut_report(), encoding="utf-8")
    reply = tmp_path / "reply.md"
    reply.write_text(_pointer(real), encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--resolving", "feature/beta").returncode == 0
    out = run_cli(home, "cut", "gamma", "--question-from", str(reply))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["question"] == CUT_QUESTION
    outside = tmp_path / "outside.md"
    outside.write_text(_cut_report(), encoding="utf-8")
    reply.write_text(_pointer(outside), encoding="utf-8")
    refused = run_cli(home, "cut", "gamma", "--clear", "--report-from", str(reply))
    assert refused.returncode == 1 and "no '## Cut report' block" in json.loads(refused.stdout)["error"]


@needs_git
def test_runfiles_kickoff_and_report_on_a_released_version_state(tmp_path: Path, _private_data: Path) -> None:
    """A state file the released version wrote (none of this step's Log lines) reads as today."""
    home = make_repo(tmp_path)
    state = make_state(home)
    assert not any(word in state.sections["Log"] for word in ("launched", "mark ", "limit:", "go: spoken", "flaky "))
    folder = json.loads(run_cli(home, "runfiles").stdout)["dir"]
    assert folder == rs.runfiles_dir(_private_data, home, "demo").as_posix()
    report = tmp_path / "report.md"
    report.write_text(REPORT, encoding="utf-8")
    assert json.loads(run_cli(home, "report", str(report)).stdout)["status"] == "done"
    kickoff = run_cli(home, "kickoff", "next")
    assert kickoff.returncode == 0 and set(json.loads(kickoff.stdout)) == {"kind", "text", "out"}
    assert json.loads(run_cli(home, "runfiles", "--clear").stdout)["removed"] is True


FAILURE_OUTPUT = (
    "tests/a.py::test_x[a,b] FAILED\n"
    "=========================== short test summary info ===========================\n"
    "FAILED tests/a.py::test_x[a,b] - AssertionError: assert 1 == 2\n"
    "ERROR tests/b.py\n"
    "FAILED tests/a.py::test_x[a,b] - AssertionError: again\n"
    "PASSED tests/ok.py::test_fine\n"
    " FAIL  src/x.test.ts > suite > adds\n"
    "   × src/y.test.ts > z\n"
    "==================== 2 failed, 1 passed, 1 error in 0.12s ====================\n"
)


def test_failure_ids_pytest_and_vitest() -> None:
    assert rs.failure_ids(FAILURE_OUTPUT) == [
        "tests/a.py::test_x[a;b]", "tests/b.py", "src/x.test.ts > suite > adds", "src/y.test.ts > z",
    ]
    assert rs.failure_ids(FAILURE_OUTPUT.replace("\n", "\r\n")) == rs.failure_ids(FAILURE_OUTPUT)
    assert rs.failure_ids("12 passed in 0.5s\n") == []


def test_failure_ids_skip_captured_log_errors() -> None:
    log = (
        "------------------------------ Captured log call ------------------------------\n"
        "ERROR    root:test_x.py:5 request 0x7f3a failed at 12:01:07\n"
        "ERROR root:test_x.py:5 request 0x7f3a failed for a::b\n"
    )
    assert rs.failure_ids(log) == []
    assert rs.failure_ids(
        "ERROR tests/b.py::test_y - fixture 'db' not found\nERROR tests/c.py - ImportError\n"
    ) == ["tests/b.py::test_y", "tests/c.py"]


def test_failure_ids_keep_a_dash_inside_brackets() -> None:
    assert rs.failure_ids("FAILED tests/test_x.py::test_b[a - b] - AssertionError\n") == [
        "tests/test_x.py::test_b[a - b]"
    ]
    assert rs.failure_ids("FAILED tests/test_x.py::test_b[a - b]\n") == ["tests/test_x.py::test_b[a - b]"]
    assert rs.failure_ids("ERROR tests/test_x.py::test_b[a - b] - boom - again\n") == [
        "tests/test_x.py::test_b[a - b]"
    ]


def test_baseline_compare_new_and_known(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.header["baseline-failures"] = "tests/a.py::test_x[a;b], tests/b.py"
    ids = rs.failure_ids("FAILED tests/a.py::test_x[a,b] - boom\nFAILED tests/c.py::t\n")
    assert rs.baseline_compare(state, ids) == {"new": ["tests/c.py::t"], "known": ["tests/a.py::test_x[a;b]"]}
    state.header["baseline-failures"] = ""
    assert rs.baseline_compare(state, ids) == {"new": ids, "known": []}


@needs_git
def test_cli_baseline_capture_compare_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    trunk_out = tmp_path / "trunk.txt"
    trunk_out.write_bytes(FAILURE_OUTPUT.encode("utf-8") + b"FAILED tests/d.py::t \xff - bad byte\n")
    out = run_cli(home, "baseline", "capture", "--from", str(trunk_out))
    assert out.returncode == 0, out.stdout
    failures = json.loads(out.stdout)["failures"]
    assert failures[0] == "tests/a.py::test_x[a;b]" and len(failures) == 5
    state = rs.load_state(home, None)
    assert rs.split_list(state.header["baseline-failures"]) == failures
    assert state.sections["Log"].splitlines()[-1].endswith("baseline: 5 known failures (wave 1)")
    slice_out = tmp_path / "slice.txt"
    slice_out.write_text("FAILED tests/a.py::test_x[a,b] - boom\nERROR tests/b.py\nFAILED tests/c.py::t\n", encoding="utf-8")
    out = run_cli(home, "baseline", "compare", "--from", str(slice_out))
    assert json.loads(out.stdout) == {"new": ["tests/c.py::t"], "known": ["tests/a.py::test_x[a;b]", "tests/b.py"]}
    assert "## Flaky\n\n## Map" in (home / "docs" / "roadmap" / "demo.md").read_text(encoding="utf-8"), "read-only"
    for _ in range(2):
        out = run_cli(home, "baseline", "compare", "--from", str(slice_out), "--record")
        assert out.returncode == 0, out.stdout
    flaky = rs.load_state(home, None).sections["Flaky"].splitlines()
    assert len(flaky) == 2
    assert re.fullmatch(r"- \d{4}-\d\d-\d\d \d\d:\d\d tests/a\.py::test_x\[a;b\]", flaky[0])
    assert flaky[1].endswith(" tests/b.py")
    bad = run_cli(home, "baseline", "capture", "--from", str(trunk_out), "--record")
    assert bad.returncode == 1 and "--record goes with baseline compare" in json.loads(bad.stdout)["error"]
    assert run_cli(home, "baseline", "compare").returncode == 2, "--from is required"


# what the Windows Store `python` stub prints, exit 9009 (Git Bash's `$?` reads it as 49)
WINDOWS_STORE_STUB = (
    "Python was not found; run without arguments to install from the Microsoft Store, or disable this"
    " shortcut from Settings > Manage App Execution Aliases.\n"
)
NOT_STARTED_OUTPUTS = {
    "bash": ("bash: line 1: python: command not found\n", 127, "python"),
    "git bash": ("/usr/bin/bash: python: command not found\n", 127, "python"),
    "dash": ("sh: 1: python: not found\n", 127, "python"),
    "zsh": ("zsh: command not found: python\n", 127, "python"),
    "zsh eval": ("(eval):1: command not found: python3\n", 127, "python3"),
    "missing path": ("bash: ./scripts/check.sh: No such file or directory\n", 127, "./scripts/check.sh"),
    "cmd.exe": ("'python' is not recognized as an internal or external command,\noperable program or batch file.\n", 1, "python"),
    "powershell": ("python : The term 'python' is not recognized as the name of a cmdlet, function, script file\n", 1, "python"),
    "windows store stub": (WINDOWS_STORE_STUB, 9009, "Python"),
}


@pytest.mark.parametrize("name", sorted(NOT_STARTED_OUTPUTS))
def test_check_not_started_shapes(name: str) -> None:
    text, code, word = NOT_STARTED_OUTPUTS[name]
    reason = rs.check_not_started(text, code)
    assert reason.startswith("the check command could not start") and f"`{word}`" in reason, reason
    assert rs.check_not_started(text, None) == reason.replace(f"(exit {code})", "(exit unknown)"), "no --exit: the text decides"
    assert rs.check_not_started(text, 0) == "", "a green run started"


def test_check_not_started_suggests_the_other_python() -> None:
    assert "`python3` in place of `python`" in rs.check_not_started("zsh: command not found: python\n", 127)
    assert "`python` in place of `python3`" in rs.check_not_started("bash: python3: command not found\n", 127)
    assert "could not start (exit 126)" in rs.check_not_started("", 126), "126 and 127 are the shell's own codes"


def test_check_not_started_catches_the_windows_store_stub() -> None:
    assert "could not start (exit 9009)" in rs.check_not_started("", 9009), "Windows' own not-found code"
    reason = rs.check_not_started(WINDOWS_STORE_STUB, 49)
    assert reason.startswith("the check command could not start: `Python` was not found here (exit 49)"), reason
    assert "in place of" not in reason, "python3 is the same stub there: no swap is suggested"
    assert rs.check_not_started("FAILED tests/a.py::test_x\n" + WINDOWS_STORE_STUB, 1) == "", "a failing id: it ran"


def test_check_not_started_ignores_the_stub_line_inside_a_real_run() -> None:
    """A test run that itself starts `python` on a machine with the Store stub, or a collection
    error that prints its line, ran: the stub's line counts only as the output's first line, or
    with the stub's own exit (9009, or 49 through Git Bash)."""
    ran = "collected 3 items\n" + WINDOWS_STORE_STUB + "1 error in 0.12s\n"
    for code in (1, 2, None):
        assert rs.check_not_started(ran, code) == "", code
    assert "`Python` was not found here (exit 49)" in rs.check_not_started(ran, 49)
    assert "`Python` was not found here (exit 9009)" in rs.check_not_started(ran, 9009)
    assert "`Python` was not found here (exit 1)" in rs.check_not_started(WINDOWS_STORE_STUB + "\n", 1)


@needs_git
def test_set_header_setup_checks_rewrites_the_checks_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the tail runs the Success criteria copy: a check command fixed mid-wave must reach it
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = planned_state(home)
    state.sections["Success criteria"] = "- checks: npm test\n- api: `x`\n- manual smoke: open the page"
    rs.save_state(state)
    out = run_cli(home, "set", "header", "setup-checks=python3 -m pytest -q")
    assert out.returncode == 0, out.stdout + out.stderr
    saved = rs.load_state(home, None)
    assert saved.header["setup-checks"] == "python3 -m pytest -q"
    assert saved.sections["Success criteria"] == "- checks: python3 -m pytest -q\n- api: `x`\n- manual smoke: open the page"
    rs.apply_set(saved, "header", "-", ["setup-checks="])
    assert saved.sections["Success criteria"].splitlines()[0] == "- checks: (none detected)", "the manifest's own wording"
    rs.apply_set(saved, "header", "-", ["stale-after=30m"])
    assert saved.sections["Success criteria"].splitlines()[0] == "- checks: (none detected)", "other keys leave it"
    fresh = make_state(tmp_path / "fresh")
    rs.apply_set(fresh, "header", "-", ["setup-checks=make test"])
    assert fresh.sections["Success criteria"] == "", "no manifest yet: nothing to rewrite"


def test_set_header_setup_checks_keeps_a_slice_named_checks(tmp_path: Path) -> None:
    """A slice whose id is `checks` has its own `- checks: <verify>` line under the project's:
    only the first line, the project's, is rewritten."""
    state = make_state(tmp_path)
    state.sections["Success criteria"] = "- checks: npm test\n- checks: `pytest tests/checks`\n- api: `x`"
    rs.apply_set(state, "header", "-", ["setup-checks=make test"])
    assert state.sections["Success criteria"] == "- checks: make test\n- checks: `pytest tests/checks`\n- api: `x`"


def test_check_not_started_keeps_real_failures() -> None:
    ran = (
        "FAILED tests/a.py::test_x - FileNotFoundError: [Errno 2] No such file or directory: 'x'\n"
        "bash: helper: command not found\n"
    )
    assert rs.check_not_started(ran, 1) == "", "a failing test id means the check ran"
    assert rs.check_not_started("Ran 3 tests\nFAILED (failures=1)\n", 1) == ""
    assert rs.check_not_started("cat: x: No such file or directory\n", 1) == "", "only the shell's own line counts"
    early = "bash: python: command not found\n" + "".join(f"line {n}\n" for n in range(6))
    assert rs.check_not_started(early, 1) == "", "only the last lines count"


@needs_git
def test_cli_baseline_refuses_a_check_that_could_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    state_file = home / "docs" / "roadmap" / "demo.md"
    before = state_file.read_text(encoding="utf-8")
    missing = tmp_path / "missing.txt"
    missing.write_text("bash: line 1: python: command not found\n", encoding="utf-8")
    windows = tmp_path / "windows.txt"
    windows.write_text(NOT_STARTED_OUTPUTS["cmd.exe"][0], encoding="utf-8")
    for args in (
        ("capture", "--from", str(missing), "--exit", "127"),
        ("capture", "--from", str(missing)),
        ("capture", "--from", str(windows), "--exit", "1"),
        ("compare", "--from", str(missing), "--exit", "127"),
        ("compare", "--from", str(missing), "--exit", "127", "--record"),
        ("compare", "--from", str(windows), "--exit", "1", "--record"),
    ):
        out = run_cli(home, "baseline", *args)
        assert out.returncode == 1, (args, out.stdout, out.stderr)
        error = json.loads(out.stdout)["error"]
        assert error.startswith("the check command could not start: `python`") and "Fix:" in error, error
    assert state_file.read_text(encoding="utf-8") == before, "no baseline, no log line, no Flaky entry"
    ran = tmp_path / "ran.txt"
    ran.write_text(
        "FAILED tests/a.py::test_x - FileNotFoundError: [Errno 2] No such file or directory: 'x'\n1 failed\n",
        encoding="utf-8",
    )
    out = run_cli(home, "baseline", "capture", "--from", str(ran), "--exit", "1")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout) == {"failures": ["tests/a.py::test_x"]}
    state = rs.load_state(home, None)
    assert state.header["baseline-failures"] == "tests/a.py::test_x"
    assert state.sections["Log"].splitlines()[-1].endswith("baseline: 1 known failures (wave 1)")
    out = run_cli(home, "baseline", "compare", "--from", str(ran), "--exit", "1")
    assert json.loads(out.stdout) == {"new": [], "known": ["tests/a.py::test_x"]}


def test_heartbeat_buckets() -> None:
    now = 10_000.0
    stamps = [now, now - 4 * 60, now - 5 * 60, now - 59 * 60, now - 60 * 60, now + 30]
    assert rs.heartbeat_buckets(stamps, now) == [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 3]
    assert rs.heartbeat_buckets([], now) == [0] * 12


def test_checklist_progress(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    assert rs.checklist_progress(wt, "api") == {"done": 0, "total": 0}
    assert rs.heartbeat_series(wt, "api", "", 10_000.0) == [0] * 12, "absent worktree: twelve zeros"
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("# api\n- [x] a\n- [ ] b\n- [X] c\nnot a task\n", encoding="utf-8")
    assert rs.checklist_progress(wt, "api") == {"done": 2, "total": 3}


@needs_git
def test_status_board_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    base_sha = git(home, "rev-parse", "origin/main")
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "origin/main")
    git(wt, "commit", "-q", "--allow-empty", "-m", "work")
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
    rs.apply_set(state, "slice", "api", [
        f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api", f"base-sha={base_sha}",
    ])
    for n in range(25):
        rs.append_log(state, f"event {n}")
    state.header["board-url"] = "http://127.0.0.1:5301/"
    rs.save_state(state)
    payload = rs.gather_status(home, None, ["lead-api"], use_gh=False)
    by_id = {item["id"]: item for item in payload["slices"]}
    api = by_id["api"]
    assert api["status"] == "building"
    assert len(api["heartbeat"]) == 12 and sum(api["heartbeat"]) >= 2 and api["heartbeat"][11] >= 1
    assert sum(api["heartbeat"]) == 2, "the init commit predates the cut: only the work commit and the checklist"
    assert api["tasks"] == {"done": 1, "total": 2}
    assert by_id["ui"]["heartbeat"] == [0] * 12 and by_id["ui"]["tasks"] == {"done": 0, "total": 0}
    assert payload["attention"] == {"stale": 0, "blocked": 0, "gates": 1}
    assert len(payload["log_tail"]) == 20 and payload["log_tail"][-1].endswith(" event 24")
    assert payload["board_url"] == "http://127.0.0.1:5301/" and payload["preview_url"] is None
    assert payload["wave_done"] is False and payload["last_wave"] == 1
    later = rs.gather_status(home, None, ["lead-api"], use_gh=False, now=datetime.now().timestamp() + 7200)
    assert next(item for item in later["slices"] if item["id"] == "api")["heartbeat"] == [0] * 12
    out = run_cli(home, "status", "--no-gh")
    assert out.returncode == 0 and json.loads(out.stdout)["attention"]["gates"] == 1
    # status always prints JSON: a flag that would claim to choose it is refused, not ignored
    refused = run_cli(home, "status", "--json", "--no-gh")
    assert refused.returncode == 2 and "unrecognized arguments: --json" in refused.stderr


def test_status_wave_done_and_last_wave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    rs.slice_row(state, "ui")["wave"] = "2"
    rs.slice_row(state, "docs")["wave"] = "3"
    rs.save_state(state)
    statuses = {"api": "merged", "ui": "building", "docs": "parked"}
    monkeypatch.setattr(rs, "derive_status", lambda row, facts: statuses[row["id"]])
    monkeypatch.setattr(rs.gs, "detect_main_branch", lambda root: "main")
    monkeypatch.setattr(rs.gs, "detect_trunk", lambda root, main: {"trunk": "main", "configured": False, "missing": False})
    monkeypatch.setattr(rs.gs, "resolve_trunk_ref", lambda trunk, root: None)
    monkeypatch.setattr(rs.gs, "_git_out", lambda args, cwd: None)
    monkeypatch.setattr(rs, "fetch_origin", lambda root: False)
    payload = rs.gather_status(tmp_path, None, None, use_gh=False)
    assert payload["wave_done"] is True, "wave 1 holds only api, merged"
    assert payload["last_wave"] == 2, "a parked slice's wave never runs"
    state.header["wave"] = "2"
    rs.save_state(state)
    assert rs.gather_status(tmp_path, None, None, use_gh=False)["wave_done"] is False


def test_integrate_order(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    state.header["merge-policy"] = "integrate"
    result = rs.integrate_order(state, tmp_path, "dev")
    target = rs.integration_target(state, tmp_path)
    assert result == {
        "branch": target["branch"], "worktree": target["worktree"], "order": ["api", "ui"], "trunk": "dev", "wave": 1,
    }
    rs.slice_row(state, "ui")["wave"] = "2"
    state.header["wave"] = "2"
    result = rs.integrate_order(state, tmp_path, "dev")
    assert result["order"] == ["ui"] and result["wave"] == 2
    assert result["branch"].endswith("-w2") and result["worktree"].endswith("-w2")


def test_integrate_order_refuses_per_slice(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="merge policy is per-slice: nothing to integrate"):
        rs.integrate_order(state, tmp_path, "dev")


@needs_git
def test_cli_integrate_record_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    refused = run_cli(home, "integrate", "order")
    assert refused.returncode == 1
    assert json.loads(refused.stdout)["error"] == "merge policy is per-slice: nothing to integrate"
    state.header["merge-policy"] = "integrate"
    rs.save_state(state)
    before = state.path.read_text(encoding="utf-8")
    out = run_cli(home, "integrate", "order")
    assert out.returncode == 0, out.stdout
    payload = json.loads(out.stdout)
    assert payload["order"] == ["api", "ui"] and payload["trunk"] == "main"
    assert payload["branch"] == "feature/integrate-demo"
    assert state.path.read_text(encoding="utf-8") == before, "order is read-only"
    missing = run_cli(home, "integrate", "record")
    assert missing.returncode == 1 and "--pr" in json.loads(missing.stdout)["error"]
    out = run_cli(home, "integrate", "record", "--pr", "12")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout) == {"pr": 12, "branch": "feature/integrate-demo"}
    log = rs.load_state(home, None).sections["Log"].splitlines()
    assert log[-1].endswith("integration PR #12 merged feature/integrate-demo (wave 1)")
    assert run_cli(home, "integrate", "record", "--pr", "x").returncode == 2


def _merged_worktree(home: Path, wt: Path, branch: str, name: str) -> str:
    """Cut `branch` from origin/dev into `wt`, commit one file, merge it into dev and push.
    Returns the base-sha the cut recorded."""
    base_sha = git(home, "rev-parse", "origin/dev")
    git(home, "worktree", "add", "-q", str(wt), "-b", branch, "origin/dev")
    (wt / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
    git(wt, "add", f"{name}.txt")
    git(wt, "commit", "-q", "-m", f"{name} work")
    git(home, "merge", "-q", "--no-ff", branch, "-m", f"merge {name}")
    git(home, "push", "-q", "origin", "dev:dev")
    return base_sha


@needs_git
def test_remove_worktrees_by_stored_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    state.slices.append(rs._blank_slice(id="cli", title="CLI", size="S"))
    wts = tmp_path / "worktrees"
    monkeypatch.setattr(rs, "WORKTREES_DIR", wts)
    api_wt, ui_wt, dirty_wt = ((wts / f"home-{sid}").as_posix() for sid in ("api", "ui", "cli"))
    integ_wt = (wts / "home-integrate-demo").as_posix()
    # api: one commit, merged into dev and pushed -> removed
    api_base = _merged_worktree(home, Path(api_wt), "feature/api", "api")
    rs.apply_set(state, "slice", "api", [f"worktree={api_wt}", "branch=feature/api", f"base-sha={api_base}"])
    # ui: never committed; its head is its base-sha, an ancestor of origin/dev -> not merged
    ui_base = git(home, "rev-parse", "origin/dev")
    git(home, "worktree", "add", "-q", ui_wt, "-b", "feature/ui", "origin/dev")
    rs.apply_set(state, "slice", "ui", [f"worktree={ui_wt}", "branch=feature/ui", f"base-sha={ui_base}"])
    # cli: merged, but an untracked file is left behind -> dirty
    cli_base = _merged_worktree(home, Path(dirty_wt), "feature/cli", "cli")
    (Path(dirty_wt) / "notes.txt").write_text("left behind\n", encoding="utf-8")
    rs.apply_set(state, "slice", "cli", [f"worktree={dirty_wt}", "branch=feature/cli", f"base-sha={cli_base}"])
    # the integration worktree, merged -> removed and the header cleared
    _merged_worktree(home, Path(integ_wt), "feature/integrate-demo", "integrate")
    state.header["integration-worktree"] = integ_wt
    # a worktree the state file does not name -> untouched
    unrelated = wts / "home-other"
    git(home, "worktree", "add", "-q", str(unrelated), "-b", "feature/other", "origin/dev")
    rs.save_state(state)
    calls = _spy_on_subprocesses(monkeypatch)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev")
    assert result["removed"] == [api_wt, integ_wt]
    assert {"path": ui_wt, "reason": "not merged"} in result["skipped"]
    assert {"path": dirty_wt, "reason": "dirty"} in result["skipped"]
    assert len(result["skipped"]) == 2
    assert not Path(api_wt).exists() and not Path(integ_wt).exists()
    assert Path(ui_wt).is_dir() and Path(dirty_wt).is_dir()
    assert unrelated.is_dir() and rs.load_state(home, None).header["integration-worktree"] == ""
    assert not any("prune" in call or "--force" in call for call in calls)
    # candidates come from the state file: `worktree list` only tells registered from leftover
    removes = [call for call in calls if call[:3] == ["git", "worktree", "remove"]]
    assert removes and not any(str(unrelated.as_posix()) in call for call in removes)
    log = rs.load_state(home, None).sections["Log"].splitlines()
    assert log[-2].endswith(f"removed worktree {api_wt}") and log[-1].endswith(f"removed worktree {integ_wt}")
    # a second pass finds both directories gone
    again = rs.remove_worktrees(rs.load_state(home, None), home, "dev")
    assert again["removed"] == [] and {"path": api_wt, "reason": "absent"} in again["skipped"]


def test_remove_worktrees_retries_long_paths_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path)
    wt = tmp_path / "wt-api"
    wt.mkdir()
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "base-sha=abc1234"])
    monkeypatch.setattr(rs, "fetch_origin", lambda root: False)
    monkeypatch.setattr(rs, "branch_merged", lambda branch, base_sha, trunk_ref, root: True)
    monkeypatch.setattr(rs, "worktree_dirty_paths", lambda worktree: [])
    calls: list[list[str]] = []

    def fake_run(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 1, "", "error: unable to unlink: Filename too long\nmore\n")

    monkeypatch.setattr(rs.gs, "_run", fake_run)
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: None)
    result = rs.remove_worktrees(state, tmp_path, "dev")
    # `worktree list` fails here too: git could not say, so the folder counts as registered
    assert [c for c in calls if "remove" in c] == [
        ["git", "worktree", "remove", wt.as_posix()],
        ["git", "-c", "core.longpaths=true", "worktree", "remove", wt.as_posix()],
    ]
    assert result == {"removed": [], "skipped": [{"path": wt.as_posix(), "reason": "git refused: error: unable to unlink: Filename too long"}]}


@needs_git
def test_cli_worktrees_remove(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.apply_set(state, "slice", "api", [f"worktree={(tmp_path / 'gone').as_posix()}"])
    rs.save_state(state)
    out = run_cli(home, "worktrees", "remove")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout) == {"removed": [], "skipped": [{"path": (tmp_path / "gone").as_posix(), "reason": "absent"}]}
    assert run_cli(home, "worktrees", "list").returncode == 2


# --------------------------------------------------------------------------
# worktree removal: stopping processes, leftover folders, locked folders
# --------------------------------------------------------------------------


def _proc(pid: int, ppid: int, name: str, cmdline: str) -> rs.ProcessInfo:
    return rs.ProcessInfo(pid, ppid, name, cmdline)


def test_processes_to_stop_allow_and_never_lists(tmp_path: Path) -> None:
    wt = tmp_path / "worktrees" / "home-api"
    win = str(wt).replace("/", "\\")
    snap = rs.ProcessSnapshot(
        {
            10: _proc(10, 1, "claude", "claude"),
            11: _proc(11, 10, "python", f"python roadmap_state.py {wt.as_posix()}"),  # this process
            20: _proc(20, 1, "node", f"node {wt.as_posix()}/node_modules/vite/bin/vite.js"),
            21: _proc(21, 20, "chrome", "chrome --headless=new --user-data-dir=C:/tmp/x"),  # started by node
            22: _proc(22, 1, "chrome", f"chrome {wt.as_posix()}/index.html"),  # not headless
            23: _proc(23, 1, "pytest", f'pytest "{win}\\tests"'),  # backslashes
            24: _proc(24, 1, "python", f"python {wt.as_posix()}2/run.py"),  # home-api2, not home-api
            30: _proc(30, 1, "code", f"code {wt.as_posix()}"),
            31: _proc(31, 1, "bash", f"bash --cd {wt.as_posix()}"),
            32: _proc(32, 1, "git", f"git -C {wt.as_posix()} status"),  # not a build or test tool
            40: _proc(40, 1, "java", "java -jar server.jar"),
            41: _proc(41, 1, "svchost", "svchost -k"),
        },
        {5173: [40, 41, 11], 5174: [20]},
    )
    stop, holders = rs.processes_to_stop(snap, wt, 5173, protected={10, 11})
    assert [p.pid for p in stop] == [20, 21, 23, 40]
    assert [p.pid for p in holders] == [11, 30, 31]
    no_port, _ = rs.processes_to_stop(snap, wt, None, protected={10, 11})
    assert [p.pid for p in no_port] == [20, 21, 23]


def _no_processes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """No process lookup; any kill is recorded, never sent."""
    kills: list[int] = []
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: None)
    monkeypatch.setattr(rs, "_kill_process", lambda pid: kills.append(pid) or True)
    return kills


def _unregister(wt: Path) -> None:
    """What git leaves when a locked file stops `git worktree remove`: the admin dir is gone,
    the folder (and its `.git` file) stay."""
    shutil.rmtree(git(wt, "rev-parse", "--absolute-git-dir"))


def _removal_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, rs.State, Path]:
    """Home on dev and the api slice's worktree, merged into dev and pushed."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    wt = tmp_path / "worktrees" / "home-api"
    base = _merged_worktree(home, wt, "feature/api", "api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    return home, state, wt


@needs_git
def test_remove_worktrees_stops_processes_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    rs.apply_set(state, "slice", "api", ["port=5173"]); rs.save_state(state)
    me = os.getpid()
    snap = rs.ProcessSnapshot(
        {me: _proc(me, 1, "python", f"python {wt.as_posix()}"), 4242: _proc(4242, 1, "node", f"node {wt.as_posix()}/x.js")},
        {5173: [4343]},
    )
    asked: list[set[int]] = []
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: asked.append(ports) or snap)
    order: list[str] = []
    monkeypatch.setattr(rs, "_kill_process", lambda pid: order.append(f"kill {pid}") or True)
    real_remove = rs._remove_worktree
    monkeypatch.setattr(rs, "_remove_worktree", lambda path, root: order.append("remove") or real_remove(path, root))
    sleeps: list[float] = []
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=sleeps.append)
    assert order == ["kill 4242", "kill 4343", "remove"], "never this process; stops come before git"
    assert asked == [{5173}] and sleeps == [rs.STOP_SETTLE]
    assert result["removed"] == [wt.as_posix()] and not wt.exists()
    assert result["stopped"] == [
        {"path": wt.as_posix(), "pid": 4242, "name": "node"},
        {"path": wt.as_posix(), "pid": 4343, "name": "process"},
    ]
    log = rs.load_state(home, None).sections["Log"]
    assert f"stopped node pid 4242 in {wt.as_posix()}" in log


@needs_git
def test_remove_worktrees_without_lookup_skips_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    kills = _no_processes(monkeypatch)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [wt.as_posix()], "skipped": []} and kills == []


@needs_git
def test_remove_worktrees_stops_a_real_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if rs._process_snapshot(set()) is None:
        pytest.skip("no process lookup on this platform")
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", wt.as_posix()])
    try:
        result = rs.remove_worktrees(rs.load_state(home, None), home, "dev")
        assert sleeper.wait(timeout=20) is not None
    finally:
        if sleeper.poll() is None:
            sleeper.kill()
    assert sleeper.pid in [s["pid"] for s in result["stopped"]], result
    assert result["removed"] == [wt.as_posix()]


def test_process_snapshot_sees_a_port_listener() -> None:
    import socket
    if rs._process_snapshot(set()) is None:
        pytest.skip("no process lookup on this platform")
    if sys.platform != "win32" and shutil.which("lsof") is None:
        pytest.skip("no lsof")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        snap = rs._process_snapshot({port})
    assert snap is not None and os.getpid() in snap.listeners.get(port, []), snap and snap.listeners
    assert os.getpid() in snap.processes


def test_process_snapshot_keeps_the_whole_command_line(tmp_path: Path) -> None:
    """procps `ps` cut `args` at 80 columns when its output is a pipe (no -ww), so a long
    command line lost the worktree path at its end and the holder was never stopped."""
    if rs._process_snapshot(set()) is None:
        pytest.skip("no process lookup on this platform")
    marker = (tmp_path / ("w" * 200) / "home-api").as_posix()
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", marker])
    try:
        snap = rs._process_snapshot(set())
        assert snap is not None and sleeper.pid in snap.processes
        assert snap.processes[sleeper.pid].cmdline.rstrip().endswith(marker), snap.processes[sleeper.pid]
    finally:
        sleeper.kill()
        sleeper.wait(timeout=10)


def test_posix_snapshot_parses_ps_and_lsof(monkeypatch: pytest.MonkeyPatch) -> None:
    """The POSIX branch's parsing, from canned `ps` and `lsof` output (runs on every system)."""
    ps = (
        "    1     0 /sbin/launchd\n"
        "  412     1 /usr/local/bin/python3.12 -m pytest /w/home-api\n"
        "  413   412 node /w/home-api/node_modules/.bin/vite --port 5173\n"
        " junk line\n"
        "  500   413\n"
    )
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        out = ps if argv[0] == "ps" else ("413\n" if "-iTCP:5173" in argv else "")
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(rs.subprocess, "run", fake_run)
    monkeypatch.setattr(rs.shutil, "which", lambda name: "/usr/sbin/lsof" if name == "lsof" else None)
    snap = rs._posix_snapshot({5173, 9999})
    assert snap is not None
    assert snap.processes[412] == rs.ProcessInfo(412, 1, "python3.12", "/usr/local/bin/python3.12 -m pytest /w/home-api")
    assert snap.processes[413].name == "node" and snap.processes[413].ppid == 412
    assert snap.processes[500] == rs.ProcessInfo(500, 413, "", "")
    assert set(snap.processes) == {1, 412, 413, 500}
    assert snap.listeners == {5173: [413]}
    assert calls[0][:3] == ["ps", "-ww", "-A"] and [c[0] for c in calls[1:]] == ["ps", "lsof", "lsof"]
    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    assert rs._posix_snapshot({5173}).listeners == {}, "no lsof: no listeners, the processes still"


def test_posix_snapshot_falls_back_without_wide_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """BusyBox's ps refuses -ww with a usage error; the plain form still lists the processes.
    Both refusing is no snapshot (runs on every system)."""
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        if "-ww" in argv or refuse_all:
            return subprocess.CompletedProcess(argv, 1, "", "Usage: ps [-o COL1,COL2=HEADER] [-T]")
        return subprocess.CompletedProcess(argv, 0, "    7     1 sleep 30\n", "")

    refuse_all = False
    monkeypatch.setattr(rs.subprocess, "run", fake_run)
    snap = rs._posix_snapshot(set())
    assert snap is not None and snap.processes == {7: rs.ProcessInfo(7, 1, "sleep", "sleep 30")}
    assert [c[:3] for c in calls] == [["ps", "-ww", "-A"], ["ps", "-A", "-o"], ["ps", "-A", "-o"]], "args, then the start list"
    refuse_all = True
    assert rs._posix_snapshot(set()) is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX twin: ps lists the processes there")
def test_posix_snapshot_sees_this_process() -> None:
    snap = rs._process_snapshot(set())
    assert snap is not None, "ps answered"
    me = snap.processes[os.getpid()]
    assert me.ppid == os.getppid() and "pytest" in me.cmdline, me


@needs_git
def test_remove_worktrees_deletes_an_earlier_leftover_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)
    _unregister(wt)
    (wt / "untracked.txt").write_text("x", encoding="utf-8")  # no dirty check on a leftover
    rs.append_log(state, f"removed worktree {wt.as_posix()}"); rs.save_state(state)
    calls = _spy_on_subprocesses(monkeypatch)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [wt.as_posix()], "skipped": []} and not wt.exists()
    assert not any(call[:3] == ["git", "worktree", "remove"] for call in calls), "git no longer knows it"
    assert not any("prune" in call or "--force" in call for call in calls)
    log = rs.load_state(home, None).sections["Log"]
    assert log.count(f"removed worktree {wt.as_posix()}") == 1


@needs_git
def test_remove_worktrees_deletes_a_leftover_of_this_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)

    def locked_remove(path: str, root: Path) -> str:
        _unregister(Path(path))
        return f"error: failed to delete '{path}': Permission denied"
    monkeypatch.setattr(rs, "_remove_worktree", locked_remove)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [wt.as_posix()], "skipped": []} and not wt.exists()
    log = rs.load_state(home, None).sections["Log"]
    assert log.count(f"removed worktree {wt.as_posix()}") == 1


@needs_git
def test_remove_worktrees_keeps_an_unmerged_leftover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, _ = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)
    wt = tmp_path / "worktrees" / "home-ui"
    base = git(home, "rev-parse", "origin/dev")
    git(home, "worktree", "add", "-q", wt.as_posix(), "-b", "feature/ui", "origin/dev")
    (wt / "ui.txt").write_text("ui", encoding="utf-8"); git(wt, "add", "."); git(wt, "commit", "-q", "-m", "ui")
    rs.apply_set(state, "slice", "ui", [f"worktree={wt.as_posix()}", "branch=feature/ui", f"base-sha={base}"])
    rs.save_state(state)
    _unregister(wt)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert {"path": wt.as_posix(), "reason": "not merged"} in result["skipped"] and wt.is_dir()


def _outside_root_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, Path, Path, list[int], list[str]]:
    """Home, the root, the api worktree under it and a merged, clean ui worktree outside it whose process
    is in the snapshot: (home, root, wt, outside, kills, removes)."""
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    root = tmp_path / "worktrees"
    outside = tmp_path / "elsewhere" / "home-ui"
    base = _merged_worktree(home, outside, "feature/ui", "ui")
    rs.apply_set(state, "slice", "ui", ["branch=feature/ui", f"base-sha={base}"])
    rs.save_state(state)
    snap = rs.ProcessSnapshot({4242: _proc(4242, 1, "node", f"node {outside.as_posix()}/x.js")})
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: snap)
    kills: list[int] = []
    monkeypatch.setattr(rs, "_kill_process", lambda pid: kills.append(pid) or True)
    removes: list[str] = []
    real_remove = rs._remove_worktree
    monkeypatch.setattr(rs, "_remove_worktree", lambda path, root_: removes.append(path) or real_remove(path, root_))
    return home, root, wt, outside, kills, removes


def _point_ui_at(home: Path, path: str) -> None:
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "ui", [f"worktree={path}"])
    rs.save_state(state)


@needs_git
def test_remove_worktrees_skips_a_folder_outside_the_worktree_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A `worktree` cell is a committed value: a merged, clean worktree outside the root is never touched,
    named through `..` here (the link case is the next test)."""
    home, root, wt, outside, kills, removes = _outside_root_setup(tmp_path, monkeypatch)
    dotted = f"{root.as_posix()}/../elsewhere/home-ui"
    _point_ui_at(home, dotted)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["removed"] == [wt.as_posix()]
    assert result["skipped"] == [{"path": dotted, "reason": f"outside the worktree folder {root.as_posix()}"}]
    assert removes == [wt.as_posix()] and kills == [] and (outside / "ui.txt").is_file()


@needs_git
def test_remove_worktrees_skips_a_link_to_a_folder_outside_the_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, root, wt, outside, kills, removes = _outside_root_setup(tmp_path, monkeypatch)
    link = root / "home-link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"no symlink right on this machine (Windows without developer mode): {exc}")
    _point_ui_at(home, link.as_posix())
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["skipped"] == [{"path": link.as_posix(), "reason": f"outside the worktree folder {root.as_posix()}"}]
    assert removes == [wt.as_posix()] and kills == [] and (outside / "ui.txt").is_file()


@needs_git
def test_remove_worktrees_runs_the_leftover_guards_before_any_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder git no longer lists meets `leftover_refusal` before its processes are looked up."""
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _unregister(wt)
    git(tmp_path, "init", "-q", (wt / "nested").as_posix())
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: pytest.fail("no process lookup for a refused leftover"))
    monkeypatch.setattr(rs, "_kill_process", lambda pid: pytest.fail("nothing stopped"))
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    nested = (wt / "nested" / ".git").as_posix()
    assert result == {
        "removed": [], "skipped": [{"path": wt.as_posix(), "reason": f"leftover kept: it holds a .git directory: {nested}"}],
    }


@needs_git
def test_remove_worktrees_keeps_a_leftover_holding_a_git_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)
    _unregister(wt)
    git(tmp_path, "init", "-q", (wt / "nested").as_posix())
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    nested = (wt / "nested" / ".git").as_posix()
    assert result == {
        "removed": [], "skipped": [{"path": wt.as_posix(), "reason": f"leftover kept: it holds a .git directory: {nested}"}],
    }
    assert wt.is_dir()


@needs_git
def test_remove_worktrees_integration_leftover_judged_from_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    _no_processes(monkeypatch)
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    integ = tmp_path / "worktrees" / "home-integrate-demo"
    git(home, "worktree", "add", "-q", integ.as_posix(), "-b", "feature/integrate-demo", "origin/dev")
    (integ / "i.txt").write_text("i", encoding="utf-8"); git(integ, "add", "."); git(integ, "commit", "-q", "-m", "i")
    state.header["integration-worktree"] = integ.as_posix()
    rs.save_state(state)
    _unregister(integ)
    # the integration branch is not in origin/dev yet: kept
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["skipped"] == [{"path": integ.as_posix(), "reason": "not merged"}] and integ.is_dir()
    git(home, "merge", "-q", "--no-ff", "feature/integrate-demo", "-m", "merge integration")
    git(home, "push", "-q", "origin", "dev:dev")
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [integ.as_posix()], "skipped": []} and not integ.exists()
    assert rs.load_state(home, None).header["integration-worktree"] == ""


@needs_git
def test_leftover_refusal_guards(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    main = tmp_path / "main-checkout"
    main.mkdir()
    folder = tmp_path / "worktrees" / "home-api"
    folder.mkdir(parents=True)
    (folder / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")  # a worktree's .git file is fine
    protected = [("home", home), ("main checkout", main)]
    stored = [folder, home, main, tmp_path]
    assert rs.leftover_refusal(folder, stored, protected) is None
    assert rs.leftover_refusal(folder, [home], protected) == "not on the stored worktree list"
    assert rs.leftover_refusal(home, stored, protected) == f"it is or contains the home {home.as_posix()}"
    assert rs.leftover_refusal(main, stored, protected) == f"it is or contains the main checkout {main.as_posix()}"
    assert rs.leftover_refusal(tmp_path, stored, protected) == f"it is or contains the home {home.as_posix()}"
    (folder / "sub" / ".git").mkdir(parents=True)
    assert rs.leftover_refusal(folder, stored, protected) == (
        f"it holds a .git directory: {(folder / 'sub' / '.git').as_posix()}"
    )


def test_delete_leftover_clears_read_only_bits(tmp_path: Path) -> None:
    folder = tmp_path / "left"
    (folder / "sub").mkdir(parents=True)
    for target in (folder / "a.txt", folder / "sub" / "b.txt"):
        target.write_text("x", encoding="utf-8")
        os.chmod(target, 0o444)
    assert rs.delete_leftover(folder, sleep=lambda s: pytest.fail("no retry needed")) is None
    assert not folder.exists()


def test_delete_leftover_tries_three_times(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "left"
    folder.mkdir()
    answers = iter([(folder / "x").as_posix(), None])
    monkeypatch.setattr(rs, "_rmtree_once", lambda path: next(answers))
    sleeps: list[float] = []
    assert rs.delete_leftover(folder, sleep=sleeps.append) is None and sleeps == [2.0]
    monkeypatch.setattr(rs, "_rmtree_once", lambda path: (folder / "y").as_posix())
    sleeps.clear()
    assert rs.delete_leftover(folder, sleep=sleeps.append) == (folder / "y").as_posix()
    assert sleeps == [2.0, 2.0]


@needs_git
def test_remove_worktrees_reports_a_locked_leftover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _unregister(wt)
    snap = rs.ProcessSnapshot({77: _proc(77, 1, "code", f"code {wt.as_posix()}")})
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: snap)
    monkeypatch.setattr(rs, "_kill_process", lambda pid: pytest.fail("an editor is never stopped"))
    held = (wt / "api.txt").as_posix()
    monkeypatch.setattr(rs, "_rmtree_once", lambda path: held)
    sleeps: list[float] = []
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=sleeps.append)
    assert result == {"removed": [], "skipped": [{"path": wt.as_posix(), "reason": f"locked: {held} (held by code pid 77)"}]}
    assert sleeps == [2.0, 2.0]
    assert "removed worktree" not in rs.load_state(home, None).sections["Log"]


@pytest.mark.skipif(sys.platform != "win32", reason="an open file blocks its delete on Windows only")
@needs_git
def test_remove_worktrees_locked_by_an_open_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)
    _unregister(wt)
    with open(wt / "api.txt", encoding="utf-8"):
        result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["skipped"] == [{"path": wt.as_posix(), "reason": f"locked: {(wt / 'api.txt').as_posix()}"}]
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [wt.as_posix()], "skipped": []} and not wt.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX twin: an open file does not block its delete there")
@needs_git
def test_remove_worktrees_with_an_open_file_posix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)
    _unregister(wt)
    with open(wt / "api.txt", encoding="utf-8"):
        result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [wt.as_posix()], "skipped": []} and not wt.exists()


def _board_script(tmp_path: Path, pid: str) -> Path:
    """A stand-in for roadmap_board.py: one startup line (`pid` is a Python expression, or
    empty for no line at all), then a 30 s sleep."""
    script = tmp_path / "fake_board.py"
    line = (
        "print(json.dumps({\"url\": \"http://127.0.0.1:5399/\", \"port\": 5399, \"pid\": "
        + pid + ", \"roadmaps\": [\"demo\"]}), flush=True)\n"
        if pid else ""
    )
    script.write_text("import json, os, time\n" + line + "time.sleep(30)\n", encoding="utf-8")
    return script


def _spy_on_popen(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[str]]:
    spawned: list[subprocess.Popen[str]] = []

    class Spy(subprocess.Popen):  # type: ignore[type-arg]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            spawned.append(self)

    monkeypatch.setattr(rs.subprocess, "Popen", Spy)
    return spawned


def _end_children(spawned: list[subprocess.Popen[str]]) -> None:
    for proc in spawned:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()  # board_start leaves them open after a failed start


def test_board_start_refuses_without_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", tmp_path / "roadmap_board.py")
    spawned = _spy_on_popen(monkeypatch)
    with pytest.raises(rs.RoadmapError, match="^roadmap_board.py not found next to roadmap_state.py$"):
        rs.board_start(state, None)
    assert spawned == []


def test_board_start_stores_the_servers_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "999999"))
    spawned = _spy_on_popen(monkeypatch)
    try:
        result = rs.board_start(state, None)
        assert result == {"url": "http://127.0.0.1:5399/", "pid": 999999, "reused": False, "opened": False}
        assert len(spawned) == 1 and spawned[0].stdout is not None and spawned[0].stdout.closed
        assert spawned[0].args[-2:] == ["--state", str(state.path)], "no --port unless given"
        saved = rs.load_state(tmp_path, None)
        assert saved.header["board-pid"] == "999999" and saved.header["board-pid"] != str(spawned[0].pid)
        assert saved.header["board-url"] == "http://127.0.0.1:5399/"
        assert saved.sections["Log"].splitlines()[-1].endswith("board started http://127.0.0.1:5399/")
        # a board that answers with this slug is reused, nothing new is spawned
        monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: True)
        monkeypatch.setattr(rs, "board_build_of", lambda url, slug, timeout=2.0: rs.board_build())
        assert rs.board_start(saved, 5300) == {"url": "http://127.0.0.1:5399/", "pid": 999999, "reused": True, "opened": False}
        assert len(spawned) == 1
    finally:
        _end_children(spawned)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows consoles only")
def test_board_start_gives_the_board_a_hidden_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no console at all, every git and gh the board runs opens its own visible window.
    The stand-in reports pid 777 only when it holds a console (a code page) with no window."""
    kernel32 = "__import__('ctypes').windll.kernel32"
    hidden = f"{kernel32}.GetConsoleCP() and not {kernel32}.GetConsoleWindow() and 777"
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, hidden))
    spawned = _spy_on_popen(monkeypatch)
    try:
        assert rs.board_start(state, None)["pid"] == 777
    finally:
        _end_children(spawned)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX twin: the board leads its own session there")
def test_board_start_gives_the_board_its_own_session_posix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """start_new_session: a signal to the caller's process group (a closed terminal) leaves the
    board running. The stand-in reports pid 777 only when it is its session's leader."""
    leader = "__import__('os').getsid(0) == __import__('os').getpid() and 777"
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, leader))
    spawned = _spy_on_popen(monkeypatch)
    try:
        assert rs.board_start(state, None)["pid"] == 777
    finally:
        _end_children(spawned)


def test_board_start_refuses_without_startup_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    before = state.path.read_text(encoding="utf-8")
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, ""))
    monkeypatch.setattr(rs, "BOARD_START_TIMEOUT", 1)
    spawned = _spy_on_popen(monkeypatch)
    try:
        with pytest.raises(rs.RoadmapError, match=r"^board did not report its startup line \(still running\)$"):
            rs.board_start(state, 5301)
        assert spawned[0].args[-2:] == ["--port", "5301"]
        spawned[0].wait(timeout=10)  # board_start terminated it
        assert state.path.read_text(encoding="utf-8") == before
    finally:
        _end_children(spawned)


def test_board_start_reports_how_a_silent_board_ended(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A board that dies before its startup line: the error carries its exit code and the
    tail of its stderr, so the user sees why there is no board."""
    state = make_state(tmp_path)
    before = state.path.read_text(encoding="utf-8")
    script = tmp_path / "fake_board.py"
    script.write_text("import sys\nsys.stderr.write('Traceback: boom\\n')\nsys.exit(3)\n", encoding="utf-8")
    monkeypatch.setattr(rs, "BOARD_SCRIPT", script)
    spawned = _spy_on_popen(monkeypatch)
    try:
        with pytest.raises(rs.RoadmapError) as exc:
            rs.board_start(state, None)
        assert str(exc.value) == "board did not report its startup line (exit code 3); its stderr: Traceback: boom"
        assert state.path.read_text(encoding="utf-8") == before
    finally:
        _end_children(spawned)


def test_board_start_and_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "os.getpid()"))
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: True)
    spawned = _spy_on_popen(monkeypatch)
    try:
        started = rs.board_start(state, None)
        assert started["reused"] is False and isinstance(started["pid"], int)
        assert rs.board_stop(rs.load_state(tmp_path, None)) == {"stopped": True}
        spawned[0].wait(timeout=5)
        saved = rs.load_state(tmp_path, None)
        assert saved.header["board-url"] == "" and saved.header["board-pid"] == ""
        assert saved.sections["Log"].splitlines()[-1].endswith("board stopped")
    finally:
        _end_children(spawned)


def test_board_stop_never_kills_a_stranger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    state.header["board-url"] = "http://127.0.0.1:5399/"
    state.header["board-pid"] = "4242"
    rs.save_state(state)
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: False)
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    assert rs.board_stop(state) == {"stopped": False}
    assert kills == []
    saved = rs.load_state(tmp_path, None)
    assert saved.header["board-url"] == "" and saved.header["board-pid"] == ""
    assert saved.sections["Log"].splitlines()[-1].endswith("board stopped")


def test_board_stop_needs_the_recorded_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another board on the recorded port answers with this slug but its own pid: the
    recorded pid is a stranger, so nothing is signalled."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"roadmaps": [{"slug": "demo"}], "pid": 1111}')

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    try:
        assert rs.board_alive(url, "demo") is True, "unchanged without pid"
        assert rs.board_alive(url, "demo", pid=1111) is True
        assert rs.board_alive(url, "demo", pid=4242) is False
        state = make_state(tmp_path)
        state.header["board-url"] = url
        state.header["board-pid"] = "4242"
        rs.save_state(state)
        assert rs.board_stop(state) == {"stopped": False}
        assert kills == []
        saved = rs.load_state(tmp_path, None)
        assert saved.header["board-url"] == "" and saved.header["board-pid"] == ""
        # the board that recorded pid 1111 is stopped
        saved.header["board-url"] = url
        saved.header["board-pid"] = "1111"
        assert rs.board_stop(saved) == {"stopped": True}
        assert [pid for pid, _ in kills] == [1111]
    finally:
        server.shutdown()
        server.server_close()


def test_board_header_counts_only_a_loopback_url_and_a_pid_above_1(tmp_path: Path) -> None:
    """The header sits in a committed file: what it records is used only when it can be a board of this machine."""
    state = make_state(tmp_path)
    for url, pid, expected in (
        ("http://127.0.0.1:5399/", "4242", ("http://127.0.0.1:5399/", 4242)),
        ("http://localhost:1/", "2", ("http://localhost:1/", 2)),
        ("http://[::1]:5300/", "", ("http://[::1]:5300/", None)),
        ("http://LOCALHOST:5300/", "77", ("http://LOCALHOST:5300/", 77)),
        ("", "4242", ("", None)),
        ("http://127.0.0.1:5399/", "0", ("", None)),
        ("http://127.0.0.1:5399/", "1", ("", None)),
        ("http://127.0.0.1:5399/", "²", ("", None)),  # a digit to str.isdigit, not to int()
        ("http://127.0.0.1:5399/", "9" * 5000, ("", None)),  # past the int digit limit: no error, no board
        ("https://127.0.0.1:5399/", "4242", ("", None)),
        ("http://example.com:5399/", "4242", ("", None)),
        ("http://127.0.0.1.example.com/", "4242", ("", None)),
        ("http://someone" + "@" + "127.0.0.1:5399/", "4242", ("", None)),  # a user part (split: no address-like literal)
        ("http://127.0.0.1:port/", "4242", ("", None)),
        ("file:///etc/passwd", "4242", ("", None)),
    ):
        state.header["board-url"], state.header["board-pid"] = url, pid
        assert rs.board_header(state) == expected, (url, pid)


def test_set_header_refuses_a_board_that_does_not_count(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    for pair in ("board-pid=0", "board-pid=1", "board-url=http://example.com:5300/", "board-url=http://someone" + "@" + "localhost:1/"):
        with pytest.raises(rs.RoadmapError, match="^header board-"):
            rs.apply_set(state, "header", "", [pair])
    rs.apply_set(state, "header", "", ["board-url=http://127.0.0.1:5300/", "board-pid=4242"])
    rs.apply_set(state, "header", "", ["board-url=", "board-pid="])
    assert state.header["board-url"] == "" and state.header["board-pid"] == ""


@pytest.mark.parametrize("pid", ["0", "1"])
def test_board_stop_never_signals_pid_0_or_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pid: str) -> None:
    """`os.kill(0, SIGTERM)` stops the caller's process group on POSIX; a server that echoes the pid
    the file names must not be enough."""
    state = make_state(tmp_path)
    state.header["board-url"] = "http://127.0.0.1:5399/"
    state.header["board-pid"] = pid
    rs.save_state(state)
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: True)
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    assert rs.board_stop(rs.load_state(tmp_path, None)) == {"stopped": False}
    assert kills == []
    saved = rs.load_state(tmp_path, None)
    assert saved.header["board-url"] == "" and saved.header["board-pid"] == ""


def test_board_never_requests_a_url_that_is_not_loopback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`board stop` clears the keys without a request; `board start` starts a fresh board."""
    state = make_state(tmp_path)
    state.header["board-url"] = "http://example.invalid:5399/"
    state.header["board-pid"] = "4242"
    rs.save_state(state)
    asked: list[str] = []
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: asked.append(url) or True)
    monkeypatch.setattr(rs, "board_build_of", lambda url, slug, timeout=2.0: asked.append(url) or "")
    # `rs.os` is the process's one `os` module: the recorder is held only around the calls it guards, so the
    # stand-in board is stopped below with the real `os.kill` (POSIX `Popen.kill()` calls it)
    with monkeypatch.context() as patched:
        patched.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
        assert rs.board_stop(rs.load_state(tmp_path, None)) == {"stopped": False}
    assert asked == [] and kills == []
    saved = rs.load_state(tmp_path, None)
    assert saved.header["board-url"] == "" and saved.header["board-pid"] == ""
    saved.header["board-url"] = "http://example.invalid:5399/"
    saved.header["board-pid"] = "4242"
    rs.save_state(saved)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "999999"))
    spawned = _spy_on_popen(monkeypatch)
    try:
        with monkeypatch.context() as patched:
            patched.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
            result = rs.board_start(rs.load_state(tmp_path, None), None)
        assert result == {"url": "http://127.0.0.1:5399/", "pid": 999999, "reused": False, "opened": False}
        assert asked == [] and kills == [] and len(spawned) == 1
    finally:
        _end_children(spawned)


@needs_git
def test_status_and_locate_never_show_a_board_that_does_not_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    state.header["board-url"] = "http://example.invalid:5399/"
    state.header["board-pid"] = "0"
    rs.save_state(state)
    assert rs.gather_status(home, None, None, use_gh=False)["board_url"] is None
    assert rs.locate_roadmap(home)["board_url"] is None
    out = run_cli(home, "status", "--no-gh")
    assert out.returncode == 0, out.stdout
    assert "example.invalid" not in out.stdout


def test_read_startup_line() -> None:
    import io
    line = rs.read_startup_line(io.StringIO('{"url": "http://127.0.0.1:5301/", "port": 5301, "pid": 7, "roadmaps": []}\n'), 1.0)
    assert line["url"] == "http://127.0.0.1:5301/" and line["pid"] == 7
    for bad in ("", "not json\n", '{"url": "u"}\n', '{"pid": 7}\n', '["url", "pid"]\n', '{"url": "u", "pid": "7"}\n'):
        with pytest.raises(rs.RoadmapError, match="^board did not report its startup line$"):
            rs.read_startup_line(io.StringIO(bad), 1.0)
    with pytest.raises(rs.RoadmapError, match="^board failed to start: port 5301 in use$"):
        rs.read_startup_line(io.StringIO('{"error": "port 5301 in use"}\n'), 1.0)


def test_board_start_reports_the_boards_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    before = state.path.read_text(encoding="utf-8")
    script = tmp_path / "fake_board.py"
    script.write_text(
        "import json, sys\nprint(json.dumps({\"error\": \"no roadmap state at x.md\"}), flush=True)\nsys.exit(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(rs, "BOARD_SCRIPT", script)
    spawned = _spy_on_popen(monkeypatch)
    try:
        with pytest.raises(rs.RoadmapError, match="^board failed to start: no roadmap state at x.md$"):
            rs.board_start(state, None)
        assert state.path.read_text(encoding="utf-8") == before
    finally:
        _end_children(spawned)


def test_board_alive() -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            found = self.path == "/api/state"
            self.send_response(200 if found else 404)
            self.end_headers()
            self.wfile.write(b'{"roadmaps": ["demo"]}' if found else b"no")

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        assert rs.board_alive(url, "demo") is True
        assert rs.board_alive(url, "dem") is False, "the slug with its quotes"
        assert rs.board_alive(url + "x/", "demo") is False, "404"
    finally:
        server.shutdown()
        server.server_close()
    assert rs.board_alive(url, "demo", timeout=0.5) is False, "nothing listens"
    assert rs.board_alive("not a url", "demo") is False


@needs_git
def test_cli_board_stop_and_arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    out = run_cli(home, "board", "stop")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout) == {"stopped": False}
    refused = run_cli(home, "board", "stop", "--port", "5301")
    assert refused.returncode == 1 and json.loads(refused.stdout)["error"] == "--port goes with board start"
    assert run_cli(home, "board", "start", "--port", "x").returncode == 2
    assert run_cli(home, "board", "restart").returncode == 2


@needs_git
def test_probe_repo_and_repos_add(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1"); monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path / "own", trunk="dev")
    other = make_repo(tmp_path / "oth", trunk="dev")
    state = make_state(home)
    facts = rs.probe_repo(other)
    assert facts["trunk"] == "dev" and facts["trunk_configured"] is True
    assert facts["home"].endswith("/home/dev") and facts["home_source"] == "new" and facts["live_roadmaps"] == []
    out = run_cli(home, "repos", "add", "oth", "--path", other.as_posix())
    assert out.returncode == 0, out.stderr
    row = rs.repo_row(rs.load_state(home, None), "oth")
    assert row["path"] == other.as_posix() and row["trunk"] == "dev"
    listed = json.loads(run_cli(home, "repos", "list").stdout)
    assert [r["name"] for r in listed["repos"]] == ["oth"]


@needs_git
def test_probe_repo_reports_live_roadmap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1"); monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    other = make_repo(tmp_path / "oth")
    st = make_state(other, "theirs"); st.header["status"] = "running"; rs.save_state(st)
    assert rs.probe_repo(other)["live_roadmaps"] == ["theirs"]


def test_find_repo_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "sib" / "svc").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "h")
    assert rs.find_repo_candidates("svc", tmp_path / "sib" / "main") == [tmp_path / "sib" / "svc"]
    # then beside the repos the registry knows, each folder once; no fixed folder under home
    (tmp_path / "h" / "code" / "svc").mkdir(parents=True)
    shop = tmp_path / "elsewhere" / "shop"
    shop.mkdir(parents=True)
    (tmp_path / "elsewhere" / "svc").mkdir()
    rs.registry_update("shop", "demo", "running", shop.as_posix())
    rs.registry_update("sib", "other", "running", (tmp_path / "sib" / "main").as_posix() + "-gone")
    (tmp_path / "sib" / "main").mkdir()
    rs.registry_update("main", "again", "running", (tmp_path / "sib" / "main").as_posix())
    found = rs.find_repo_candidates("svc", tmp_path / "sib" / "main")
    assert [p.resolve() for p in found] == [(tmp_path / "sib" / "svc").resolve(), (tmp_path / "elsewhere" / "svc").resolve()]


@needs_git
def test_repos_add_updates_once_and_refuses_a_non_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1"); monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path / "own", trunk="dev")
    other = make_repo(tmp_path / "oth")
    make_state(home)
    for _ in range(2):
        out = run_cli(home, "repos", "add", "oth", "--path", other.as_posix())
        assert out.returncode == 0, out.stdout
    state = rs.load_state(home, None)
    assert [r["name"] for r in state.repos] == ["oth"]
    assert "repo oth added" in state.sections["Log"]
    row = rs.repo_row(state, "oth")
    assert row["trunk"] == "main" and row["home"] == other.as_posix()  # main trunk: home is the checkout
    plain = tmp_path / "plain"
    plain.mkdir()
    before = state.path.read_bytes()
    for path in (plain, tmp_path / "missing"):
        out = run_cli(home, "repos", "add", "plain", "--path", path.as_posix())
        assert out.returncode == 1 and "error" in json.loads(out.stdout)
    assert state.path.read_bytes() == before
    with pytest.raises(rs.RoadmapError, match="not a git repository"):
        rs.probe_repo(plain)
    (tmp_path / "own" / "roadmap-sibling-xyz").mkdir()  # a sibling of the main checkout
    found = json.loads(run_cli(home, "repos", "find", "roadmap-sibling-xyz").stdout)
    assert found == {"candidates": [(tmp_path / "own" / "roadmap-sibling-xyz").as_posix()]}


# --------------------------------------------------------------------------
# other-repo slices: status, pr-check, dispatch, manifest
# --------------------------------------------------------------------------


def _two_repo_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, reader_deps: tuple[str, ...] = ("api",),
    other_trunk: str = "dev", other_name: str = "home",
) -> tuple[Path, Path, rs.State]:
    """Owning repo `own` (trunk dev) with api, ui; other repo `oth` (trunk `other_trunk`, clone
    folder `other_name`) with slice `reader` (lane other:oth). The other clone is on its trunk,
    so it is that repo's home."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path / "own", trunk="dev")
    other = make_repo(tmp_path / "oth", trunk=other_trunk, name=other_name)
    reader = {"id": "reader", "title": "Reader", "lane": "other:oth", "depends_on": list(reader_deps),
              "plan_after": "", "size": "M", "lead": "agent"}
    triage = {"concurrency": 2, "slices": [*TRIAGE["slices"], reader], "gates": []}
    state = rs.init_state("demo", home, triage)
    state.path = home / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    out = run_cli(home, "repos", "add", "oth", "--path", other.as_posix())
    assert out.returncode == 0, out.stdout + out.stderr
    state = rs.load_state(home, None)
    rs.apply_set(state, "repo", "oth", [f"home={other.as_posix()}"])
    rs.save_state(state)
    return home, other, rs.load_state(home, None)


def _plan_and_commit(
    home: Path, state: rs.State, sid: str, repo: str = "", gates: str = "", files_owned: list[str] | None = None
) -> None:
    """A valid handoff plan for `sid` at docs/plans/2026-11-03-<sid>.md, `plan=` set, committed
    and pushed on the owning trunk (dev); `state` is reloaded in place."""
    owned = files_owned if files_owned is not None else [f"src/{sid}/**"]
    text = (
        HANDOFF.replace("- id: api", f"- id: {sid}")
        .replace("- gates: keys", f"- gates: {gates or 'none'}")
        .replace("- files-owned: src/api/**, tests/api/**", f"- files-owned: {', '.join(owned)}")
    )
    if repo:
        text += f"- repo: {repo}\n"
    rel = f"docs/plans/2026-11-03-{sid}.md"
    path = home / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    rs.apply_set(state, "slice", sid, [f"plan={rel}"])
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", f"Plan {sid}")
    git(home, "push", "-q", "origin", "dev:dev")
    vars(state).update(vars(rs.load_state(home, None)))


@needs_git
def test_status_other_repo_slice_uses_its_own_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, other_trunk="stage")
    _plan_and_commit(home, state, "reader", repo="oth")
    payload = rs.gather_status(home, None, None, use_gh=False)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["reader"]["repo"] == "oth" and by_id["reader"]["status"] == "queued"  # api not merged
    assert by_id["api"]["repo"] == "" and by_id["reader"]["flags"] == []
    assert payload["repos"][0]["name"] == "oth" and payload["repos"][0]["trunk"] == "stage"
    assert payload["repos"][0]["home_ok"] is True and payload["repos"][0]["trunk_ref"] == "origin/stage"
    assert payload["last_wave"] == 1 and payload["wave_done"] is False
    # api merges into the owning trunk: the cross-repo edge is satisfied, reader is planned
    base = git(home, "rev-parse", "origin/dev")
    git(home, "checkout", "-q", "-b", "feature/api")
    git(home, "commit", "-q", "--allow-empty", "-m", "api work")
    git(home, "checkout", "-q", "dev")
    git(home, "merge", "-q", "--no-ff", "feature/api", "-m", "merge api")
    rs.apply_set(state, "slice", "api", ["branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    by_id = {s["id"]: s for s in rs.gather_status(home, None, None, use_gh=False)["slices"]}
    assert by_id["api"]["status"] == "merged" and by_id["reader"]["status"] == "planned"
    # reader's branch is cut in the other repo; the same commits merged into the OWNING trunk only
    # leave it unmerged: it is judged in its own repository, against its own trunk
    reader_base = git(other, "rev-parse", "origin/stage")
    git(other, "checkout", "-q", "-b", "feature/reader")
    git(other, "commit", "-q", "--allow-empty", "-m", "reader work")
    git(other, "checkout", "-q", "stage")
    rs.apply_set(state, "slice", "reader", ["branch=feature/reader", f"base-sha={reader_base}"])
    rs.save_state(state)
    git(home, "fetch", "-q", other.as_posix(), "feature/reader:feature/reader")
    git(home, "merge", "-q", "--no-ff", "--allow-unrelated-histories", "feature/reader", "-m", "merge reader here")
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev:dev")
    assert rs.branch_merged("feature/reader", reader_base, "origin/dev", home)  # merged here, by construction
    by_id = {s["id"]: s for s in rs.gather_status(home, None, None, use_gh=False)["slices"]}
    assert by_id["reader"]["status"] == "planned"
    # merged into the other repository's trunk: now it is merged
    git(other, "merge", "-q", "--no-ff", "feature/reader", "-m", "merge reader")
    git(other, "push", "-q", "origin", "stage:stage")
    by_id = {s["id"]: s for s in rs.gather_status(home, None, None, use_gh=False)["slices"]}
    assert by_id["reader"]["status"] == "merged"


@needs_git
def test_status_flags_missing_repo_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    rs.apply_set(state, "repo", "oth", [f"home={(tmp_path / 'nowhere' / 'oth-dev').as_posix()}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    reader = next(s for s in payload["slices"] if s["id"] == "reader")
    assert "repo-missing" in reader["flags"]
    assert payload["repos"][0]["home_ok"] is False and payload["repos"][0]["trunk_ref"] is None
    assert run_cli(home, "status").returncode == 0
    # a slice whose repo has no Repos row is flagged too, and status still answers
    state.repos.clear()
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert payload["repos"] == []
    assert "repo-missing" in next(s for s in payload["slices"] if s["id"] == "reader")["flags"]


@needs_git
def test_pr_check_other_repo_slice_judges_other_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    wt = tmp_path / "wt-reader"
    base = git(other, "rev-parse", "origin/dev")
    git(other, "worktree", "add", "-q", str(wt), "-b", "feature/reader", "origin/dev")
    rs.apply_set(state, "slice", "reader", [f"worktree={wt.as_posix()}", "branch=feature/reader", f"base-sha={base}"])
    rs.save_state(state)
    assert run_cli(home, "pr-check", "reader").returncode == 0
    # gh looked and found no PR: the CLI route reports exactly that, from the other repo
    seen: list[Path] = []

    def no_pr(branch: str, root: Path, use_gh: bool, base_sha: str) -> None:
        seen.append(root)
        return None

    monkeypatch.setattr(rs, "_pr_for_branch", no_pr)
    out = rs._dispatch(rs.build_parser().parse_args(["pr-check", "reader"]), home)
    assert out["ok"] is False and "no PR for feature/reader" in out["problems"]
    assert [p.as_posix() for p in seen] == [other.as_posix()]
    # the check ran in the other repo: a branch that exists only there is found
    assert not any("local branch feature/reader not found" in p for p in out["problems"])
    run_root, trunk, trunk_ref = rs.slice_root(state, home, "reader")
    assert run_root.as_posix() == other.as_posix() and trunk == "dev" and trunk_ref == "origin/dev"
    # with a PR on record, the only problem left is the skipped fetch: base and head are judged there
    head = git(other, "rev-parse", "feature/reader")
    pr = {"state": "OPEN", "number": 4, "url": "u", "base": "dev", "head": "feature/reader", "head_oid": head,
          "cross_repo": False}
    monkeypatch.setattr(rs, "_pr_for_branch", lambda branch, root, use_gh, base_sha: pr)
    checked = rs.pr_check(state, run_root, "reader", trunk)
    assert checked["problems"] == ["git fetch origin failed or was skipped: origin's head is not fresh"]
    state.repos.clear()
    with pytest.raises(rs.RoadmapError, match="repos add oth"):
        rs.slice_root(state, home, "reader")


@needs_git
def test_status_payload_has_no_retired_gate_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    make_state(home)
    out = run_cli(home, "status")
    assert out.returncode == 0, out.stdout + out.stderr
    payload = json.loads(out.stdout)
    assert [g["id"] for g in payload["gates"]] == ["keys", "infra"]
    assert not any("legacy" in key for key in payload)


def test_render_ascii_map_names_the_other_repo() -> None:
    payload = status_payload()
    payload["slices"][1]["repo"] = "oth"
    text = rs.render_ascii_map(payload)
    assert "├─ ui [oth] queued          waits: api" in text
    assert "├─ api      building" in text


@needs_git
def test_dispatch_other_repo_slice_from_its_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_name="theirs")
    _plan_and_commit(home, state, "reader", repo="oth")
    rs.apply_set(state, "repo", "oth", ["setup-port-base=5500"])
    rs.save_state(state)
    # the other repo's local trunk is one unpushed commit ahead: the base is origin's trunk
    git(other, "commit", "-q", "--allow-empty", "-m", "local only")
    assert git(other, "rev-parse", "dev") != git(other, "rev-parse", "origin/dev")
    payload = rs.gather_status(home, None, None, use_gh=False)
    out = rs.next_dispatch(state, payload, home)
    entry = next(e for e in out["dispatch"] if e["id"] == "reader")
    assert entry["repo"] == "oth" and entry["home"] == other.as_posix()
    assert entry["worktree"].endswith("/theirs/reader") and not entry["worktree"].endswith("/home/reader")
    assert entry["base_ref"] == "origin/dev"
    assert entry["base_sha"] == git(other, "rev-parse", "origin/dev")
    assert entry["merge_in"] == [] and entry["port"] == "5503"  # reader is table index 3
    assert entry["existing"] == "none"
    # a branch cut in the other repository is found there, not in the owning one
    git(other, "branch", "feature/reader", "origin/dev")
    rs.apply_set(state, "slice", "reader", [f"base-sha={entry['base_sha']}"])
    again = next(e for e in rs.next_dispatch(state, payload, home)["dispatch"] if e["id"] == "reader")
    assert again["existing"] == "branch"


@needs_git
def test_dispatch_waits_when_repo_home_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    rs.apply_set(state, "slice", "ui", ["depends-on="])
    rs.save_state(state)
    _plan_and_commit(home, state, "reader", repo="oth")
    _plan_and_commit(home, state, "api")
    _plan_and_commit(home, state, "ui")
    rs.apply_set(state, "repo", "oth", [f"home={(tmp_path / 'nowhere').as_posix()}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    out = rs.next_dispatch(state, payload, home)
    assert out["waiting"]["reader"].startswith("repo oth home missing")
    # the owning repo's slices in the same call still go out
    assert sorted(e["id"] for e in out["dispatch"]) == ["api", "ui"]
    assert all(e["repo"] == "" and e["home"] == home.as_posix() for e in out["dispatch"])
    state.repos.clear()
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert rs.next_dispatch(state, payload, home)["waiting"]["reader"] == "repo oth not in Repos"


@needs_git
def test_integrate_never_stacks_on_a_cross_repo_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # ui depends on reader (other repo) under integrate: ui's base is the trunk, not feature/reader
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    rs.apply_set(state, "slice", "ui", ["depends-on=reader"])
    state.header["merge-policy"] = "integrate"
    state.header["integration-branch"] = "feature/integrate-demo"
    rs.save_state(state)
    _plan_and_commit(home, state, "reader", repo="oth")
    _plan_and_commit(home, state, "ui")
    base = git(other, "rev-parse", "origin/dev")
    git(other, "branch", "feature/reader", "origin/dev")
    rs.apply_set(state, "slice", "reader", ["branch=feature/reader", f"base-sha={base}"])
    rs.save_state(state)
    # reader's PR is open in the other repository: across repositories that is not enough
    open_pr = {"state": "OPEN", "number": 3, "base": "dev", "head": "feature/reader", "merged_at": None}
    monkeypatch.setattr(
        rs, "_pr_for_branch", lambda branch, root, use_gh, base_sha: open_pr if branch == "feature/reader" else None
    )
    payload = rs.gather_status(home, None, None, use_gh=False)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["reader"]["status"] == "pr-open" and by_id["ui"]["status"] == "queued"
    out = rs.next_dispatch(state, payload, home)
    assert "ui" in out["waiting"]  # reader not merged: a cross-repo edge waits for the merge
    assert not any(e["id"] == "ui" and e["base_ref"] == "feature/reader" for e in out["dispatch"])
    # even when ui is dispatchable, it is cut from its own trunk, never from the other repo's branch
    for item in payload["slices"]:
        if item["id"] == "ui":
            item["status"], item["deps_merged"] = "planned", True
    ui = next(e for e in rs.next_dispatch(state, payload, home)["dispatch"] if e["id"] == "ui")
    assert ui["base_ref"] == "origin/dev" and ui["merge_in"] == []


def test_file_matrix_prefixes_other_repo_paths() -> None:
    handoffs = {"api": {"files_owned": ["src/api/**"]}, "reader": {"files_owned": ["src/api/**"]}}
    matrix = rs.build_file_matrix(handoffs, {"api": "", "reader": "oth"})
    assert matrix == {"oth:src/api/**": ["reader"], "src/api/**": ["api"]}
    assert rs.choose_merge_policy(handoffs, {"api": "", "reader": "oth"}) == "per-slice"
    # a bare glob in this repo never reaches into another repository's paths
    loose = rs.build_file_matrix({"api": {"files_owned": ["*.md"]}, "reader": {"files_owned": ["README.md"]}},
                                 {"api": "", "reader": "oth"})
    assert loose == {"*.md": ["api"], "oth:README.md": ["reader"]}
    # two slices of one other repository that overlap share the prefixed key
    both = rs.build_file_matrix({"a": {"files_owned": ["src/**"]}, "b": {"files_owned": ["src/x.py"]}},
                                {"a": "oth", "b": "oth"})
    assert both == {"oth:src/**": ["a", "b"], "oth:src/x.py": ["a", "b"]}
    assert rs.choose_merge_policy({"a": {"files_owned": ["src/**"]}, "b": {"files_owned": ["src/x.py"]}},
                                  {"a": "oth", "b": "oth"}) == "per-slice"


CROSS_TRIAGE: dict[str, Any] = {"slices": [
    {"id": "a", "title": "A", "lane": "repo"}, {"id": "b", "title": "B", "lane": "other:oth", "depends_on": ["a"]},
    {"id": "c", "title": "C", "lane": "repo", "depends_on": ["b"]}, {"id": "d", "title": "D", "lane": "repo", "depends_on": ["c"]},
    {"id": "e", "title": "E", "lane": "repo"}], "gates": []}


def test_split_cross_repo_waves_moves_dependents(tmp_path: Path) -> None:
    # wave 1: a (repo) -> b (other) -> c (repo); under integrate c moves to wave 2 with its dependent d
    state = rs.init_state("demo", tmp_path, CROSS_TRIAGE)
    state.header["merge-policy"] = "integrate"
    moves = rs.split_cross_repo_waves(state, {s["id"]: rs.split_list(s["depends-on"]) for s in state.slices})
    assert moves == [{"ids": ["c", "d"], "to": 2, "through": "b"}]
    assert {s["id"]: s["wave"] for s in state.slices} == {"a": "1", "b": "1", "c": "2", "d": "2", "e": "1"}


def test_split_is_a_no_op_under_per_slice(tmp_path: Path) -> None:
    state = rs.init_state("demo", tmp_path, CROSS_TRIAGE)
    assert state.header["merge-policy"] == "per-slice"
    moves = rs.split_cross_repo_waves(state, {s["id"]: rs.split_list(s["depends-on"]) for s in state.slices})
    assert moves == [] and {s["wave"] for s in state.slices} == {"1"}


def test_approval_line_names_every_repo() -> None:
    line = rs.approval_line({"name": "web", "trunk": "dev", "count": 3},
                            [{"name": "svc", "trunk": "dev", "count": 2, "home": "~/worktrees/svc-dev", "home_exists": False},
                             {"name": "docs", "trunk": "main", "count": 4, "home": "/r", "home_exists": True}], True, True)
    assert line.startswith(
        "Type `/roadmap:run` to create 3 worktrees in web, 2 in svc (and its home `~/worktrees/svc-dev`)"
        " and 4 in docs, and launch."
    )
    assert ("`dev` of web, `dev` of svc and `main` of docs (its main branch: these merges land on `main` and may deploy"
            " a live site)") in line
    assert line.endswith("the integration PR, the wiki compile, and removing those worktrees when merged.")


def test_approval_line_notes_each_trunk_that_is_its_main_branch() -> None:
    """The note follows each repository's own main branch (master too), the owning one included,
    and says the merges land on that branch and may deploy a live site."""
    note = "(its main branch: these merges land on `master` and may deploy a live site)"
    line = rs.approval_line({"name": "web", "trunk": "master", "count": 1, "main_branch": "master"},
                            [{"name": "svc", "trunk": "master", "count": 1, "home": "/s", "home_exists": True,
                              "main_branch": "master"},
                             {"name": "docs", "trunk": "main", "count": 1, "home": "/d", "home_exists": True,
                              "main_branch": "trunk-main"},
                             {"name": "api", "trunk": "dev", "count": 1, "home": "/a", "home_exists": True,
                              "main_branch": "main"}], False, False)
    assert f"slice PRs into `master` of web {note}, `master` of svc {note}, `main` of docs and `dev` of api, " in line
    single = rs.approval_line({"name": "web", "trunk": "master", "count": 2, "main_branch": "master"}, [], False, False)
    assert single == (
        "Type `/roadmap:run` to create 2 worktrees and launch. That is the standing approval for the slice PRs into"
        f" `master` {note}, and removing these 2 worktrees when merged.")
    dev = rs.approval_line({"name": "web", "trunk": "dev", "count": 2, "main_branch": "master"}, [], False, False)
    assert note not in dev and "may deploy" not in dev


def test_approval_line_single_repo_unchanged() -> None:
    assert rs.approval_line({"name": "web", "trunk": "dev", "count": 2}, [], False, False) == \
        "Type `/roadmap:run` to create 2 worktrees and launch. That is the standing approval for the slice PRs into `dev`, and removing these 2 worktrees when merged."


@needs_git
def test_manifest_flips_advisory_gate_named_by_handoff_and_gates_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    state.gates.append(rs._blank_gate(id="sql", title="SQL", **{"done-when": "ran it"}))
    rs.save_state(state)
    _plan_and_commit(home, state, "reader", repo="oth", gates="sql")
    _plan_and_commit(home, state, "api")
    _plan_and_commit(home, state, "ui")
    out = run_cli(home, "manifest")
    assert out.returncode == 0, out.stdout + out.stderr
    payload = json.loads(out.stdout)
    assert payload["repos_named"] == ["oth"] and payload["needs_approval"] is True  # status manifest: first run
    assert payload["worktree_counts"] == {"": 2, "oth": 1} and payload["worktree_count"] == 3
    assert payload["wave_moves"] == []
    assert payload["approval_line"].startswith("Type `/roadmap:run` to create 2 worktrees in home and 1 in oth, and launch.")
    state = rs.load_state(home, None)
    assert state.header["status"] == "manifest"
    assert rs.gate_row(state, "sql")["kind"] == "slice" and rs.gate_row(state, "sql")["handoff-blocks"] == "reader"
    assert "gate sql kind -> slice (named by reader)" in state.sections["Log"]
    assert "other:oth: reader" in state.sections["Lanes"].splitlines()
    assert "| oth:src/reader/** | reader |" in state.sections["Shared-file matrix"]
    rs.apply_set(state, "header", "-", ["status=running"])
    rs.save_state(state)
    assert json.loads(run_cli(home, "manifest").stdout)["needs_approval"] is True  # running, nothing approved
    rs.apply_set(state, "header", "-", ["status=running", "approved-repos=oth"])
    rs.save_state(state)
    assert json.loads(run_cli(home, "manifest").stdout)["needs_approval"] is False


@needs_git
def test_manifest_refuses_overlap_inside_other_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    state.slices.append(dict(rs.slice_row(state, "reader"), id="writer", title="Writer"))
    rs.save_state(state)
    _plan_and_commit(home, state, "reader", repo="oth", files_owned=["src/shared/**"])
    _plan_and_commit(home, state, "writer", repo="oth", files_owned=["src/shared/x.py"])
    _plan_and_commit(home, state, "api", files_owned=["src/shared/**"])  # this repo's path: no overlap
    _plan_and_commit(home, state, "ui")
    before = state.path.read_bytes()
    out = run_cli(home, "manifest")
    assert out.returncode == 1
    assert json.loads(out.stdout)["error"] == "oth: reader and writer share src/shared/**; serialise them with depends-on"
    assert state.path.read_bytes() == before
    # serialised, the two may own the same path: the second is cut after the first merges
    rs.apply_set(state, "slice", "writer", ["depends-on=reader"])
    rs.save_state(state)
    out = run_cli(home, "manifest")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["policy"] == "per-slice"


@needs_git
def test_manifest_refuses_other_repo_slice_without_repos_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    _plan_and_commit(home, state, "reader", repo="oth")
    state.repos.clear()
    rs.save_state(state)
    before = state.path.read_bytes()
    out = run_cli(home, "manifest")
    assert out.returncode == 1 and "repos add oth" in json.loads(out.stdout)["error"]
    assert state.path.read_bytes() == before


# --------------------------------------------------------------------------
# other-repo slices: handoff repo line and kickoffs
# --------------------------------------------------------------------------


def test_handoff_repo_key_defaults_to_dot() -> None:
    assert rs.parse_handoff(HANDOFF)["repo"] == "."
    assert rs.parse_handoff(HANDOFF + "- repo: oth\n")["repo"] == "oth"


@needs_git
def test_plan_check_refuses_repo_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    _plan_and_commit(home, state, "reader")  # no repo line: "."
    assert "handoff repo . != oth" in rs.plan_check(state, home, "reader")["problems"]
    _plan_and_commit(home, state, "api", repo="oth")
    assert "handoff repo oth != ." in rs.plan_check(state, home, "api")["problems"]
    with pytest.raises(rs.RoadmapError, match="handoff repo"):
        rs.load_handoffs(state, home)


@needs_git
def test_lead_kickoff_for_other_repo_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # a distinct trunk and folder name, so nothing passes by reading the owning repo's values
    home, other, state = _two_repo_state(
        tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo",
    )
    _plan_and_commit(home, state, "reader", repo="oth")
    out = run_cli(home, "kickoff", "lead", "reader")
    assert out.returncode == 0, out.stdout + out.stderr
    text = json.loads(out.stdout)["text"]
    assert "$" not in text and "\n\n\n" not in text
    assert rs.worktree_path(other, "reader").as_posix().endswith("/othrepo/reader")
    assert f"worktree `{rs.worktree_path(other, 'reader').as_posix()}`" in text
    assert "The trunk is `trunk2`" in text and "origin/trunk2" in text and other.as_posix() in text
    assert "The trunk is `dev`" not in text
    assert f"Execute `{home.as_posix()}/docs/plans/2026-11-03-reader.md`" in text
    assert "Roadmap sessions" in text and "Never touch `" + other.as_posix() in text
    assert "Its permanent lines bind you here: (permanent) The trunk is" in text
    assert "`- Roadmap demo: orchestrated from " + home.as_posix() + ".`" in text
    own = json.loads(run_cli(home, "kickoff", "lead", "reader").stdout)["text"]
    assert own == text, "rendering is read-only and stable"


@needs_git
def test_lead_kickoff_for_owning_slice_has_no_repo_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    _plan_and_commit(home, state, "api")
    text = json.loads(run_cli(home, "kickoff", "lead", "api").stdout)["text"]
    assert "Its permanent lines bind you here" not in text and "\n\n\n" not in text
    assert f"Never touch `{home.as_posix()}`" in text


@needs_git
def test_planner_kickoff_for_other_repo_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    out = run_cli(home, "kickoff", "planner", "reader")
    assert out.returncode == 0, out.stdout + out.stderr
    text = json.loads(out.stdout)["text"]
    assert f'cd "{other.as_posix()}" && ' in text and "- repo: oth" in text
    assert "(trunk `dev`)" in text
    assert f"`roadmap_state.py` commands are the exception: run them from `{home.as_posix()}`" in text
    api = json.loads(run_cli(home, "kickoff", "planner", "api").stdout)["text"]
    assert "another repository" not in api and "- repo:" not in api


def test_other_repo_kickoff_kind_is_gone() -> None:
    assert "other-repo" not in rs.KICKOFF_KINDS
    assert not list(rs.REFERENCES.glob("other-repo*.md")), "the other-repo kickoff template is retired"


# --------------------------------------------------------------------------
# preflight repo rows, multi-gate tick, waiting on the user
# --------------------------------------------------------------------------


@needs_git
def test_preflight_repo_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    payload = rs.gather_status(home, None, None, use_gh=False)
    rows = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert "legacy" not in rows and rows["repo oth"]["detail"].startswith("trunk dev")
    assert "gh unavailable" in rows["repo oth"]["detail"], "gh is checked in that repository too"
    # the clean case passes: gh answers there, and the home is clean, on its trunk and synced
    monkeypatch.setattr(rs, "gh_ready", lambda root: True)
    payload = rs.gather_status(home, None, None, use_gh=True)
    rows = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert rows["repo oth"]["ok"] is True, rows["repo oth"]
    assert rows["repo oth"]["detail"].startswith("trunk dev"), rows["repo oth"]
    (other / "junk.txt").write_text("x", encoding="utf-8")
    rows = {c["name"]: c for c in rs.preflight(home, state, rs.gather_status(home, None, None, use_gh=False))["checks"]}
    assert rows["repo oth"]["ok"] is False and "dirty" in rows["repo oth"]["detail"]


@needs_git
def test_preflight_ignores_a_tag_named_like_the_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tag `dev` on an old commit (fetch auto-follows it back) must not stand in for branch dev:
    bare `dev` resolved to the tag, so preflight read `heads/dev` and counted the tag as behind."""
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    monkeypatch.setattr(rs, "gh_ready", lambda root: True)
    for repo in (home, other):
        git(repo, "tag", "dev", "main")
        (repo / "dev.txt").write_text("dev\n", encoding="utf-8")
        git(repo, "add", "dev.txt")
        git(repo, "commit", "-q", "-m", "dev work")
        git(repo, "push", "-q", "origin", "refs/heads/dev:refs/heads/dev")
        assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "heads/dev"
        assert rs.gs.current_branch(repo) == "dev"
        assert rs.gs._origin_pair("dev", repo) == (0, 0)
    payload = rs.gather_status(home, None, None, use_gh=True)
    rows = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert rows["on_trunk"]["ok"] is True and rows["on_trunk"]["detail"] == "on dev", rows["on_trunk"]
    assert rows["trunk_synced"]["ok"] is True, rows["trunk_synced"]
    assert rows["repo oth"]["ok"] is True and "clean, on dev, synced" in rows["repo oth"]["detail"], rows["repo oth"]


@needs_git
def test_preflight_repo_row_names_each_fix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    monkeypatch.setattr(rs, "gh_ready", lambda root: True)

    def repo_row_check() -> dict[str, Any]:
        payload = rs.gather_status(home, None, None, use_gh=True)
        return {c["name"]: c for c in rs.preflight(home, rs.load_state(home, None), payload)["checks"]}["repo oth"]

    row = repo_row_check()
    assert row["ok"] is True and row["detail"].startswith("trunk dev"), row
    rs.apply_set(state, "repo", "oth", [f"home={(tmp_path / 'nowhere').as_posix()}"])
    rs.save_state(state)
    git(other, "checkout", "-q", "main")  # the trunk is free, so the run can create the home
    row = repo_row_check()
    assert row["ok"] is True and "home missing: run creates it" in row["detail"], row
    git(other, "checkout", "-q", "dev")
    rs.apply_set(state, "repo", "oth", [f"home={other.as_posix()}"])
    rs.save_state(state)
    peer = tmp_path / "peer"
    subprocess.run(["git", "clone", "-q", "-b", "dev", str(tmp_path / "oth" / "origin.git"), str(peer)], check=True)
    git(peer, "config", "user.email", "t@example.com")
    git(peer, "config", "user.name", "t")
    (peer / "x.txt").write_text("x\n", encoding="utf-8")
    git(peer, "add", "x.txt")
    git(peer, "commit", "-q", "-m", "elsewhere")
    git(peer, "push", "-q", "origin", "dev")
    git(other, "fetch", "-q", "origin")
    row = repo_row_check()
    assert row["ok"] is False and f"git pull --ff-only in {other.as_posix()}" in row["detail"], row
    git(other, "pull", "-q", "--ff-only")
    make_state(other, "live")
    live = rs.load_state(other, "live")
    rs.apply_set(live, "header", "-", ["status=planning"])
    rs.save_state(live)
    git(other, "add", "docs")
    git(other, "commit", "-q", "-m", "a live roadmap there")
    git(other, "push", "-q", "origin", "dev")
    row = repo_row_check()
    assert row["ok"] is False and "roadmap live is live in oth: finish it or park these slices" in row["detail"], row


@needs_git
def test_preflight_rows_name_no_retired_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    payload = rs.gather_status(home, None, None, use_gh=False)
    rows = {c["name"]: c for c in rs.preflight(home, state, payload)["checks"]}
    assert "legacy" not in rows and set(rs.USER_FIX_NOTES) <= set(rows) | {"policy"}


@needs_git
def test_tick_several_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    state.gates.append(rs._blank_gate(id="sql", title="SQL", kind="slice", blocks="ui", **{"done-when": "ran it"}))
    rs.save_state(state)
    out = json.loads(run_cli(home, "tick", "keys", "sql").stdout)
    assert out["ticked"] == ["keys", "sql"]
    after = rs.load_state(home, None)
    assert {g["id"]: g["ticked"] for g in after.gates} == {"keys": "yes", "infra": "no", "sql": "yes"}
    log = after.sections["Log"]
    assert "gate keys ticked" in log and "gate sql ticked" in log
    before = after.path.read_bytes()
    bad = run_cli(home, "tick", "infra", "nope")
    assert bad.returncode == 1 and "nope" in json.loads(bad.stdout)["error"]
    assert after.path.read_bytes() == before, "an unknown id ticks nothing"


def test_waiting_on_user_skips_env_gates_and_merged_holds(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.gates.append(rs._blank_gate(id="sql", title="SQL", kind="slice", blocks="ui", **{"done-when": "ran 0012 on dev"}))
    state.gates.append(rs._blank_gate(id="key2", title="Key", kind="slice", blocks="ui", **{"done-when": "API_KEY_2 in .env"}))
    items = rs.waiting_on_user(state, {"api": "merged", "ui": "planned", "docs": "parked"})
    assert items == [{"id": "sql", "done_when": "ran 0012 on dev", "holds": "ui", "reply": "done sql", "look_at": ""}]
    assert rs.waiting_on_user(state, {"api": "merged", "ui": "merged", "docs": "parked"}) == []


# --------------------------------------------------------------------------
# two-repository round trip
# --------------------------------------------------------------------------


@needs_git
def test_two_repo_round_trip(tmp_path, monkeypatch) -> None:
    """setup → manifest → dispatch reader in oth → simulate its lead (commit + push feature/reader, merge into oth's dev) → status sees it merged → api dispatches (api depends on reader here)."""
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")  # the slice worktree is really created
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    rs.apply_set(state, "slice", "api", ["depends-on=reader"]); rs.save_state(state)
    _plan_and_commit(home, state, "reader", repo="oth"); _plan_and_commit(home, state, "api"); _plan_and_commit(home, state, "ui")
    assert run_cli(home, "manifest").returncode == 0
    state = rs.load_state(home, None); rs.apply_set(state, "header", "-", ["status=running", "approved-repos=oth"]); rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    first = rs.next_dispatch(state, payload, home)["dispatch"]
    assert "api" not in [e["id"] for e in first], "a cross-repo dependency counts only a merge"
    entry = next(e for e in first if e["id"] == "reader")
    git(other, "worktree", "add", "-q", entry["worktree"], "-b", entry["branch"], entry["base_sha"])
    rs.apply_set(state, "slice", "reader", [f"worktree={entry['worktree']}", f"branch={entry['branch']}", f"base-sha={entry['base_sha']}", "lead-id=lead-reader"]); rs.save_state(state)
    wt = Path(entry["worktree"]); (wt / "r.txt").write_text("r", encoding="utf-8"); git(wt, "add", "."); git(wt, "commit", "-q", "-m", "reader"); git(wt, "push", "-q", "-u", "origin", "feature/reader")
    pushed = rs.gather_status(home, None, None, use_gh=False)
    assert "api" not in [e["id"] for e in rs.next_dispatch(rs.load_state(home, None), pushed, home)["dispatch"]], "pushed is not merged"
    git(other, "merge", "-q", "--no-ff", "feature/reader", "-m", "merge"); git(other, "push", "-q", "origin", "dev:dev")
    payload = rs.gather_status(home, None, None, use_gh=False)
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["reader"]["status"] == "merged" and by_id["api"]["status"] == "planned"
    assert "api" in [e["id"] for e in rs.next_dispatch(rs.load_state(home, None), payload, home)["dispatch"]]


@needs_git
def test_worktrees_remove_other_repo_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An other-repo slice's worktree is judged against that repository's trunk and removed there."""
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo")
    wt = rs.worktree_path(other, "reader")
    base = git(other, "rev-parse", "origin/trunk2")
    git(other, "worktree", "add", "-q", wt.as_posix(), "-b", "feature/reader", base)
    (wt / "r.txt").write_text("r", encoding="utf-8")
    git(wt, "add", "."); git(wt, "commit", "-q", "-m", "reader"); git(wt, "push", "-q", "-u", "origin", "feature/reader")
    rs.apply_set(state, "slice", "reader", [f"worktree={wt.as_posix()}", "branch=feature/reader", f"base-sha={base}"])
    rs.save_state(state)
    out = rs.remove_worktrees(rs.load_state(home, None), home, "dev")
    assert out["skipped"] == [{"path": wt.as_posix(), "reason": "not merged"}] and wt.is_dir()
    git(other, "merge", "-q", "--no-ff", "feature/reader", "-m", "merge"); git(other, "push", "-q", "origin", "trunk2:trunk2")
    state = rs.load_state(home, None)
    out = rs.remove_worktrees(state, home, "dev")
    assert out == {"removed": [wt.as_posix()], "skipped": []} and not wt.exists()
    assert f"removed worktree {wt.as_posix()}" in rs.load_state(home, None).sections["Log"]


def _missing_home_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, free_trunk: bool) -> tuple[Path, dict[str, Any]]:
    """The `repo oth` preflight row with a home that does not exist; the clone at the Repos
    path has `dev` checked out unless `free_trunk` switches it to main."""
    home, other, state = _two_repo_state(tmp_path, monkeypatch)
    monkeypatch.setattr(rs, "gh_ready", lambda root: True)
    rs.apply_set(state, "repo", "oth", [f"home={(tmp_path / 'oth-dev').as_posix()}"])
    rs.save_state(state)
    if free_trunk:
        git(other, "checkout", "-q", "main")
    payload = rs.gather_status(home, None, None, use_gh=True)
    rows = {c["name"]: c for c in rs.preflight(home, rs.load_state(home, None), payload)["checks"]}
    return other, rows["repo oth"]


@needs_git
def test_preflight_missing_home_refused_while_trunk_checked_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other, row = _missing_home_row(tmp_path, monkeypatch, free_trunk=False)
    assert row["ok"] is False, row
    assert f"home missing and {other.as_posix()} has dev checked out: check out another branch there (git checkout main)" in row["detail"], row
    assert f"then run creates {(tmp_path / 'oth-dev').as_posix()}" in row["detail"], row
    assert "home missing: run creates it" not in row["detail"], row


@needs_git
def test_preflight_missing_home_ok_when_trunk_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other, row = _missing_home_row(tmp_path, monkeypatch, free_trunk=True)
    assert row["ok"] is True and "home missing: run creates it" in row["detail"], row
    assert "checked out" not in row["detail"], row


# --------------------------------------------------------------------------
# other-repo homes, worktrees and collisions
# --------------------------------------------------------------------------


@needs_git
def test_planner_kickoff_falls_back_to_path_when_home_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo")
    # home present and distinct from the path: a worktree holding the trunk
    git(other, "checkout", "-q", "main")
    other_home = tmp_path / "othrepo-trunk2"
    git(other, "worktree", "add", "-q", other_home.as_posix(), "trunk2")
    rs.apply_set(state, "repo", "oth", [f"home={other_home.as_posix()}"]); rs.save_state(state)
    text = json.loads(run_cli(home, "kickoff", "planner", "reader").stdout)["text"]
    assert f'cd "{other_home.as_posix()}" && ' in text and "show origin/" not in text, text
    # home missing: the planner works from the path and reads the trunk through git show
    missing = tmp_path / "nowhere"
    rs.apply_set(state, "repo", "oth", [f"home={missing.as_posix()}"]); rs.save_state(state)
    text = json.loads(run_cli(home, "kickoff", "planner", "reader").stdout)["text"]
    assert f'cd "{other.as_posix()}" && ' in text and missing.as_posix() not in text, text
    assert f'git -C "{other.as_posix()}" show origin/trunk2:<file>' in text, text


@needs_git
def test_lead_repo_block_names_the_slice_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo")
    _plan_and_commit(home, state, "reader", repo="oth")
    text = json.loads(run_cli(home, "kickoff", "lead", "reader").stdout)["text"]
    worktree = rs.worktree_path(other, "reader").as_posix()
    assert f"add it to `{worktree}/CLAUDE.md` on your branch" in text, text
    assert f"add it to `{other.as_posix()}/CLAUDE.md`" not in text, text


@needs_git
def test_worktrees_remove_skips_a_missing_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo")
    gone = tmp_path / "gone"
    stray = tmp_path / "worktrees" / "othrepo-reader"
    stray.mkdir(parents=True)  # a directory where the slice worktree was recorded
    rs.apply_set(state, "repo", "oth", [f"home={(gone / 'home').as_posix()}", f"path={(gone / 'path').as_posix()}"])
    rs.apply_set(state, "slice", "reader", [f"worktree={stray.as_posix()}", "branch=feature/reader", "base-sha=abc1234"])
    rs.apply_set(state, "slice", "api", [f"worktree={(tmp_path / 'worktrees' / 'home-api').as_posix()}"])
    rs.save_state(state)
    out = run_cli(home, "worktrees", "remove")
    assert out.returncode == 0, out.stdout + out.stderr
    skipped = {s["path"]: s["reason"] for s in json.loads(out.stdout)["skipped"]}
    assert skipped[stray.as_posix()] == "repo missing", skipped
    assert skipped[(tmp_path / "worktrees" / "home-api").as_posix()] == "absent", skipped


@needs_git
def test_live_roadmaps_read_from_origin_trunk_without_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")  # its home stays missing
    other = make_repo(tmp_path / "oth", trunk="trunk2", name="othrepo")
    # a live roadmap that reaches origin/trunk2 from another clone, never this checkout
    peer = tmp_path / "peer"
    subprocess.run(["git", "clone", "-q", "-b", "trunk2", str(tmp_path / "oth" / "origin.git"), str(peer)], check=True)
    git(peer, "config", "user.email", "t@example.com")
    git(peer, "config", "user.name", "t")
    live = make_state(peer, "live")
    rs.apply_set(live, "header", "-", ["status=running"])
    rs.save_state(live)
    git(peer, "add", "."); git(peer, "commit", "-q", "-m", "live roadmap"); git(peer, "push", "-q", "origin", "trunk2")
    git(other, "fetch", "-q", "origin")
    assert not (other / rs.STATE_DIR).exists()
    facts = rs.probe_repo(other)
    assert facts["home_exists"] is False and facts["live_roadmaps"] == ["live"], facts


@needs_git
def test_collisions_check_the_other_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo")
    git(other, "branch", "feature/reader")  # taken there, free in the owning repository
    assert rs.resolve_collisions(state, home, remote=False) == {"reader": "reader-r2"}
    assert rs.slice_row(state, "reader-r2")["lane"] == "other:oth"


@needs_git
def test_slice_root_refuses_an_empty_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=(), other_trunk="trunk2", other_name="othrepo")
    rs.apply_set(state, "repo", "oth", ["home="])
    with pytest.raises(rs.RoadmapError, match="oth"):
        rs.slice_root(state, home, "reader")


# --------------------------------------------------------------------------
# intake, merged, tuning, released
# --------------------------------------------------------------------------


def test_status_outside_the_list_is_refused(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.header["status"] = "running"
    rs.save_state(state)
    text = state.path.read_text(encoding="utf-8")
    state.path.write_text(text.replace("status: running", "status: bogus"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="status 'bogus' not in"):
        rs.load_state(tmp_path, "demo")
    # `done` is what older versions called merged: refused with the older-version fix
    state.path.write_text(text.replace("status: running", "status: done"), encoding="utf-8")
    with pytest.raises(rs.RoadmapError, match="written by an older roadmap version"):
        rs.load_state(tmp_path, "demo")
    state.path.write_text(text, encoding="utf-8")
    assert rs.load_state(tmp_path, "demo").header["status"] == "running"


def test_init_intake_status_and_description(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0]["description"] = "Read-only JSON over the orders table."
    state = rs.init_state("demo", tmp_path, triage, status="intake")
    assert state.header["status"] == "intake"
    assert state.slices[0]["description"] == "Read-only JSON over the orders table."
    assert state.slices[1]["description"] == ""


def test_init_cli_accepts_status_intake(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    out = run_cli(home, "init", "demo", "--home", str(home), "--from", str(triage), "--status", "intake")
    assert out.returncode == 0, out.stdout
    assert rs.load_state(home, "demo").header["status"] == "intake"
    bad = run_cli(home, "init", "demo2", "--home", str(home), "--from", str(triage), "--status", "running")
    assert bad.returncode != 0


def test_description_with_pipe_survives_save_and_load(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0]["description"] = "Reads A | writes B"
    state = rs.init_state("demo", tmp_path, triage)
    state.path = tmp_path / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    loaded = rs.load_state(tmp_path, "demo")
    assert [row["id"] for row in loaded.slices] == ["api", "ui", "docs"]
    assert loaded.slices[0]["description"] == "Reads A | writes B"
    rs.apply_set(loaded, "slice", "ui", ["description=left | right"])
    rs.save_state(loaded)
    again = rs.load_state(tmp_path, "demo")
    assert len(again.slices) == 3 and rs.slice_row(again, "ui")["description"] == "left | right"


def test_tunes_must_name_a_known_slice(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    text = _set_cell(state.path.read_text(encoding="utf-8"), "ui", "tunes", "nope")
    with pytest.raises(rs.RoadmapError, match="nope"):
        rs.parse_state(text, "bad.md")


@pytest.mark.parametrize("status,expected", [
    ("intake", "/roadmap:setup"), ("merged", "/roadmap:done"), ("tuning", "/roadmap:run"), ("released", "none"),
])
def test_next_command_new_statuses(tmp_path: Path, status: str, expected: str) -> None:
    state = make_state(tmp_path)
    state.header["status"] = status
    assert rs.next_command(state, {}) == expected


def test_next_command_at_intake_waits_for_every_slice_to_settle(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.header["status"] = "intake"
    assert rs.next_command(state, {"api": "discussing", "ui": "settled", "docs": "parked"}) == "/roadmap:intake"
    assert rs.next_command(state, {"api": "settled", "ui": "settled", "docs": "parked"}) == "/roadmap:setup"
    # a parked slice is no work slice: its status never holds setup back
    assert rs.next_command(state, {"api": "settled", "ui": "settled", "docs": "discussing"}) == "/roadmap:setup"


@needs_git
def test_status_and_locate_at_intake_name_intake_while_a_slice_discusses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path, "--status", "intake")
    source = tmp_path / "more.json"
    source.write_text(json.dumps({"slices": [NEW_SLICE]}), encoding="utf-8")
    assert run_cli(home, "slices", "add", "--from", str(source)).returncode == 0
    assert json.loads(run_cli(home, "status", "--no-gh").stdout)["next_command"] == "/roadmap:intake"
    assert json.loads(run_cli(home, "locate").stdout)["next_command"] == "/roadmap:intake"
    answers = tmp_path / "answers.txt"
    answers.write_text("1. one file per table\n", encoding="utf-8")
    assert run_cli(home, "context", "answer", "export", "--from", str(answers)).returncode == 0
    assert json.loads(run_cli(home, "status", "--no-gh").stdout)["next_command"] == "/roadmap:setup"
    assert json.loads(run_cli(home, "locate").stdout)["next_command"] == "/roadmap:setup"


def test_check_enum_refuses_bad_header_values() -> None:
    with pytest.raises(rs.RoadmapError):
        rs.check_enum("header", "home-created", "maybe")
    with pytest.raises(rs.RoadmapError):
        rs.check_enum("header", "tune-round", "x")
    with pytest.raises(rs.RoadmapError):
        rs.check_enum("header", "tune-round", "-1")
    with pytest.raises(rs.RoadmapError):
        rs.check_enum("header", "status", "done")
    assert rs.check_enum("header", "tune-round", "2") == "2"
    assert rs.check_enum("header", "home-created", "yes") == "yes"


def test_status_constants() -> None:
    assert rs.STATUSES == ("intake", "setup", "planning", "manifest", "running", "merged", "tuning", "released")
    assert rs.LIVE_STATUSES == rs.STATUSES[:-1]
    at = rs.SLICE_COLUMNS.index("codex")
    assert rs.SLICE_COLUMNS[at + 1:at + 4] == ("description", "model", "tunes")


# --------------------------------------------------------------------------
# marker and registry
# --------------------------------------------------------------------------


def _init_cli(home: Path, tmp_path: Path, *extra: str) -> None:
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    out = run_cli(home, "init", "demo", "--home", str(home), "--from", str(triage), *extra)
    assert out.returncode == 0, out.stdout


def _marker(home: Path) -> str | None:
    proc = subprocess.run(["git", "config", "--get", "roadmap.open"], cwd=home, capture_output=True, encoding="utf-8")
    return proc.stdout.strip() if proc.returncode == 0 else None


@needs_git
def test_marker_clear_and_write_survive_a_key_with_several_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    git(home, "config", "--add", "roadmap.open", "x")
    git(home, "config", "--add", "roadmap.open", "x")

    def values() -> list[str]:
        proc = subprocess.run(["git", "config", "--get-all", "roadmap.open"], cwd=home,
                              capture_output=True, encoding="utf-8")
        return proc.stdout.split("\n")[:-1] if proc.returncode == 0 else []

    assert values() == ["x", "x"]
    assert run_cli(home, "marker", "clear").returncode == 0
    assert values() == [], "marker clear leaves no value behind"
    git(home, "config", "--add", "roadmap.open", "x")
    git(home, "config", "--add", "roadmap.open", "x")
    _init_cli(home, tmp_path)  # init writes the marker over both values
    assert values() == [f"demo setup {Path(home).resolve().as_posix()}"]
    assert run_cli(home, "marker", "write").returncode == 0
    assert len(values()) == 1


@needs_git
def test_marker_clear_drops_the_registry_entry_of_every_marker_value(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    posix = Path(home).resolve().as_posix()
    repo = rs._main_repo_name(home)
    rs.registry_update(repo, "real", "running", posix, 0)
    rs.registry_update(repo, "stray", "merged", posix, 0)
    rs.registry_update("elsewhere", "other", "merged", tmp_path.as_posix(), 0)
    git(home, "config", "--add", "roadmap.open", f"real running {posix}")
    git(home, "config", "--add", "roadmap.open", f"stray merged {posix}")
    assert run_cli(home, "marker", "clear").returncode == 0
    assert [(e["repo"], e["slug"]) for e in rs.registry_list()] == [("elsewhere", "other")], "both entries gone"
    gone = subprocess.run(["git", "config", "--get-all", "roadmap.open"], cwd=home, capture_output=True)
    assert gone.returncode == 1


@needs_git
def test_marker_written_on_init_and_status_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = tmp_path / "reg.json"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(registry))
    home = make_repo(tmp_path / "with space")
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    assert _marker(home) == f"demo setup {posix}"
    entries = json.loads(registry.read_text(encoding="utf-8"))
    assert [(e["repo"], e["slug"], e["status"], e["home"], e["tune_round"]) for e in entries] == [
        ("home", "demo", "setup", posix, 0)
    ]
    assert entries[0]["updated"]
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    assert _marker(home) == f"demo running {posix}"
    shown = json.loads(run_cli(home, "marker", "show").stdout)
    assert shown == {"marker": {"slug": "demo", "status": "running", "home": posix}}
    assert run_cli(home, "set", "header", "status=released").returncode == 0
    assert _marker(home) == f"demo released {posix}"
    assert [(e["slug"], e["status"]) for e in rs.registry_list()] == [("demo", "released")]
    # a cell change that leaves the status alone does not touch the registry
    before = registry.stat().st_mtime_ns
    assert run_cli(home, "set", "header", "codex=off").returncode == 0
    assert registry.stat().st_mtime_ns == before
    cleared = run_cli(home, "marker", "clear")
    assert cleared.returncode == 0, cleared.stdout
    assert json.loads(cleared.stdout) == {"marker": None}
    assert _marker(home) is None
    assert rs.registry_list() == []
    assert json.loads(run_cli(home, "marker", "show").stdout) == {"marker": None}


@needs_git
def test_marker_visible_from_another_worktree(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    other = tmp_path / "wt"
    git(home, "worktree", "add", "-q", "-b", "side", str(other))
    assert rs.marker_read(other) == {"slug": "demo", "status": "setup", "home": Path(home).resolve().as_posix()}


@needs_git
def test_marker_clear_without_marker_is_quiet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = tmp_path / "none" / "reg.json"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(registry))
    home = make_repo(tmp_path)
    rs.marker_clear(home)  # no marker, no registry file
    rs.marker_clear(tmp_path / "not-a-repo")
    assert not registry.exists()
    out = run_cli(home, "marker", "clear")
    assert out.returncode == 0 and json.loads(out.stdout) == {"marker": None}
    registry.parent.mkdir()
    registry.write_text("not json", encoding="utf-8")
    rs.marker_clear(home)  # corrupt registry: still quiet
    git(home, "config", "roadmap.open", "demo running " + home.as_posix())
    rs.marker_clear(home)
    assert _marker(home) is None


def test_registry_list_filters_missing_homes_without_rewriting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = tmp_path / "reg.json"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(registry))
    entries = [
        {"repo": "gone", "slug": "old", "status": "running", "home": (tmp_path / "missing").as_posix(),
         "tune_round": 0, "updated": "2026-11-01T10:00:00"},
        {"repo": "here", "slug": "live", "status": "merged", "home": tmp_path.as_posix(),
         "tune_round": 1, "updated": "2026-11-01T10:00:00"},
    ]
    registry.write_text(json.dumps(entries), encoding="utf-8")
    os.utime(registry, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
    before = registry.stat().st_mtime_ns
    assert [e["slug"] for e in rs.registry_list()] == ["live"]
    assert registry.stat().st_mtime_ns == before
    assert len(json.loads(registry.read_text(encoding="utf-8"))) == 2
    # a write prunes the stale entry
    rs.registry_update("here", "next", "setup", tmp_path.as_posix())
    assert sorted(e["slug"] for e in json.loads(registry.read_text(encoding="utf-8"))) == ["live", "next"]


def test_registry_concurrent_updates_keep_every_entry(tmp_path: Path) -> None:
    registry = tmp_path / "reg.json"
    env = dict(os.environ, ROADMAP_REGISTRY=str(registry))
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import roadmap_state as rs\n"
        "for n in range(10):\n"
        "    rs.registry_update('repo' + sys.argv[2], f's{n}', 'running', sys.argv[3], 0)\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(SCRIPT.parent), str(worker), tmp_path.as_posix()], env=env)
        for worker in range(4)
    ]
    assert [proc.wait(timeout=120) for proc in procs] == [0, 0, 0, 0]
    entries = json.loads(registry.read_text(encoding="utf-8"))
    assert len(entries) == 40
    assert {(e["repo"], e["slug"]) for e in entries} == {(f"repo{w}", f"s{n}") for w in range(4) for n in range(10)}
    assert not list(tmp_path.glob("reg.json.tmp-*"))


def test_registry_corrupt_file_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = tmp_path / "reg.json"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(registry))
    registry.write_text("not json", encoding="utf-8")
    assert rs.registry_list() == []
    rs.registry_update("home", "demo", "running", tmp_path.as_posix(), 2)
    entries = json.loads(registry.read_text(encoding="utf-8"))
    assert len(entries) == 1 and entries[0]["slug"] == "demo" and entries[0]["tune_round"] == 2
    rs.registry_remove("home", "demo")
    assert json.loads(registry.read_text(encoding="utf-8")) == []


def test_registry_lock_is_exclusive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second open of the lock file waits for the first (msvcrt on Windows, fcntl elsewhere)."""
    registry = tmp_path / "reg.json"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(registry))
    monkeypatch.setattr(rs, "REGISTRY_LOCK_WAIT_S", 0.3)
    home = tmp_path / "h"
    home.mkdir()
    fd = os.open(str(registry.with_name(registry.name + ".lock")), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        rs._lock_file(fd)
        with pytest.raises(rs.RoadmapError, match="registry lock busy"):
            rs.registry_update("home", "demo", "running", home.as_posix())
        assert not registry.exists()
        rs._unlock_file(fd)
        rs.registry_update("home", "demo", "running", home.as_posix())
    finally:
        os.close(fd)
    assert [e["slug"] for e in rs.registry_list()] == ["demo"]


def test_registry_path_defaults_to_the_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROADMAP_REGISTRY", raising=False)
    assert rs.registry_path() == Path(os.environ["ROADMAP_DATA_DIR"]) / "roadmaps.json"
    monkeypatch.setenv("ROADMAP_DATA_DIR", str(tmp_path / "data"))
    assert rs.registry_path() == tmp_path / "data" / "roadmaps.json"
    monkeypatch.delenv("ROADMAP_DATA_DIR")
    with pytest.raises(rs.RoadmapError, match="data folder is unknown"):
        rs.registry_path()


# --------------------------------------------------------------------------
# locate
# --------------------------------------------------------------------------

LOCATE_KEYS = {
    "slug", "status", "home", "home_ok", "state_file", "board_url", "next_command", "close_incomplete",
    "release_pending", "release_pending_commits", "registry_elsewhere", "home_created", "main_checkout",
}


@needs_git
def test_locate_from_another_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    rs.registry_update("elsewhere", "other", "merged", tmp_path.as_posix(), 1)
    other_wt = tmp_path / "wt"
    git(home, "worktree", "add", "-q", "-b", "side", str(other_wt))
    assert not (other_wt / rs.STATE_DIR).exists()
    out = run_cli(other_wt, "locate")
    assert out.returncode == 0, out.stdout
    found = json.loads(out.stdout)
    assert set(found) == LOCATE_KEYS
    assert found["slug"] == "demo" and found["status"] == "setup" and found["home"] == posix
    assert found["home_ok"] is True and found["close_incomplete"] is False
    assert found["state_file"] == f"{posix}/{rs.STATE_DIR}/demo.md"
    assert found["next_command"] == "/roadmap:run" and found["board_url"] is None
    assert [(e["repo"], e["slug"]) for e in found["registry_elsewhere"]] == [("elsewhere", "other")]


@needs_git
def test_locate_released_marker_reads_close_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=released").returncode == 0
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["status"] == "released" and found["close_incomplete"] is True
    assert found["next_command"] == "/roadmap:done"
    assert run_cli(home, "marker", "clear").returncode == 0
    after = json.loads(run_cli(home, "locate").stdout)
    assert after["status"] == "released" and after["close_incomplete"] is False
    assert after["slug"] == "demo" and after["next_command"] == "none"


@needs_git
def test_locate_never_requires_home(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    missing = (tmp_path / "gone home").as_posix()
    git(home, "config", "roadmap.open", f"demo running {missing}")
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["home"] == missing and found["home_ok"] is False
    assert found["slug"] == "demo" and found["status"] == "running" and found["state_file"] is None


# ---------------------------------------------------------------- state files an older version wrote


def old_state_text(home: Path, status: str, oldest: bool = False) -> str:
    """A state file as an older version wrote it: without the Gates `ready-when` column, or
    (`oldest`) also without the header keys, sections and columns added since, at `status`."""
    state = rs.init_state("legacy", home, TRIAGE)
    text = _drop_column(rs.render_state(state), "ready-when")
    if oldest:
        for column in ("codex", "description", "model", "tunes", "kind"):
            text = _drop_column(text, column)
        keep = [line for line in text.split("\n") if line.split(":")[0] not in rs.OLD_FORMAT_HEADER_KEYS]
        text = "\n".join(keep)
        for name in rs.OLD_FORMAT_SECTIONS:
            text = text.replace(f"## {name}\n\n", "")
    return text.replace("status: setup\n", f"status: {status}\n")


def write_old_state(home: Path, status: str, oldest: bool = False) -> Path:
    path = home / rs.STATE_DIR / "legacy.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(old_state_text(home, status, oldest), encoding="utf-8")
    return path


OLD_FORMAT_ERROR = (
    "docs/roadmap/legacy.md was written by an older roadmap version, which this version cannot read."
    " Fix: finish or close that roadmap with the version that wrote it, or move the file out of"
    " docs/roadmap to start a new roadmap."
)


def _old_format_refused(out: subprocess.CompletedProcess) -> bool:
    """The older-version refusal, followed by the file's own parse error: nothing is hidden."""
    error = json.loads(out.stdout).get("error", "")
    return out.returncode == 1 and error.startswith(OLD_FORMAT_ERROR + " The parse error: ") and "legacy.md" in error[len(OLD_FORMAT_ERROR):]


def test_old_format_is_told_from_a_broken_file(tmp_path: Path) -> None:
    for oldest in (False, True):
        text = old_state_text(tmp_path, "released", oldest)
        with pytest.raises(rs.RoadmapError):
            rs.parse_state(text, "legacy.md")
        assert rs.old_format(text), oldest
    assert "## Repos" not in old_state_text(tmp_path, "done", True) and "home-created:" not in old_state_text(tmp_path, "done", True)
    current = rs.render_state(rs.init_state("demo", tmp_path, TRIAGE))
    assert not rs.old_format(current)
    assert rs.old_format(current.replace("status: setup\n", "status: done\n")), "the old name of merged"
    assert not rs.old_format(current.replace("## Gates\n", "## Gatez\n")), "a renamed section is damage"
    assert not rs.old_format(_drop_column(current, "lane")), "a column every version wrote is damage"
    assert not rs.old_format(current.replace("| 1 | M |", "| 1 | M | x |")), "a broken row is damage"
    assert not rs.old_format("# Notes\n\nstatus: released\n"), "not a roadmap file"
    other_gate = current.replace("| keys | Second API key | manual |", "| keys | Second API key | other:infra |")
    assert rs.old_format(other_gate), "a gate on an other-repo lane, from before other-repo slices"
    # a current file that lost a line older versions also lacked is damage, not an older version:
    # every older format lacks the Gates `ready-when` column, the last of those additions
    for name, damaged in _damaged_current(current):
        with pytest.raises(rs.RoadmapError):
            rs.parse_state(damaged, "demo.md")
        assert not rs.old_format(damaged), name


def _damaged_current(text: str) -> list[tuple[str, str]]:
    """A current file that lost one line by a hand edit or a merge conflict: its `codex:` header
    line, its `## Flaky` heading, its Slices `model` column."""
    damaged = [
        ("codex key", "\n".join(line for line in text.split("\n") if not line.startswith("codex:"))),
        ("Flaky heading", text.replace("## Flaky\n", "")),
        ("Slices model column", _drop_column(text, "model")),
    ]
    assert all(other != text for _, other in damaged)
    return damaged


@needs_git
def test_damaged_current_file_keeps_its_own_parse_error(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    state = make_state(home)
    assert state.path is not None
    for name, damaged in _damaged_current(rs.render_state(state)):
        state.path.write_text(damaged, encoding="utf-8")
        with pytest.raises(rs.RoadmapError) as caught:
            rs.load_state(home, None)
        assert "older roadmap version" not in str(caught.value) and "demo.md" in str(caught.value), (name, str(caught.value))


@needs_git
def test_old_other_repo_gate_lane_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # older versions put gates on an `other:<repo>` lane; such a file read as closed must stay closed
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    state = rs.init_state("legacy", home, TRIAGE)
    text = rs.render_state(state).replace("| keys | Second API key | manual |", "| keys | Second API key | other:infra |")
    path = home / rs.STATE_DIR / "legacy.md"
    path.parent.mkdir(parents=True)
    path.write_text(text.replace("status: setup\n", "status: released\n"), encoding="utf-8")
    assert rs.state_files(home / rs.STATE_DIR) == []
    assert json.loads(run_cli(home, "locate").stdout) == {"error": "no open roadmap in this repository"}
    path.write_text(text.replace("status: setup\n", "status: running\n"), encoding="utf-8")
    assert _old_format_refused(run_cli(home, "locate"))


@needs_git
def test_old_closed_file_is_skipped_beside_a_new_intake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    write_old_state(home, "released")
    assert rs.state_files(home / rs.STATE_DIR) == [], "a closed old file is not counted"
    out = run_cli(home, "locate")
    assert out.returncode == 1 and json.loads(out.stdout) == {"error": "no open roadmap in this repository"}
    brief = _next(home)
    assert brief["where"] == "No roadmap is open in this repository." and brief["next"]["command"] == "/roadmap:intake"
    # intake goes on: init writes the new roadmap beside it, and every lookup finds the new one
    _init_cli(home, tmp_path, "--status", "intake")
    for marker in (True, False):
        found = json.loads(run_cli(home, "locate").stdout)
        assert found["slug"] == "demo" and found["status"] == "intake", found
        assert rs.load_state(home, None).slug == "demo"
        assert "legacy" not in json.dumps(_next(home))
        status = run_cli(home, "status", "--no-gh")
        assert status.returncode == 0 and json.loads(status.stdout)["slug"] == "demo"
        assert run_cli(home, "marker", "clear").returncode == 0  # the second pass finds it without the marker
    assert rs.gather_probe(home, None)["existing_roadmaps"] == ["demo"]
    # named on purpose, the old file is refused with the fix
    named = run_cli(home, "status", "--slug", "legacy", "--no-gh")
    assert _old_format_refused(named)
    # its slug picked again: init says what the file is and what to do, not a bare "already exists"
    clash = run_cli(home, "init", "legacy", "--home", str(home), "--from", str(tmp_path / "triage.json"))
    error = json.loads(clash.stdout)["error"]
    assert clash.returncode == 1 and error.endswith(
        "legacy.md already exists: a closed roadmap an older roadmap version wrote. Fix: choose another slug,"
        " or move that file out of docs/roadmap."
    ), error


@needs_git
def test_old_live_file_is_refused_with_the_fix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    for status, oldest in (("running", False), ("done", True)):
        home = make_repo(tmp_path / status)
        write_old_state(home, status, oldest)
        assert [p.name for p in rs.state_files(home / rs.STATE_DIR)] == ["legacy.md"], "a live old file counts as open"
        for args in (("locate",), ("status", "--no-gh"), ("next",)):
            out = run_cli(home, *args)
            assert _old_format_refused(out), (status, args, out.stdout)


@needs_git
def test_broken_current_file_keeps_its_own_error(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    state = make_state(home)
    text = rs.render_state(state).replace("status: setup\n", "status: released\n").replace("| 1 | M |", "| 1 | M | x |")
    assert state.path is not None
    state.path.write_text(text, encoding="utf-8")
    assert rs.state_files(home / rs.STATE_DIR) == [state.path], "a broken file is never skipped"
    out = run_cli(home, "locate")
    error = json.loads(out.stdout)["error"]
    assert out.returncode == 1 and "row has" in error and "older roadmap version" not in error


@needs_git
def test_locate_without_marker_or_state_file(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    out = run_cli(home, "locate")
    assert out.returncode == 1
    assert json.loads(out.stdout) == {"error": "no open roadmap in this repository"}


def _released_on_dev_merged_on_main(home: Path, tmp_path: Path, close_text: str | None = None, push: bool = True) -> None:
    """The /roadmap:done shape on a dev trunk: main got the `merged` copy at the release, the
    close commit sits on dev only, the marker is cleared, and the checkout is on main.
    `close_text` replaces the close commit's file (garbage for the parse-failure test)."""
    _init_cli(home, tmp_path)
    state_file = home / rs.STATE_DIR / "demo.md"
    assert run_cli(home, "set", "header", "status=merged").returncode == 0
    git(home, "add", rs.STATE_DIR)
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "dev")
    git(home, "checkout", "-q", "main")
    git(home, "merge", "-q", "--ff-only", "dev")
    git(home, "push", "-q", "origin", "main")
    git(home, "checkout", "-q", "dev")
    if close_text is None:
        assert run_cli(home, "set", "header", "status=released").returncode == 0
    else:
        state_file.write_text(close_text, encoding="utf-8")
    git(home, "add", rs.STATE_DIR)
    git(home, "commit", "-q", "-m", "Close roadmap demo")
    if push:
        git(home, "push", "-q", "origin", "dev")
    assert run_cli(home, "marker", "clear").returncode == 0
    git(home, "checkout", "-q", "main")
    assert rs._file_status(state_file) == "merged"


@needs_git
def test_locate_reads_the_close_on_the_trunk_from_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    _released_on_dev_merged_on_main(home, tmp_path)
    out = run_cli(home, "locate")
    assert out.returncode == 0, out.stdout
    found = json.loads(out.stdout)
    assert found["slug"] == "demo" and found["status"] == "released"
    assert found["close_incomplete"] is False and found["next_command"] == "none"
    assert found["state_file"] == f"{Path(home).resolve().as_posix()}/{rs.STATE_DIR}/demo.md"
    assert rs._file_status(home / rs.STATE_DIR / "demo.md") == "merged"  # read, never written


@needs_git
def test_locate_keeps_merged_while_the_close_is_unpushed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    _released_on_dev_merged_on_main(home, tmp_path, push=False)
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["status"] == "merged" and found["next_command"] == "/roadmap:done"


@needs_git
def test_locate_falls_back_when_the_trunk_copy_does_not_parse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    _released_on_dev_merged_on_main(home, tmp_path, close_text="not a roadmap\nstatus: released\n")
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["status"] == "merged" and found["next_command"] == "/roadmap:done"


@needs_git
def test_locate_reads_a_trunk_copy_that_starts_with_a_bom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    _released_on_dev_merged_on_main(home, tmp_path)
    state_file = home / rs.STATE_DIR / "demo.md"
    git(home, "checkout", "-q", "dev")
    state_file.write_text("﻿" + state_file.read_text(encoding="utf-8"), encoding="utf-8")  # PowerShell's Out-File
    git(home, "commit", "-q", "-am", "Hand edit")
    git(home, "push", "-q", "origin", "dev")
    git(home, "checkout", "-q", "main")
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["status"] == "released" and found["next_command"] == "none"


@needs_git
def test_locate_on_a_main_trunk_never_reads_a_remote_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=merged").returncode == 0
    assert run_cli(home, "marker", "clear").returncode == 0
    calls: list[list[str]] = []
    real_git = rs.gs._git

    def spy(args: list[str], cwd: Path, *rest: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        return real_git(args, cwd, *rest, **kwargs)

    monkeypatch.setattr(rs.gs, "_git", spy)
    found = rs.locate_roadmap(home)
    assert found["status"] == "merged" and found["next_command"] == "/roadmap:done"
    assert not [args for args in calls if args[:1] == ["show"]]


# --------------------------------------------------------------------------
# slices add (intake grows the cut) and the marker-first slug lookup
# --------------------------------------------------------------------------

NEW_SLICE: dict[str, Any] = {
    "id": "export", "title": "CSV export", "lane": "repo", "depends_on": ["api"], "plan_after": "", "size": "S",
    "lead": "agent", "description": "Download the orders table as CSV.",
    "context": "Settled: one CSV per table.\nOut: Excel.",
    "open_questions": ["Zip several tables? Recommended: no, one file per table."],
}


def _intake_state(tmp_path: Path) -> rs.State:
    state = rs.init_state("demo", tmp_path, TRIAGE, status="intake")
    state.path = tmp_path / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    return state


def test_slices_add_appends_rows_gates_and_context_at_intake(tmp_path: Path) -> None:
    state = _intake_state(tmp_path)
    gate = {"id": "csv-ok", "title": "CSV format agreed", "lane": "manual", "owner": "user", "kind": "slice",
            "blocks": ["export"], "done_when": "format signed off"}
    result = rs.slices_add(state, {"slices": [dict(NEW_SLICE)], "gates": [gate]})
    assert result == {"added": ["export"], "gates": ["csv-ok"]}
    row = rs.slice_row(state, "export")
    assert (row["title"], row["depends-on"], row["size"], row["description"]) == (
        "CSV export", "api", "S", "Download the orders table as CSV.")
    assert row["wave"] == "1" and rs.gate_row(state, "csv-ok")["blocks"] == "export"
    assert rs.parse_context_block(state.context["export"])["open_questions"] == [NEW_SLICE["open_questions"][0]]
    assert "slices added: export" in state.sections["Log"]
    rs.save_state(state)
    assert [row["id"] for row in rs.load_state(tmp_path, "demo").slices][-1] == "export"


@needs_git
def test_cli_slices_add_shows_the_new_card_discussing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path, "--status", "intake")
    source = tmp_path / "more.json"
    source.write_text(json.dumps({"slices": [NEW_SLICE]}), encoding="utf-8")
    out = run_cli(home, "slices", "add", "--from", str(source))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"added": ["export"], "gates": []}
    slices = {item["id"]: item for item in json.loads(run_cli(home, "status", "--no-gh").stdout)["slices"]}
    assert slices["export"]["status"] == "discussing"
    assert (home / rs.STATE_DIR / "demo.you.md").is_file()


def test_slices_add_refuses_a_duplicate_id(tmp_path: Path) -> None:
    state = _intake_state(tmp_path)
    for taken in ("api", "keys"):
        with pytest.raises(rs.RoadmapError, match="already"):
            rs.slices_add(state, {"slices": [dict(NEW_SLICE, id=taken)]})
    with pytest.raises(rs.RoadmapError, match="already"):
        rs.slices_add(state, {"slices": [dict(NEW_SLICE), dict(NEW_SLICE)]})
    assert all(row["id"] != "export" for row in state.slices), "nothing written on a refusal"


@pytest.mark.parametrize("status", ["setup", "planning", "merged"])
def test_slices_add_refused_outside_intake(tmp_path: Path, status: str) -> None:
    state = _intake_state(tmp_path)
    state.header["status"] = status
    with pytest.raises(rs.RoadmapError, match=f"status is {status}"):
        rs.slices_add(state, {"slices": [dict(NEW_SLICE)]})


def test_slices_add_refuses_an_unknown_dependency(tmp_path: Path) -> None:
    state = _intake_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="unknown slice"):
        rs.slices_add(state, {"slices": [dict(NEW_SLICE, depends_on=["ghost"])]})


def _closed(tmp_path: Path, slug: str) -> None:
    state = make_state(tmp_path, slug)
    state.header["status"] = "released"
    rs.save_state(state)


def test_find_state_file_prefers_the_one_open_roadmap(tmp_path: Path) -> None:
    _closed(tmp_path, "old")
    make_state(tmp_path, "new")
    assert rs.find_state_file(tmp_path, None).name == "new.md"


@needs_git
def test_find_state_file_prefers_the_marker(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home, "one")
    make_state(home, "two")
    git(home, "config", "roadmap.open", f"two running {home.as_posix()}")
    assert rs.find_state_file(home, None).name == "two.md"
    git(home, "config", "roadmap.open", f"ghost running {home.as_posix()}")
    with pytest.raises(rs.RoadmapError, match="several roadmaps"):
        rs.find_state_file(home, None)


@needs_git
def test_locate_with_only_closed_roadmaps_is_no_open_roadmap(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    _closed(home, "one")
    _closed(home, "two")
    out = run_cli(home, "locate")
    assert out.returncode == 1 and json.loads(out.stdout) == {"error": "no open roadmap in this repository"}


# --------------------------------------------------------------------------
# tune add
# --------------------------------------------------------------------------

TUNE_ITEM: dict[str, Any] = {
    "id": "t1-card-colors", "title": "Card colours", "description": "Brighter cards on the API page.",
    "tunes": "api", "size": "S", "context": "Settled: two colours.\nOut: the layout.", "open_questions": [],
}
MERGED = {"api": "merged", "ui": "merged", "docs": "parked"}


def _merged_state(tmp_path: Path) -> rs.State:
    state = make_state(tmp_path)
    state.header["status"] = "merged"
    rs.save_state(state)
    return state


def test_tune_add_first_call_opens_a_round(tmp_path: Path) -> None:
    state = _merged_state(tmp_path)
    result = rs.tune_add(state, [dict(TUNE_ITEM)], MERGED)
    assert result == {"added": ["t1-card-colors"], "round": 1, "wave": 2}
    assert state.header["status"] == "tuning" and state.header["tune-round"] == "1"
    row = rs.slice_row(state, "t1-card-colors")
    assert row["lane"] == "repo" and row["depends-on"] == "api" and row["tunes"] == "api"
    assert row["wave"] == "2" and row["size"] == "S" and row["description"] == "Brighter cards on the API page."
    assert state.context["t1-card-colors"].startswith("Settled: two colours.")
    assert "Open questions: none" in state.context["t1-card-colors"]
    assert "tune round 1" in state.sections["Log"]
    rs.save_state(state)
    assert rs.derive_status(rs.slice_row(rs.load_state(tmp_path, "demo"), "t1-card-colors"), {}) == "triaged"


def test_tune_add_second_call_same_round_does_not_bump(tmp_path: Path) -> None:
    state = _merged_state(tmp_path)
    rs.tune_add(state, [dict(TUNE_ITEM)], MERGED)
    second = dict(TUNE_ITEM, id="t1-ui-spacing", tunes="ui", size="M", context="")
    result = rs.tune_add(state, [second], MERGED)
    assert result == {"added": ["t1-ui-spacing"], "round": 1, "wave": 2}
    assert state.header["tune-round"] == "1" and state.sections["Log"].count("tune round") == 1
    assert "t1-ui-spacing" not in state.context


@pytest.mark.parametrize("change,message", [
    ({"size": "L"}, "size"),
    ({"id": "card-colors"}, "t<round>-"),
    ({"tunes": "nope"}, "nope"),
    ({"tunes": "docs"}, "not merged"),
    ({"id": "api"}, "t<round>-"),
])
def test_tune_add_refuses_bad_items(tmp_path: Path, change: dict[str, str], message: str) -> None:
    state = _merged_state(tmp_path)
    before = rs.render_state(state)
    with pytest.raises(rs.RoadmapError, match=message):
        rs.tune_add(state, [dict(TUNE_ITEM, **change)], MERGED)
    assert rs.render_state(state) == before


def test_tune_add_refuses_parent_not_merged(tmp_path: Path) -> None:
    state = _merged_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="not merged"):
        rs.tune_add(state, [dict(TUNE_ITEM)], dict(MERGED, api="pr-open"))
    assert state.header["status"] == "merged" and state.header["tune-round"] == "0"


@pytest.mark.parametrize("status", ["setup", "running", "released"])
def test_tune_add_refuses_status_outside_merged_and_tuning(tmp_path: Path, status: str) -> None:
    state = make_state(tmp_path)
    state.header["status"] = status
    with pytest.raises(rs.RoadmapError, match="merged"):
        rs.tune_add(state, [dict(TUNE_ITEM)], MERGED)


def test_tune_add_refuses_an_id_already_taken(tmp_path: Path) -> None:
    state = _merged_state(tmp_path)
    rs.tune_add(state, [dict(TUNE_ITEM)], MERGED)
    with pytest.raises(rs.RoadmapError, match="t1-card-colors"):
        rs.tune_add(state, [dict(TUNE_ITEM)], MERGED)


def test_manifest_moves_a_tune_round_to_the_approval_line(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    state.header["status"] = "tuning"
    payload = rs.build_manifest(state, rs.load_handoffs(state, tmp_path))
    assert state.header["status"] == "manifest" and payload["needs_approval"] is True


@needs_git
def test_tune_add_cli_reads_the_merged_parent_from_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    _init_cli(home, tmp_path)
    state = rs.load_state(home, "demo")
    base = git(home, "rev-parse", "dev")
    git(home, "checkout", "-q", "-b", "feature/api")
    (home / "api.py").write_text("x = 1\n", encoding="utf-8")
    git(home, "add", "api.py")
    git(home, "commit", "-q", "-m", "Add api")
    git(home, "checkout", "-q", "dev")
    git(home, "merge", "-q", "--no-ff", "-m", "Merge api", "feature/api")
    git(home, "push", "-q", "origin", "dev:dev")
    rs.apply_set(state, "slice", "api", [
        "branch=feature/api", "worktree=" + (tmp_path / "wt-api").as_posix(), f"base-sha={base}",
    ])
    rs.apply_set(state, "header", "-", ["status=merged"])
    rs.save_state(state)
    items = tmp_path / "tune.json"
    items.write_text(json.dumps({"slices": [TUNE_ITEM]}), encoding="utf-8")
    out = run_cli(home, "tune", "add", "--from", str(items))
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout) == {"added": ["t1-card-colors"], "round": 1, "wave": 2}
    loaded = rs.load_state(home, "demo")
    assert loaded.header["status"] == "tuning" and loaded.header["tune-round"] == "1"
    assert rs.marker_read(home)["status"] == "tuning"
    assert [(e["status"], e["tune_round"]) for e in rs.registry_list()] == [("tuning", 1)]
    # ui never merged: a tweak to it is refused and nothing is written
    before = loaded.path.read_bytes()
    items.write_text(json.dumps({"slices": [dict(TUNE_ITEM, id="t1-ui", tunes="ui")]}), encoding="utf-8")
    refused = run_cli(home, "tune", "add", "--from", str(items))
    assert refused.returncode == 1 and "not merged" in json.loads(refused.stdout)["error"]
    assert loaded.path.read_bytes() == before


# --------------------------------------------------------------------------
# the user's instruction file, docs/roadmap/<slug>.you.md
# --------------------------------------------------------------------------


def _you(home: Path) -> Path:
    return home / rs.STATE_DIR / "demo.you.md"


@needs_git
def test_you_render_lists_open_user_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    path = _you(home)
    assert path.is_file(), "init writes the file"
    text = path.read_text(encoding="utf-8")
    first = text.splitlines()[0]
    assert first.startswith("```")
    block = text.split("```")[1]
    assert f"Read {path.resolve().as_posix()}" in block
    assert Path(home).resolve().as_posix() in block
    assert "## Waiting on you" in text and "1. Second API key" in text and "2. Infra repo trunk" in text
    assert "/roadmap:status tick keys" in text and "/roadmap:status tick infra" in text
    assert "Holds: Public API" in text and "Make this true: key in .env." in text
    assert "Check:" not in text, "steps that only restate the done-when leave the Check line out"
    assert "Nothing waits on you." not in text and "## At merged" not in text
    assert text.index("## Waiting on you") < text.index("## Done")
    for modal in (" should ", " could ", " might "):
        assert modal not in text.lower()
    # still the one roadmap in docs/roadmap: the instruction file is no state file
    assert json.loads(run_cli(home, "status", "--no-gh").stdout)["slug"] == "demo"
    out = run_cli(home, "you", "render")
    assert json.loads(out.stdout) == {"path": path.resolve().as_posix(), "open": 2, "done": 0}


@needs_git
def test_you_render_after_every_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "tick", "keys").returncode == 0
    text = _you(home).read_text(encoding="utf-8")
    today = date.today().isoformat()
    assert f"- [x] Second API key (ticked {today})" in text
    assert "/roadmap:status tick keys" not in text and "1. Infra repo trunk" in text
    assert run_cli(home, "tick", "infra").returncode == 0
    text = _you(home).read_text(encoding="utf-8")
    assert "Nothing waits on you." in text
    assert f"- [x] Second API key (ticked {today})" in text and f"- [x] Infra repo trunk (ticked {today})" in text
    assert json.loads(run_cli(home, "you", "render").stdout)["open"] == 0


@needs_git
def test_you_render_at_merged_carries_the_close_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    assert "## At merged" not in _you(home).read_text(encoding="utf-8")
    assert run_cli(home, "set", "header", "status=merged").returncode == 0
    text = _you(home).read_text(encoding="utf-8")
    section = text.split("## At merged")[1].split("## Done")[0]
    posix = Path(home).resolve().as_posix()
    assert "/roadmap:done" in section and "/roadmap:tune" in section
    assert "Instructions: docs/roadmap/demo.you.md" in section and posix in section
    # a trunk that is main has no release step
    whole = ("/roadmap:done is the whole close: it pulls the main checkout, asks about the prod tag and closes."
             " /roadgit:release and /roadgit:prod are not needed for a roadmap.")
    lines = section.splitlines()
    assert lines[lines.index("  Not satisfied:  /roadmap:tune") + 1] == whole
    assert run_cli(home, "set", "header", "status=tuning").returncode == 0
    assert "## At merged" in _you(home).read_text(encoding="utf-8")


@needs_git
def test_you_render_at_merged_names_the_whole_close_on_a_dev_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    _init_cli(home, tmp_path)
    for created in ("no", "yes"):
        assert run_cli(home, "set", "header", "status=merged", f"home-created={created}").returncode == 0
        section = _you(home).read_text(encoding="utf-8").split("## At merged")[1].split("## Done")[0]
        lines = section.splitlines()
        assert "  Satisfied:      /roadmap:done   (asks once before releasing dev → main, then closes)" in lines
        assert lines[lines.index("  Not satisfied:  /roadmap:tune") + 1] == (
            "/roadmap:done is the whole close: it releases, pulls the main checkout, asks about the prod tag and"
            " closes. /roadgit:release and /roadgit:prod are not needed for a roadmap."
        ), created


@needs_git
def test_you_close_lines_send_done_to_the_main_checkout_when_intake_made_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    main = make_repo(tmp_path)
    home = tmp_path / "app-dev"
    git(main, "worktree", "add", "-q", "-b", "dev", str(home))
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=merged", "home-created=yes").returncode == 0
    section = _you(home).read_text(encoding="utf-8").split("## At merged")[1].split("## Done")[0]
    main_posix, home_posix = main.resolve().as_posix(), home.resolve().as_posix()
    assert (f"Type /roadmap:done from the main checkout, {main_posix}; /roadmap:tune from home ({home_posix})."
            in section), section
    assert "/roadmap:done" in section and "/roadmap:tune" in section
    assert "from any checkout of" not in section, "done refuses inside the home it removes"
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert payload["main_checkout"] == main_posix and payload["home_created"] is True
    # intake made no home: home is the main checkout and the wording stands
    assert run_cli(home, "set", "header", "home-created=no", "status=merged").returncode == 0
    assert "from any checkout of" in _you(home).read_text(encoding="utf-8")


@needs_git
def test_you_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path, "--status", "intake")
    assert _you(home).is_file(), "init writes it at intake too"
    assert json.loads(run_cli(home, "you", "delete").stdout) == {"deleted": True}
    assert not _you(home).exists()
    assert json.loads(run_cli(home, "you", "delete").stdout) == {"deleted": False}
    assert rs.you_delete(home, "demo") is False


@needs_git
def test_you_file_stays_gone_once_deleted_at_released(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=merged").returncode == 0
    assert run_cli(home, "you", "render").returncode == 0
    # the close deletes the file; nothing after it may bring the file back into the closing commit
    assert json.loads(run_cli(home, "you", "delete").stdout) == {"deleted": True}
    assert run_cli(home, "set", "header", "-", "status=released").returncode == 0
    assert not _you(home).exists(), "status=released recreated the deleted instruction file"
    assert run_cli(home, "tick", "keys").returncode == 0
    assert run_cli(home, "set", "header", "-", "status=released").returncode == 0
    out = json.loads(run_cli(home, "you", "render").stdout)
    assert not _you(home).exists() and out["open"] == 0
    # an existing file is still kept current at released, so a close that stopped before its delete resumes
    other = make_repo(tmp_path / "second")
    _init_cli(other, tmp_path / "second")
    assert run_cli(other, "set", "header", "-", "status=released").returncode == 0
    assert _you(other).is_file()
    assert json.loads(run_cli(other, "you", "delete").stdout) == {"deleted": True}


def test_render_you_orders_gates_by_dispatch_and_reads_kickoff(tmp_path: Path) -> None:
    triage = json.loads(json.dumps(TRIAGE))
    triage["gates"].insert(0, {
        "id": "ui-host", "title": "UI host account", "owner": "user", "kind": "slice", "blocks": ["ui"],
        "done_when": "account exists",
    })
    state = rs.init_state("demo", tmp_path, triage)
    state.path = tmp_path / rs.STATE_DIR / "demo.md"
    rs.apply_set(state, "gate", "ui-host", ["kickoff=Open the host site; Create an account"])
    text = rs.render_you(state, tmp_path)
    waiting = text.split("## Waiting on you")[1].split("## Done")[0]
    # keys holds api, which dispatches before ui: keys first, then ui-host, then infra (holds no slice)
    assert waiting.index("Second API key") < waiting.index("UI host account") < waiting.index("Infra repo trunk")
    assert "1. Open the host site" in waiting and "2. Create an account" in waiting
    assert "No task is done yet." in text


def _you_paths_state(tmp_path: Path) -> tuple[rs.State, Path, Path, Path]:
    """Home plus two slice worktrees; the worktrees hold files home does not, and are never
    looked in: paths resolve under home only."""
    home, wt_api, wt_ui = tmp_path / "home", tmp_path / "wt-api", tmp_path / "wt-ui"
    _write(home, "docs/guide.md", "home copy\n")
    _write(home, "db/migrations/0003_add_orders.sql", "create table\n")
    _write(wt_api, "docs/guide.md", "worktree copy\n")
    _write(wt_api, "docs/runbooks/migrate.md", "runbook\n")
    _write(wt_ui, "db/migrations/0099_only_here.sql", "create table\n")
    _write(home, "data/0015_a.sql", "a\n")
    _write(home, "data/0015_b.sql", "b\n")
    state = rs.init_state("demo", home, TRIAGE)
    state.path = home / rs.STATE_DIR / "demo.md"
    rs.apply_set(state, "slice", "api", [f"worktree={wt_api.as_posix()}"])
    rs.apply_set(state, "slice", "ui", [f"worktree={wt_ui.as_posix()}"])
    return state, home.resolve(), wt_api.resolve(), wt_ui.resolve()


def test_render_you_writes_gate_paths_absolute(tmp_path: Path) -> None:
    state, home, wt_api, wt_ui = _you_paths_state(tmp_path)
    done_when = (
        "applied db/migrations/0003 by following docs/runbooks/migrate.md (see docs/guide.md). "
        "Then new/notes.md, data/0015, db/migrations/0099 and read/write stay as they are"
    )
    rs.apply_set(state, "gate", "keys", [f"done-when={done_when}"])
    text = rs.render_you(state, home)
    task = text.split("1. Second API key")[1].split("2. Infra repo trunk")[0]
    sql = f"{home.as_posix()}/db/migrations/0003_add_orders.sql"
    runbook = f"{home.as_posix()}/docs/runbooks/migrate.md"
    guide = f"{home.as_posix()}/docs/guide.md"
    expected = (
        f"applied {sql} by following {runbook} (see {guide}). "
        f"Then {home.as_posix()}/new/notes.md, data/0015, db/migrations/0099 and read/write stay as they are"
    )
    # home only: a worktree's copy and a worktree-only file are never named; a prefix names the
    # one sql file; a file with an extension lands under home (where the merge brings it); no
    # unique match and no extension leaves the token; punctuation stays outside the path
    assert wt_api.as_posix() not in text and wt_ui.as_posix() not in text
    assert f"     1. Make this true: {expected}." in task, task
    assert "- Check:" not in task, "the steps are the done-when restated: the sentence is said once"
    # only the rendered text changes: the stored done-when is the same string
    assert state.gates[0]["done-when"] == done_when


def test_render_you_leaves_non_paths_and_reads_kickoff(tmp_path: Path) -> None:
    state, home, _, _ = _you_paths_state(tmp_path)
    kickoff = (
        "Open `docs/runbooks/migrate.md` in your editor; "
        "Read https://example.com/docs/guide.md, C:/abs/docs/guide.md, ~/docs/guide.md and src/api/**; "
        "Type /roadmap:status then set SERVICE_KEY in .env"
    )
    rs.apply_set(state, "gate", "keys", [f"kickoff={kickoff}"])
    rs.save_state(state)
    before = state.path.read_bytes()
    rs.you_write(state, home)
    text = rs.you_path(home, "demo").read_text(encoding="utf-8")
    assert f"1. Open `{home.as_posix()}/docs/runbooks/migrate.md` in your editor." in text
    assert ("2. Read https://example.com/docs/guide.md, C:/abs/docs/guide.md, ~/docs/guide.md and src/api/**."
            in text)
    assert "3. Type /roadmap:status then set SERVICE_KEY in .env." in text
    # the paste-prompt block and the state file stay as they were
    block = text.split("```")[1]
    assert block.startswith(f"text\nRead {rs.you_path(home, 'demo').resolve().as_posix()}. Guide me"), block
    assert state.path.read_bytes() == before


def test_you_template_is_a_module_constant() -> None:
    assert isinstance(rs.YOU_TEMPLATE, str) and "Waiting on you" in rs.YOU_TEMPLATE
    for modal in ("should", "could", "might"):
        assert modal not in rs.YOU_TEMPLATE.lower()


# --------------------------------------------------------------------------
# gate readiness: ready-when, waiting / ready / done
# --------------------------------------------------------------------------

def test_gate_table_without_ready_when_is_refused(tmp_path: Path) -> None:
    """Every gate table carries `ready-when`; an empty value means the gate's kind decides."""
    state = make_state(tmp_path)
    text = state.path.read_text(encoding="utf-8")
    assert "| done-when | ready-when | ticked |" in text
    with pytest.raises(rs.RoadmapError, match="unknown or missing columns"):
        rs.parse_state(_drop_column(text, "ready-when"), "demo.md")
    again = rs.load_state(tmp_path, "demo")
    assert [g["ready-when"] for g in again.gates] == ["", ""] and rs.render_state(again) == text


def test_ready_when_values_and_validation(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "gate", "infra", ["ready-when=merged: api , ui"])
    assert rs.gate_row(state, "infra")["ready-when"] == "merged:api,ui", "normalized where it is set"
    rs.apply_set(state, "gate", "infra", ["ready-when=status:merged"])
    rs.apply_set(state, "gate", "infra", ["ready-when="])
    for bad, why in (
        ("merged:", "empty, merged:<id>"), ("status:running", "empty, merged:<id>"), ("soon", "empty, merged:<id>"),
        ("merged:ghost", "unknown slice 'ghost'"),
    ):
        with pytest.raises(rs.RoadmapError, match=re.escape(why)):
            rs.apply_set(state, "gate", "infra", [f"ready-when={bad}"])
    with pytest.raises(rs.RoadmapError, match="waits for api, a slice it blocks"):
        rs.apply_set(state, "gate", "keys", ["ready-when=merged:api"])
    assert rs.gate_row(state, "infra")["ready-when"] == "", "a refusal leaves the row as it was"
    # a hand-edited file naming an unknown slice does not load
    rs.save_state(state)
    broken = state.path.read_text(encoding="utf-8").replace("| infra on dev | ", "| infra on dev | merged:ghost ")
    with pytest.raises(rs.RoadmapError, match="ready-when names unknown slice 'ghost'"):
        rs.parse_state(broken, "x")


def test_gate_readiness_states(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "gate", "infra", ["ready-when=merged:api,ui"])
    state.gates.append(rs._blank_gate(id="rel", title="Release vars", kind="release"))
    assert rs.gate_states(state, set())["infra"] == ("waiting", "Public API, Dashboard UI")
    assert rs.gate_states(state, {"api"})["infra"] == ("waiting", "Dashboard UI")
    assert rs.gate_states(state, {"api", "ui"})["infra"] == ("ready", "")
    assert rs.gate_states(state, set())["rel"] == ("waiting", "the merge")
    for status in rs.REACHED_MERGED:
        state.header["status"] = status
        assert rs.gate_states(state, set())["rel"] == ("ready", "")
    rs.gate_row(state, "infra")["ticked"] = "yes"
    assert rs.gate_states(state, set())["infra"] == ("done", "")


def test_waiting_on_user_lists_ready_gates_and_names_the_waiting(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    state.gates.append(rs._blank_gate(
        id="sql", title="SQL", kind="slice", blocks="ui", **{"done-when": "ran 0012 on dev", "ready-when": "merged:api"},
    ))
    statuses = {"api": "pr-open", "ui": "planned", "docs": "parked"}
    assert [i["id"] for i in rs.waiting_on_user(state, statuses)] == ["keys"]
    assert rs.waiting_later(state, statuses) == [{"id": "sql", "title": "SQL", "waits_for": "Public API", "holds": "ui"}]
    statuses["api"] = "merged"
    assert [i["id"] for i in rs.waiting_on_user(state, statuses)] == ["sql"]
    assert rs.waiting_later(state, statuses) == []


@needs_git
def test_status_payload_carries_gate_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    rs.apply_set(state, "gate", "infra", ["ready-when=merged:api"])
    state.gates.append(rs._blank_gate(id="rel", title="Release vars", kind="release"))
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    gates = {g["id"]: g for g in payload["gates"]}
    assert (gates["keys"]["state"], gates["keys"]["waits_for"]) == ("ready", "")
    assert (gates["infra"]["state"], gates["infra"]["waits_for"]) == ("waiting", "Public API")
    assert (gates["rel"]["state"], gates["rel"]["waits_for"]) == ("waiting", "the merge")
    assert gates["infra"]["ready-when"] == "merged:api" and gates["infra"]["open"] is True
    assert payload["gates_ready"] == ["keys"]
    assert payload["waiting_later"] == []  # infra holds no slice: not a quiescence item
    # api merges: infra turns ready
    wt = tmp_path / "worktrees" / "home-api"
    base = _merged_worktree(home, wt, "feature/api", "api")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert payload["gates_ready"] == ["keys", "infra"]
    assert rs.local_merged_ids(rs.load_state(home, None), home) == {"api"}, "the render's rule agrees"


@needs_git
def test_cli_gates_ready_announces_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    rs.apply_set(state, "gate", "infra", ["ready-when=merged:api"])
    rs.save_state(state)
    you = rs.you_path(home, "demo").resolve().as_posix()
    first = run_cli(home, "gates", "ready")
    assert first.returncode == 0, first.stdout + first.stderr
    assert json.loads(first.stdout) == {
        "ready": [{"id": "keys", "title": "Second API key"}],
        "lines": [f"Ready for you now: Second API key — {you}"],
    }
    assert json.loads(run_cli(home, "gates", "ready").stdout) == {"ready": [], "lines": []}
    wt = tmp_path / "worktrees" / "home-api"
    base = _merged_worktree(home, wt, "feature/api", "api")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    third = json.loads(run_cli(home, "gates", "ready").stdout)
    assert third["ready"] == [{"id": "infra", "title": "Infra repo trunk"}]
    assert json.loads(run_cli(home, "gates", "ready").stdout)["ready"] == []
    log = rs.load_state(home, None).sections["Log"]
    assert log.count("gate keys ready") == 1 and log.count("gate infra ready") == 1
    # the instruction file now has infra under Do now
    text = _you(home).read_text(encoding="utf-8")
    assert "### Later" not in text and "Infra repo trunk" in text.split("### Do now")[1]


@needs_git
def test_tick_on_a_waiting_gate_is_logged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    rs.apply_set(state, "gate", "infra", ["ready-when=merged:api"])
    rs.save_state(state)
    out = run_cli(home, "tick", "infra", "keys")
    assert out.returncode == 0 and json.loads(out.stdout) == {"ticked": ["infra", "keys"]}
    log = rs.load_state(home, None).sections["Log"].splitlines()
    assert log[-2].endswith("gate infra ticked before it was ready (waits for Public API)")
    assert log[-1].endswith("gate keys ticked")
    today = date.today().isoformat()
    assert f"- [x] Infra repo trunk (ticked {today})" in _you(home).read_text(encoding="utf-8")


def test_render_you_groups_do_now_and_later(tmp_path: Path) -> None:
    state = rs.init_state("demo", tmp_path, TRIAGE)
    state.path = tmp_path / rs.STATE_DIR / "demo.md"
    rs.apply_set(state, "gate", "infra", ["ready-when=merged:ui"])
    state.gates.append(rs._blank_gate(id="rel", title="Release vars", kind="release", **{"done-when": "vars set"}))
    text = rs.render_you(state, tmp_path, merged_ids=set())
    waiting = text.split("## Waiting on you")[1].split("## Done")[0]
    now, later = waiting.split("### Later")
    assert "### Do now" in now and "1. Second API key" in now and "Infra repo trunk" not in now
    assert "2. Infra repo trunk" in later and "   - Waits for: Dashboard UI. Do it once that is in." in later
    assert "3. Release vars" in later and "   - Waits for: the merge." in later
    assert "/roadmap:status tick infra" in later, "a Later task can still be ticked"
    assert 'Guide me through the tasks under "Do now"' in text
    # nothing ready yet: Do now says so, Later still lists the tasks
    rs.gate_row(state, "keys")["ticked"] = "yes"
    text = rs.render_you(state, tmp_path, merged_ids=set())
    assert rs.YOU_NOTHING_NOW in text.split("### Later")[0] and "1. Infra repo trunk" in text
    # ui merged and the roadmap at merged: every task is under Do now
    state.header["status"] = "merged"
    text = rs.render_you(state, tmp_path, merged_ids={"api", "ui"})
    assert "### Later" not in text and "Waits for" not in text
    for modal in (" should ", " could ", " might "):
        assert modal not in text.lower()


@needs_git
def test_slices_add_and_tune_add_write_ready_when(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path, "--status", "intake")
    more = tmp_path / "more.json"
    more.write_text(json.dumps({"slices": [], "gates": [
        {"id": "seed", "title": "Seed the data", "owner": "user", "kind": "advisory", "done_when": "seeded",
         "ready_when": "merged:api"},
    ]}), encoding="utf-8")
    assert run_cli(home, "slices", "add", "--from", str(more)).returncode == 0
    assert rs.gate_row(rs.load_state(home, None), "seed")["ready-when"] == "merged:api"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"gates": [{"id": "x1", "title": "X", "ready_when": "merged:ghost"}]}), encoding="utf-8")
    refused = run_cli(home, "slices", "add", "--from", str(bad))
    assert refused.returncode == 1 and "unknown slice 'ghost'" in json.loads(refused.stdout)["error"]
    # tune add: a gate may wait for the new tune slice
    state = rs.load_state(home, None)
    state.header["status"] = "merged"
    tune = [{"id": "t1-colors", "title": "Colors", "size": "S", "tunes": "api"}]
    gates = [{"id": "t1-look", "title": "Look at the colors", "done_when": "looked", "ready_when": "merged:t1-colors"}]
    result = rs.tune_add(state, tune, {"api": "merged", "ui": "merged"}, gates)
    assert result["gates"] == ["t1-look"] and rs.gate_row(state, "t1-look")["ready-when"] == "merged:t1-colors"
    with pytest.raises(rs.RoadmapError, match="unknown slice 'ghost'"):
        rs.tune_add(state, [{"id": "t1-more", "title": "More", "size": "S", "tunes": "api"}],
                    {"api": "merged"}, [{"id": "t1-g", "title": "G", "ready_when": "merged:ghost"}])
    assert "t1-more" not in [row["id"] for row in state.slices], "every item is checked before any is written"


# --------------------------------------------------------------------------
# Codex review: prompt file, background job, report validation
# --------------------------------------------------------------------------

FAKE_COMPANION = Path(__file__).resolve().parent / "fixtures" / "fake_companion.py"
SPEC_TEXT = "# UI design\n\nThe spec body, read from disk.\n"


def _codex_slice(tmp_path: Path) -> rs.State:
    """api planned (owns src/api/**); ui's spec and plan written by its planner, not committed."""
    state = planned_state(tmp_path)
    rs.apply_set(state, "slice", "ui", ["plan="])
    _write(tmp_path, "docs/specs/2026-10-31-ui-design.md", SPEC_TEXT)
    _write(tmp_path, "docs/plans/2026-10-31-ui.md", UI_HANDOFF + "\n## Codex review\n\n(pending)\n")
    return state


def _fake_codex(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {FAKE_COMPANION}")
    monkeypatch.setenv("FAKE_CODEX_MODE", mode)
    monkeypatch.setattr(rs, "CODEX_POLL_S", 0.05)
    monkeypatch.setattr(rs, "CODEX_BAD_POLL_S", 0.05)


def test_codex_prompt_carries_preamble_owned_files_spec_and_plan(tmp_path: Path) -> None:
    state = _codex_slice(tmp_path)
    text = rs.codex_prompt(state, tmp_path, "ui")
    assert text.startswith("Read-only, no edits:")
    assert "api: src/api/**, tests/api/**" in text, "the files other slices own"
    assert SPEC_TEXT.strip() in text and UI_HANDOFF.strip() in text, "the full spec and plan, from disk"
    assert "docs/specs/2026-10-31-ui-design.md" in text and "docs/plans/2026-10-31-ui.md" in text
    assert (
        text.index("Read-only") < text.index("api: src/api/**") < text.index(SPEC_TEXT.strip())
        < text.index("## Roadmap handoff")
    )


def test_codex_prompt_refuses_without_a_plan_or_slice(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    with pytest.raises(rs.RoadmapError, match="no plan docs/plans/<date>-ui.md"):
        rs.codex_prompt(state, tmp_path, "ui")
    with pytest.raises(rs.RoadmapError, match="no slice 'nope'"):
        rs.codex_prompt(state, tmp_path, "nope")


@needs_git
def test_codex_prompt_cli_writes_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    rs.save_state(_codex_slice(home))
    out = tmp_path / "prompt.md"
    proc = run_cli(home, "codex", "prompt", "ui", "--out", str(out))
    assert proc.returncode == 0, proc.stdout
    assert out.read_text(encoding="utf-8").startswith("Read-only, no edits:")
    assert json.loads(proc.stdout)["out"] == out.as_posix()


@pytest.mark.parametrize("mode,status,reason", [
    ("completed", "completed", None),
    ("failed", "failed", "job failed"),
    ("cancelled", "failed", "job cancelled"),
    ("empty", "failed", "no job id in task output"),
    ("junk", "failed", "status output not JSON"),
    ("crash", "failed", "task exited 2: "),
    ("empty-result", "failed", "empty result"),
])
def test_codex_run_against_the_fake_companion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, status: str, reason: str | None
) -> None:
    state = _codex_slice(tmp_path)
    _fake_codex(monkeypatch, mode)
    out = tmp_path / "scratch" / "codex-ui.md"
    result = rs.codex_run(state, tmp_path, "ui", out)
    assert result["status"] == status and result["out"] == out.as_posix()
    if reason is None:
        assert result["reason"] is None and out.read_text(encoding="utf-8").strip() == "OK"
    else:
        assert result["reason"].startswith(reason) and not out.exists()
    if mode == "crash":
        assert "boom" in result["reason"], "the stderr tail"
    prompt = Path(str(out) + ".prompt.md")
    assert prompt.read_text(encoding="utf-8").startswith("Read-only, no edits:"), "the prompt goes by file"
    assert result["job"] == (None if mode in ("empty", "crash") else "task-fake01-abc123")


def test_codex_run_hang_hits_the_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _codex_slice(tmp_path)
    _fake_codex(monkeypatch, "hang")
    monkeypatch.setattr(rs, "CODEX_POLL_S", 10)  # the real cadence: the timeout cuts the wait short
    started = time.monotonic()
    result = rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md", timeout_min=0.02)
    assert result["status"] == "timeout" and result["job"] == "task-fake01-abc123"
    assert result["reason"].startswith("timeout")
    assert time.monotonic() - started < 8


def test_codex_run_cancels_the_job_on_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _codex_slice(tmp_path)
    _fake_codex(monkeypatch, "hang")
    log = tmp_path / "cancel.log"
    monkeypatch.setenv("FAKE_CODEX_CANCEL_LOG", str(log))
    result = rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md", timeout_min=0.005)
    assert result["status"] == "timeout"
    assert log.read_text(encoding="utf-8").split() == ["task-fake01-abc123"], "one cancel, for the job it started"


def test_codex_run_completed_never_cancels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _codex_slice(tmp_path)
    _fake_codex(monkeypatch, "completed")
    log = tmp_path / "cancel.log"
    monkeypatch.setenv("FAKE_CODEX_CANCEL_LOG", str(log))
    assert rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md")["status"] == "completed"
    assert not log.exists()


def test_codex_run_polls_through_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _codex_slice(tmp_path)
    _fake_codex(monkeypatch, "completed")
    counter = tmp_path / "polls"
    monkeypatch.setenv("FAKE_CODEX_COUNTER", str(counter))
    monkeypatch.setenv("FAKE_CODEX_RUNNING", "2")
    result = rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md")
    assert result["status"] == "completed" and counter.read_text(encoding="utf-8") == "3"


def test_codex_run_missing_companion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _codex_slice(tmp_path)
    monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {(tmp_path / 'gone' / 'companion.py').as_posix()}")
    result = rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md")
    assert result == {
        "status": "failed", "job": None, "out": (tmp_path / "codex-ui.md").as_posix(), "reason": "companion not found",
        "minutes": None, "repeat": False, "adopted": False,
    }
    monkeypatch.setenv("ROADMAP_CODEX_CMD", "no-such-program-anywhere-1234")
    assert rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md")["reason"] == "companion not found"
    monkeypatch.delenv("ROADMAP_CODEX_CMD")
    monkeypatch.setattr(rs.Path, "home", classmethod(lambda cls: tmp_path / "nohome"))
    assert rs.codex_run(state, tmp_path, "ui", tmp_path / "codex-ui.md")["reason"] == "companion not found"


def test_codex_run_raises_only_for_a_bad_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _codex_slice(tmp_path)
    _fake_codex(monkeypatch, "completed")
    with pytest.raises(rs.RoadmapError, match="no slice 'nope'"):
        rs.codex_run(state, tmp_path, "nope", tmp_path / "x.md")
    bare = tmp_path / "bare"
    result = rs.codex_run(make_state(bare), bare, "ui", tmp_path / "x.md")
    assert result["status"] == "failed" and "no plan" in result["reason"], "nothing to review is a failed run"


def test_codex_run_companion_guard_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_CODEX_CMD", "no-such-program-anywhere-1234")
    rc, out, err = rs._companion(["status", "x", "--json"], 5)
    assert rc != 0 and out == "" and err
    monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {FAKE_COMPANION}")
    monkeypatch.setenv("FAKE_CODEX_MODE", "completed")
    rc, out, err = rs._companion(["result", "task-fake01-abc123"], 30)
    assert (rc, out.strip(), err) == (0, "OK", "")


def test_codex_run_companion_guard_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
    monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {sleeper.as_posix()}")
    started = time.monotonic()
    rc, _, err = rs._companion(["task"], 1)
    assert rc != 0 and "timed out" in err and time.monotonic() - started < 15


def test_codex_run_task_returns_while_its_worker_holds_the_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real `task --background` exits at once but leaves a detached worker that, on Windows,
    inherits its output handles for the whole review. The call must return when the companion
    exits, not when the worker does."""
    _fake_codex(monkeypatch, "completed")
    pid_file = tmp_path / "worker.pid"
    monkeypatch.setenv("FAKE_CODEX_WORKER_S", "30")
    monkeypatch.setenv("FAKE_CODEX_WORKER_PID", str(pid_file))
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Read-only, no edits: review.\n", encoding="utf-8")
    started = time.monotonic()
    try:
        rc, out, err = rs._companion(["task", "--background", "--prompt-file", str(prompt)], 20)
        elapsed = time.monotonic() - started
    finally:
        if pid_file.is_file():
            try:
                os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGTERM)
            except OSError:
                pass
    assert (rc, err) == (0, ""), err
    assert rs.CODEX_JOB_RE.search(out).group(1) == "task-fake01-abc123"
    assert elapsed < 10, f"waited {elapsed:.1f}s for the worker"


def test_codex_run_job_status_reads_both_shapes() -> None:
    assert rs._job_status({"status": "running"}) == "running"
    assert rs._job_status({"workspaceRoot": "/w", "job": {"id": "task-1", "status": "completed"}}) == "completed"
    assert rs._job_status({"job": "x"}) is None and rs._job_status([1]) is None


def test_codex_run_companion_cmd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ROADMAP_CODEX_CMD", "python  /x/fake.py")
    assert rs.codex_companion_cmd() == ["python", "/x/fake.py"]
    monkeypatch.delenv("ROADMAP_CODEX_CMD")
    cache = tmp_path / ".claude" / "plugins" / "cache" / "openai-codex" / "codex"
    for version in ("1.0.4", "1.0.10", "0.9.0"):
        script = cache / version / "scripts" / "codex-companion.mjs"
        script.parent.mkdir(parents=True)
        script.write_text("", encoding="utf-8")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(rs.Path, "home", classmethod(lambda cls: tmp_path))
    assert rs.codex_companion_cmd() == ["node", (cache / "1.0.10" / "scripts" / "codex-companion.mjs").as_posix()]
    # the cache sits under the Claude config folder, wherever CLAUDE_CONFIG_DIR puts it
    moved = tmp_path / "other config" / "plugins" / "cache" / "openai-codex" / "codex" / "2.0.0" / "scripts"
    moved.mkdir(parents=True)
    (moved / "codex-companion.mjs").write_text("", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other config"))
    assert rs.codex_companion_cmd() == ["node", (moved / "codex-companion.mjs").as_posix()]


@needs_git
def test_codex_run_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setenv("ROADMAP_CODEX_CMD", f"{sys.executable} {FAKE_COMPANION}")
    monkeypatch.setenv("FAKE_CODEX_MODE", "failed")
    home = make_repo(tmp_path)
    rs.save_state(_codex_slice(home))
    out = tmp_path / "codex-ui.md"
    proc = run_cli(home, "codex", "run", "ui", "--out", str(out), "--timeout-min", "1")
    assert proc.returncode == 0, proc.stdout
    payload = json.loads(proc.stdout)
    assert payload.pop("minutes") >= 1
    assert payload == {
        "status": "failed", "job": "task-fake01-abc123", "out": out.as_posix(), "reason": "job failed",
        "repeat": False, "adopted": False,
    }


def test_planner_codex_on_names_the_run_command() -> None:
    for part in ("codex run", "Bash", "15 minutes", "## Codex review", "codex: failed:"):
        assert part in rs.PLANNER_CODEX_ON, part
    assert "codex-rescue" not in rs.PLANNER_CODEX_ON
    # a Bash call stops at 10 minutes at most: the review runs in the background and the
    # planner reads the result file only after the completion notice
    for part in ("run_in_background: true", "completion notice", "<scratchpad>/codex-$id.md"):
        assert part in rs.PLANNER_CODEX_ON, part
    assert "it blocks" not in rs.PLANNER_CODEX_ON


def test_codex_prompt_line_in_the_planner_kickoff_names_the_slice(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    rs.apply_set(state, "slice", "ui", ["plan="])
    line = rs.planner_vars(state, tmp_path, "ui", date(2026, 10, 31))["codex_line"]
    assert "codex run ui --out <scratchpad>/codex-ui.md" in line and "$" not in line.replace("$HOME", "")


@pytest.mark.parametrize("value,ok", [
    ("folded 2, rejected 1", True), ("off", True), ("failed: timeout", True), ("failed: job failed", True),
    ("skipped", False), ("failed:", False), ("folded 2", False), ("on", False),
])
def test_parse_report_planner_codex_value(value: str, ok: bool) -> None:
    text = REPORTS["planner"].replace("- codex: folded 2, rejected 1", f"- codex: {value}")
    if ok:
        assert rs.parse_report(text, "planner")["codex"] == value
    else:
        with pytest.raises(rs.RoadmapError, match="codex"):
            rs.parse_report(text, "planner")


def test_plan_check_flags_codex_review_pending(tmp_path: Path) -> None:
    state = _codex_slice(tmp_path)
    result = rs.plan_check(state, tmp_path, "ui")
    assert result["ok"] is False and result["problems"] == ["codex review pending"]
    _write(tmp_path, "docs/plans/2026-10-31-ui.md", UI_HANDOFF + "\n## Codex review\n\n- folded: 1\n")
    assert rs.plan_check(state, tmp_path, "ui")["ok"] is True
    _write(tmp_path, "docs/plans/2026-10-31-ui.md", UI_HANDOFF)
    assert rs.plan_check(state, tmp_path, "ui")["ok"] is True, "no section: codex was off"


@needs_git
def test_report_planner_codex_failed_appends_a_log_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    report = tmp_path / "planner.md"
    report.write_text(
        REPORTS["planner"].replace("folded 2, rejected 1", "failed: status output not JSON"), encoding="utf-8"
    )
    proc = run_cli(home, "report", str(report), "--kind", "planner")
    assert proc.returncode == 0, proc.stdout
    assert json.loads(proc.stdout)["codex"] == "failed: status output not JSON"
    state = rs.load_state(home, None)
    assert state.sections["Log"].splitlines()[-1].endswith("codex failed ui: status output not JSON")
    screens = {s["id"]: s for s in rs.slice_screens(state)}
    assert screens["ui"]["codex_result"] == "failed: status output not JSON" and screens["api"]["codex_result"] == ""
    payload = rs.gather_status(home, None, None, use_gh=False)
    items = {s["id"]: s for s in payload["slices"]}
    assert items["ui"]["codex_result"] == "failed: status output not JSON" and items["api"]["codex_result"] == ""
    report.write_text(REPORTS["planner"], encoding="utf-8")
    assert run_cli(home, "report", str(report), "--kind", "planner").returncode == 0
    state = rs.load_state(home, None)
    assert {s["id"]: s for s in rs.slice_screens(state)}["ui"]["codex_result"] == "folded 2, rejected 1"


# --------------------------------------------------------------------------
# model reporting: the lead's checklist while building, the row after the report
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["lead", "planner"])
def test_parse_report_reads_an_optional_model_line(kind: str) -> None:
    _, keys = rs.REPORT_SPECS[kind]
    parsed = rs.parse_report(REPORTS[kind], kind)
    assert list(parsed) == list(keys) and parsed.get("model") is None, "absent: the keys stay exactly the spec's"
    with_model = REPORTS[kind].replace("- status:", "- model: opus-5-5\n- status:")
    parsed = rs.parse_report(with_model, kind)
    assert list(parsed) == [*keys, "model"] and parsed["model"] == "opus-5-5"


def test_parse_report_ignores_model_for_other_kinds() -> None:
    text = REPORTS["integrator"].replace("- status:", "- model: opus-5-5\n- status:")
    assert "model" not in rs.parse_report(text, "integrator")


def test_set_slice_model(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "slice", "api", ["model=sonnet-5-5"])
    rs.save_state(state)
    assert rs.slice_row(rs.load_state(tmp_path, None), "api")["model"] == "sonnet-5-5"


def test_checklist_model_reads_only_the_first_line(tmp_path: Path) -> None:
    checklist = tmp_path / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("model: opus-5-5\n# api\n- [ ] one\n", encoding="utf-8")
    assert rs.checklist_model(tmp_path, "api") == "opus-5-5"
    checklist.write_text("# api\nmodel: opus-5-5\n", encoding="utf-8")
    assert rs.checklist_model(tmp_path, "api") == ""
    assert rs.checklist_model(tmp_path / "gone", "api") == ""


@needs_git
def test_status_model_from_the_worktree_checklist_then_the_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    _write(home, "docs/plans/api.md", HANDOFF)
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api", "main")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api", "lead-id=lead-api",
                                         f"base-sha={git(home, 'rev-parse', 'main')}", "model=sonnet-5-5"])
    rs.save_state(state)
    _write(wt, "tasks/roadmap/api.md", "model: opus-5-5\n- [ ] one\n")
    items = {s["id"]: s for s in rs.gather_status(home, None, None, use_gh=False)["slices"]}
    assert items["api"]["status"] == "building" and items["api"]["model"] == "opus-5-5", "live, from the checklist"
    assert items["api"]["tasks"] == {"done": 0, "total": 1}, "the model line is not a task"
    assert items["ui"]["model"] == ""
    # the lead reports: the row keeps the model once the worktree is gone
    report = tmp_path / "lead.md"
    report.write_text(REPORT.replace("- status:", "- model: opus-5-5\n- status:"), encoding="utf-8")
    proc = run_cli(home, "report", str(report))
    assert proc.returncode == 0 and json.loads(proc.stdout)["model"] == "opus-5-5", proc.stdout
    assert rs.slice_row(rs.load_state(home, None), "api")["model"] == "opus-5-5"
    git(home, "worktree", "remove", "--force", str(wt))
    items = {s["id"]: s for s in rs.gather_status(home, None, None, use_gh=False)["slices"]}
    assert items["api"]["model"] == "opus-5-5"


@needs_git
def test_report_planner_model_lands_in_the_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    report = tmp_path / "planner.md"
    report.write_text(REPORTS["planner"].replace("- status:", "- model: fable-5-1\n- status:"), encoding="utf-8")
    assert run_cli(home, "report", str(report), "--kind", "planner").returncode == 0
    assert rs.slice_row(rs.load_state(home, None), "ui")["model"] == "fable-5-1"


def test_kickoffs_ask_for_the_model_line() -> None:
    lead = (rs.REFERENCES / "lead-kickoff.md").read_text(encoding="utf-8")
    plan = (rs.REFERENCES / "plan-kickoff.md").read_text(encoding="utf-8")
    assert "- model: <short id>" in lead and "- model: <short id>" in plan
    assert "model: <" in lead and "model: <" in plan
    assert "first line" in lead and "`model: <id>`" in lead


# --------------------------------------------------------------------------
# probe: deploy signals and the trunk recommendation
# --------------------------------------------------------------------------


def test_deploy_signals_each_kind(tmp_path: Path) -> None:
    assert rs.deploy_signals(tmp_path) == []
    for name in ("vercel.json", "netlify.toml", "fly.toml", "Procfile"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("on: push\njobs:\n  test: {}\n", encoding="utf-8")
    (workflows / "release.yml").write_text("jobs:\n  Deploy:\n    runs-on: x\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("API_KEY=\nPUBLIC_URL=\nSITE_URL=\nURL_BASE=\n", encoding="utf-8")
    assert rs.deploy_signals(tmp_path) == [
        "vercel.json", "netlify.toml", "fly.toml", "Procfile", ".github/workflows/release.yml",
        ".env.example PUBLIC_URL", ".env.example SITE_URL",
    ]


@needs_git
def test_gather_probe_recommends_dev_when_no_deploy_file_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No deploy file and no dev branch: main may still deploy through a hosting service's Git
    integration, so the probe recommends a dev trunk, in plain words."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    git(home, "tag", "dev")  # a tag named dev is no dev branch
    payload = rs.gather_probe(home, None)
    assert payload["deploy_signals"] == [] and payload["dev_branch_exists"] is False
    assert payload["trunk_recommendation"] == {
        "trunk": "dev",
        "reason": "no deploy file was found, but main may still deploy; on a dev trunk nothing reaches main until"
                  " /roadmap:done asks",
    }


@needs_git
def test_gather_probe_recommends_dev_when_main_deploys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    (home / "vercel.json").write_text("{}\n", encoding="utf-8")
    payload = rs.gather_probe(home, None)
    assert payload["deploy_signals"] == ["vercel.json"]
    recommendation = payload["trunk_recommendation"]
    assert recommendation["trunk"] == "dev" and "deploys" in recommendation["reason"]
    assert "vercel.json" in recommendation["reason"]


@needs_git
def test_gather_probe_recommends_dev_only_when_dev_is_ahead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    git(home, "branch", "dev")
    payload = rs.gather_probe(home, None)
    assert payload["dev_branch_exists"] is True and payload["trunk_recommendation"]["trunk"] == "main"
    assert "not ahead" in payload["trunk_recommendation"]["reason"]
    git(home, "checkout", "-q", "dev")
    git(home, "commit", "-q", "--allow-empty", "-m", "dev work")
    git(home, "checkout", "-q", "main")
    payload = rs.gather_probe(home, None)
    assert payload["trunk_recommendation"]["trunk"] == "dev" and "ahead" in payload["trunk_recommendation"]["reason"]
    assert payload["trunk_configured"] is False


@needs_git
def test_gather_probe_configured_trunk_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    (home / "vercel.json").write_text("{}\n", encoding="utf-8")
    assert rs.gather_probe(home, None)["trunk_recommendation"] == {"trunk": "dev", "reason": "configured"}
    git(home, "config", "roadmap.trunk", "main")
    assert rs.gather_probe(home, None)["trunk_recommendation"] == {"trunk": "main", "reason": "configured"}


# --------------------------------------------------------------------------
# board start opens the browser on a fresh start, never on a reuse
# --------------------------------------------------------------------------


def _browser_recorder(monkeypatch: pytest.MonkeyPatch, answer: Any = True) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []

    def fake_open(url: str, new: int = 0, autoraise: bool = True) -> bool:
        calls.append((url, new))
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(rs.webbrowser, "open", fake_open)
    monkeypatch.setenv("DISPLAY", ":0")  # on Linux a browser is tried only with a display
    return calls


def test_board_start_opens_the_browser_on_a_fresh_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROADMAP_NO_BROWSER")
    calls = _browser_recorder(monkeypatch)
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "999999"))
    spawned = _spy_on_popen(monkeypatch)
    try:
        result = rs.board_start(state, None)
        assert result == {"url": "http://127.0.0.1:5399/", "pid": 999999, "reused": False, "opened": True}
        assert calls == [("http://127.0.0.1:5399/", 2)], "a new tab, once"
    finally:
        _end_children(spawned)


def test_board_start_reused_never_opens_the_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROADMAP_NO_BROWSER")
    calls = _browser_recorder(monkeypatch)
    state = make_state(tmp_path)
    state.header["board-url"] = "http://127.0.0.1:5399/"
    state.header["board-pid"] = "4242"
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: True)
    monkeypatch.setattr(rs, "board_build_of", lambda url, slug, timeout=2.0: rs.board_build())
    assert rs.board_start(state, None) == {"url": "http://127.0.0.1:5399/", "pid": 4242, "reused": True, "opened": False}
    assert calls == []


def test_board_start_no_browser_env_skips_the_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _browser_recorder(monkeypatch)
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "999999"))
    spawned = _spy_on_popen(monkeypatch)
    try:
        assert rs.board_start(state, None)["opened"] is False and calls == []
        assert "browser" not in rs.load_state(tmp_path, None).sections["Log"]
    finally:
        _end_children(spawned)


@pytest.mark.parametrize("answer", [False, "raise"])
def test_board_start_browser_failure_is_logged_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    monkeypatch.delenv("ROADMAP_NO_BROWSER")
    _browser_recorder(monkeypatch, rs.webbrowser.Error("no runnable browser") if answer == "raise" else answer)
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "999999"))
    spawned = _spy_on_popen(monkeypatch)
    try:
        result = rs.board_start(state, None)
        assert result["opened"] is False and result["reused"] is False
        saved = rs.load_state(tmp_path, None)
        assert saved.header["board-url"] == "http://127.0.0.1:5399/", "the board still started"
        assert saved.sections["Log"].splitlines()[-1].split(" ", 3)[3].startswith("board did not open in the browser")
    finally:
        _end_children(spawned)


@pytest.mark.parametrize("system, display, tried", [
    ("linux", {}, False), ("linux", {"DISPLAY": ":0"}, True), ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, True),
    ("darwin", {}, True), ("win32", {}, True),
], ids=["linux-headless", "linux-x11", "linux-wayland", "macos", "windows"])
def test_board_start_opens_no_console_browser_on_headless_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str, display: dict[str, str], tried: bool
) -> None:
    """Without a display a Linux browser is a console one that holds the terminal: never started."""
    monkeypatch.delenv("ROADMAP_NO_BROWSER")
    calls = _browser_recorder(monkeypatch)
    for key in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(key, raising=False)
    for key, value in display.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(rs.doctor, "platform", lambda: system)
    state = make_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_SCRIPT", _board_script(tmp_path, "999999"))
    spawned = _spy_on_popen(monkeypatch)
    try:
        result = rs.board_start(state, None)
        assert result["opened"] is tried and bool(calls) is tried
        log = rs.load_state(tmp_path, None).sections["Log"]
        if not tried:
            assert log.splitlines()[-1].split(" ", 3)[3].startswith(
                "board did not open in the browser: no browser answered")
    finally:
        _end_children(spawned)


@needs_git
def test_board_start_opens_at_intake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    assert run_cli(home, "init", "demo", "--home", str(home), "--from", str(triage), "--status", "intake").returncode == 0
    state = rs.load_state(home, "demo")
    assert state.header["status"] == "intake"
    started: dict[str, Any] = {}
    try:
        proc = run_cli(home, "board", "start")
        assert proc.returncode == 0, proc.stdout
        started = json.loads(proc.stdout)
        assert started["reused"] is False and started["opened"] is False, "ROADMAP_NO_BROWSER is set"
        assert rs.board_alive(started["url"], "demo") is True
        again = json.loads(run_cli(home, "board", "start").stdout)
        assert again["reused"] is True and again["opened"] is False
    finally:
        if started:
            assert json.loads(run_cli(home, "board", "stop").stdout) == {"stopped": True}


# --------------------------------------------------------------------------
# intake pills and the payload's new fields
# --------------------------------------------------------------------------


@pytest.mark.parametrize("the_row,the_facts,expected", [
    (row(), facts(intake=True, context_settled=False), "discussing"),
    (row(), facts(intake=True, context_settled=True), "settled"),
    (row(lane="parked"), facts(intake=True, context_settled=False), "parked"),
    (row(), facts(intake=False, context_settled=False), "triaged"),
])
def test_derive_status_at_intake(the_row: dict[str, str], the_facts: dict[str, Any], expected: str) -> None:
    assert rs.derive_status(the_row, the_facts) == expected


@pytest.mark.parametrize("body,settled", [
    ("", True),
    ("Settled: REST only.\nOpen questions: none. I have everything.", True),
    ("Settled: one page.\nOpen questions:\n  1. Tabs or pills?", False),
    ("Settled: one page.\nOpen questions:\n  1. Tabs or pills?\nAnswers:\n  1. tabs", True),
])
def test_context_settled(body: str, settled: bool) -> None:
    assert rs.context_settled(body) is settled


@needs_git
def test_status_at_intake_discussing_until_answered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0].update(context="Settled: REST only.", open_questions=[])
    triage["slices"][1].update(context="Settled: one page.", open_questions=["Tabs or pills? Recommended: tabs."])
    source = tmp_path / "triage.json"
    source.write_text(json.dumps(triage), encoding="utf-8")
    assert run_cli(home, "init", "demo", "--home", str(home), "--from", str(source), "--status", "intake").returncode == 0
    payload = rs.gather_status(home, None, None, use_gh=False)
    statuses = {s["id"]: s["status"] for s in payload["slices"]}
    assert statuses == {"api": "settled", "ui": "discussing", "docs": "parked"}
    assert payload["counts"]["settled"] == 1 and payload["counts"]["discussing"] == 1
    answers = tmp_path / "answers.txt"
    answers.write_text("1. tabs\n", encoding="utf-8")
    assert run_cli(home, "context", "answer", "ui", "--from", str(answers)).returncode == 0
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert {s["id"]: s["status"] for s in payload["slices"]}["ui"] == "settled"
    assert run_cli(home, "set", "header", "status=setup").returncode == 0
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert {s["id"]: s["status"] for s in payload["slices"]}["ui"] == "triaged", "the pills are intake's only"


@needs_git
def test_open_questions_without_context_survive_init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    triage = json.loads(json.dumps(TRIAGE))
    triage["slices"][0].pop("context", None)
    triage["slices"][0]["open_questions"] = ["REST or GraphQL? Recommended: REST."]
    source = tmp_path / "triage.json"
    source.write_text(json.dumps(triage), encoding="utf-8")
    assert run_cli(home, "init", "demo", "--home", str(home), "--from", str(source), "--status", "intake").returncode == 0
    payload = rs.gather_status(home, None, None, use_gh=False)
    statuses = {s["id"]: s["status"] for s in payload["slices"]}
    assert statuses["api"] == "discussing" and statuses["ui"] == "settled"
    answers = tmp_path / "answers.txt"
    answers.write_text("1. REST\n", encoding="utf-8")
    assert run_cli(home, "context", "answer", "api", "--from", str(answers)).returncode == 0
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert {s["id"]: s["status"] for s in payload["slices"]}["api"] == "settled"


@needs_git
def test_status_payload_carries_tune_round_home_created_you_path_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path, "--status", "intake")
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert payload["tune_round"] == 0 and payload["home_created"] is False
    assert payload["main_branch"] == rs._you_trunks(home)[1] == "main", "the main the Close lines name"
    assert payload["you_path"] == (home / "docs" / "roadmap" / "demo.you.md").resolve().as_posix()
    assert payload["marker"] == {"slug": "demo", "status": "intake", "home": home.resolve().as_posix()}
    assert run_cli(home, "set", "header", "tune-round=2", "home-created=yes").returncode == 0
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert payload["tune_round"] == 2 and payload["home_created"] is True
    rs.marker_clear(home)
    assert rs.gather_status(home, None, None, use_gh=False)["marker"] is None
    items = {s["id"]: s for s in payload["slices"]}
    assert {"description", "model", "tunes", "codex_result"} <= set(items["api"])


# --------------------------------------------------------------------------
# preflight and release: auto, ask, user
# --------------------------------------------------------------------------

UNSAFE_FIX_RE = re.compile(r"\bstash\b|\breset\b|checkout --|\bclean\b|--force|(?:^|\s)-f(?:\s|$)|rebase|\s\+\S")


def _commit_state(home: Path, push: bool = True) -> None:
    git(home, "add", "docs")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    if push:
        git(home, "push", "-q", "origin", "dev:dev")


def _rows(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["name"]: c for c in report["checks"]}


def _all_commands(report: dict[str, Any]) -> list[str]:
    return [cmd for c in report["checks"] if "fix" in c for cmd in c["fix"]["commands"]]


def _fix_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setenv("GITSTATE_NO_GH", "1")
    monkeypatch.setenv("GITSTATE_NO_FETCH", "1")
    home = make_repo(tmp_path, trunk="dev")
    make_state(home)
    _commit_state(home)
    return home


def _preflight(home: Path) -> dict[str, Any]:
    return rs.preflight(home, rs.load_state(home, None), rs.gather_status(home, None, None, use_gh=True))


def test_unsafe_fix_reason() -> None:
    for bad in ("git stash", "git reset --hard HEAD~1", "git clean -fd", "git rebase origin/dev", "git checkout -- a.txt",
                "git push --force origin dev", "git push -f origin dev", "git push origin +dev:dev",
                "git pull --rebase", "git -C x reset HEAD", "git push --force-with-lease",
                # an allow-list: global options, other subcommands and flags are refused too
                "git --no-pager stash", "git -c alias.x='reset --hard' x", "git -C . switch dev", "git checkout .",
                "git restore a.txt", "git switch --discard-changes dev", "git switch -f dev", "git switch -C dev",
                "git push origin :dev", "git push --delete origin dev", "git fetch --prune origin", "git pull",
                "git merge --abort", "git merge -X theirs origin/dev", "rm -rf docs", "",
                f"python {rs.SCRIPT_PATH.as_posix()} set header status=planning",  # not this interpreter
                f"{Path(sys.executable).as_posix()} {rs.SCRIPT_PATH.as_posix()} set header status=released",
                f"{Path(sys.executable).as_posix()} other/roadmap_state.py set header status=planning"):
        assert rs.unsafe_fix_reason(bad), bad
        with pytest.raises(rs.RoadmapError, match="refusing a fix"):
            rs.make_fix("auto", [bad], ".", "n")
    # everything the fixes build passes
    for good in ("git switch dev", "git pull --ff-only", "git fetch origin dev:dev", "git push origin dev:dev",
                 "git merge --no-edit origin/dev", "git switch feature/clean-up",
                 "git merge --no-ff -m 'Merge main into dev' origin/main", "git fetch origin main:main",
                 f"{Path(sys.executable).as_posix()} {rs.SCRIPT_PATH.as_posix()} set header status=planning"):
        assert rs.unsafe_fix_reason(good) is None, good
    assert rs.make_fix("user", ["git switch dev"], ".", "n")["commands"] == [], "a user fix runs nothing"
    refused = rs._run_fix_command("git --no-pager stash", Path("."))
    assert refused.returncode == 1 and refused.stderr.startswith("refused: git global option")


@needs_git
def test_preflight_fixes_off_trunk_and_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    # origin/dev one commit ahead of local dev; home on a feature branch with two unpushed commits
    git(home, "commit", "-q", "--allow-empty", "-m", "on dev")
    git(home, "push", "-q", "origin", "dev:dev")
    git(home, "checkout", "-q", "-b", "feature/x", "HEAD~1")
    git(home, "branch", "-f", "dev", "feature/x")
    for n in (1, 2):
        git(home, "commit", "-q", "--allow-empty", "-m", f"work {n}")
    rows = _rows(_preflight(home))
    assert rows["on_trunk"]["fix"] == {
        "kind": "auto", "commands": ["git switch dev"], "cwd": home.as_posix(),
        "note": "tree clean; feature/x keeps its 2 unpushed commits",
    }
    assert rows["trunk_synced"]["fix"]["kind"] == "auto"
    assert rows["trunk_synced"]["fix"]["commands"] == ["git fetch origin dev:dev"], "dev is not checked out yet"
    assert rows["clean"]["ok"] is True and "fix" not in rows["clean"]
    assert rows["gh"]["fix"]["kind"] == "user" and rows["gh"]["fix"]["commands"] == []
    assert all(c["ok"] or "fix" in c for c in rows.values()), "every failing row carries a fix"
    out = run_cli(home, "preflight", "--fix", "auto")
    assert out.returncode == 0, out.stdout + out.stderr
    payload = json.loads(out.stdout)
    assert {f["name"] for f in payload["fixed"]} >= {"trunk_synced", "on_trunk", "wave_planned"}, payload
    assert payload["failed"] == []
    after = _rows(payload)
    assert after["on_trunk"]["ok"] and after["trunk_synced"]["ok"]
    assert git(home, "rev-parse", "dev") == git(home, "rev-parse", "origin/dev")
    assert git(home, "rev-list", "--count", "dev..feature/x") == "2", "the feature branch keeps its commits"
    state = rs.load_state(home, None)
    log = state.sections["Log"]
    assert "preflight fixed: on_trunk — tree clean; feature/x keeps its 2 unpushed commits" in log
    assert "preflight fixed: trunk_synced — behind origin/dev by 1" in log
    assert state.header["status"] == "planning", "wave_planned's fix ran"


@needs_git
def test_preflight_trunk_ahead_and_diverged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    state = rs.load_state(home, None)
    rs.append_log(state, "bookkeeping")
    rs.save_state(state)
    _commit_state(home, push=False)
    fix = _rows(_preflight(home))["trunk_synced"]["fix"]
    assert fix == {"kind": "auto", "commands": ["git push origin dev:dev"], "cwd": home.as_posix(),
                   "note": "1 unpushed commits, each roadmap bookkeeping: push them"}
    _write(home, "docs/wiki/entities/orders.md", "TLDR: x\n")
    git(home, "add", "docs/wiki")
    git(home, "commit", "-q", "-m", "Compile api orders-notes")
    assert _rows(_preflight(home))["trunk_synced"]["fix"]["kind"] == "auto", "a librarian commit is bookkeeping"
    git(home, "commit", "-q", "--allow-empty", "-m", "Fix the parser")
    fix = _rows(_preflight(home))["trunk_synced"]["fix"]
    assert fix["kind"] == "ask" and "Fix the parser" in fix["note"] and "Update roadmap demo" in fix["note"]
    # diverged: origin moved too
    other = tmp_path / "clone2"
    subprocess.run(["git", "clone", "-q", "-b", "dev", str(tmp_path / "origin.git"), str(other)], check=True, capture_output=True)
    git(other, "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "elsewhere")
    git(other, "push", "-q", "origin", "dev:dev")
    git(home, "fetch", "-q", "origin")
    fix = _rows(_preflight(home))["trunk_synced"]["fix"]
    assert fix["kind"] == "ask" and fix["commands"] == ["git merge --no-edit origin/dev", "git push origin dev:dev"]
    assert "diverged" in fix["note"] and "Fix the parser" in fix["note"]
    git(home, "checkout", "-q", "-b", "feature/y")
    fix = _rows(_preflight(home))["trunk_synced"]["fix"]
    assert fix["kind"] == "user" and fix["commands"] == []
    git(home, "checkout", "-q", "dev")
    # --fix ask after the user's yes: the merge and the push run
    out = json.loads(run_cli(home, "preflight", "--fix", "ask").stdout)
    assert [f["name"] for f in out["fixed"]] == ["trunk_synced"] and _rows(out)["trunk_synced"]["ok"], out


@needs_git
def test_preflight_dirty_rows_ask_or_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    git(home, "checkout", "-q", "-b", "feature/z")
    (home / "notes.txt").write_text("mine\n", encoding="utf-8")
    rows = _rows(_preflight(home))
    assert rows["on_trunk"]["fix"]["kind"] == "ask" and "notes.txt" in rows["on_trunk"]["fix"]["note"]
    assert rows["clean"]["fix"] == {"kind": "user", "commands": [], "cwd": home.as_posix(),
                                     "note": "commit or move these paths: notes.txt"}
    out = json.loads(run_cli(home, "preflight", "--fix", "auto").stdout)
    assert "on_trunk" not in [f["name"] for f in out["fixed"]], "auto never runs an ask fix"
    assert git(home, "branch", "--show-current") == "feature/z"
    out = json.loads(run_cli(home, "preflight", "--fix", "ask").stdout)
    assert [f["name"] for f in out["fixed"]] == ["on_trunk"] and git(home, "branch", "--show-current") == "dev"
    assert (home / "notes.txt").read_text(encoding="utf-8") == "mine\n", "the change came along"
    for command in _all_commands(_preflight(home)):
        assert not UNSAFE_FIX_RE.search(command), command


def _merge_reader(other: Path, state: rs.State) -> None:
    wt = rs.worktree_path(other, "reader")
    base = git(other, "rev-parse", "origin/dev")
    git(other, "worktree", "add", "-q", wt.as_posix(), "-b", "feature/reader", base)
    (wt / "r.txt").write_text("r", encoding="utf-8")
    git(wt, "add", "."); git(wt, "commit", "-q", "-m", "reader")
    git(other, "merge", "-q", "--no-ff", "feature/reader", "-m", "merge"); git(other, "push", "-q", "origin", "dev:dev")
    rs.apply_set(state, "slice", "reader", [f"worktree={wt.as_posix()}", "branch=feature/reader", f"base-sha={base}"])
    rs.save_state(state)


@needs_git
def test_preflight_repo_row_fix_and_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    home, other, state = _two_repo_state(tmp_path, monkeypatch, reader_deps=())
    monkeypatch.setattr(rs, "gh_ready", lambda root: True)
    git(other, "checkout", "-q", "-b", "feature/side")
    git(other, "commit", "-q", "--allow-empty", "-m", "side work")
    row = _rows(_preflight(home))["repo oth"]
    assert row["ok"] is False
    assert row["fix"] == {
        "kind": "auto", "commands": ["git switch dev", "git pull --ff-only"], "cwd": other.as_posix(),
        "note": "tree clean; feature/side keeps its 1 unpushed commits",
    }
    (other / "wip.txt").write_text("w", encoding="utf-8")
    fix = _rows(_preflight(home))["repo oth"]["fix"]
    assert fix["kind"] == "ask" and "wip.txt" in fix["note"] and fix["commands"] == ["git switch dev", "git pull --ff-only"]
    # a fault only the user can fix makes the whole row user, and nothing partial runs
    git(other, "branch", "-f", "dev", "feature/side")  # dev now one unpushed commit ahead of origin/dev
    fix = _rows(_preflight(home))["repo oth"]["fix"]
    assert fix["kind"] == "user" and fix["commands"] == [] and "ahead of origin/dev" in fix["note"]
    git(other, "branch", "-f", "dev", "origin/dev")
    (other / "wip.txt").unlink()
    # every slice of oth merged: no row, whatever branch its home is on
    git(other, "checkout", "-q", "dev")
    _merge_reader(other, rs.load_state(home, None))
    git(other, "checkout", "-q", "feature/side")
    payload = rs.gather_status(home, None, None, use_gh=True)
    assert {s["id"]: s["status"] for s in payload["slices"]}["reader"] == "merged"
    assert "repo oth" not in _rows(rs.preflight(home, rs.load_state(home, None), payload))


def _gate_payload(*slices: tuple[str, str, bool]) -> dict[str, Any]:
    return {"slices": [{"id": sid, "lane": "repo", "wave": "1", "status": st, "deps_merged": deps} for sid, st, deps in slices]}


def test_gates_row_fails_only_when_the_whole_wave_is_held(tmp_path: Path) -> None:
    state = make_state(tmp_path)  # keys (slice) blocks api
    ok, detail = rs._gates_check(state, _gate_payload(("api", "planned", True), ("ui", "planned", True)))
    assert ok is True and detail == "keys blocks api; free to dispatch: ui (advisory open: infra)"
    ok, detail = rs._gates_check(state, _gate_payload(("api", "planned", True), ("ui", "queued", False)))
    assert ok is False and detail == "keys blocks api (advisory open: infra)"
    state.gates.append(rs._blank_gate(id="host", title="Host", kind="slice", blocks="ui"))
    ok, detail = rs._gates_check(state, _gate_payload(("api", "planned", True), ("ui", "planned", True)))
    assert ok is False and "keys blocks api" in detail and "host blocks ui" in detail
    ok, _ = rs._gates_check(state, _gate_payload(("api", "merged", True), ("ui", "building", True)))
    assert ok is True, "nothing left to dispatch: the gates hold nothing back"


def _advance_main(home: Path, name: str, text: str) -> None:
    """One commit on origin/main that dev lacks; local main stays behind it."""
    git(home, "checkout", "-q", "main")
    (home / name).write_text(text, encoding="utf-8")
    git(home, "add", name)
    git(home, "commit", "-q", "-m", f"hotfix {name}")
    git(home, "push", "-q", "origin", "main")
    git(home, "checkout", "-q", "dev")
    git(home, "branch", "-f", "main", "main~1")


@needs_git
def test_release_fixes_main_behind_and_ahead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    _advance_main(home, "hotfix.txt", "fix\n")
    report = json.loads(run_cli(home, "release-fixes").stdout)
    rows = _rows(report)
    assert rows["trunk_synced"]["ok"] is True
    assert rows["main_synced"]["fix"]["kind"] == "auto"
    assert rows["main_synced"]["fix"]["commands"] == ["git fetch origin main:main"], "main is checked out nowhere"
    merge = rows["main_ahead_of_trunk"]["fix"]
    assert merge["kind"] == "auto" and merge["cwd"] == home.as_posix()
    assert merge["commands"] == ["git merge --no-ff -m 'Merge main into dev' origin/main", "git push origin dev:dev"]
    assert git(home, "status", "--porcelain") == "" and not (home / "hotfix.txt").exists(), "the probe left home as it was"
    out = json.loads(run_cli(home, "release-fixes", "--fix", "auto").stdout)
    assert [f["name"] for f in out["fixed"]] == ["main_synced", "main_ahead_of_trunk"] and out["failed"] == [], out
    assert out["ok"] is True
    assert git(home, "log", "-1", "--format=%s", "origin/dev") == "Merge main into dev"
    assert git(home, "rev-parse", "main") == git(home, "rev-parse", "origin/main")
    for command in _all_commands(report):
        assert not UNSAFE_FIX_RE.search(command), command


@needs_git
def test_release_fixes_conflict_leaves_home_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    _advance_main(home, "README.md", "main says\n")
    (home / "README.md").write_text("dev says\n", encoding="utf-8")
    git(home, "commit", "-q", "-am", "dev readme")
    git(home, "push", "-q", "origin", "dev:dev")
    head = git(home, "rev-parse", "HEAD")
    fix = _rows(json.loads(run_cli(home, "release-fixes").stdout))["main_ahead_of_trunk"]["fix"]
    assert fix["kind"] == "user" and fix["commands"] == [] and "conflicts: README.md" in fix["note"]
    assert git(home, "rev-parse", "HEAD") == head and git(home, "status", "--porcelain") == ""
    assert (home / "README.md").read_text(encoding="utf-8") == "dev says\n"
    assert not (home / ".git" / "MERGE_HEAD").exists()


@needs_git
def test_release_fixes_pull_the_main_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    _advance_main(home, "hotfix.txt", "fix\n")
    main_wt = tmp_path / "main-checkout"
    git(home, "worktree", "add", "-q", main_wt.as_posix(), "main")
    fix = _rows(rs.release_fixes(home, "demo"))["main_synced"]["fix"]
    assert fix == {"kind": "auto", "commands": ["git pull --ff-only"], "cwd": main_wt.as_posix(),
                   "note": f"main checkout {main_wt.as_posix()} behind origin/main by 1; tree clean: a fast-forward"}
    (main_wt / "local.txt").write_text("l", encoding="utf-8")
    fix = _rows(rs.release_fixes(home, "demo"))["main_synced"]["fix"]
    assert fix["kind"] == "ask" and "local.txt" in fix["note"]


@needs_git
def test_release_pending_in_locate_and_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    state = rs.load_state(home, None)
    state.header["status"] = "released"
    rs.save_state(state)
    _commit_state(home)  # the close commit, pushed; origin/main does not have it yet
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["release_pending"] is True and found["release_pending_commits"] == 2
    assert rs.gather_status(home, None, None, use_gh=False)["release_pending"] is True
    git(home, "push", "-q", "origin", "dev:main")  # the release merge happened
    found = json.loads(run_cli(home, "locate").stdout)
    assert found["release_pending"] is False and found["release_pending_commits"] == 0
    # a trunk that is main has no release: never pending
    plain = make_repo(tmp_path / "plain")
    st = make_state(plain)
    st.header["status"] = "released"
    rs.save_state(st)
    assert rs.release_pending_facts(plain, "released") == {"release_pending": False, "release_pending_commits": 0}


# --------------------------------------------------------------------------
# merge, release and close edge cases
# --------------------------------------------------------------------------


def test_rename_slice_rewrites_ready_when(tmp_path: Path) -> None:
    state = make_state(tmp_path)
    rs.apply_set(state, "gate", "infra", ["ready-when=merged:api,ui"])
    state.gates.append(rs._blank_gate(id="rel", title="Release", kind="release", **{"ready-when": "status:merged"}))
    rs.rename_slice(state, "api", "api-r2")
    assert rs.gate_row(state, "infra")["ready-when"] == "merged:api-r2,ui"
    assert rs.gate_row(state, "rel")["ready-when"] == "status:merged"
    rs.save_state(state)
    assert rs.gate_row(rs.load_state(tmp_path, None), "infra")["ready-when"] == "merged:api-r2,ui", "the file still loads"


@needs_git
@pytest.mark.parametrize("cell", ["home", "main", "ancestor"])
def test_remove_worktrees_never_touches_home_or_the_main_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cell: str,
) -> None:
    """A `worktree` cell naming home, the main checkout or an ancestor of either is refused before
    any process stop or `git worktree remove`, registered or not."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path)  # every target lies under the root: the protected guard decides
    main = make_repo(tmp_path, trunk="dev", name="repo")
    git(main, "checkout", "-q", "main")
    home = tmp_path / "worktrees" / "repo-dev"
    git(main, "worktree", "add", "-q", home.as_posix(), "dev")
    state = make_state(home)
    _commit_state(home)
    base = _merged_worktree(home, tmp_path / "worktrees" / "repo-api", "feature/api", "api")
    target = {"home": home, "main": main, "ancestor": tmp_path / "worktrees"}[cell]
    rs.apply_set(state, "slice", "api", [f"worktree={target.as_posix()}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: pytest.fail("no process lookup for a protected path"))
    monkeypatch.setattr(rs, "_remove_worktree", lambda path, root: pytest.fail("no git worktree remove"))
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    labelled = home if cell != "main" else main
    label = "main checkout" if cell == "main" else "home"
    assert result["skipped"] == [{"path": target.as_posix(), "reason": f"protected: it is or contains the {label} {labelled.as_posix()}"}]
    assert result["removed"] == [] and (home / "README.md").is_file() and (main / "README.md").is_file()
    listed = rs.gs.parse_worktrees(git(main, "worktree", "list", "--porcelain"))
    assert any(rs.gs._same_path(Path(e["path"]), home) for e in listed), "home is still registered"


@needs_git
def test_release_fixes_main_merge_asks_while_the_trunk_has_unpushed_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    _advance_main(home, "hotfix.txt", "fix\n")
    git(home, "commit", "-q", "--allow-empty", "-m", "Work waiting for a yes")
    rows = _rows(rs.release_fixes(home, "demo"))
    assert rows["trunk_synced"]["fix"]["kind"] == "ask"
    merge = rows["main_ahead_of_trunk"]["fix"]
    assert merge["kind"] == "ask" and "the push sends its unpushed commits too" in merge["note"]
    out = json.loads(run_cli(home, "release-fixes", "--fix", "auto").stdout)
    assert "main_ahead_of_trunk" not in [f["name"] for f in out["fixed"]]
    assert git(home, "rev-list", "--count", "origin/dev..dev") == "1", "nothing pushed without a yes"


def test_next_block_at_released_opens_in_the_main_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = make_state(tmp_path)
    state.header.update({"status": "released", "home-created": "yes"})
    monkeypatch.setattr(rs, "main_checkout", lambda home: Path("C:/repo"))
    text = rs.next_block(state, tmp_path, {"next_command": "none"})
    assert text.splitlines()[0] == "Next, in a clean session: /clear here, or a new session in C:/repo", text
    state.header["home-created"] = "no"
    home = Path(state.header["home"]).as_posix()
    assert rs.next_block(state, tmp_path, {"next_command": "none"}).splitlines()[0].endswith(f"session in {home}")


def test_next_block_at_merged_is_an_either_or_with_folder_and_command_on_their_own_lines(tmp_path: Path) -> None:
    """Merged, intake made home (trunk dev): one opening line, then tune or done, never one
    after the other. Each choice names its folder first, then the command, each on a labelled
    line of its own, and the folder ends its line, so a long path can no longer break inside
    parentheses. /roadmap:done goes to the main checkout (the close removes home), so its choice
    names no home."""
    state = make_state(tmp_path)
    state.header.update({"status": "merged", "home-created": "yes"})
    home = Path(state.header["home"]).as_posix()
    payload = {"next_command": "/roadmap:done", "trunk": "dev", "main_branch": "main", "main_checkout": "C:/main"}
    text = rs.next_block(state, tmp_path, payload)
    assert text.splitlines() == [
        "The work is merged into the trunk dev. Choose one of these two:",
        "Either improve it: one more round of fixes to what this roadmap built, on the same board, ending back here.",
        f"  Folder ({CLOSE_NOTE}): {home}",
        "  Type: /roadmap:tune",
        "",
        "Or release and close: asks once, then releases the trunk dev to main (this may deploy your live site) and closes the roadmap.",
        f"  Folder ({CLOSE_NOTE}): C:/main",
        "  Type: /roadmap:done",
    ], text
    done_choice = text.split("\n\n")[1]
    assert home not in done_choice, "done never goes to the home it removes"
    # a ready user gate: under both choices, after a blank line, never inside the second one
    you = f"{home}/docs/roadmap/demo.you.md"
    lines = rs.next_block(state, tmp_path, {**payload, "gates_ready": ["infra"], "you_path": you}).splitlines()
    assert lines[-3:] == ["  Type: /roadmap:done", "", f"Yours first: Infra repo trunk — {you}"], lines


def test_close_choices_never_say_here(tmp_path: Path) -> None:
    """The skills print the block from home, whatever folder the session is in (/roadmap:done
    finishing a run from the main checkout, /roadmap:status from another checkout), so no
    Folder line may say "here": each carries the one note that is true from any folder."""
    state = make_state(tmp_path)
    state.header.update({"status": "merged", "home-created": "yes"})
    main = tmp_path / "main"
    main.mkdir()
    payload = {"next_command": "/roadmap:done", "trunk": "dev", "main_branch": "main", "main_checkout": main.as_posix()}
    for root in (tmp_path, main, tmp_path / "other"):
        lines = rs.next_block(state, root, payload).splitlines()
        folders = [line for line in lines if line.startswith("  Folder (")]
        assert len(folders) == 2 and all(line.startswith(f"  Folder ({CLOSE_NOTE}): ") for line in folders), lines
        assert not any(re.search(r"\bhere\b", line) for line in folders), folders


@pytest.mark.parametrize("created", ["yes", "no"])
@pytest.mark.parametrize("trunk", ["dev", "main"])
@pytest.mark.parametrize("ready", [[], ["infra"]])
def test_next_block_at_merged_every_case(tmp_path: Path, created: str, trunk: str, ready: list[str]) -> None:
    """Every merged case: two choices, Either then Or, each with its folder line before its command line; done
    from the main checkout only when intake made home; no release or deploy promised when the
    trunk is main; about ten lines."""
    state = make_state(tmp_path)
    state.header.update({"status": "merged", "home-created": created})
    home = Path(state.header["home"]).as_posix()
    main_co = (tmp_path.parent / "elsewhere" / "main-checkout").as_posix()  # never under home
    you = f"{home}/docs/roadmap/demo.you.md"
    payload = {"next_command": "/roadmap:done", "trunk": trunk, "main_branch": "main", "main_checkout": main_co,
               "gates_ready": ready, "you_path": you}
    lines = rs.next_block(state, tmp_path, payload).splitlines()
    done_from = main_co if created == "yes" else home
    want = _close_block(home, done_from, trunk)
    want += ["", f"Yours first: Infra repo trunk — {you}"] if ready else []
    assert lines == want, lines
    labelled = [line.strip().split(" ")[0] for line in lines if line.startswith("  ")]
    assert labelled == ["Folder", "Type:", "Folder", "Type:"], lines
    assert [line for line in lines if line.startswith("  Type: ")] == ["  Type: /roadmap:tune", "  Type: /roadmap:done"]
    assert sum(line.startswith("Either ") for line in lines) == 1 and sum(line.startswith("Or ") for line in lines) == 1
    tune_choice, done_choice = "\n".join(lines).split("\n\n")[:2]
    assert (main_co in done_choice) is (created == "yes") and (main_co not in tune_choice)
    if created == "yes":
        assert home not in done_choice
    if trunk == "main":
        said = (lines[0] + " " + done_choice).lower()
        assert not any(word in said for word in ("release", "deploy", "push")), said
    assert len(want) - (2 if ready else 0) <= 8


def test_no_hand_off_line_ends_in_an_empty_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every status, home made by intake or not, trunk main or not, a gate ready or not, the
    payload's main checkout given or empty: each folder line is a non-empty absolute path and
    no line ends where a folder should follow."""
    state = make_state(tmp_path)
    fallback = (tmp_path / "fallback-main").resolve()
    monkeypatch.setattr(rs, "main_checkout", lambda home: fallback)
    seen = 0
    for status, command in [("intake", "/roadmap:setup"), ("running", "/roadmap:run"), ("running", "/roadmap:done"),
                            ("tuning", "/roadmap:run"), ("merged", "/roadmap:done"), ("released", "none")]:
        for created in ("yes", "no"):
            for trunk in ("dev", "main"):
                for ready in ([], ["infra"]):
                    for main_co in ((tmp_path / "main").as_posix(), ""):
                        state.header.update({"status": status, "home-created": created})
                        payload = {"next_command": command, "trunk": trunk, "main_branch": "main",
                                   "main_checkout": main_co, "gates_ready": ready}
                        text = rs.next_block(state, tmp_path, payload)
                        for line in text.splitlines():
                            bare = line.rstrip()
                            assert not bare.endswith((" from", " in", "(")) and bare.strip() != ")", (status, text)
                            assert "()" not in bare and "( " not in bare, (status, text)
                        folders = [line.split("): ", 1)[1] if "): " in line else "" for line in text.splitlines()
                                   if line.startswith("  Folder")]
                        folders += [line.rsplit(" session in ", 1)[1] for line in text.splitlines()
                                    if line.startswith("Next, in ")]
                        for folder in folders:
                            assert folder and folder != "." and Path(folder).is_absolute(), (status, folder, text)
                        seen += len(folders)
    assert seen, "every case names its folders"


def test_main_checkout_is_never_empty(tmp_path: Path) -> None:
    """Outside git (no common dir) main_checkout falls back to the folder itself, resolved."""
    folder = tmp_path / "not-a-repo"
    folder.mkdir()
    got = rs.main_checkout(folder)
    assert got == folder.resolve() and got.is_absolute() and got.as_posix() not in ("", ".")


def test_next_block_header_unchanged_for_the_other_statuses(tmp_path: Path) -> None:
    """Every status but the close keeps the one-folder header, home made by intake or not."""
    state = make_state(tmp_path)
    home = Path(state.header["home"]).as_posix()
    head = f"Next, in a clean session: /clear here, or a new session in {home}"
    cases = [
        ("intake", "no", {"next_command": "/roadmap:setup"}),
        ("running", "yes", {"next_command": "/roadmap:run"}),
        ("tuning", "yes", {"next_command": "/roadmap:run"}),
        ("released", "no", {"next_command": "none"}),
    ]
    for status, created, payload in cases:
        state.header.update({"status": status, "home-created": created})
        assert rs.next_block(state, tmp_path, payload).splitlines()[0] == head, (status, created)


@needs_git
def test_kickoff_next_at_merged_from_a_worktree_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real worktree home intake made (trunk dev), through the CLI: tune names home, done names
    the main checkout, both as absolute paths on lines of their own."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    main = make_repo(tmp_path)
    home = tmp_path / "worktrees" / "app-dev"
    git(main, "worktree", "add", "-q", "-b", "dev", str(home))
    git(main, "config", "roadmap.trunk", "dev")
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=merged", "home-created=yes").returncode == 0
    out = run_cli(home, "kickoff", "next")
    assert out.returncode == 0, out.stdout
    lines = json.loads(out.stdout)["text"].splitlines()
    home_posix, main_posix = home.resolve().as_posix(), main.resolve().as_posix()
    assert lines[0] == "The work is merged into the trunk dev. Choose one of these two:", lines
    assert lines[2:4] == [f"  Folder ({CLOSE_NOTE}): {home_posix}", "  Type: /roadmap:tune"], lines
    assert lines[5].startswith("Or release and close:"), lines
    assert lines[6:8] == [f"  Folder ({CLOSE_NOTE}): {main_posix}", "  Type: /roadmap:done"], lines


@needs_git
def test_bookkeeping_commit_is_exact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fix_home(tmp_path, monkeypatch)
    git(home, "commit", "-q", "--allow-empty", "-m", "Compile shaders")
    sha = git(home, "rev-parse", "HEAD")
    assert rs._bookkeeping_commit(sha, "Compile shaders", "demo", home) is False
    assert _rows(_preflight(home))["trunk_synced"]["fix"]["kind"] == "ask"
    _write(home, "src/shader.glsl", "x\n")
    git(home, "add", "src")
    git(home, "commit", "-q", "-m", "Compile the shaders")
    assert rs._bookkeeping_commit(git(home, "rev-parse", "HEAD"), "Compile the shaders", "demo", home) is False
    _write(home, "docs/wiki/raw/x.md", "x\n")
    git(home, "add", "docs/wiki")
    git(home, "commit", "-q", "-m", "Compile feature/api orders-notes")
    assert rs._bookkeeping_commit(git(home, "rev-parse", "HEAD"), "Compile feature/api orders-notes", "demo", home)
    assert rs._bookkeeping_commit("0" * 40, "Update roadmap demo", "demo", home)
    assert not rs._bookkeeping_commit("0" * 40, "Update roadmap other", "demo", home)


def test_python_311_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(rs.os.path, "isjunction", raising=False)
    assert rs._is_junction(tmp_path) is False
    monkeypatch.setattr(rs, "RMTREE_HAS_ONEXC", False)
    folder = tmp_path / "left"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "ro.txt").write_text("x", encoding="utf-8")
    os.chmod(folder / "sub" / "ro.txt", 0o444)
    assert rs.delete_leftover(folder, sleep=lambda s: None) is None and not folder.exists()
    stored = [tmp_path / "wt"]
    (tmp_path / "wt").mkdir()
    assert rs.leftover_refusal(tmp_path / "wt", stored, []) is None, "no isjunction: the guard still runs"



# ---------------------------------------------------------------- the memory command

# every command starts this interpreter by its full path, quoted (a path may hold a space), so
# the same line runs under /bin/sh and under cmd.exe
PY = f'"{sys.executable}"'
MEMORY_OK = PY + ' -c "import os, sys; data = sys.stdin.read(); open(\'memory-ran.txt\', \'w\').write(os.getcwd()); sys.exit(0 if data == \'\' else 5)"'
MEMORY_EXIT_3 = PY + ' -c "import sys; sys.stderr.write(\'disk full\'); sys.exit(3)"'
MEMORY_SLEEPS = PY + ' -c "import time; time.sleep(30)"'
MEMORY_MISSING = '"' + str(Path(sys.executable).parent / "no-such-memory-tool") + '"'
MEMORY_CASES = {
    "none": ("", "none", "skipped", "nothing to run: no memory command is set"),
    "slash": ("/notes:save", "slash", "skipped", "slash command: the session runs it"),
    "ok": (MEMORY_OK, "shell", "ok", None),
    "exit-3": (MEMORY_EXIT_3, "shell", "failed", "exit 3: disk full"),
    "sleeps": (MEMORY_SLEEPS, "shell", "timeout", "no exit after 1 s; stopped it and its child processes"),
    "missing-binary": (MEMORY_MISSING, "shell", "failed", "command not found"),
}


def _memory_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, **extra: str) -> None:
    store = tmp_path / "memory-settings.json"
    store.write_text(json.dumps({**rs.settings.DEFAULTS, "memory_command": command, **extra}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(store))


def _memory_log_lines(state: rs.State) -> list[str]:
    text = state.path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if "memory command" in line]


def _alive(pid: int) -> bool:
    """A process that still runs; a zombie waiting for its reaper counts as gone."""
    if sys.platform == "win32":
        snapshot = rs._process_snapshot(set())
        return snapshot is not None and pid in snapshot.processes
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, encoding="utf-8")
    return out.returncode == 0 and bool(out.stdout.strip()) and not out.stdout.strip().startswith("Z")


@pytest.mark.parametrize("command, kind", [
    ("", "none"), ("   ", "none"), ("/notes:save", "slash"), (" /notes:sync ", "slash"), ("echo saved", "shell"),
], ids=["memory-empty", "memory-blank", "memory-slash", "memory-slash-spaces", "memory-shell"])
def test_memory_show_kinds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, kind: str) -> None:
    _memory_setting(tmp_path, monkeypatch, command)
    assert rs.memory_show() == {"command": command.strip(), "kind": kind}
    out = run_cli(tmp_path, "memory", "show")
    assert out.returncode == 0 and json.loads(out.stdout) == {"command": command.strip(), "kind": kind}


@needs_git
@pytest.mark.parametrize("case", list(MEMORY_CASES), ids=[f"memory-{case}" for case in MEMORY_CASES])
def test_memory_run_statuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    command, kind, status, reason = MEMORY_CASES[case]
    home = make_repo(tmp_path)
    state = make_state(home)
    _memory_setting(tmp_path, monkeypatch, command)
    assert rs.memory_show()["kind"] == kind
    started = time.monotonic()
    out = run_cli(home, "memory", "run", "--timeout", "1")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Traceback" not in out.stderr
    assert json.loads(out.stdout) == {"status": status, "reason": reason}
    logged = _memory_log_lines(state)
    if status in ("failed", "timeout"):
        assert len(logged) == 1 and logged[0].endswith(f"memory command {status}: {reason}"), logged
    else:
        assert logged == [], "skipped and ok leave no Log line"
    if case == "ok":
        ran = home / "memory-ran.txt"
        assert ran.is_file(), "the command runs in home, with stdin closed"
        assert Path(ran.read_text(encoding="utf-8")).resolve() == home.resolve()
    if case == "sleeps":
        assert time.monotonic() - started < 25, "the timeout stopped the command"


@needs_git
def test_memory_run_timeout_stops_the_process_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A hanging command and the child it started are both stopped, on every system."""
    home = make_repo(tmp_path)
    make_state(home)
    pids = tmp_path / "memory-pids.txt"
    child = tmp_path / "memory_child.py"
    child.write_text(
        "import os, sys, time\n"
        "with open(sys.argv[1], 'a') as f:\n"
        "    f.write(f'{os.getpid()}\\n')\n"
        "time.sleep(60)\n", encoding="utf-8")
    parent = tmp_path / "memory_parent.py"
    parent.write_text(
        "import os, subprocess, sys, time\n"
        "pids, child = sys.argv[1], sys.argv[2]\n"
        "with open(pids, 'a') as f:\n"
        "    f.write(f'{os.getpid()}\\n')\n"
        "subprocess.Popen([sys.executable, child, pids])\n"
        "while len(open(pids).read().split()) < 2:\n"  # the child is up before the timeout can fire
        "    time.sleep(0.05)\n"
        "time.sleep(60)\n", encoding="utf-8")
    _memory_setting(tmp_path, monkeypatch, f'{PY} "{parent}" "{pids}" "{child}"')
    recorded: list[int] = []
    try:
        started = time.monotonic()
        result = rs.memory_run(timeout_s=10, cwd=home)
        recorded = [int(line) for line in pids.read_text(encoding="utf-8").split()] if pids.is_file() else []
        assert result == {"status": "timeout", "reason": "no exit after 10 s; stopped it and its child processes"}
        assert time.monotonic() - started < 40
        assert len(recorded) == 2, f"parent and child both started: {recorded}"
        deadline = time.monotonic() + 10
        while any(_alive(pid) for pid in recorded) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not [pid for pid in recorded if _alive(pid)], "no process is left behind"
    finally:
        for pid in recorded:
            if _alive(pid):
                rs._kill_process(pid)


@needs_git
def test_memory_run_never_raises_on_bad_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = make_repo(tmp_path)
    state = make_state(home)
    _memory_setting(tmp_path, monkeypatch, "echo saved", worktree_root="relative/wt")
    shown = rs.memory_show()
    assert shown["kind"] == "none" and "worktree_root must be an absolute path" in shown["error"]
    out = run_cli(home, "memory", "run")
    assert out.returncode == 0 and "Traceback" not in out.stderr
    payload = json.loads(out.stdout)
    assert payload["status"] == "failed" and "fix it with /roadmap:install" in payload["reason"]
    assert len(_memory_log_lines(state)) == 1


def test_memory_argv_runs_git_bash_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows: `bash -c` through Git Bash, cmd.exe only without it; POSIX: the shell as before."""
    monkeypatch.setattr(rs.doctor, "platform", lambda: "win32")
    monkeypatch.setattr(rs.doctor, "git_bash", lambda: "C:/Git/bin/bash.exe")
    args, shell, env = rs.memory_argv("~/bin/save.sh && echo done")
    assert args == ["C:/Git/bin/bash.exe", "-c", 'eval "$ROADMAP_MEMORY_COMMAND"'] and shell is False
    assert env is not None and env["ROADMAP_MEMORY_COMMAND"] == "~/bin/save.sh && echo done"
    monkeypatch.setattr(rs.doctor, "git_bash", lambda: None)
    assert rs.memory_argv("echo hi") == ("echo hi", True, None)
    monkeypatch.setattr(rs.doctor, "git_bash", lambda: "/usr/bin/bash")
    for system in ("linux", "darwin"):
        monkeypatch.setattr(rs.doctor, "platform", lambda system=system: system)
        assert rs.memory_argv("echo hi") == ("echo hi", True, None)


@pytest.mark.skipif(sys.platform == "win32" and rs.doctor.git_bash() is None, reason="no Git Bash on this machine")
def test_memory_run_takes_posix_shell_syntax(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A POSIX command (/dev/null, $HOME, single quotes, &&) works on every system."""
    _memory_setting(tmp_path, monkeypatch, "echo hi >/dev/null && test -n \"$HOME\" && printf '%s' 'saved' > posix-ran.txt")
    assert rs.memory_run(timeout_s=30, cwd=tmp_path) == {"status": "ok", "reason": None}
    assert (tmp_path / "posix-ran.txt").read_text(encoding="utf-8") == "saved"


def test_memory_run_outside_a_repository_still_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No repository and no state file: the command runs in the current folder, nothing is logged."""
    _memory_setting(tmp_path, monkeypatch, MEMORY_EXIT_3)
    out = run_cli(tmp_path, "memory", "run")
    assert out.returncode == 0 and json.loads(out.stdout) == {"status": "failed", "reason": "exit 3: disk full"}


def _skill(folder: Path, name: str, *, user_only: bool = False, front_name: str | None = None) -> None:
    """`<folder>/<name>/SKILL.md`, user-only when asked, with a frontmatter name when given."""
    lines = ["---", f"name: {front_name or name}", "description: a test skill"]
    if user_only:
        lines.append("disable-model-invocation: true")
    (folder / name).mkdir(parents=True)
    (folder / name / "SKILL.md").write_text("\n".join(lines + ["---", "", "# body", ""]), encoding="utf-8")


def test_memory_skills_offers_and_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any) -> None:
    """`memory skills`: memory-like skills the agents can start are offered; every user-only skill
    is listed for the warning; a disabled plugin's skills are not looked at."""
    config = tmp_path / "config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    _skill(config / "skills", "jot-notes")
    _skill(config / "skills", "my-capture", user_only=True)
    _skill(config / "skills", "deploy", user_only=True)
    _skill(config / "skills", "helper")
    notes = tmp_path / "plugins" / "notes" / "1.0.0"
    _skill(notes / "skills", "save-it", front_name="save-note")
    _skill(notes / "skills", "sync-memory", user_only=True)
    old = tmp_path / "plugins" / "old" / "1.0.0"
    _skill(old / "skills", "notes")
    _skill(old / "skills", "keep", user_only=True)
    fake_claude(tmp_path / "bin", [
        {"id": "notes@market", "version": "1.0.0", "scope": "user", "enabled": True, "installPath": str(notes)},
        {"id": "old@market", "version": "1.0.0", "scope": "user", "enabled": False, "installPath": str(old)},
    ]).install(monkeypatch)
    found = rs.memory_skills()
    assert found["candidates"] == ["/jot-notes", "/notes:save-note"]
    assert found["user_only"] == ["/deploy", "/my-capture", "/notes:sync-memory"]
    assert found["plugin_list"] == {"ok": True, "error": None}
    out = run_cli(tmp_path, "memory", "skills")
    assert out.returncode == 0 and json.loads(out.stdout) == found


def test_memory_skills_reads_the_skill_name_and_a_commented_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
) -> None:
    """A plugin named like memory (`notes`) does not make its every skill a candidate: only the
    skill's own name counts. `disable-model-invocation: true  # comment` is user-only."""
    config = tmp_path / "config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    (config / "skills").mkdir(parents=True)
    book = tmp_path / "plugins" / "notes" / "1.0.0"
    _skill(book / "skills", "deploy")
    _skill(book / "skills", "jot-notes")
    (book / "skills" / "quiet").mkdir()
    (book / "skills" / "quiet" / "SKILL.md").write_text(
        "---\nname: quiet\ndisable-model-invocation: true  # typed by the user only\n---\n", encoding="utf-8")
    (book / "skills" / "quoted").mkdir()
    (book / "skills" / "quoted" / "SKILL.md").write_text(
        "---\nname: quoted\ndisable-model-invocation: \"true\" # quoted\n---\n", encoding="utf-8")
    fake_claude(tmp_path / "bin", [
        {"id": "notes@market", "version": "1.0.0", "scope": "user", "enabled": True, "installPath": str(book)},
    ]).install(monkeypatch)
    found = rs.memory_skills()
    assert found["candidates"] == ["/notes:jot-notes"], found
    assert found["user_only"] == ["/notes:quiet", "/notes:quoted"], found


def test_memory_skills_without_a_plugin_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No `claude` on PATH: the user's own skills are still read, and nothing raises."""
    config = tmp_path / "config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    _skill(config / "skills", "save-memory")
    (config / "skills" / "broken").mkdir()
    (config / "skills" / "broken" / "SKILL.md").write_text("no frontmatter here\n", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    found = rs.memory_skills()
    assert found["candidates"] == ["/save-memory"] and found["user_only"] == []
    assert found["plugin_list"]["ok"] is False


# --------------------------------------------------------------------------
# next: the recovery brief (/roadmap:next)
# --------------------------------------------------------------------------

NEXT_KEYS = {
    "where", "todo", "next", "board", "stale", "interrupted", "maybe_live", "resume", "home", "here", "unattended",
    "default_mode", "go", "standing_go",
}


def _next_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str | None = None) -> None:
    """No gh, no fetch, and a Claude config of the test's own: `mode` is its permissions.defaultMode."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    config = tmp_path / "claude-config"
    config.mkdir(exist_ok=True)
    body: dict[str, Any] = {"permissions": {"defaultMode": mode}} if mode else {}
    (config / "settings.json").write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))


def _next(cwd: Path) -> dict[str, Any]:
    out = run_cli(cwd, "next")
    assert out.returncode == 0, out.stdout + out.stderr
    brief = json.loads(out.stdout)
    assert set(brief) == NEXT_KEYS, set(brief) ^ NEXT_KEYS
    return brief


def _building(home: Path, tmp_path: Path, slice_id: str = "api", old: bool = False) -> Path:
    """Dispatch `slice_id` into a worktree as /roadmap:run would; `old` dates its only commit 2020."""
    state = rs.load_state(home, None)
    wt = tmp_path / "worktrees" / f"home-{slice_id}"
    base_sha = git(home, "rev-parse", "HEAD")
    git(home, "worktree", "add", "-q", str(wt), "-b", f"feature/{slice_id}")
    rs.apply_set(state, "slice", slice_id, [
        f"worktree={wt.as_posix()}", f"branch=feature/{slice_id}", f"lead-id=lead-{slice_id}", f"base-sha={base_sha}",
    ])
    rs.save_state(state)
    if old:
        old_env = {"GIT_AUTHOR_DATE": "2020-01-01T00:00:00", "GIT_COMMITTER_DATE": "2020-01-01T00:00:00"}
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "old"], cwd=wt, check=True,
                       env={**os.environ, **old_env})
    return wt


@needs_git
def test_next_from_a_second_worktree_names_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    other_wt = tmp_path / "wt"
    git(home, "worktree", "add", "-q", "-b", "side", str(other_wt))
    brief = _next(other_wt)
    assert brief["next"] == {"command": "/roadmap:run", "folder": posix}
    assert brief["home"] == posix and brief["here"] is False and brief["go"] is False
    assert brief["where"] == "Roadmap demo is being planned, with 2 slices."
    assert brief["interrupted"] is False and brief["resume"] is None and brief["stale"] == []
    assert brief["board"] == {"url": None, "alive": False, "offer": True}
    at_home = _next(home)
    assert at_home["next"] == brief["next"] and at_home["here"] is True
    assert at_home["go"] is False, "a run is offered a go only in a session that runs agents unattended"


@needs_git
def test_next_without_a_roadmap_is_the_intake_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    brief = _next(home)
    assert brief["where"] == "No roadmap is open in this repository."
    assert brief["next"]["command"] == "/roadmap:intake"
    assert Path(brief["next"]["folder"]).resolve() == home.resolve()
    assert brief["todo"] == [] and brief["interrupted"] is False and brief["resume"] is None
    assert brief["board"] == {"url": None, "alive": False, "offer": False}, "no board without a roadmap"
    assert brief["here"] is True and brief["go"] is True, "intake needs no unattended session"


def test_next_outside_git_names_no_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plain = tmp_path / "plain"
    plain.mkdir()
    brief = _next(plain)
    assert brief["where"] == "This folder is not inside a git repository."
    assert brief["next"] is None and brief["go"] is False and brief["todo"]


@needs_git
def test_next_orphaned_and_quiet_building_slice_is_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Orphaned in this session and stale: the run stopped, so next names the resume command."""
    _next_env(monkeypatch, tmp_path, mode="bypassPermissions")
    home = make_repo(tmp_path)
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running", "stale-after=45m").returncode == 0
    _building(home, tmp_path, old=True)
    brief = _next(home)
    assert brief["interrupted"] is True and brief["maybe_live"] is False
    assert brief["resume"] == {"command": "/roadmap:run", "folder": posix}
    assert brief["next"] == {"command": "/roadmap:run", "folder": posix}
    assert brief["where"] == "Roadmap demo is running: 0 built, 1 building, 1 waiting."
    assert brief["go"] is True, "a stopped run may be resumed from home in an unattended session"


@needs_git
def test_next_orphaned_but_fresh_building_slice_may_be_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A fresh lead is orphaned only because next cannot see another session's leads: a run may
    still be working there, so next names no resume, offers no go, and points at /roadmap:status."""
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    _building(home, tmp_path)
    brief = _next(home)
    assert brief["maybe_live"] is True and brief["interrupted"] is False and brief["resume"] is None
    assert brief["stale"] == [], "a fresh lead is orphaned in this session, not quiet"
    assert brief["where"] == ("Roadmap demo is running: 0 built, 1 building, 1 waiting."
                              " A run may still be working on it in another session.")
    assert brief["todo"][-1] == ("Look at the other terminal first; /roadmap:status shows what the run is doing."
                                 f" Type /roadmap:run in {posix} only if no other session is running it.")
    assert brief["next"] == {"command": "/roadmap:status", "folder": posix}
    assert brief["here"] is True and brief["go"] is False


@needs_git
def test_next_never_offers_a_go_while_a_run_may_be_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In home, unattended, with one fresh and one quiet lead: a second run is never offered."""
    _next_env(monkeypatch, tmp_path, mode="bypassPermissions")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running", "stale-after=45m").returncode == 0
    _building(home, tmp_path, "api", old=True)
    _building(home, tmp_path, "ui")
    brief = _next(home)
    assert [item["title"] for item in brief["stale"]] == ["Public API"]
    assert brief["maybe_live"] is True and brief["interrupted"] is False and brief["resume"] is None
    assert brief["here"] is True and brief["unattended"] is True
    assert brief["go"] is False
    assert brief["next"]["command"] != "/roadmap:run"
    assert run_cli(home, "set", "header", "status=tuning").returncode == 0
    tuning = _next(home)
    assert tuning["maybe_live"] is True and tuning["go"] is False


def test_gone_quiet_without_a_sign_of_life_reads_the_state_file_age(tmp_path: Path) -> None:
    """No stamp at all: quiet only when the state file is older than the stale window."""
    state_file = tmp_path / "demo.md"
    state_file.write_text("x", encoding="utf-8")
    now = time.time()
    blank = {"flags": ["orphaned"], "age_min": None}
    assert rs._gone_quiet(blank, state_file, 45, now=now) is False, "a fresh state file: the run may be writing it"
    os.utime(state_file, (now - 46 * 60, now - 46 * 60))
    assert rs._gone_quiet(blank, state_file, 45, now=now) is True
    assert rs._gone_quiet(blank, tmp_path / "missing.md", 45, now=now) is False, "unreadable: not quiet"
    assert rs._gone_quiet({"flags": ["orphaned", "stale"], "age_min": 50}, state_file, 45, now=now) is True
    assert rs._gone_quiet({"flags": ["orphaned"], "age_min": 3}, state_file, 45, now=now) is False


@needs_git
def test_next_released_marker_resumes_the_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=released").returncode == 0
    brief = _next(home)
    assert brief["interrupted"] is True
    assert brief["resume"] == {"command": "/roadmap:done", "folder": posix}
    assert brief["next"] == brief["resume"]
    assert "released but not closed" in brief["where"]
    assert brief["here"] is True and brief["go"] is True
    assert run_cli(home, "marker", "clear").returncode == 0
    closed = _next(home)
    assert closed["where"] == "Roadmap demo is closed. No roadmap is open in this repository."
    assert closed["next"]["command"] == "/roadmap:intake" and closed["interrupted"] is False


@needs_git
def test_next_quiet_slice_is_listed_by_title(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running", "stale-after=45m").returncode == 0
    _building(home, tmp_path, old=True)
    brief = _next(home)
    assert [item["title"] for item in brief["stale"]] == ["Public API"]
    assert brief["stale"][0]["quiet_minutes"] > 45
    assert brief["interrupted"] is True and brief["resume"]["command"] == "/roadmap:run"


@needs_git
def test_next_at_merged_names_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path, trunk="dev")
    posix = Path(home).resolve().as_posix()
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=merged").returncode == 0
    brief = _next(home)
    assert brief["next"] == {"command": "/roadmap:done", "folder": posix}
    assert brief["where"].startswith("Roadmap demo is merged, waiting for your look at dev:")
    assert brief["todo"][-1] == (f"Look at the result on the trunk dev first. If it needs changes, type"
                                 f" /roadmap:tune in {posix} instead.")
    assert brief["interrupted"] is False and brief["go"] is True and brief["here"] is True


@needs_git
def test_next_sends_done_to_the_main_checkout_when_intake_made_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _next_env(monkeypatch, tmp_path)
    main = make_repo(tmp_path, trunk="dev", name="main")
    git(main, "checkout", "-q", "main")
    home = tmp_path / "home-dev"
    git(main, "worktree", "add", "-q", str(home), "dev")
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=merged", "home-created=yes").returncode == 0
    brief = _next(home)
    main_posix = Path(main).resolve().as_posix()
    assert brief["next"] == {"command": "/roadmap:done", "folder": main_posix}
    assert brief["here"] is False and brief["go"] is False, "the close removes home and refuses to run inside it"
    from_main = _next(main)
    assert from_main["next"] == brief["next"] and from_main["here"] is True and from_main["go"] is True


@needs_git
def test_next_go_for_a_run_needs_an_unattended_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path, mode="bypassPermissions")
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    brief = _next(home)
    assert brief["next"]["command"] == "/roadmap:run"
    assert brief["unattended"] is True and brief["default_mode"] == "bypassPermissions"
    assert brief["here"] is True and brief["go"] is True
    other_wt = tmp_path / "wt"
    git(home, "worktree", "add", "-q", "-b", "side", str(other_wt))
    assert _next(other_wt)["go"] is False, "elsewhere: the command and folder only"
    _next_env(monkeypatch, tmp_path, mode="default")
    asks = _next(home)
    assert asks["unattended"] is False and asks["default_mode"] == "default" and asks["go"] is False


@needs_git
def test_next_with_home_missing_says_how_to_recreate_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    missing = (tmp_path / "gone home").as_posix()
    git(home, "config", "roadmap.open", f"demo running {missing}")
    brief = _next(home)
    assert "its home folder" in brief["where"] and missing in brief["where"]
    assert brief["todo"] and f'git worktree add "{missing}"' in brief["todo"][0]
    assert brief["next"] == {"command": "/roadmap:run", "folder": missing}
    assert brief["here"] is False and brief["go"] is False and brief["board"]["offer"] is False


@needs_git
def test_next_lists_the_gates_waiting_on_the_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    payload = rs.gather_status(home, None, [], use_gh=False)
    assert payload["waiting_on_user"], "the triage's user gate on api is ready"
    brief = _next(home)
    assert len(brief["todo"]) == len(payload["waiting_on_user"])
    assert brief["todo"][0].startswith("Second API key: key in .env (steps in ")
    for item in payload["waiting_on_user"]:
        assert any(f"/roadmap:status tick {item['id']}" in line for line in brief["todo"]), item


def test_status_words_cover_every_status() -> None:
    assert rs.status_words("merged") == "merged, waiting for your look"
    assert rs.status_words("merged", 0, "dev") == "merged, waiting for your look at dev"
    assert rs.status_words("tuning", 2) == "in tune round 2"
    assert {rs.status_words(s) for s in ("setup", "planning", "manifest")} == {"being planned"}


# --------------------------------------------------------------------------
# relaunch, pause and the usage limit (slice 2)
# --------------------------------------------------------------------------

NO_PROCESSES = rs.ProcessSnapshot({})
LIMIT_TEXT = "paused: usage limit, retry after {}"


def _minute(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def _row(home: Path, slice_id: str = "api") -> dict[str, str]:
    return rs.slice_row(rs.load_state(home, None), slice_id)


def _log_lines(home: Path) -> list[str]:
    return [line for line in rs.load_state(home, None).sections.get("Log", "").splitlines() if line.strip()]


def _state_file(home: Path) -> Path:
    return home / rs.STATE_DIR / "demo.md"


def _relaunch(home: Path, slice_id: str = "api", **kw: Any) -> dict[str, Any]:
    """`relaunch` in-process on a fresh load of the state file, with no process naming anything
    unless the call passes its own `snapshot`."""
    kw.setdefault("snapshot", lambda ports: NO_PROCESSES)
    return rs.relaunch(rs.load_state(home, None), home, slice_id, use_gh=False, **kw)


def _main(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    """The CLI in this process (so `_process_snapshot` can be replaced): exit code and JSON."""
    monkeypatch.chdir(home)
    capsys.readouterr()
    code = rs.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _second_lead(home: Path, tmp_path: Path, slice_id: str = "ui") -> Path:
    """`slice_id` building in its own registered worktree, so it holds a lead slot."""
    wt = tmp_path / "worktrees" / f"home-{slice_id}"
    git(home, "worktree", "add", "-q", str(wt), "-b", f"feature/{slice_id}")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", slice_id, [f"worktree={wt.as_posix()}", f"branch=feature/{slice_id}", f"lead-id=lead-{slice_id}"])
    rs.save_state(state)
    return wt


def _set(home: Path, slice_id: str, *pairs: str) -> None:
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", slice_id, list(pairs))
    rs.save_state(state)


@needs_git
def test_relaunch_stalled_counts_and_logs_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: NO_PROCESSES)
    assert _row(home)["relaunches"] == "0" and _row(home)["started"] == ""
    before = _log_lines(home)
    low = datetime.now()
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    high = datetime.now()
    assert code == 0 and out["relaunched"] is True and out["cause"] == "stalled", out
    row = _row(home)
    assert row["relaunches"] == "1"
    assert row["started"] in {_minute(low), _minute(high)}, row["started"]
    after = _log_lines(home)
    assert after[:len(before)] == before and len(after) == len(before) + 1, after[len(before):]
    assert after[-1].endswith("relaunch api cause=stalled relaunches=1"), after[-1]
    # a later stall, past stale-after, counts again: the count is the script's, never the caller's
    later = datetime.now() + timedelta(minutes=50)
    assert _relaunch(home, cause="stalled", now=later)["relaunches"] == 2
    assert _row(home)["relaunches"] == "2" and _row(home)["started"] == _minute(later)
    assert len(_log_lines(home)) == len(before) + 2


@needs_git
def test_relaunch_other_causes_log_and_do_not_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _set(home, "api", "relaunches=1")
    for hour, cause in enumerate(("limit", "session-end", "slot"), start=9):
        before = _log_lines(home)
        moment = datetime(2026, 11, 26, hour, 7)
        out = _relaunch(home, cause=cause, now=moment)
        row = _row(home)
        assert out["relaunched"] is True and out["relaunches"] == 1, out
        assert row["relaunches"] == "1", (cause, row["relaunches"])
        assert row["started"] == _minute(moment), (cause, row["started"])
        after = _log_lines(home)
        assert len(after) == len(before) + 1, (cause, after[len(before):])
        assert after[-1] == f"- 2026-11-26 {hour:02d}:07 relaunch api cause={cause} relaunches=1", after[-1]


@needs_git
def test_relaunch_third_stalled_is_refused_and_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    first, second = datetime.now() - timedelta(hours=5), datetime.now() - timedelta(hours=3)
    assert _relaunch(home, cause="stalled", now=first)["relaunches"] == 1
    assert _relaunch(home, cause="stalled", now=second)["relaunches"] == 2
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: NO_PROCESSES)
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    assert code == 1 and "third relaunch is never done" in out["error"], out
    row = _row(home)
    assert row["relaunches"] == "2" and row["started"] == _minute(second)
    assert row["blocked"] == "third relaunch due"
    assert _log_lines(home)[-1].endswith("relaunch api refused: third relaunch due")
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert next(s for s in payload["slices"] if s["id"] == "api")["status"] == "blocked"
    # a block is a person's to clear: asked again, it is refused and nothing moves
    with pytest.raises(rs.RoadmapError, match="is blocked: third relaunch due"):
        _relaunch(home, cause="stalled")
    assert _row(home)["relaunches"] == "2"


@needs_git
def test_relaunch_stalled_asked_twice_counts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: NO_PROCESSES)
    code, first = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    assert code == 0 and first["relaunched"] is True and _row(home)["relaunches"] == "1"
    written = _state_file(home).read_bytes()
    code, again = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    assert code == 0, again
    assert again["relaunched"] is False and again["done_already"] is True
    assert "relaunched already" in again["note"] and "nothing changed" in again["note"], again["note"]
    assert _state_file(home).read_bytes() == written, "the second call changes nothing"
    assert _row(home)["relaunches"] == "1"
    # the guard is the stale-after window: past it, a stall is a new one and counts
    past = datetime.now() + timedelta(minutes=46)
    assert _relaunch(home, cause="stalled", now=past)["relaunches"] == 2


def _snap(*procs: rs.ProcessInfo) -> rs.ProcessSnapshot:
    return rs.ProcessSnapshot({p.pid: p for p in procs})


@needs_git
def test_relaunch_refused_while_a_listed_process_names_the_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    posix, back = wt.as_posix(), wt.as_posix().replace("/", "\\")
    windows = sys.platform == "win32"
    me, ancestor = os.getpid(), 990_001
    # never count: another worktree whose name starts the same, this process and its ancestor, a shell
    harmless = [
        _proc(4201, 1, "python", f"python -m pytest {posix}2/tests"),
        _proc(me, ancestor, "python", f"python -m pytest {posix}/tests"),
        _proc(ancestor, 1, "python", f"python -m pytest {posix}"),
        _proc(4202, 1, "bash", f"bash -c 'cd {posix} && make'"),
    ]
    running = [
        _proc(4101, 1, "python", f"python -m pytest {posix}/tests"),  # forward slashes
        _proc(4102, 1, "node", f"node {back}\\node_modules\\vite\\bin\\vite.js"),  # back slashes
    ]
    upper = _proc(4103, 1, "pytest", f"pytest {posix.upper()}")
    (running if windows else harmless).append(upper)  # case-blind on Windows only
    original = _state_file(home).read_bytes()
    for proc in running:
        with pytest.raises(rs.RoadmapError) as refused:
            _relaunch(home, cause="stalled", snapshot=lambda ports, p=proc: _snap(*harmless, p))
        assert f"{proc.name} pid {proc.pid} still runs in {posix}" in str(refused.value), str(refused.value)
        assert _state_file(home).read_bytes() == original, "a refusal leaves the state file as it was"
    # through the CLI: a non-zero exit and the process named
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: _snap(*harmless, running[0]))
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    assert code == 1 and "python pid 4101" in out["error"], out
    assert _state_file(home).read_bytes() == original
    # the guard is the stalled relaunch's only: another cause goes ahead whatever runs
    accepted = _relaunch(home, cause="session-end", snapshot=lambda ports: _snap(*harmless, *running))
    assert accepted["relaunched"] is True and accepted["relaunches"] == 0
    _state_file(home).write_bytes(original)
    # only harmless processes: the stalled relaunch goes ahead
    out = _relaunch(home, cause="stalled", snapshot=lambda ports: _snap(*harmless))
    assert out["relaunched"] is True and out["process_check"].startswith("clear"), out
    assert _row(home)["relaunches"] == "1"


@needs_git
def test_relaunch_refused_while_a_real_child_process_names_the_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    if rs._process_snapshot(set()) is None:
        pytest.skip("no process lookup on this platform")
    home, wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    original = _state_file(home).read_bytes()
    # the worktree as this platform spells it: back slashes on Windows
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", str(wt)])
    try:
        out = run_cli(home, "relaunch", "api", "--cause", "stalled")
    finally:
        rs._kill_tree(sleeper.pid)
        sleeper.wait(timeout=20)
    assert out.returncode == 1, out.stdout + out.stderr
    error = json.loads(out.stdout)["error"]
    assert f"pid {sleeper.pid}" in error and f"still runs in {wt.as_posix()}" in error, error
    assert _state_file(home).read_bytes() == original
    # the process is gone: the same call goes ahead
    again = run_cli(home, "relaunch", "api", "--cause", "stalled")
    assert again.returncode == 0, again.stdout + again.stderr
    assert json.loads(again.stdout)["relaunched"] is True and _row(home)["relaunches"] == "1"


@needs_git
def test_relaunch_goes_ahead_when_the_process_list_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: None)
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    assert code == 0 and out["relaunched"] is True, out
    assert out["process_check"] == "skipped: the process list could not be read"
    assert _row(home)["relaunches"] == "1"


PROCESS_STOP_TEXT = "process node pid 4301 still runs in the worktree"


@needs_git
def test_relaunch_refusal_for_a_process_becomes_a_stop_after_three_stale_afters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "45m")  # age m at t0 + m minutes
    server = _proc(4301, 1, "node", f"node {wt.as_posix()}/node_modules/vite/bin/vite.js")  # a dead lead's dev server
    listing = lambda ports: _snap(server)  # noqa: E731
    original = _state_file(home).read_bytes()
    assert rs.PROCESS_REFUSAL_STALE_AFTERS == 3
    # up to three stale-afters of age (135m here) the refusal is as before: nothing changes
    for minutes in (91, 135):
        with pytest.raises(rs.RoadmapError, match="Leave the slice as it is until its next dead line") as refused:
            _relaunch(home, cause="stalled", snapshot=listing, now=datetime.fromtimestamp(t0 + minutes * 60))
        assert "node pid 4301 still runs in" in str(refused.value)
        assert _state_file(home).read_bytes() == original, minutes
    # past them: a stop with an owner, logged; nothing relaunched, nothing counted, nothing stopped
    with pytest.raises(rs.RoadmapError) as stop:
        _relaunch(home, cause="stalled", snapshot=listing, now=datetime.fromtimestamp(t0 + 136 * 60))
    assert "It is a stop (§15)" in str(stop.value) and "nothing was stopped" in str(stop.value), str(stop.value)
    assert "heartbeat is 136m old, past 3 times stale-after (45m)" in str(stop.value)
    row = _row(home)
    assert row["blocked"] == PROCESS_STOP_TEXT
    assert row["relaunches"] == "0" and row["started"] == ""
    assert _log_lines(home)[-1].endswith(f"relaunch api refused: {PROCESS_STOP_TEXT}")
    assert rs.pause_of(row["blocked"]) is None, "an ordinary block, a person's to clear"
    assert _api(rs.gather_status(home, None, None, use_gh=False))["status"] == "blocked"
    with pytest.raises(rs.RoadmapError, match=f"is blocked: {PROCESS_STOP_TEXT}"):
        _relaunch(home, cause="stalled", snapshot=listing, now=datetime.fromtimestamp(t0 + 200 * 60))
    # through the CLI, on the clock: a non-zero exit, the age counted from the row's own signs
    _state_file(home).write_bytes(original)
    set_mtime(wt / "tasks" / "roadmap" / "api.md", time.time() - 200 * 60)
    _set(home, "api", f"started={_minute(datetime.now() - timedelta(minutes=200))}")
    monkeypatch.setattr(rs, "_process_snapshot", listing)
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "stalled")
    assert code == 1 and "It is a stop (§15)" in out["error"], out
    assert _row(home)["blocked"] == PROCESS_STOP_TEXT and _row(home)["relaunches"] == "0"
    # the guard sees command lines only, and the accepted answer says so
    _set(home, "api", "blocked=")
    accepted = _relaunch(home, cause="stalled", snapshot=lambda ports: NO_PROCESSES)
    assert accepted["process_check"] == (
        "clear: no build, test or tool command line names the worktree (working folders are not checked)"
    )


@needs_git
def test_relaunch_stalled_is_refused_on_a_paused_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    t = datetime(2026, 11, 26, 14, 5)
    for kind in ("slot", "limit"):
        _relaunch(home, pause=kind, now=t)
        written = _state_file(home).read_bytes()
        # a paused row draws no watchdog line, so nothing asks for a stall relaunch of it
        with pytest.raises(rs.RoadmapError, match=rf"is paused \(paused: .+\), not stalled: relaunch it with --cause {kind}"):
            _relaunch(home, cause="stalled", now=t + timedelta(minutes=61))
        assert _state_file(home).read_bytes() == written and _row(home)["relaunches"] == "0"
        assert _relaunch(home, cause=kind, now=t + timedelta(minutes=61))["relaunched"] is True


@needs_git
def test_pause_limit_stores_a_retry_time_60_minutes_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _set(home, "api", "relaunches=1", "started=2026-11-26T13:00")
    out = _relaunch(home, pause="limit", now=datetime(2026, 11, 26, 14, 5, 40))
    assert out["blocked"] == "paused: usage limit, retry after 2026-11-26T15:05", out
    row = _row(home)
    assert row["blocked"] == "paused: usage limit, retry after 2026-11-26T15:05"
    assert row["relaunches"] == "1" and row["started"] == "2026-11-26T13:00"
    assert _log_lines(home)[-1] == "- 2026-11-26 14:05 relaunch api paused: usage limit, retry after 2026-11-26T15:05"
    # through the CLI, on the clock: the minute 60 minutes after now
    low = datetime.now()
    code, cli = _main(home, monkeypatch, capsys, "relaunch", "api", "--pause", "limit")
    high = datetime.now()
    assert code == 0, cli
    assert _row(home)["blocked"] in {
        LIMIT_TEXT.format(_minute(low + timedelta(minutes=60))), LIMIT_TEXT.format(_minute(high + timedelta(minutes=60)))
    }
    assert _row(home)["relaunches"] == "1"


@needs_git
def test_pause_slot_stores_the_waiting_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _set(home, "api", "relaunches=2", "started=2026-11-26T13:00")
    out = _relaunch(home, pause="slot", now=datetime(2026, 11, 26, 14, 5))
    assert out["blocked"] == "paused: waiting for a lead slot" and out["paused"] == {"cause": "slot", "retry_after": None}
    row = _row(home)
    assert row["blocked"] == "paused: waiting for a lead slot"
    assert row["relaunches"] == "2" and row["started"] == "2026-11-26T13:00"
    assert _log_lines(home)[-1] == "- 2026-11-26 14:05 relaunch api paused: waiting for a lead slot"


@needs_git
def test_relaunch_clears_a_pause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, pause="slot", now=t)
    status = rs.gather_status(home, None, None, use_gh=False, now=t.timestamp())
    assert next(s for s in status["slices"] if s["id"] == "api")["status"] == "paused"
    out = _relaunch(home, cause="slot", now=t + timedelta(minutes=1))
    assert out["relaunched"] is True and out["cleared"] == "paused: waiting for a lead slot"
    assert _row(home)["blocked"] == "" and _row(home)["started"] == "2026-11-26T14:06"
    assert _log_lines(home)[-1].endswith("relaunch api cause=slot relaunches=0 (was paused: waiting for a lead slot)")
    status = rs.gather_status(home, None, None, use_gh=False, now=(t + timedelta(minutes=1)).timestamp())
    assert next(s for s in status["slices"] if s["id"] == "api")["status"] == "building"
    # a usage-limit pause the same way, once its minute has come
    _relaunch(home, pause="limit", now=t + timedelta(minutes=2))
    out = _relaunch(home, cause="limit", now=t + timedelta(minutes=62))
    assert out["cleared"] == "paused: usage limit, retry after 2026-11-26T15:07" and _row(home)["blocked"] == ""
    assert _row(home)["relaunches"] == "0"


@needs_git
def test_relaunch_out_of_a_pause_refused_without_a_free_slot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    state = rs.load_state(home, None)
    state.header["concurrency"] = "1"
    rs.save_state(state)
    _second_lead(home, tmp_path)  # ui builds: the one slot is taken
    t = datetime(2026, 11, 26, 14, 5)
    for kind, cause in (("slot", "slot"), ("limit", "limit")):
        _relaunch(home, pause=kind, now=t)
        paused = _row(home)["blocked"]
        written = _state_file(home).read_bytes()
        with pytest.raises(rs.RoadmapError, match=r"stays paused: no lead slot is free \(1 of 1 building\)"):
            _relaunch(home, cause=cause, now=t + timedelta(minutes=61))
        assert _row(home)["blocked"] == paused and _state_file(home).read_bytes() == written
    # ui stops building (a person's block): the slot is free and the pause ends
    _set(home, "ui", "blocked=needs the second API key")
    out = _relaunch(home, cause="limit", now=t + timedelta(minutes=61))
    assert out["relaunched"] is True and _row(home)["blocked"] == ""


@needs_git
def test_relaunch_before_the_retry_time_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, pause="limit", now=t)
    written = _state_file(home).read_bytes()
    for cause in ("limit", "stalled", "session-end"):
        with pytest.raises(rs.RoadmapError, match="retry minute 2026-11-26T15:05 has not come"):
            _relaunch(home, cause=cause, now=t + timedelta(minutes=59))
    assert _state_file(home).read_bytes() == written
    out = _relaunch(home, cause="limit", now=t + timedelta(minutes=60))
    assert out["relaunched"] is True and _row(home)["blocked"] == ""


@needs_git
def test_pause_retry_time_on_the_next_day_compares_correctly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    late = datetime(2026, 11, 26, 23, 30)
    _relaunch(home, pause="limit", now=late)
    assert _row(home)["blocked"] == "paused: usage limit, retry after 2026-11-27T00:30"
    before_midnight, after_retry = datetime(2026, 11, 26, 23, 59), datetime(2026, 11, 27, 0, 31)

    def due(moment: datetime) -> bool:
        payload = rs.gather_status(home, None, None, use_gh=False, now=moment.timestamp())
        return next(s for s in payload["slices"] if s["id"] == "api")["paused"]["due"]
    # 23:59 is later than 00:30 as a clock time, earlier as a date and time
    assert due(before_midnight) is False and due(after_retry) is True
    with pytest.raises(rs.RoadmapError, match="has not come"):
        _relaunch(home, cause="limit", now=before_midnight)
    assert _relaunch(home, cause="limit", now=after_retry)["relaunched"] is True


@needs_git
def test_pause_retry_time_is_read_back_by_a_new_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    now = datetime.now()
    _relaunch(home, pause="limit", now=now)
    retry = _minute(now + timedelta(minutes=60))
    written = _state_file(home).read_bytes()
    status = run_cli(home, "status", "--no-gh")
    assert status.returncode == 0, status.stdout + status.stderr
    api = next(s for s in json.loads(status.stdout)["slices"] if s["id"] == "api")
    assert api["status"] == "paused" and api["paused"]["retry_after"] == retry, api["paused"]
    refused = run_cli(home, "relaunch", "api", "--cause", "limit")
    assert refused.returncode == 1 and f"retry minute {retry} has not come" in json.loads(refused.stdout)["error"]
    assert _state_file(home).read_bytes() == written


@needs_git
def test_second_limit_pause_does_not_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _set(home, "api", "relaunches=1")
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, pause="limit", now=t)
    _relaunch(home, cause="limit", now=t + timedelta(minutes=61))
    # the replacement fails on the limit again: another 60 minutes, still no relaunch counted
    _relaunch(home, pause="limit", now=t + timedelta(minutes=70))
    assert _row(home)["blocked"] == "paused: usage limit, retry after 2026-11-26T16:15"
    assert _row(home)["relaunches"] == "1"
    with pytest.raises(rs.RoadmapError, match="2026-11-26T16:15 has not come"):
        _relaunch(home, cause="limit", now=t + timedelta(minutes=100))
    assert _relaunch(home, cause="limit", now=t + timedelta(minutes=130))["relaunches"] == 1
    assert _row(home)["relaunches"] == "1"


# ---------------------------------------------------------------- whose lead it is (launched, launcher)

CLAUDE_PID, OTHER_CLAUDE_PID = 990_401, 990_501
CLAUDE_START = 1_764_400_000.7  # seconds since the epoch, with a fraction the identity drops


def _launcher_chain(claude_pid: int = CLAUDE_PID, start: float = CLAUDE_START, name: str = "claude",
                    cmdline: str = "claude --model x") -> list[rs.ProcessInfo]:
    """This process under two shells under one Claude Code process, as a Bash call runs the script."""
    me = os.getpid()
    return [
        rs.ProcessInfo(me, 990_403, "python", "python roadmap_state.py launched api", started=start + 61),
        rs.ProcessInfo(990_403, 990_402, "bash", "bash -c 'python roadmap_state.py'", started=start + 60),
        rs.ProcessInfo(990_402, claude_pid, "bash", "bash", started=start + 30),
        rs.ProcessInfo(claude_pid, 990_400, name, cmdline, started=start),
        rs.ProcessInfo(990_400, 0, "explorer", "explorer", started=start - 9000),
    ]


def _identity(claude_pid: int = CLAUDE_PID, start: float = CLAUDE_START) -> str:
    return f"{claude_pid}@{int(start)}"


def _other_session(start: float = CLAUDE_START) -> list[rs.ProcessInfo]:
    """Another Claude Code session, not in this process's lineage, still running."""
    return [rs.ProcessInfo(OTHER_CLAUDE_PID, 990_400, "claude", "claude", started=start - 500)]


def _launched_by(home: Path, identity: str, slice_id: str = "api") -> None:
    """The Log line `launched` writes, as if this or another session had run it."""
    state = rs.load_state(home, None)
    rs.append_log(state, f"lead {slice_id} launched: by={identity}")
    rs.save_state(state)


def test_launcher_identity_walks_through_a_shell_to_claude_code() -> None:
    first = _snap(*_launcher_chain())
    assert rs.launcher_identity(first) == _identity(), "the nearest Claude Code ancestor, its start in whole seconds"
    assert "." not in rs.launcher_identity(first).split("@")[1]
    # a minute later: another shell between, another process listed, the same Claude Code process
    later = _launcher_chain()
    later[0] = rs.ProcessInfo(os.getpid(), 990_404, "python", "python roadmap_state.py", started=CLAUDE_START + 121)
    later.append(rs.ProcessInfo(990_404, 990_403, "bash", "bash", started=CLAUDE_START + 120))
    later.append(rs.ProcessInfo(990_777, 1, "node", "node vite.js", started=CLAUDE_START + 100))
    assert rs.launcher_identity(_snap(*later)) == _identity()
    # the npm install form: node whose command line holds claude-code
    npm = _launcher_chain(name="node", cmdline="node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js")
    assert rs.launcher_identity(_snap(*npm)) == _identity()
    # an image the lookup does not expect, a plain node, a start time that cannot be read: no identity
    assert rs.launcher_identity(_snap(*_launcher_chain(name="claude-desktop"))) is None
    assert rs.launcher_identity(_snap(*_launcher_chain(name="node", cmdline="node server.js"))) is None
    unknown = _launcher_chain()
    unknown[3] = rs.ProcessInfo(CLAUDE_PID, 990_400, "claude", "claude", started=None)
    assert rs.launcher_identity(_snap(*unknown)) is None
    # a parent id reused by a process younger than its child is no parent
    reused = _launcher_chain()
    reused[3] = rs.ProcessInfo(CLAUDE_PID, 990_400, "claude", "claude", started=CLAUDE_START + 90)
    assert rs.launcher_identity(_snap(*reused)) is None


def test_launcher_identity_is_none_on_an_unreadable_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: None)
    assert rs.launcher_identity() is None
    assert rs.launcher_identity(NO_PROCESSES) is None, "this process not listed"
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: _snap(*_launcher_chain()))
    assert rs.launcher_identity() == _identity(), "no snapshot given: the script takes one"


def test_claude_code_process_predicate() -> None:
    assert rs.is_claude_code(_proc(1, 0, "claude", "claude -p"))
    assert rs.is_claude_code(_proc(1, 0, "node", "node C:/npm/node_modules/@anthropic-ai/claude-code/cli.js"))
    for info in (_proc(1, 0, "node", "node vite.js"), _proc(1, 0, "python", "python claude-code.py"),
                 _proc(1, 0, "claude-desktop", "claude-desktop")):
        assert not rs.is_claude_code(info), info


@needs_git
def test_launched_writes_the_identity_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: _snap(*_launcher_chain()))
    before = _log_lines(home)
    code, out = _main(home, monkeypatch, capsys, "launched", "api")
    assert code == 0 and out == {"slice": "api", "by": _identity()}, out
    after = _log_lines(home)
    assert len(after) == len(before) + 1 and after[-1].endswith(f"lead api launched: by={_identity()}"), after[-1]
    # no identity (the list cannot be read, or no Claude Code ancestor): no line, nothing written
    written = _state_file(home).read_bytes()
    for listing in (None, NO_PROCESSES):
        monkeypatch.setattr(rs, "_process_snapshot", lambda ports, s=listing: s)
        code, out = _main(home, monkeypatch, capsys, "launched", "api")
        assert code == 0 and out == {"slice": "api", "by": None}, out
        assert _state_file(home).read_bytes() == written
    code, out = _main(home, monkeypatch, capsys, "launched", "nope")
    assert code == 1 and "no slice 'nope'" in out["error"], out
    assert _state_file(home).read_bytes() == written


def test_free_log_refuses_the_launched_line() -> None:
    with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
        rs.check_log_text(f"lead api launched: by={_identity()}")
    with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
        rs.check_log_text("lead api launched: by=someone")
    for text in ("lead api relaunched by hand", "lead time is long", "smoke passed"):
        assert rs.check_log_text(text) == text


@needs_git
def test_launcher_of_reads_this_other_gone_and_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    mine = _snap(*_launcher_chain())
    assert rs.launcher_of(rs.load_state(home, None), "api", mine) is None, "no line: a lead leased as today"
    _launched_by(home, _identity())
    state = rs.load_state(home, None)
    assert rs.launcher_of(state, "api", mine) == "this"
    assert rs.launcher_of(state, "api", None) is None, "no list read: nothing rests on it"
    # this session is another process now (a fresh session): the old one still runs, or is gone
    fresh = _launcher_chain(claude_pid=OTHER_CLAUDE_PID, start=CLAUDE_START + 3600)
    old = rs.ProcessInfo(CLAUDE_PID, 990_400, "claude", "claude", started=CLAUDE_START + 0.2)
    assert rs.launcher_of(state, "api", _snap(*fresh, old)) == "other"
    assert rs.launcher_of(state, "api", _snap(*fresh)) == "gone"
    # its pid reused by another process (after a reboot): another start time, or not Claude Code
    reused = rs.ProcessInfo(CLAUDE_PID, 990_400, "claude", "claude", started=CLAUDE_START + 7200)
    assert rs.launcher_of(state, "api", _snap(*fresh, reused)) == "gone"
    editor = rs.ProcessInfo(CLAUDE_PID, 990_400, "code", "code", started=CLAUDE_START)
    assert rs.launcher_of(state, "api", _snap(*fresh, editor)) == "gone"
    # the last line counts: a relaunch by the fresh session wrote its own
    _launched_by(home, _identity(OTHER_CLAUDE_PID, CLAUDE_START + 3600))
    state = rs.load_state(home, None)
    assert rs.launcher_of(state, "api", _snap(*fresh, old)) == "this"
    assert rs.launcher_of(state, "api", mine) == "gone"
    assert rs.launcher_of(state, "ui", mine) is None, "another slice's line is not this one's"


@needs_git
def test_launcher_start_time_holds_within_two_seconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Old procps derives a start from the boot time and can move it by a second between two calls:
    the same pid with a start 1 s off on either side is the same process; 3 s off is a reused pid."""
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _launched_by(home, _identity())
    state = rs.load_state(home, None)
    lease = {"pid": OTHER_WATCHER_PID, "written": time.time(), "launcher": _identity(), "started": WATCHER_START}
    monkeypatch.setattr(rs, "_watch_double_sleep", lambda s: None)
    fresh = _launcher_chain(claude_pid=OTHER_CLAUDE_PID, start=CLAUDE_START + 3600)
    for shift, same in ((1, True), (-1, True), (3, False)):
        mine = _snap(*_launcher_chain(start=CLAUDE_START + shift))
        assert rs.launcher_of(state, "api", mine) == ("this" if same else "gone"), shift
        old = rs.ProcessInfo(CLAUDE_PID, 990_400, "claude", "claude", started=CLAUDE_START + shift)
        assert rs.launcher_of(state, "api", _snap(*fresh, old)) == ("other" if same else "gone"), shift
        assert rs.watcher_mine(lease, mine) is same, shift
        listed = _snap(*_launcher_chain(), _other_watcher(WATCHER_START + shift))
        assert rs.running_watcher(lease, listed, lambda s=listed: s) == (OTHER_WATCHER_PID if same else None), shift
        assert rs.spoken_go_of(_identity(), mine) is same, shift
        spoken = _spoken_state("running", f"go: spoken by={_identity()}")
        monkeypatch.setattr(rs, "_process_snapshot", lambda ports, s=mine: s)
        assert rs.go_spoken(spoken)["logged"] is not same, f"{shift}: an open line by this process is not written again"
    assert rs.START_TOLERANCE_S == 2


@needs_git
def test_a_watcher_poll_takes_no_process_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A poll reads no `launcher`, `mine` or `spoken`: a building slice with a `launched` line and an
    open spoken go still cost no process list (a PowerShell call a minute on Windows)."""
    home, _wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _launched_by(home, _identity())
    state = rs.load_state(home, None)
    rs.append_log(state, f"go: spoken by={_identity()}")
    rs.save_state(state)

    def no_list(ports: set[int]) -> rs.ProcessSnapshot:
        raise AssertionError("a poll took a process list")

    monkeypatch.setattr(rs, "_process_snapshot", no_list)
    slices: dict[str, dict[str, Any]] = {}
    for minute in (1, 2, 3):
        assert rs.watch_once(home, None, slices, now=t0 + minute * 60) == [], minute


@needs_git
def test_status_gives_the_launcher_of_each_building_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    asked: list[set[int]] = []
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: asked.append(ports) or _snap(*_launcher_chain()))
    # a state as the released version writes it: no line, so no process list is taken at all
    payload = rs.gather_status(home, None, None, use_gh=False)
    api = next(s for s in payload["slices"] if s["id"] == "api")
    assert api["status"] == "building" and api["launcher"] is None and asked == []
    assert all(s["launcher"] is None for s in payload["slices"])
    _launched_by(home, _identity())
    _launched_by(home, _identity(), "ui")  # ui is not building: never looked up
    payload = rs.gather_status(home, None, None, use_gh=False)
    launcher = {s["id"]: s["launcher"] for s in payload["slices"]}
    assert launcher == {"api": "this", "ui": None, "docs": None} and len(asked) == 1, (launcher, asked)
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: None)
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert next(s for s in payload["slices"] if s["id"] == "api")["launcher"] is None

    # launchers=False (the board): no process list, every launcher None
    def refuse(ports: set[int]) -> rs.ProcessSnapshot | None:
        raise AssertionError("no process list with launchers=False")

    monkeypatch.setattr(rs, "_process_snapshot", refuse)
    payload = rs.gather_status(home, None, None, use_gh=False, launchers=False)
    assert all(s["launcher"] is None for s in payload["slices"])


# ---------------------------------------------------------------- the watchdog's lease (its options, a second watcher)

OTHER_WATCHER_PID = 990_601
WATCHER_START = CLAUDE_START + 200  # the other watcher's process start


def _other_watcher(start: float = WATCHER_START) -> rs.ProcessInfo:
    """Another session's watcher process, still running."""
    return rs.ProcessInfo(OTHER_WATCHER_PID, 990_600, "python", "python roadmap_state.py watch --interval 60", started=start)


def _lease_of_other_watcher(home: Path) -> Path:
    """The lease another session's watcher wrote: its pid, its start time, its options."""
    lease = rs.watch_lease_path(home, "demo")
    options = {"gh": False, "forget": [], "launcher": _identity(OTHER_CLAUDE_PID), "started": WATCHER_START}
    rs.write_watch_lease(lease, time.time(), pid=OTHER_WATCHER_PID, options=options)
    return lease


def _no_poll(*args: Any, **kwargs: Any) -> list[str]:
    raise AssertionError("a refused watch never polls")


def test_watch_lease_holds_the_options_and_the_watchers_start(tmp_path: Path) -> None:
    lease = tmp_path / "roadmap-watch-abc-demo.lease"
    now = time.time()
    options = {"gh": True, "forget": ["api", "ui"], "launcher": _identity(), "started": CLAUDE_START + 61}
    rs.write_watch_lease(lease, now, pid=4242, options=options)
    assert json.loads(lease.read_text(encoding="utf-8")) == {"version": 1, "pid": 4242, "written": now, **options}
    assert rs.read_watch_lease(lease) == {"pid": 4242, "written": now}, "the plain read is as today"
    assert rs.read_watch_lease(lease, full=True) == {"pid": 4242, "written": now, **options}
    # no options: the file the released version writes
    rs.write_watch_lease(lease, now, pid=4242)
    assert json.loads(lease.read_text(encoding="utf-8")) == {"version": 1, "pid": 4242, "written": now}
    assert rs.read_watch_lease(lease, full=True) == {"pid": 4242, "written": now}
    # an identity or a start that could not be read is written null and reads as absent
    rs.write_watch_lease(lease, now, pid=4242, options={**options, "launcher": None, "started": None})
    assert rs.read_watch_lease(lease, full=True) == {"pid": 4242, "written": now, "gh": True, "forget": ["api", "ui"]}
    # a bad value is that key's absence only: the lease still reads, and reading never raises
    base = {"version": 1, "pid": 4242, "written": now}
    bad = [
        ("gh", "yes"), ("gh", 1), ("gh", None), ("forget", "api"), ("forget", [1]), ("forget", {"api": 1}),
        ("launcher", 7), ("launcher", "me"), ("launcher", "12@"), ("launcher", True),
        ("started", True), ("started", "x"), ("started", -1), ("started", [1]),
    ]
    for key, value in bad:
        lease.write_text(json.dumps({**base, key: value}), encoding="utf-8")
        assert rs.read_watch_lease(lease, full=True) == {"pid": 4242, "written": now}, (key, value)
        assert rs.read_watch_lease(lease) == {"pid": 4242, "written": now}, (key, value)
    for text in ("NaN", "Infinity", "-Infinity", "1e999", str(10**400)):
        lease.write_text(json.dumps(base)[:-1] + f', "started": {text}}}', encoding="utf-8")
        assert rs.read_watch_lease(lease, full=True) == {"pid": 4242, "written": now}, text


def test_watch_lease_written_by_the_released_version_reads_as_today(tmp_path: Path) -> None:
    lease = tmp_path / "roadmap-watch-abc-demo.lease"
    now = time.time()
    lease.write_text(json.dumps({"version": 1, "pid": OTHER_WATCHER_PID, "written": now}), encoding="utf-8")
    old = {"pid": OTHER_WATCHER_PID, "written": now}
    assert rs.read_watch_lease(lease) == old and rs.read_watch_lease(lease, full=True) == old
    listed = _snap(*_launcher_chain(), _other_watcher())
    facts = rs.watcher_facts(tmp_path, "demo", now, rs.read_watch_lease(lease, full=True), listed)
    assert facts["gh"] is None and facts["mine"] is None and facts["pid"] == OTHER_WATCHER_PID
    # its process runs, but the lease holds no start time: never a refusal, no second look
    assert rs.running_watcher(old, listed, lambda: pytest.fail("no second look")) is None


@needs_git
def test_watch_writes_its_options_and_identity_every_turn_from_one_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path)
    make_state(home)
    lease = rs.watch_lease_path(home, "demo")
    asked: list[set[int]] = []
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: asked.append(ports) or _snap(*_launcher_chain()))
    seen: list[Any] = []

    def poll(root: Path, slug: Any, slices: Any, use_gh: bool = False, now: Any = None) -> list[str]:
        seen.append(rs.read_watch_lease(lease, full=True))
        return []

    clock = {"now": time.time()}
    _watch_turns(home, monkeypatch, 2, poll, clock)
    mine = {"pid": os.getpid(), "written": clock["now"], "gh": False, "forget": [],
            "launcher": _identity(), "started": CLAUDE_START + 61}
    assert seen == [mine, mine], seen
    assert len(asked) == 1, "one process list per watch start, never one per poll"
    # --once with --gh and --forget: the options as given
    monkeypatch.setattr(rs, "watch_once", lambda *a, **k: [])
    assert rs.watch(home, None, 60, True, False, ["api", "ui"], True, clock=lambda: clock["now"]) == 0
    assert rs.read_watch_lease(lease, full=True) == {**mine, "gh": True, "forget": ["api", "ui"]}
    # a list that cannot be read: no identity, no start, the watch still runs
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: None)
    assert rs.watch(home, None, 60, True, False, [], False, clock=lambda: clock["now"]) == 0
    assert rs.read_watch_lease(lease, full=True) == {"pid": os.getpid(), "written": clock["now"], "gh": False, "forget": []}


WATCHER_REFUSAL = f"error a watcher for demo already runs (pid {OTHER_WATCHER_PID})"


@needs_git
def test_watch_refuses_a_second_watcher_while_the_first_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path)
    make_state(home)
    lease = _lease_of_other_watcher(home)
    before = lease.read_bytes()
    looks: list[int] = []
    paused: list[float] = []
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: looks.append(1) or _snap(*_launcher_chain(), _other_watcher()))
    monkeypatch.setattr(rs, "_watch_double_sleep", paused.append)
    monkeypatch.setattr(rs, "watch_once", _no_poll)
    capsys.readouterr()
    for once in (True, False):
        looks[:], paused[:] = [], []
        assert rs.watch(home, None, 60, once, False, [], False) == 1
        assert capsys.readouterr().out.splitlines() == [WATCHER_REFUSAL]
        assert lease.read_bytes() == before, "the lease is not touched"
        # it looked again about once a second for five seconds before it refused
        assert paused == [1] * rs.WATCH_DOUBLE_RETRY_S and len(looks) == 1 + rs.WATCH_DOUBLE_RETRY_S
    assert not rs.watch_state_path(home, "demo").exists(), "no poll, no watch file"
    # through the CLI: the same line, exit 1, as the watch's other fatal starts
    monkeypatch.chdir(home)
    assert rs.main(["watch", "--interval", "60", "--reset", "--gh"]) == 1
    assert capsys.readouterr().out.splitlines() == [WATCHER_REFUSAL]
    assert lease.read_bytes() == before
    # the first watcher ended: the same start goes through, at once, and the lease is this one's
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: _snap(*_launcher_chain()))
    monkeypatch.setattr(rs, "watch_once", lambda *a, **k: [])
    paused[:] = []
    assert rs.watch(home, None, 60, True, False, [], False) == 0
    assert paused == [] and capsys.readouterr().out == ""
    record = rs.read_watch_lease(lease, full=True)
    assert record is not None and record["pid"] == os.getpid() and record["launcher"] == _identity()


@needs_git
def test_watch_rearmed_right_after_a_stop_goes_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path)
    make_state(home)
    paused: list[float] = []
    monkeypatch.setattr(rs, "_watch_double_sleep", paused.append)
    monkeypatch.setattr(rs, "watch_once", lambda *a, **k: [])
    # the old watcher is still listed at the first look (its stop is under way), gone at a later one
    for still_listed in range(1, rs.WATCH_DOUBLE_RETRY_S + 1):
        lease = _lease_of_other_watcher(home)
        looks: list[int] = []

        def listing(ports: set[int], n: int = still_listed) -> rs.ProcessSnapshot:
            looks.append(1)
            return _snap(*_launcher_chain(), *([_other_watcher()] if len(looks) <= n else []))

        monkeypatch.setattr(rs, "_process_snapshot", listing)
        paused[:] = []
        capsys.readouterr()
        assert rs.watch(home, None, 60, True, True, ["api"], True) == 0, still_listed
        assert capsys.readouterr().out == ""
        assert paused == [1] * still_listed, (still_listed, paused)
        record = rs.read_watch_lease(lease, full=True)
        assert record is not None and record["pid"] == os.getpid() and record["forget"] == ["api"]
    # a look again that cannot read the list cannot check: it never refuses
    _lease_of_other_watcher(home)
    answers = iter([_snap(*_launcher_chain(), _other_watcher()), None])
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: next(answers))
    paused[:] = []
    assert rs.watch(home, None, 60, True, False, [], False) == 0
    assert paused == [1]


@needs_git
def test_watch_never_refuses_a_lease_it_cannot_tie_to_a_running_watcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home = make_repo(tmp_path)
    make_state(home)
    lease = rs.watch_lease_path(home, "demo")
    paused: list[float] = []
    monkeypatch.setattr(rs, "_watch_double_sleep", paused.append)
    monkeypatch.setattr(rs, "watch_once", lambda *a, **k: [])
    chain = _launcher_chain()

    def released(home: Path) -> None:  # the lease as the released version writes it: no start time
        rs.write_watch_lease(lease, time.time(), pid=OTHER_WATCHER_PID)

    def of_this_process(home: Path) -> None:  # this very process, re-entering `watch`
        rs.write_watch_lease(lease, time.time(), pid=os.getpid(),
                             options={"gh": False, "forget": [], "launcher": _identity(), "started": CLAUDE_START + 61})

    cases = [
        ("its pid reused by another process", _lease_of_other_watcher, _snap(*chain, _other_watcher(WATCHER_START + 3600))),
        ("its process ended", _lease_of_other_watcher, _snap(*chain)),
        ("the list cannot be read", _lease_of_other_watcher, None),
        ("a lease of the released version", released, _snap(*chain, _other_watcher())),
        ("a lease of this process", of_this_process, _snap(*chain)),
        ("no lease", lambda home: lease.unlink(), _snap(*chain, _other_watcher())),
    ]
    for name, write, listing in cases:
        write(home)
        monkeypatch.setattr(rs, "_process_snapshot", lambda ports, s=listing: s)
        paused[:] = []
        capsys.readouterr()
        assert rs.watch(home, None, 60, True, False, [], False) == 0, name
        assert capsys.readouterr().out == "", name
        assert paused == [], f"{name}: no second look"
        record = rs.read_watch_lease(lease, full=True)
        assert record is not None and record["pid"] == os.getpid(), name


@needs_git
def test_watch_refused_while_a_real_watcher_runs_and_accepted_after_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    lease = rs.watch_lease_path(home, "demo")
    first = subprocess.Popen(
        [sys.executable, str(SCRIPT), "watch", "--interval", "60"], cwd=home,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    record: dict[str, Any] | None = None
    try:
        deadline = time.time() + 60
        while time.time() < deadline and first.poll() is None:
            record = rs.read_watch_lease(lease, full=True)
            if record is not None:
                break
            time.sleep(0.2)
        assert first.poll() is None and record is not None, "the first watcher runs and wrote its lease"
        if "started" not in record:
            pytest.skip("this platform's process list gives no start time: the refusal cannot fire")
        monkeypatch.setattr(rs, "_watch_double_sleep", lambda seconds: None)
        monkeypatch.setattr(rs, "watch_once", _no_poll)
        capsys.readouterr()
        assert rs.watch(home, None, 60, True, False, [], False) == 1
        assert capsys.readouterr().out.splitlines() == [f"error a watcher for demo already runs (pid {record['pid']})"]
        assert rs.read_watch_lease(lease, full=True) == record, "the first watcher's lease stays"
    finally:
        # the venv's python may be a launcher with the real interpreter as its child: stop both
        if record is not None and record["pid"] != first.pid:
            rs._kill_process(int(record["pid"]))
        first.kill()
        first.wait(timeout=30)
    assert first.poll() is not None
    gone_by = time.time() + 30
    while True:
        listing = rs._process_snapshot(set())
        held = listing.processes.get(int(record["pid"])) if listing is not None else None
        if held is None or held.started is None or int(held.started) != int(record["started"]):
            break
        assert time.time() < gone_by, "the first watcher's process is gone"
        time.sleep(0.2)
    monkeypatch.setattr(rs, "watch_once", lambda *a, **k: [])
    assert rs.watch(home, None, 60, True, False, [], False) == 0
    after = rs.read_watch_lease(lease, full=True)
    assert after is not None and after["pid"] == os.getpid()


@needs_git
def test_watcher_facts_give_gh_and_whose_watcher_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    lease = rs.watch_lease_path(home, "demo")
    now = time.time()
    mine = _snap(*_launcher_chain())

    def facts(snapshot: rs.ProcessSnapshot | None, **options: Any) -> dict[str, Any]:
        rs.write_watch_lease(lease, now, pid=OTHER_WATCHER_PID, options=options or None)
        return rs.watcher_facts(home, "demo", now, None, snapshot)

    assert facts(mine, gh=True, forget=[], launcher=_identity(), started=WATCHER_START)["mine"] is True
    got = facts(mine, gh=False, forget=[], launcher=_identity(OTHER_CLAUDE_PID), started=WATCHER_START)
    assert got["mine"] is False and got["gh"] is False
    assert facts(mine, gh=True, forget=[], launcher=_identity())["gh"] is True
    assert facts(mine, gh=True, forget=[], launcher=None, started=None)["mine"] is None, "a watcher with no identity"
    assert facts(None, gh=True, forget=[], launcher=_identity())["mine"] is None, "no list read"
    assert facts(NO_PROCESSES, gh=True, forget=[], launcher=_identity())["mine"] is None, "this process has no identity"
    old = facts(mine)  # a lease of the released version
    assert old["gh"] is None and old["mine"] is None and old["pid"] == OTHER_WATCHER_PID
    lease.unlink()
    assert rs.watcher_facts(home, "demo", now) == {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}
    # status: one process list at most, and none for a lease with no launcher
    asked: list[set[int]] = []
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: asked.append(ports) or mine)
    rs.write_watch_lease(lease, now, pid=OTHER_WATCHER_PID)
    watcher = rs.gather_status(home, None, [], use_gh=False)["watcher"]
    assert watcher["gh"] is None and watcher["mine"] is None and asked == [], (watcher, asked)
    rs.write_watch_lease(lease, now, pid=OTHER_WATCHER_PID,
                         options={"gh": True, "forget": ["api"], "launcher": _identity(), "started": WATCHER_START})
    watcher = rs.gather_status(home, None, [], use_gh=False)["watcher"]
    assert watcher["gh"] is True and watcher["mine"] is True and len(asked) == 1, (watcher, asked)
    _launched_by(home, _identity())  # a building slice's launcher too: still one list
    asked[:] = []
    payload = rs.gather_status(home, None, [], use_gh=False)
    assert payload["watcher"]["mine"] is True and _api(payload)["launcher"] == "this" and len(asked) == 1
    # a plain status shows no watcher: it takes no list for it
    state = rs.load_state(home, None)
    state.sections["Log"] = "\n".join(
        line for line in state.sections["Log"].splitlines() if " launched: by=" not in line
    )
    rs.save_state(state)
    asked[:] = []
    assert "watcher" not in rs.gather_status(home, None, None, use_gh=False) and asked == []

    # the board (launchers=False): `mine` None, no list taken
    def refuse(ports: set[int]) -> rs.ProcessSnapshot | None:
        raise AssertionError("no process list with launchers=False")

    monkeypatch.setattr(rs, "_process_snapshot", refuse)
    watcher = rs.gather_status(home, None, None, use_gh=False, with_lease=True, launchers=False)["watcher"]
    assert watcher["gh"] is True and watcher["mine"] is None


ENDED_REFUSAL = ("its task is not reported ended: check the task list, then run it again with --ended;"
                 " nothing changed")


@needs_git
def test_relaunch_session_end_refused_for_this_sessions_lead_without_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _launched_by(home, _identity())
    mine = lambda ports: _snap(*_launcher_chain())  # noqa: E731
    original = _state_file(home).read_bytes()
    with pytest.raises(rs.RoadmapError) as refused:
        _relaunch(home, cause="session-end", snapshot=mine)
    assert str(refused.value).endswith(ENDED_REFUSAL), str(refused.value)
    assert _state_file(home).read_bytes() == original, "a refusal leaves the state file as it was"
    monkeypatch.setattr(rs, "_process_snapshot", mine)
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "session-end")
    assert code == 1 and out["error"].endswith(ENDED_REFUSAL), out
    assert _state_file(home).read_bytes() == original
    # the session read its task list and says the task ended: the relaunch goes, uncounted
    code, out = _main(home, monkeypatch, capsys, "relaunch", "api", "--cause", "session-end", "--ended")
    assert code == 0 and out["relaunched"] is True and out["relaunches"] == 0, out
    assert _log_lines(home)[-1].endswith("relaunch api cause=session-end relaunches=0")


@needs_git
def test_relaunch_session_end_refused_while_another_session_that_started_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _launched_by(home, _identity(OTHER_CLAUDE_PID, CLAUDE_START - 500))
    listing = lambda ports: _snap(*_launcher_chain(), *_other_session())  # noqa: E731
    original = _state_file(home).read_bytes()
    for ended in (False, True):  # --ended speaks for this session's tasks only
        with pytest.raises(rs.RoadmapError) as refused:
            _relaunch(home, cause="session-end", ended=ended, snapshot=listing)
        message = str(refused.value)
        assert "another session that still runs started it" in message and message.endswith("nothing changed"), message
        assert _state_file(home).read_bytes() == original
    # a limit relaunch does not ask whose lead it is
    assert _relaunch(home, cause="limit", snapshot=listing)["relaunched"] is True


@needs_git
def test_relaunch_refused_while_a_headless_lead_names_the_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    back = wt.as_posix().replace("/", "\\") if sys.platform == "win32" else wt.as_posix()
    marker = f'--append-system-prompt "roadmap lead-api in {back}"'
    leads = [
        rs.ProcessInfo(990_601, 990_400, "claude", f"claude -p --model x {marker}", started=CLAUDE_START + 5),
        rs.ProcessInfo(990_602, 990_400, "node", f"node /npm/@anthropic-ai/claude-code/cli.js -p {marker}",
                       started=CLAUDE_START + 5),
    ]
    original = _state_file(home).read_bytes()
    # no `launched` line (a row an old session leased) and a line of a session that is gone: the process decides
    for line in (None, _identity(990_999)):
        if line is not None:
            _launched_by(home, line)
            original = _state_file(home).read_bytes()
        for lead in leads:
            for cause in ("session-end", "limit"):
                with pytest.raises(rs.RoadmapError) as refused:
                    _relaunch(home, cause=cause, ended=cause == "session-end",
                              snapshot=lambda ports, p=lead: _snap(*_launcher_chain(), p))
                message = str(refused.value)
                assert f"pid {lead.pid}" in message and message.endswith("nothing changed"), message
                assert _state_file(home).read_bytes() == original
    # a stalled relaunch keeps its own check: a Claude Code process is never one it counts
    assert _relaunch(home, cause="stalled", snapshot=lambda ports: _snap(*_launcher_chain(), *leads))["relaunched"]


@needs_git
def test_relaunch_session_end_and_limit_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    # a leftover test runner and dev server of a dead session still name the worktree
    leftovers = [
        _proc(990_701, 1, "python", f"python -m pytest {wt.as_posix()}/tests"),
        _proc(990_702, 1, "node", f"node {wt.as_posix()}/node_modules/vite/bin/vite.js"),
    ]
    with_leftovers = lambda ports: _snap(*_launcher_chain(), *leftovers)  # noqa: E731
    original = _state_file(home).read_bytes()

    def passes(cause: str, ended: bool = False, snapshot: Any = with_leftovers) -> None:
        out = _relaunch(home, cause=cause, ended=ended, snapshot=snapshot)
        assert out["relaunched"] is True and out["relaunches"] == 0, out
        _state_file(home).write_bytes(original)

    # no line (leased without `launched`, or by the released version): as today
    passes("session-end")
    passes("limit")
    passes("session-end", snapshot=lambda ports: None)
    # gone: the launching process ended, or its pid now belongs to a process with another start time
    _launched_by(home, _identity(OTHER_CLAUDE_PID, CLAUDE_START - 500))
    original = _state_file(home).read_bytes()
    passes("session-end")
    reused = [rs.ProcessInfo(OTHER_CLAUDE_PID, 990_400, "claude", "claude", started=CLAUDE_START + 9)]
    passes("session-end", snapshot=lambda ports: _snap(*_launcher_chain(), *leftovers, *reused))
    # the list cannot be read: nothing is refused on it
    passes("session-end", snapshot=lambda ports: None)
    # this session's lead whose task ended
    _launched_by(home, _identity())
    original = _state_file(home).read_bytes()
    passes("session-end", ended=True)
    passes("limit")
    # the leftovers still refuse a stalled relaunch, as before
    with pytest.raises(rs.RoadmapError, match="still runs in"):
        _relaunch(home, cause="stalled", snapshot=with_leftovers)


@needs_git
def test_relaunch_ended_goes_with_session_end_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    original = _state_file(home).read_bytes()
    for kw in ({"cause": "stalled"}, {"cause": "limit"}, {"cause": "slot"}, {"pause": "limit"}):
        with pytest.raises(rs.RoadmapError, match="--ended goes with --cause session-end"):
            _relaunch(home, ended=True, **kw)
    assert _state_file(home).read_bytes() == original


@needs_git
def test_released_version_state_relaunches_session_end_as_today(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A row the released version leased (no `launched` line), relaunched through the CLI with the
    machine's real process list."""
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    assert not any(" launched: " in line for line in _log_lines(home))
    out = run_cli(home, "relaunch", "api", "--cause", "session-end")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["relaunched"] is True and _row(home)["relaunches"] == "0"
    status = run_cli(home, "status", "--no-gh")
    assert next(s for s in json.loads(status.stdout)["slices"] if s["id"] == "api")["launcher"] is None


def test_remove_worktrees_leaves_a_marked_headless_lead_alone(tmp_path: Path) -> None:
    wt = tmp_path / "worktrees" / "home-api"
    marker = f'--append-system-prompt "roadmap lead-api in {wt.as_posix()}"'
    snap = _snap(
        _proc(50, 1, "claude", f"claude -p {marker}"),
        _proc(51, 1, "node", f"node /npm/@anthropic-ai/claude-code/cli.js -p {marker}"),
        _proc(52, 1, "node", f"node {wt.as_posix()}/node_modules/vite/bin/vite.js"),
    )
    snap.listeners[5173] = [51, 52]
    stop, holders = rs.processes_to_stop(snap, wt, 5173, protected=set())
    assert [p.pid for p in stop] == [52], "a headless lead is never stopped, whatever its install form"
    assert [p.pid for p in holders] == [50, 51], "it is reported as a holder"


@needs_git
def test_remove_worktrees_does_not_stop_a_headless_lead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    marker = f'--append-system-prompt "roadmap lead-api in {wt.as_posix()}"'
    snap = _snap(_proc(4250, 1, "node", f"node /npm/@anthropic-ai/claude-code/cli.js -p {marker}"),
                 _proc(4251, 1, "claude", f"claude -p {marker}"))
    monkeypatch.setattr(rs, "_process_snapshot", lambda ports: snap)
    kills: list[int] = []
    monkeypatch.setattr(rs, "_kill_process", lambda pid: kills.append(pid) or True)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert kills == [] and "stopped" not in result, result


def test_ps_start_line_parses_the_start_time() -> None:
    """One line of `ps -A -o pid= -o lstart=`: a pid and its start, or None when the line holds
    no pid or its date does not parse (another locale, another number of words)."""
    expected = time.mktime(time.strptime("Sun Nov 29 10:00:05 2026", "%a %b %d %H:%M:%S %Y"))
    assert rs._ps_start_line("  412 Sun Nov 29 10:00:05 2026") == (412, expected)
    padded = rs._ps_start_line("    7 Mon Nov  9 08:01:02 2026")
    assert padded is not None and padded[0] == 7
    assert rs._ps_start_line("  123 So 29 Nov 10:00:05 2026") is None, "a German date: no start"
    assert rs._ps_start_line("  413 Sun Foo 99 10:00:05 2026") is None
    assert rs._ps_start_line("  414 2026-11-29 10:00:05") is None, "another number of words"
    assert rs._ps_start_line("  500") is None and rs._ps_start_line(" junk line") is None


def _two_ps(args_out: str, start_out: str | None, calls: list[tuple[list[str], dict[str, Any]]]) -> Any:
    """A fake `subprocess.run` for the POSIX branch: the args list, then the start list (None: that
    call fails)."""
    def fake_run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kw))
        if "lstart=" in argv:
            if start_out is None:
                return subprocess.CompletedProcess(argv, 1, "", "ps: unknown keyword lstart")
            return subprocess.CompletedProcess(argv, 0, start_out, "")
        return subprocess.CompletedProcess(argv, 0, args_out, "")
    return fake_run


def test_posix_snapshot_reads_the_start_times_in_a_second_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The command lines come from the released call alone; the start times from a second one,
    merged by pid. A pid in one list and not in the other has no start time."""
    calls: list[tuple[list[str], dict[str, Any]]] = []
    args_out = "  412     1 /usr/local/bin/claude -p x\n    9     1 sleep 30\n"
    start_out = "  412 Sun Nov 29 10:00:05 2026\n  777 Sun Nov 29 10:00:06 2026\n"
    monkeypatch.setattr(rs.subprocess, "run", _two_ps(args_out, start_out, calls))
    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    monkeypatch.delenv("LC_TIME", raising=False)
    snap = rs._posix_snapshot(set())
    assert snap is not None and set(snap.processes) == {412, 9}, "a pid only in the start list is no process"
    expected = time.mktime(time.strptime("Sun Nov 29 10:00:05 2026", "%a %b %d %H:%M:%S %Y"))
    assert snap.processes[412] == rs.ProcessInfo(412, 1, "claude", "/usr/local/bin/claude -p x", expected)
    assert snap.processes[9] == rs.ProcessInfo(9, 1, "sleep", "sleep 30"), "no start listed: None"
    (first, first_kw), (second, second_kw) = calls
    assert first == ["ps", "-ww", "-A", "-o", "pid=", "-o", "ppid=", "-o", "args="], "the released call"
    assert first_kw.get("env") is None, "the first call's environment is the user's, unchanged"
    assert second == ["ps", "-A", "-o", "pid=", "-o", "lstart="]
    # only the date is made English: every other variable is the user's own, none forced or dropped
    changed = {k: v for k, v in second_kw["env"].items() if os.environ.get(k) != v}
    assert changed == {"LC_TIME": "C"} and set(second_kw["env"]) == set(os.environ) | {"LC_TIME"}, changed


def test_posix_snapshot_keeps_the_command_lines_under_another_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    """A user's own LC_ALL wins over LC_TIME: a German date parses to nothing, and the command
    lines and image names are untouched (the `--cause stalled` guard still sees its tools)."""
    calls: list[tuple[list[str], dict[str, Any]]] = []
    args_out = "  123     1 /usr/bin/python3 -m pytest /wt\n  124   123 node x.js\n"
    start_out = "  123 So 29 Nov 10:00:05 2026\n  124 Mo 30 Nov 10:00:05 2026\n"
    monkeypatch.setattr(rs.subprocess, "run", _two_ps(args_out, start_out, calls))
    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    snap = rs._posix_snapshot(set())
    assert snap is not None
    assert snap.processes[123] == rs.ProcessInfo(123, 1, "python3", "/usr/bin/python3 -m pytest /wt")
    assert snap.processes[124] == rs.ProcessInfo(124, 123, "node", "node x.js")
    assert all(p.started is None for p in snap.processes.values())


def test_posix_snapshot_survives_a_failing_start_call(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(rs.subprocess, "run", _two_ps("    9     1 claude\n", None, calls))
    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    snap = rs._posix_snapshot(set())
    assert snap is not None and snap.processes == {9: rs.ProcessInfo(9, 1, "claude", "claude")}

    def raising_second(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        if "lstart=" in argv:
            raise subprocess.TimeoutExpired(argv, 30)
        return subprocess.CompletedProcess(argv, 0, "    9     1 claude\n", "")
    monkeypatch.setattr(rs.subprocess, "run", raising_second)
    snap = rs._posix_snapshot(set())
    assert snap is not None and snap.processes == {9: rs.ProcessInfo(9, 1, "claude", "claude")}


def test_process_snapshot_reads_a_start_time() -> None:
    """The real list: a process started now reads a start time within a minute of now, and the
    same value from a second snapshot."""
    if rs._process_snapshot(set()) is None:
        pytest.skip("no process lookup on this platform")
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    launched_at = time.time()
    try:
        first = rs._process_snapshot(set())
        second = rs._process_snapshot(set())
    finally:
        sleeper.kill()
        sleeper.wait(timeout=10)
    assert first is not None and second is not None
    started = first.processes[sleeper.pid].started
    assert started is not None and abs(started - launched_at) < 60, (started, launched_at)
    assert int(second.processes[sleeper.pid].started) == int(started)


@needs_git
def test_watch_prints_nothing_for_a_paused_slice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "30m")
    minutes = range(25, 400, 75)  # past stale-after, past twice it, and hours on
    unpaused = poll_lines(home, {}, t0, minutes)
    assert any(line.startswith("dead id=api") for _, line in unpaused), "the same slice unpaused has lines"
    for kind in ("limit", "slot"):
        _relaunch(home, pause=kind, now=datetime.fromtimestamp(t0))
        assert poll_lines(home, {}, t0, minutes) == [], kind
        _set(home, "api", "blocked=")


@needs_git
def test_dispatch_counts_a_paused_slice_out_and_lists_its_cause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    plan = rs.next_dispatch(rs.load_state(home, None), rs.gather_status(home, None, None, use_gh=False), home)
    assert plan["building"] == ["api"] and plan["slots"] == 1
    t = datetime(2026, 11, 26, 14, 5)
    for kind, text in (("limit", "paused: usage limit, retry after 2026-11-26T15:05"),
                       ("slot", "paused: waiting for a lead slot")):
        _relaunch(home, pause=kind, now=t)
        plan = rs.next_dispatch(rs.load_state(home, None), rs.gather_status(home, None, None, use_gh=False), home)
        assert plan["building"] == [] and plan["slots"] == 2, plan
        assert plan["waiting"]["api"] == text, plan["waiting"]
        assert "api" not in [entry["id"] for entry in plan["dispatch"]]


@needs_git
def test_status_payload_separates_paused_from_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    _set(home, "ui", "blocked=needs the second API key")
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, pause="limit", now=t)
    payload = rs.gather_status(home, None, None, use_gh=False, now=t.timestamp())
    by_id = {s["id"]: s for s in payload["slices"]}
    assert by_id["api"]["status"] == "paused" and by_id["ui"]["status"] == "blocked"
    assert payload["counts"]["paused"] == 1 and payload["counts"]["blocked"] == 1 and payload["counts"]["building"] == 0
    assert payload["attention"]["blocked"] == 1
    assert by_id["api"]["paused"] == {"cause": "limit", "retry_after": "2026-11-26T15:05", "due": False}
    assert by_id["api"]["flags"] == [], "a paused slice is no lead to flag"
    assert by_id["ui"]["paused"] is None
    assert payload["paused"] == [{"id": "api", "cause": "limit", "retry_after": "2026-11-26T15:05", "due": False}]
    _relaunch(home, pause="slot", now=t)
    payload = rs.gather_status(home, None, None, use_gh=False, now=t.timestamp())
    assert payload["paused"] == [{"id": "api", "cause": "slot", "retry_after": None, "due": True}]


@needs_git
def test_next_brief_does_not_call_a_paused_slice_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    _building(home, tmp_path)
    assert run_cli(home, "relaunch", "api", "--pause", "limit").returncode == 0
    brief = _next(home)
    assert not any("blocked" in line for line in brief["todo"]), brief["todo"]
    assert brief["where"] == "Roadmap demo is running: 0 built, 0 building, 1 paused, 1 waiting.", brief["where"]
    # the same slice under a person's block is listed as blocked
    assert run_cli(home, "set", "slice", "api", "blocked=needs the second API key").returncode == 0
    brief = _next(home)
    assert "Public API is blocked: needs the second API key" in brief["todo"], brief["todo"]


NEAR_MISSES = (
    "paused: awaiting production approval",
    "Paused: waiting for a lead slot",
    "paused: waiting for a lead slot.",
    "paused: usage limit, retry after tomorrow",
    "paused: usage limit, retry after 2026-11-26T14:05 or so",
)


@needs_git
def test_a_hand_written_paused_text_is_an_ordinary_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    later = datetime(2026, 11, 27, 9, 0)
    for text in NEAR_MISSES:
        assert rs.pause_of(text) is None, text
        _set(home, "api", f"blocked={text}")
        payload = rs.gather_status(home, None, None, use_gh=False)
        api = next(s for s in payload["slices"] if s["id"] == "api")
        assert api["status"] == "blocked" and api["paused"] is None, (text, api["status"])
        assert payload["paused"] == [] and payload["counts"]["blocked"] == 1, text
        plan = rs.next_dispatch(rs.load_state(home, None), payload, home)
        assert plan["waiting"]["api"] == f"blocked: {text}", plan["waiting"]
        written = _state_file(home).read_bytes()
        for how in ({"cause": "limit"}, {"cause": "slot"}, {"cause": "stalled"}, {"pause": "limit"}):
            with pytest.raises(rs.RoadmapError, match="is blocked: "):
                _relaunch(home, now=later, **how)
        assert _state_file(home).read_bytes() == written, text
    # the two forms the script writes are the pauses
    assert rs.pause_of("paused: waiting for a lead slot") == {"cause": "slot", "retry_after": None}
    assert rs.pause_of("paused: usage limit, retry after 2026-11-26T14:05") == {
        "cause": "limit", "retry_after": "2026-11-26T14:05"
    }


@needs_git
def test_an_open_pr_wins_over_a_pause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    building = row(plan="p.md", **{"lead-id": "lead-api"})
    base = facts(plan_in_trunk=True, worktree_registered=True, worktree_exists=True)
    for text in ("paused: waiting for a lead slot", "paused: usage limit, retry after 2026-11-26T15:05"):
        paused = dict(building, blocked=text)
        assert rs.derive_status(paused, base) == "paused"
        assert rs.derive_status(paused, dict(base, pr={"state": "OPEN"})) == "pr-open", text
        assert rs.derive_status(paused, dict(base, pr={"state": "CLOSED"})) == "paused"
        assert rs.derive_status(paused, dict(base, pr="unknown")) == "paused"
        assert rs.derive_status(paused, dict(base, merged=True)) == "merged"
    # not over an ordinary block: a person's block holds whatever the PR says
    assert rs.derive_status(dict(building, blocked="tests red"), dict(base, pr={"state": "OPEN"})) == "blocked"
    # a lead that opened its PR, then died on the usage limit and was paused
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, pause="limit", now=t)
    later = (t + timedelta(minutes=90)).timestamp()
    assert _api(rs.gather_status(home, None, None, use_gh=False, now=later))["status"] == "paused", "the control"
    open_pr = {"state": "OPEN", "number": 12, "url": "https://github.com/x/y/pull/12", "merged_at": None,
               "base": "main", "head": "feature/api"}
    monkeypatch.setattr(rs, "_pr_for_branch", lambda branch, root, use_gh, base_sha: dict(open_pr) if branch == "feature/api" else None)
    payload = rs.gather_status(home, None, None, use_gh=False, now=later)
    api = _api(payload)
    assert api["status"] == "pr-open" and api["paused"] is None, api
    assert payload["paused"] == [] and payload["counts"]["paused"] == 0, "the probe never relaunches it"
    # the watcher says it is done, so the merge path takes it
    slices = {"api": {"stage": "dead", "printed": 0.0, "seen": ""}}
    assert rs.watch_once(home, None, slices, now=later) == ["done id=api status=pr-open"]


def test_state_file_keys_and_columns_are_those_of_the_released_format() -> None:
    """Copied from `git show 55b6937:plugins/roadmap/scripts/roadmap_state.py`: a pause is a
    `blocked` text, never a new key or column, so either version reads the other's file."""
    assert rs.HEADER_KEYS == (
        "status", "home", "merge-policy", "integration-branch", "concurrency",
        "implementers-per-lead", "stale-after", "wave", "env-template",
        "setup-install", "setup-env-source", "setup-port-base", "setup-checks",
        "preview-url", "board-url", "board-pid", "baseline-failures", "codex", "integration-worktree",
        "approved-repos", "tune-round", "home-created",
    )
    assert rs.SLICE_COLUMNS == (
        "id", "title", "lane", "depends-on", "plan-after", "wave", "size", "contract", "codex",
        "description", "model", "tunes", "lead",
        "branch", "worktree", "port", "plan", "pr", "base-sha", "started", "lead-id",
        "relaunches", "blocked",
    )
    assert rs.GATE_COLUMNS == (
        "id", "title", "lane", "owner", "kind", "blocks", "handoff-blocks", "done-when", "ready-when", "ticked",
        "kickoff",
    )
    assert rs.REPO_COLUMNS == (
        "name", "path", "trunk", "home", "setup-install", "setup-checks", "setup-env-source", "setup-port-base",
    )


RELEASED = "55b6937"


def _log_the_three_stores(home: Path) -> None:
    """Append one line of each store (go, models, look-at) and a go took line, as this branch writes them."""
    state = rs.load_state(home, None)
    for text in ("go: on section=planning", "models: top=second builder=third", "look-at keys: docs/a.html | b",
                 "go took: kept dev as the trunk",
                 "agent integrator-w1 started: role=integrator attempt=1",
                 "agent integrator-w1 ended: outcome=blocked attempt=1 report: a `tick` and $(x) | b",
                 "agent plan-api started: role=planner attempt=1 cause=dead",
                 "integration wave 1: api came in through the cut of ui", "integration wave 1: started",
                 "integration wave 1: merged ui through the cut of api", "integration wave 1: checks ui passed",
                 "integration wave 1: conflict on api: integrator started", "integration wave 1: PR #9 opened"):
        rs.append_log(state, text)
    rs.save_state(state)


@needs_git
def test_the_released_script_reads_a_state_file_this_branch_wrote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = SCRIPT.parents[3]
    found = subprocess.run(["git", "cat-file", "-e", f"{RELEASED}^{{commit}}"], cwd=repo, capture_output=True)
    if found.returncode != 0:
        pytest.skip(f"commit {RELEASED} is not in this clone")
    released = tmp_path / "released"
    for folder in ("plugins/roadmap/scripts/", "plugins/roadgit/scripts/"):
        for name in git(repo, "ls-tree", "--name-only", RELEASED, folder).splitlines():
            if name.endswith(".py"):
                blob = subprocess.run(["git", "show", f"{RELEASED}:{name}"], cwd=repo, capture_output=True, check=True)
                (released / name).parent.mkdir(parents=True, exist_ok=True)
                (released / name).write_bytes(blob.stdout)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    for row_id in ("r-stalled", "r-limit", "r-session-end", "r-slot"):
        state.slices.append(rs._blank_slice(
            id=row_id, title=f"Row {row_id}", worktree=(tmp_path / "worktrees" / f"home-{row_id}").as_posix(),
            branch=f"feature/{row_id}", **{"lead-id": f"lead-{row_id}"},
        ))
    rs.apply_set(state, "slice", "api", [f"worktree={(tmp_path / 'worktrees' / 'home-api').as_posix()}", "lead-id=lead-api"])
    rs.apply_set(state, "slice", "ui", [f"worktree={(tmp_path / 'worktrees' / 'home-ui').as_posix()}", "lead-id=lead-ui"])
    rs.save_state(state)
    t = datetime(2026, 11, 26, 14, 5)
    _relaunch(home, "api", pause="limit", now=t)
    _relaunch(home, "ui", pause="slot", now=t)
    _relaunch(home, "r-stalled", cause="stalled", now=t)
    _relaunch(home, "r-limit", pause="limit", now=t - timedelta(hours=2))
    _relaunch(home, "r-limit", cause="limit", now=t)  # out of a pause whose minute has passed
    _relaunch(home, "r-session-end", cause="session-end", now=t)
    _relaunch(home, "r-slot", pause="slot", now=t - timedelta(hours=1))
    _relaunch(home, "r-slot", cause="slot", now=t)
    mine = {row["id"]: row for row in rs.load_state(home, None).slices}
    assert mine["api"]["blocked"] == "paused: usage limit, retry after 2026-11-26T15:05"
    assert mine["ui"]["blocked"] == "paused: waiting for a lead slot"
    _log_the_three_stores(home)  # the released script reads a Log holding the go, models and look-at lines
    out = subprocess.run(
        [sys.executable, str(released / "plugins" / "roadmap" / "scripts" / "roadmap_state.py"), "status", "--no-gh"],
        cwd=home, capture_output=True, encoding="utf-8",
        env={**os.environ, "ROADMAP_PLUGIN_ROADGIT": str(released / "plugins" / "roadgit")},
    )
    assert out.returncode == 0, out.stdout + out.stderr
    theirs = {item["id"]: item for item in json.loads(out.stdout)["slices"]}
    assert set(theirs) == set(mine)
    for row_id, row in mine.items():
        for column in ("blocked", "started", "relaunches"):
            assert theirs[row_id][column] == row[column], (row_id, column, theirs[row_id][column])
    # the released script knows no pause: to it a paused row is blocked, as it was before
    assert theirs["api"]["status"] == "blocked" and theirs["ui"]["status"] == "blocked"
    assert mine["r-stalled"]["relaunches"] == "1" and mine["r-limit"]["relaunches"] == "0"


# --------------------------------------------------------------------------
# the branch cut: `dispatch`'s merge_in, `cut-check` and `cut` (step 2)
# --------------------------------------------------------------------------

CUT_QUESTION = 'alpha\'s `parse()` returns "a list" and beta\'s returns $(touch pwned); a dict | a set?'
CUT_RECOMMENDED = 'keep beta\'s dict; run `make check` | then `echo "done"`'
CUT_KEYS = {
    "id", "branch", "worktree", "in_progress", "merging", "unmerged", "remaining", "markers", "dirty", "tip", "ok", "answer",
}
OPEN_PR = {"state": "OPEN", "number": 1, "url": "u", "merged_at": None, "base": "main"}


def _cut_world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conflict: bool = True, eol: str = "\n", cut: bool = True,
) -> tuple[Path, Path]:
    """`gamma` depends on `alpha`, `beta` and `delta` (policy integrate), all with a branch of one commit
    from main. With `conflict`, alpha and beta change the same line of shared.txt, else different ones;
    delta adds one file that quotes conflict markers; notes.txt (on main) quotes one too. `cut`: gamma's
    worktree is cut from alpha, with a row that holds worktree, branch, base-sha and started.
    Returns (home, gamma's worktree)."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    git(home, "config", "core.autocrlf", "false")

    def put(path: Path, lines: list[str]) -> None:
        path.write_bytes((eol.join(lines) + eol).encode("utf-8"))

    put(home / "shared.txt", ["one", "two", "three", "four", "five"])
    put(home / "notes.txt", ["<<<<<<< a quoted example, not a conflict"])
    git(home, "add", "-A")
    git(home, "commit", "-q", "-m", "Add shared files")
    git(home, "push", "-q", "origin", "main")
    state = make_state(home)
    state.header["merge-policy"] = "integrate"
    for sid, deps in (("alpha", ""), ("beta", ""), ("delta", ""), ("gamma", "alpha,beta,delta")):
        state.slices.append(rs._blank_slice(id=sid, title=sid.title(), **{"depends-on": deps}))
    for sid in ("alpha", "beta", "delta", "gamma"):
        rs.apply_set(state, "slice", sid, [f"branch=feature/{sid}"])
    rs.save_state(state)
    edits = {
        "alpha": ["one", "ALPHA", "three", "four", "five"],
        "beta": ["one", "BETA", "three", "four", "five"] if conflict else ["one", "two", "three", "BETA", "five"],
    }
    for sid in ("alpha", "beta", "delta"):
        wt = tmp_path / "worktrees" / f"home-{sid}"
        git(home, "worktree", "add", "-q", str(wt), "-b", f"feature/{sid}", "main")
        if sid == "delta":
            put(wt / "delta.txt", ["<<<<<<< quoted by delta", "body", ">>>>>>> quoted by delta"])
        else:
            put(wt / "shared.txt", edits[sid])
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", f"{sid} work")
    gamma = tmp_path / "worktrees" / "home-gamma"
    if cut:
        base = git(home, "rev-parse", "feature/alpha")
        git(home, "worktree", "add", "-q", str(gamma), "-b", "feature/gamma", "feature/alpha")
        _set(home, "gamma", f"worktree={gamma.as_posix()}", f"base-sha={base}", "started=2026-11-20T10:00")
    return home, gamma


def _try_merge(wt: Path, branch: str) -> int:
    return subprocess.run(["git", "merge", "--no-ff", "--no-edit", branch], cwd=wt, capture_output=True).returncode


def _check(home: Path, slice_id: str = "gamma") -> dict[str, Any]:
    return rs.cut_check(rs.load_state(home, None), home, slice_id)


def _cut_report(branch: str = "feature/beta", status: str = "blocked", **over: str) -> str:
    fields = {
        "slice": "gamma", "branch": branch, "status": status, "resolved": "none",
        "question": CUT_QUESTION if status == "blocked" else "none",
        "recommended": CUT_RECOMMENDED if status == "blocked" else "none", "concerns": "none",
    }
    fields.update(over)
    return "chatter\n\n## Cut report\n" + "".join(f"- {key}: {value}\n" for key, value in fields.items())


def _dispatch_plan(home: Path) -> dict[str, Any]:
    """`dispatch` over a payload where alpha, beta and delta have open PRs and gamma is planned."""
    state = rs.load_state(home, None)
    items = [
        {"id": sid, "status": "pr-open", "flags": [], "depends-on": "", "lane": "repo", "deps_merged": True,
         "wave": "1", "branch": f"feature/{sid}"}
        for sid in ("alpha", "beta", "delta")
    ] + [{"id": "gamma", "status": "planned", "flags": [], "depends-on": "alpha,beta,delta", "lane": "repo",
          "deps_merged": True, "wave": "1", "branch": "feature/gamma"}]
    return rs.next_dispatch(state, status_payload(trunk_ref="origin/main", slices=items, gates=[]), home)


@needs_git
def test_dispatch_merge_in_lists_only_the_branches_the_slice_lacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, cut=False)
    first = _dispatch_plan(home)["dispatch"][0]
    assert first["id"] == "gamma" and first["existing"] == "none" and first["base_ref"] == "feature/alpha"
    assert first["merge_in"] == ["feature/beta", "feature/delta"], "no branch yet: every dependency but the base"
    # a worktree cut from alpha and nothing merged: the same two, and `existing` says nothing about it
    base = git(home, "rev-parse", "feature/alpha")
    git(home, "worktree", "add", "-q", str(gamma), "-b", "feature/gamma", "feature/alpha")
    _set(home, "gamma", f"worktree={gamma.as_posix()}", f"base-sha={base}", "started=2026-11-20T10:00")
    cut = _dispatch_plan(home)["dispatch"][0]
    assert cut["existing"] == "worktree" and cut["merge_in"] == ["feature/beta", "feature/delta"]
    assert _try_merge(gamma, "feature/delta") == 0
    after_delta = _dispatch_plan(home)["dispatch"][0]
    assert after_delta["existing"] == "worktree" and after_delta["merge_in"] == ["feature/beta"]
    assert _try_merge(gamma, "feature/beta") != 0, "a conflict, left in progress"
    assert _dispatch_plan(home)["dispatch"][0]["merge_in"] == ["feature/beta"], "a merge in progress is not a merge"
    git(gamma, "checkout", "--theirs", "shared.txt")
    git(gamma, "add", "-A")
    git(gamma, "commit", "-q", "--no-edit")
    done = _dispatch_plan(home)["dispatch"][0]
    assert done["existing"] == "worktree" and done["merge_in"] == []
    # a branch that is not this row's (no base-sha) is a mismatch and is merged from scratch
    _set(home, "gamma", "base-sha=")
    mismatch = _dispatch_plan(home)["dispatch"][0]
    assert mismatch["existing"] == "mismatch" and mismatch["merge_in"] == ["feature/beta", "feature/delta"]


@needs_git
def test_cut_check_a_clean_cut_and_its_unfinished_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    start = _check(home)
    assert set(start) == CUT_KEYS and start["ok"] is False
    assert start["remaining"] == ["feature/beta", "feature/delta"] and start["in_progress"] is False
    assert start["merging"] is None and start["unmerged"] == [] and start["markers"] == [] and start["dirty"] == []
    assert start["branch"] == "feature/gamma" and start["worktree"] == gamma.as_posix()
    assert _try_merge(gamma, "feature/delta") == 0
    one_of_two = _check(home)
    assert one_of_two["remaining"] == ["feature/beta"] and one_of_two["ok"] is False
    assert one_of_two["tip"] == git(gamma, "rev-parse", "HEAD")
    assert _try_merge(gamma, "feature/beta") == 0
    clean = _check(home)
    assert clean["ok"] is True and clean["remaining"] == [] and clean["markers"] == [], clean
    assert clean["tip"] == git(gamma, "rev-parse", "HEAD") != one_of_two["tip"]
    # the marker-like lines quoted by notes.txt (never touched) and delta.txt (one side only) are not reported
    assert (gamma / "notes.txt").read_text(encoding="utf-8").startswith("<<<<<<<")
    assert (gamma / "delta.txt").read_text(encoding="utf-8").startswith("<<<<<<<")
    # a tree that is not clean is not ok; an ignored file is no change
    (home / ".git" / "info").mkdir(exist_ok=True)
    (home / ".git" / "info" / "exclude").write_text("ignored.log\n", encoding="utf-8")
    (gamma / "ignored.log").write_text("noise\n", encoding="utf-8")
    assert _check(home)["ok"] is True
    (gamma / "scratch.txt").write_text("left behind\n", encoding="utf-8")
    dirty = _check(home)
    assert dirty["dirty"] == ["scratch.txt"] and dirty["ok"] is False
    with pytest.raises(rs.RoadmapError, match="no worktree on disk"):
        rs.cut_check(rs.load_state(home, None), home, "alpha")


@needs_git
def test_cut_check_names_a_conflict_in_progress_its_paths_and_its_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch)
    assert _try_merge(gamma, "feature/delta") == 0
    assert _try_merge(gamma, "feature/beta") != 0
    check = _check(home)
    assert check["in_progress"] is True and check["merging"] == "feature/beta" and check["unmerged"] == ["shared.txt"]
    assert check["remaining"] == ["feature/beta"] and check["dirty"] == [] and check["ok"] is False
    # the dependency moved on since a dead session left the merge: no branch head is that MERGE_HEAD
    beta = tmp_path / "worktrees" / "home-beta"
    git(beta, "commit", "-q", "--allow-empty", "-m", "beta moved on")
    assert _check(home)["merging"] == "stale"
    # after `git add -A` the abort succeeds and leaves the tree clean; a file left behind is dirty
    git(gamma, "add", "-A")
    git(gamma, "merge", "--abort")
    (gamma / "scratch.txt").write_text("left behind\n", encoding="utf-8")
    after = _check(home)
    assert after["in_progress"] is False and after["merging"] is None and after["unmerged"] == []
    assert after["dirty"] == ["scratch.txt"] and after["remaining"] == ["feature/beta"] and after["ok"] is False


@needs_git
@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_cut_check_reports_a_marker_a_cut_merge_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eol: str) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, eol=eol)
    assert _try_merge(gamma, "feature/delta") == 0
    assert _try_merge(gamma, "feature/beta") != 0
    assert b"<<<<<<<" in (gamma / "shared.txt").read_bytes()
    git(gamma, "add", "-A")
    git(gamma, "commit", "-q", "--no-edit")  # committed with the markers still in
    kept = _check(home)
    assert kept["markers"] == ["shared.txt"] and kept["ok"] is False and kept["remaining"] == []
    assert kept["in_progress"] is False and kept["dirty"] == []
    # resolved by hand in a later commit: the marker is gone from the file
    (gamma / "shared.txt").write_bytes((eol.join(["one", "ALPHA and BETA", "three"]) + eol).encode("utf-8"))
    git(gamma, "commit", "-q", "-am", "Resolve")
    resolved = _check(home)
    assert resolved["markers"] == [] and resolved["ok"] is True


@needs_git
def test_cut_question_text_passes_through_no_shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)
    report = tmp_path / "report.md"
    report.write_text(_cut_report(), encoding="utf-8")
    out = run_cli(home, "cut", "gamma", "--resolving", "feature/beta")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {
        "id": "gamma", "branch": "feature/beta", "blocked": "cut: resolving feature/beta", "start": 1, "counted": True,
        "log": "cut gamma: resolving feature/beta (start 1)",
    }
    out = run_cli(home, "cut", "gamma", "--question-from", str(report))
    assert out.returncode == 0, out.stdout + out.stderr
    text = f"cut conflict: feature/beta: {CUT_QUESTION} Recommended: {CUT_RECOMMENDED}; owner: user"
    result = json.loads(out.stdout)
    assert result["blocked"] == text and result["question"] == CUT_QUESTION and result["recommended"] == CUT_RECOMMENDED
    assert set(result) == {"id", "branch", "blocked", "question", "recommended", "log"}
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == text, "the state file holds the text unchanged"
    assert not (home / "pwned").exists() and not list(tmp_path.rglob("pwned")), "nothing in the text was run"
    assert rs.cut_of(text) == {
        "state": "question", "branch": "feature/beta", "question": CUT_QUESTION, "recommended": CUT_RECOMMENDED,
    }
    log = rs.load_state(home, None).sections["Log"].splitlines()
    assert log[-1].endswith(f"cut gamma: question on feature/beta: {CUT_QUESTION}")
    # the status payload names the cut beside the blocked text; any other block has none
    payload = rs.gather_status(home, None, None, use_gh=False)
    gamma_item = next(s for s in payload["slices"] if s["id"] == "gamma")
    assert gamma_item["status"] == "blocked" and gamma_item["blocked"] == text
    assert gamma_item["cut"] == {**rs.cut_of(text), "answer": None} and gamma_item["paused"] is None
    assert next(s for s in payload["slices"] if s["id"] == "alpha")["cut"] is None
    _set(home, "alpha", "blocked=needs a person")
    assert next(s for s in rs.gather_status(home, None, None, use_gh=False)["slices"] if s["id"] == "alpha")["cut"] is None
    # refusals: a report of another slice, a done report, another branch while resolving
    state = rs.load_state(home, None)
    with pytest.raises(rs.RoadmapError, match="is for slice 'alpha'"):
        rs.cut_question(state, "gamma", _cut_report(slice="alpha"))
    with pytest.raises(rs.RoadmapError, match="holds no question"):
        rs.cut_question(state, "gamma", _cut_report(status="done"))
    rs.cut_resolving(state, "gamma", "feature/delta")
    with pytest.raises(rs.RoadmapError, match="is resolving feature/delta"):
        rs.cut_question(state, "gamma", _cut_report(branch="feature/beta"))
    with pytest.raises(rs.RoadmapError, match="' Recommended: '"):
        rs.cut_question_text("feature/beta", "one. Recommended: two", "three")
    for question in ("", "none", "a\nb", "x" * 301):
        with pytest.raises(rs.RoadmapError):
            rs.cut_question_text("feature/beta", question, "ok")


def test_a_cut_report_needs_a_question_and_a_recommendation_when_blocked() -> None:
    heading, keys = rs.REPORT_SPECS["cut"]
    assert heading == "## Cut report" and keys == (
        "slice", "branch", "status", "resolved", "question", "recommended", "concerns"
    )
    done = rs.parse_report(_cut_report(status="done", resolved="src/app.py"), "cut")
    assert list(done) == list(keys) and done["status"] == "done" and done["resolved"] == "src/app.py"
    blocked = rs.parse_report(_cut_report(), "cut")
    assert blocked["question"] == CUT_QUESTION and blocked["recommended"] == CUT_RECOMMENDED
    for key in ("question", "recommended"):
        for empty in ("", "none"):
            with pytest.raises(rs.RoadmapError, match=f"needs a {key}"):
                rs.parse_report(_cut_report(**{key: empty}), "cut")
        assert rs.parse_report(_cut_report(**{key: "x" * 300}), "cut")[key] == "x" * 300
        with pytest.raises(rs.RoadmapError, match="at most 300"):
            rs.parse_report(_cut_report(**{key: "x" * 301}), "cut")
    with pytest.raises(rs.RoadmapError, match=r"missing \['recommended'\]"):
        rs.parse_report(re.sub(r"- recommended: .*\n", "", _cut_report()), "cut")


def test_cut_report_parser_edges(tmp_path: Path) -> None:
    """The block the cut kickoff asks for, as an agent writes it: the last block wins, a later heading ends it,
    and a done report carries `none` where a blocked one carries its question."""
    first = _cut_report(question="an earlier draft", recommended="an earlier draft")
    last = _cut_report(status="done", resolved="src/app.py, tests/test_app.py", concerns="the lock file regenerated")
    parsed = rs.parse_report(first + "\nmore chatter\n" + last + "\n## Notes\n- status: blocked\n", "cut")
    assert parsed["status"] == "done" and parsed["question"] == "none" and parsed["concerns"] == "the lock file regenerated"
    assert parsed["slice"] == "gamma" and parsed["branch"] == "feature/beta"
    for status in ("maybe", "Done", ""):
        with pytest.raises(rs.RoadmapError, match="status"):
            rs.parse_report(_cut_report(status=status, question="q", recommended="r"), "cut")
    indented = "## Cut report\n" + "".join(
        f"    - {key}: {value}\n" for key, value in (
            ("slice", "gamma"), ("branch", "feature/beta"), ("status", "blocked"), ("resolved", "none"),
            ("question", "One side renames x, the other deletes it."), ("recommended", "Keep the rename."), ("concerns", "none"),
        )
    )
    assert rs.parse_report(indented, "cut")["question"] == "One side renames x, the other deletes it."
    with pytest.raises(rs.RoadmapError, match="no '## Cut report' block"):
        rs.parse_report("## Integrator report\n- wave: 1\n", "cut")
    report = tmp_path / "cut.md"
    report.write_text(_cut_report(question=""), encoding="utf-8")
    refused = run_cli(tmp_path, "report", str(report), "--kind", "cut")
    assert refused.returncode == 1 and "needs a question" in json.loads(refused.stdout)["error"]
    report.write_text(_cut_report(), encoding="utf-8")
    ok = run_cli(tmp_path, "report", str(report), "--kind", "cut")
    assert ok.returncode == 0 and json.loads(ok.stdout)["status"] == "blocked"


@needs_git
def test_cut_resolving_counts_starts_from_the_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)

    def call(*argv: str) -> dict[str, Any]:
        out = run_cli(home, "cut", "gamma", *argv)
        assert out.returncode == 0, out.stdout + out.stderr
        return json.loads(out.stdout)

    assert call("--resolving", "feature/beta")["start"] == 1
    assert call("--resolving", "feature/beta")["start"] == 2
    limited = call("--resolving", "feature/beta", "--after-limit")
    assert limited["start"] == 2 and limited["counted"] is False and limited["log"].endswith("(after limit)")
    assert call("--resolving", "feature/beta")["start"] == 3, "counted from the Log, the limit start not raising it"
    assert call("--resolving", "feature/delta")["start"] == 1, "another branch counts for itself"
    assert call("--resolving", "feature/beta")["start"] == 1, "after a start for another merge"
    asked = call("--no-report", "feature/beta")
    assert asked["blocked"] == (
        "cut conflict: feature/beta: The agent that merges feature/beta into this slice's branch gave no usable report"
        " twice. Recommended: start the agent once more.; owner: user"
    ) and asked["log"] == "cut gamma: no report on feature/beta"
    assert rs.cut_of(asked["blocked"])["state"] == "question"
    answered = call("--resolving", "feature/beta")
    assert answered["start"] == 1 and answered["log"].endswith("(start 1, owner answered)")
    assert call("--resolving", "feature/beta")["start"] == 2
    assert call("--clear")["cleared"] == "cut: resolving feature/beta"
    assert call("--resolving", "feature/beta")["start"] == 1, "a clear ends the count"
    refused = run_cli(home, "cut", "gamma", "--clear", "--after-limit")
    assert "--after-limit goes with --resolving" in json.loads(refused.stdout)["error"]


@needs_git
def test_a_cut_start_after_a_limit_end_is_not_counted_in_a_fresh_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each call is its own process, as a fresh session's would be: the Log alone says the cut agent
    ended on a usage limit, so the next `--resolving` is not counted without `--after-limit`."""
    home, _gamma = _cut_world(tmp_path, monkeypatch)

    def call(*argv: str) -> dict[str, Any]:
        out = run_cli(home, *argv)
        assert out.returncode == 0, out.stdout + out.stderr
        return json.loads(out.stdout)

    assert call("cut", "gamma", "--resolving", "feature/beta")["start"] == 1
    call("agent", "start", "cut-gamma", "--role", "cut", "--subject", "gamma")
    call("agent", "end", "cut-gamma", "--outcome", "limit")
    waiting = {e["name"]: e for e in _status_live(home)["agents"]}["cut-gamma"]
    assert waiting["wait_until"] and waiting["lost"] is False
    again = call("cut", "gamma", "--resolving", "feature/beta")
    assert again["counted"] is False and again["start"] == 1 and again["log"].endswith("(after limit)"), again
    call("agent", "start", "cut-gamma", "--role", "cut", "--subject", "gamma", "--cause", "limit")
    assert call("cut", "gamma", "--resolving", "feature/beta")["counted"] is True, "the open restart: counted again"
    # one-shot: once the restart ends any other way, the next start counts
    call("agent", "end", "cut-gamma", "--outcome", "no-report")
    counted = call("cut", "gamma", "--resolving", "feature/beta")
    assert counted["counted"] is True and counted["start"] == 3, counted
    # `--after-limit` stays accepted and means the same
    flagged = call("cut", "gamma", "--resolving", "feature/beta", "--after-limit")
    assert flagged["counted"] is False and flagged["start"] == 3


@needs_git
def test_cut_refuses_a_pause_and_a_persons_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)
    assert rs.cut_clear(rs.load_state(home, None), "gamma") == {"id": "gamma", "cleared": "", "log": None}
    for text in ("paused: waiting for a lead slot", "paused: usage limit, retry after 2026-11-26T15:05", "needs the owner",
                 "cut: resolving", "cut: resolving feature/beta now"):
        _set(home, "gamma", f"blocked={text}")
        written = _state_file(home).read_bytes()
        for call in (
            lambda: rs.cut_clear(rs.load_state(home, None), "gamma"),
            lambda: rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta"),
            lambda: rs.cut_no_report(rs.load_state(home, None), "gamma", "feature/beta"),
            lambda: rs.cut_question(rs.load_state(home, None), "gamma", _cut_report()),
        ):
            with pytest.raises(rs.RoadmapError, match="is blocked: "):
                call()
        assert _state_file(home).read_bytes() == written, text
    # the report's `resolved` goes into the Log line of the clear
    _set(home, "gamma", "blocked=")
    rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")
    report = tmp_path / "done.md"
    report.write_text(_cut_report(status="done", resolved="shared.txt: kept both lines"), encoding="utf-8")
    cleared = run_cli(home, "cut", "gamma", "--clear", "--report-from", str(report))
    assert cleared.returncode == 0, cleared.stdout
    assert json.loads(cleared.stdout)["log"] == "cut gamma: cleared (resolved: shared.txt: kept both lines)"
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == ""
    again = rs.cut_clear(rs.load_state(home, None), "gamma")
    assert again["cleared"] == "" and again["log"] is None, "safe to ask twice"


@needs_git
def test_cut_done_moves_base_sha_once_and_only_over_cut_merges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    first_base = rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"]

    def done(where: Path) -> dict[str, Any]:
        out = run_cli(where, "cut", "gamma", "--done")
        assert out.returncode == 0, out.stdout + out.stderr
        return json.loads(out.stdout)

    early = done(home)
    assert early["moved"] is False and early["declined"] is True
    assert "not yet merged: feature/beta, feature/delta" in early["reason"]
    assert _try_merge(gamma, "feature/delta") == 0
    # a lead's own commit between the cut merges: never swallowed
    (gamma / "lead.txt").write_text("lead work\n", encoding="utf-8")
    git(gamma, "add", "lead.txt")
    git(gamma, "commit", "-q", "-m", "Lead work")
    assert _try_merge(gamma, "feature/beta") == 0
    refused = done(home)
    assert refused["moved"] is False and refused["declined"] is True and "is no merge of a dependency" in refused["reason"]
    assert rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"] == first_base
    assert "cut gamma: done" not in rs.load_state(home, None).sections.get("Log", "")


@needs_git
def test_cut_done_asked_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    base = rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"]
    assert _try_merge(gamma, "feature/delta") == 0 and _try_merge(gamma, "feature/beta") == 0
    tip = git(gamma, "rev-parse", "HEAD")
    out = run_cli(home, "cut", "gamma", "--done")
    moved = json.loads(out.stdout)
    assert moved["moved"] is True and moved["declined"] is False and moved["was"] == base and moved["base_sha"] == tip
    assert moved["log"] == f"cut gamma: done, base-sha {base[:12]} to {tip[:12]}"
    assert rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"] == tip
    written = _state_file(home).read_bytes()
    twice = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert twice["moved"] is False and twice["declined"] is False and twice["reason"] == "base-sha is already the head"
    assert _state_file(home).read_bytes() == written


@needs_git
def test_a_cleared_cut_row_is_planned_and_comes_back_from_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    plan = home / "docs" / "plans" / "gamma.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# plan\n", encoding="utf-8")
    git(home, "add", "docs/plans/gamma.md")
    git(home, "commit", "-q", "-m", "Add the gamma plan")
    git(home, "push", "-q", "origin", "main")
    _set(home, "gamma", "plan=docs/plans/gamma.md")
    open_branches = ("feature/alpha", "feature/beta", "feature/delta")
    monkeypatch.setattr(
        rs, "_pr_for_branch",
        lambda branch, root, use_gh, base_sha: dict(OPEN_PR, head=branch) if branch in open_branches else None,
    )
    base = rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"]
    assert rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")["start"] == 1
    assert _try_merge(gamma, "feature/delta") == 0 and _try_merge(gamma, "feature/beta") == 0
    assert rs.cut_clear(rs.load_state(home, None), "gamma")["cleared"] == "cut: resolving feature/beta"

    def check_comes_back() -> None:
        row_now = rs.slice_row(rs.load_state(home, None), "gamma")
        assert row_now["blocked"] == "" and row_now["lead-id"] == "" and row_now["worktree"] and row_now["started"]
        payload = rs.gather_status(home, None, None, use_gh=False)
        item = next(s for s in payload["slices"] if s["id"] == "gamma")
        assert item["status"] == "planned" and item["cut"] is None, item
        assert rs.watch_once(home, None, {}, now=time.time()) == [], "a planned row draws no watchdog event"
        plan_now = rs.next_dispatch(rs.load_state(home, None), payload, home)
        assert [d["id"] for d in plan_now["dispatch"]] == ["gamma"], plan_now
        assert plan_now["dispatch"][0]["existing"] == "worktree" and plan_now["dispatch"][0]["merge_in"] == []
        # the lead slots are full: it waits, with its worktree kept
        payload["slices"] = [dict(s, status="building") if s["id"] == "alpha" else s for s in payload["slices"]]
        state = rs.load_state(home, None)
        state.header["concurrency"] = "1"
        full = rs.next_dispatch(state, payload, home)
        assert full["dispatch"] == [] and full["waiting"]["gamma"] == "no free slot"

    assert git(gamma, "rev-parse", "HEAD") != base, "the head is past base-sha by the cut merges alone"
    check_comes_back()
    done = rs.cut_done(rs.load_state(home, None), home, "gamma")
    assert done["moved"] is True and rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"] == done["tip"] != base
    check_comes_back()
    assert git(gamma, "rev-parse", "HEAD") == rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"]


@pytest.mark.parametrize("text", [
    "cut: resolving", "cut: resolving feature/x extra", "Cut: resolving feature/x", "cut: resolving  feature/x",
    "cut conflict: feature/x: q", "cut conflict: feature/x: q Recommended: r",
    "cut conflict: feature/x q Recommended: r; owner: user", "cut conflict: feature/x: q Recommended: r; owner: user.",
    "cut conflict: feature/x: Recommended: r; owner: user",
])
def test_cut_near_misses_are_ordinary_blocks_never_paused(text: str) -> None:
    assert rs.cut_of(text) is None and rs.pause_of(text) is None
    base = facts(plan_in_trunk=True, worktree_registered=True, worktree_exists=True)
    assert rs.derive_status(row(plan="p.md", blocked=text, **{"lead-id": "lead-api"}), base) == "blocked"


def test_the_two_cut_texts_derive_as_blocked_and_never_as_paused() -> None:
    texts = (
        rs.cut_resolving_text("feature/beta"),
        rs.cut_question_text("feature/beta", "Which one stays?", "the dict."),
    )
    assert texts == (
        "cut: resolving feature/beta", "cut conflict: feature/beta: Which one stays? Recommended: the dict.; owner: user",
    )
    base = facts(plan_in_trunk=True, worktree_registered=True, worktree_exists=True)
    for text in texts:
        assert rs.cut_of(text) is not None and rs.pause_of(text) is None
        for lead in ({}, {"lead-id": "lead-api"}):
            blocked = row(plan="p.md", blocked=text, **lead)
            assert rs.derive_status(blocked, base) == "blocked"
            assert rs.derive_status(blocked, dict(base, pr={"state": "OPEN"})) == "blocked"
    assert rs.cut_of(texts[0])["state"] == "resolving" and rs.cut_of(texts[1])["question"] == "Which one stays?"
    # what `cut --clear` leaves: a worktree, a branch, a moved base-sha, no lead and no block
    left = row(plan="p.md", worktree="w", branch="feature/api", started="2026-11-20T10:00", **{"base-sha": "abc"})
    assert rs.derive_status(left, base) == "planned"
    assert rs.derive_status(left, dict(base, deps_merged=False)) == "queued"


@needs_git
def test_worktrees_remove_keeps_a_row_with_a_cut_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    api_wt = (tmp_path / "worktrees" / "home-api").as_posix()
    base = _merged_worktree(home, Path(api_wt), "feature/api", "api")  # its branch is an ancestor of the trunk
    rs.apply_set(state, "slice", "api", [f"worktree={api_wt}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    for text in (rs.cut_resolving_text("feature/beta"), rs.cut_question_text("feature/beta", "Which?", "this one.")):
        _set(home, "api", f"blocked={text}")
        result = rs.remove_worktrees(rs.load_state(home, None), home, "dev")
        assert result == {"removed": [], "skipped": [{"path": api_wt, "reason": "cut in progress"}]}, text
        assert Path(api_wt).is_dir()
    _set(home, "api", "blocked=needs a person")  # any other text: git decides, as before
    assert rs.remove_worktrees(rs.load_state(home, None), home, "dev")["removed"] == [api_wt]


@needs_git
def test_the_released_script_reads_a_state_file_with_cut_texts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = SCRIPT.parents[3]
    found = subprocess.run(["git", "cat-file", "-e", f"{RELEASED}^{{commit}}"], cwd=repo, capture_output=True)
    if found.returncode != 0:
        pytest.skip(f"commit {RELEASED} is not in this clone")
    released = tmp_path / "released"
    for folder in ("plugins/roadmap/scripts/", "plugins/roadgit/scripts/"):
        for name in git(repo, "ls-tree", "--name-only", RELEASED, folder).splitlines():
            if name.endswith(".py"):
                blob = subprocess.run(["git", "show", f"{RELEASED}:{name}"], cwd=repo, capture_output=True, check=True)
                (released / name).parent.mkdir(parents=True, exist_ok=True)
                (released / name).write_bytes(blob.stdout)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    for row_id in ("r-resolving", "r-question", "r-moved"):
        state.slices.append(rs._blank_slice(
            id=row_id, title=f"Row {row_id}", worktree=(tmp_path / "worktrees" / f"home-{row_id}").as_posix(),
            branch=f"feature/{row_id}", **{"base-sha": "0123456789abcdef0123456789abcdef01234567"},
        ))
    rs.save_state(state)
    rs.cut_resolving(rs.load_state(home, None), "r-resolving", "feature/beta")
    rs.cut_question(rs.load_state(home, None), "r-question", _cut_report(slice="r-question"))
    # `cut --done` moved this one's base-sha past where the row was cut
    _set(home, "r-moved", "base-sha=fedcba9876543210fedcba9876543210fedcba98")
    mine = {row_["id"]: row_ for row_ in rs.load_state(home, None).slices}
    assert "|" in mine["r-question"]["blocked"]
    _log_the_three_stores(home)
    out = subprocess.run(
        [sys.executable, str(released / "plugins" / "roadmap" / "scripts" / "roadmap_state.py"), "status", "--no-gh"],
        cwd=home, capture_output=True, encoding="utf-8",
        env={**os.environ, "ROADMAP_PLUGIN_ROADGIT": str(released / "plugins" / "roadgit")},
    )
    assert out.returncode == 0, out.stdout + out.stderr
    theirs = {item["id"]: item for item in json.loads(out.stdout)["slices"]}
    assert set(theirs) == set(mine)
    for row_id, row_mine in mine.items():
        for column in ("blocked", "base-sha", "started", "worktree", "branch"):
            assert theirs[row_id][column] == row_mine[column], (row_id, column, theirs[row_id][column])
    # the released script knows no cut: to it both texts are plain blocks
    assert theirs["r-resolving"]["status"] == "blocked" and theirs["r-question"]["status"] == "blocked"


# --------------------------------------------------------------------------
# integration takes the cut's resolution: `integrate carried <id>` (step 2, task 5)
# --------------------------------------------------------------------------

CUT_RESOLUTION = ["one", "RESOLVED", "three", "four", "five"]


def _carried(home: Path, slice_id: str) -> dict[str, Any]:
    out = run_cli(home, "integrate", "carried", slice_id)
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout)


def _resolved_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, str]:
    """`_cut_world` with the cut done: gamma merged delta, then beta (a conflict on shared.txt, resolved
    as CUT_RESOLUTION), and `cut --done` moved gamma's base-sha to that merge. Returns (home, gamma's
    worktree, the cut tip)."""
    home, gamma = _cut_world(tmp_path, monkeypatch)
    assert _try_merge(gamma, "feature/delta") == 0
    assert _try_merge(gamma, "feature/beta") != 0
    (gamma / "shared.txt").write_bytes(("\n".join(CUT_RESOLUTION) + "\n").encode("utf-8"))
    git(gamma, "add", "-A")
    git(gamma, "commit", "-q", "--no-edit")
    moved = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert moved["moved"] is True
    return home, gamma, git(gamma, "rev-parse", "HEAD")


def _integration(home: Path, tmp_path: Path) -> Path:
    wt = tmp_path / "worktrees" / "home-integrate"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/integrate-demo", "main")
    return wt


@needs_git
def test_carried_offers_the_cut_tip_and_it_merges_clean_with_the_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma, tip = _resolved_cut(tmp_path, monkeypatch)
    assert _carried(home, "beta") == {"id": "beta", "tips": [{"slice": "gamma", "tip": tip, "whole": True}]}
    assert _carried(home, "alpha")["tips"] == [{"slice": "gamma", "tip": tip, "whole": True}]
    assert _carried(home, "gamma")["tips"] == [], "nothing comes after the last slice of the order"
    integ = _integration(home, tmp_path)
    assert _try_merge(integ, "feature/alpha") == 0
    assert _try_merge(integ, "feature/beta") != 0, "the second dependency conflicts, as it did at the cut"
    git(integ, "merge", "--abort")
    assert _try_merge(integ, _carried(home, "beta")["tips"][0]["tip"]) == 0
    assert (integ / "shared.txt").read_bytes().decode("utf-8").split("\n")[:5] == CUT_RESOLUTION
    # both dependencies are in now: neither is merged again
    for branch in ("feature/beta", "feature/delta"):
        assert git(integ, "merge-base", "--is-ancestor", branch, "HEAD") == ""


@needs_git
def test_carried_says_not_whole_when_the_dependency_gained_a_commit_after_the_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma, tip = _resolved_cut(tmp_path, monkeypatch)
    beta = tmp_path / "worktrees" / "home-beta"
    (beta / "later.txt").write_text("beta after the cut\n", encoding="utf-8")
    git(beta, "add", "-A")
    git(beta, "commit", "-q", "-m", "beta after the cut")
    assert _carried(home, "beta")["tips"] == [{"slice": "gamma", "tip": tip, "whole": False}]
    assert _carried(home, "alpha")["tips"][0]["whole"] is True, "alpha did not move"
    integ = _integration(home, tmp_path)
    assert _try_merge(integ, "feature/alpha") == 0
    assert _try_merge(integ, "feature/beta") != 0
    git(integ, "merge", "--abort")
    assert _try_merge(integ, tip) == 0, "the tip first: the cut's resolution comes in"
    assert not (integ / "later.txt").exists()
    assert _try_merge(integ, "feature/beta") == 0, "then beta brings only what it gained since"
    assert (integ / "later.txt").is_file()
    assert (integ / "shared.txt").read_bytes().decode("utf-8").split("\n")[:5] == CUT_RESOLUTION


@needs_git
def test_carried_offers_no_tip_for_a_slice_nobody_was_cut_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, cut=False)
    assert _carried(home, "alpha")["tips"] == [], "gamma has no base-sha"
    # cut from alpha, nothing merged yet: the base-sha is no merge commit
    base = git(home, "rev-parse", "feature/alpha")
    git(home, "worktree", "add", "-q", str(gamma), "-b", "feature/gamma", "feature/alpha")
    _set(home, "gamma", f"worktree={gamma.as_posix()}", f"base-sha={base}", "started=2026-11-20T10:00")
    assert _carried(home, "alpha")["tips"] == []
    # a merge commit that holds nothing of beta's work: gamma is cut and merges delta only
    assert _try_merge(gamma, "feature/delta") == 0
    _set(home, "gamma", f"base-sha={git(gamma, 'rev-parse', 'HEAD')}")
    assert _carried(home, "beta")["tips"] == []
    assert [t["slice"] for t in _carried(home, "delta")["tips"]] == ["gamma"]


@needs_git
def test_carried_lists_a_tip_that_conflicts_and_the_fallback_is_the_orchestrators(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma, tip = _resolved_cut(tmp_path, monkeypatch)
    integ = _integration(home, tmp_path)
    assert _try_merge(integ, "feature/alpha") == 0
    (integ / "shared.txt").write_bytes(b"one\nINTEG\nthree\nfour\nfive\n")
    git(integ, "commit", "-q", "-am", "A change the cut did not see")
    assert _try_merge(integ, "feature/beta") != 0
    git(integ, "merge", "--abort")
    offered = _carried(home, "beta")["tips"]
    assert [t["tip"] for t in offered] == [tip], "the script lists it; whether it merges is git's answer"
    assert _try_merge(integ, tip) != 0
    git(integ, "merge", "--abort")
    assert git(integ, "status", "--porcelain") == ""
    assert _try_merge(integ, "feature/beta") != 0, "merging the dependency again leaves the conflict for the integrator"


@needs_git
def test_carried_never_offers_a_tip_of_another_wave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma, tip = _resolved_cut(tmp_path, monkeypatch)
    _set(home, "gamma", "wave=2")
    assert _carried(home, "beta")["tips"] == [], "gamma is wave 2: not in the order of the wave that integrates"
    out = run_cli(home, "integrate", "carried", "gamma")
    assert out.returncode != 0 and "not in the merge order of wave 1" in out.stdout + out.stderr
    for args in (("integrate", "carried"), ("integrate", "order", "alpha")):
        refused = run_cli(home, *args)
        assert refused.returncode != 0, args


# --------------------------------------------------------------------------
# the review's fixes: every way back into a cut, a stop, markers, carried, next
# --------------------------------------------------------------------------


@needs_git
@pytest.mark.parametrize("held", ["resolving", "question"])
def test_an_agent_that_committed_the_merge_and_died_leaves_a_planned_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: str,
) -> None:
    """The loop starts again at step 1: `cut-check` is ok, nothing remains, `cut --done` moves base-sha and
    empties the row's cut text in the same save; the row is `planned`, not `blocked`."""
    home, gamma = _cut_world(tmp_path, monkeypatch)
    assert _try_merge(gamma, "feature/delta") == 0
    assert _try_merge(gamma, "feature/beta") != 0
    base = rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"]
    rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")
    if held == "question":
        rs.cut_no_report(rs.load_state(home, None), "gamma", "feature/beta")
    git(gamma, "checkout", "--theirs", "shared.txt")
    git(gamma, "add", "-A")
    git(gamma, "commit", "-q", "--no-edit")  # the agent committed the merge and died before its report
    assert _check(home)["ok"] is True
    done = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    tip = git(gamma, "rev-parse", "HEAD")
    assert done["moved"] is True and done["declined"] is False and done["check_ok"] is True
    assert done["cleared"].startswith("cut: resolving" if held == "resolving" else "cut conflict: feature/beta")
    assert done["log"] == f"cut gamma: done, base-sha {base[:12]} to {tip[:12]}, cleared the cut text"
    row_now = rs.slice_row(rs.load_state(home, None), "gamma")
    assert row_now["blocked"] == "" and row_now["base-sha"] == tip
    item = next(s for s in rs.gather_status(home, None, None, use_gh=False)["slices"] if s["id"] == "gamma")
    assert item["status"] != "blocked" and item["blocked"] == "" and item["cut"] is None, item  # no plan in this world: triaged
    twice = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert twice["moved"] is False and twice["declined"] is False and twice["log"] is None


@needs_git
def test_cut_done_clears_a_cut_text_when_base_sha_is_already_the_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    assert _try_merge(gamma, "feature/delta") == 0 and _try_merge(gamma, "feature/beta") == 0
    _set(home, "gamma", f"base-sha={git(gamma, 'rev-parse', 'HEAD')}")
    rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")
    done = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert done["moved"] is False and done["declined"] is False and done["reason"] == "base-sha is already the head"
    assert done["log"] == "cut gamma: cleared, cleared the cut text"
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == ""
    # a person's block is not a cut text: --done leaves it alone
    _set(home, "gamma", "blocked=needs a person")
    json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == "needs a person"


@needs_git
def test_cut_done_logs_its_own_decline_and_frees_the_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An owner's resolution that holds an ordinary commit: the check is ok, `--done` declines to move
    base-sha, writes its Log line with the reason itself, and the row is no longer blocked."""
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    base = rs.slice_row(rs.load_state(home, None), "gamma")["base-sha"]
    assert _try_merge(gamma, "feature/delta") == 0
    (gamma / "owner.txt").write_text("the owner's own commit\n", encoding="utf-8")
    git(gamma, "add", "owner.txt")
    git(gamma, "commit", "-q", "-m", "Owner's resolution")
    assert _try_merge(gamma, "feature/beta") == 0
    rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")
    rs.cut_no_report(rs.load_state(home, None), "gamma", "feature/beta")
    done = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert done["moved"] is False and done["declined"] is True and done["check_ok"] is True
    assert "is no merge of a dependency" in done["reason"]
    assert done["log"].startswith(f"cut gamma: base-sha {base[:12]} kept, commit ") and done["log"].endswith(
        "is no merge of a dependency, cleared the cut text"
    )
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith(done["log"])
    row_now = rs.slice_row(rs.load_state(home, None), "gamma")
    assert row_now["blocked"] == "" and row_now["base-sha"] == base


@needs_git
def test_cut_done_on_a_check_that_is_not_ok_says_so_and_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    for branch in ("feature/beta", "feature/delta"):
        assert _try_merge(gamma, branch) == 0
    (gamma / "setup-output.lock").write_text("x\n", encoding="utf-8")
    rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")
    written = _state_file(home).read_bytes()
    done = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert done["declined"] is True and done["check_ok"] is False and done["moved"] is False
    assert done["reason"] == "cut-check is not ok: the tree is not clean: setup-output.lock" and done["log"] is None
    assert _state_file(home).read_bytes() == written


@needs_git
def test_cut_stop_writes_an_ordinary_block_for_a_check_no_agent_can_fix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False)
    for branch in ("feature/beta", "feature/delta"):
        assert _try_merge(gamma, branch) == 0
    refused = run_cli(home, "cut", "gamma", "--stop")
    assert refused.returncode != 0 and "cut-check is ok, there is nothing to stop" in json.loads(refused.stdout)["error"]
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == ""
    odd = "a$(touch pwned);b.txt"  # a path with shell syntax: written by the script, run by nothing
    (gamma / odd).write_text("left behind\n", encoding="utf-8")
    rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")  # a held cut text is replaced
    out = run_cli(home, "cut", "gamma", "--stop")
    assert out.returncode == 0, out.stdout + out.stderr
    result = json.loads(out.stdout)
    text = f"cut stopped: the tree is not clean: {odd}; owner: user"
    assert set(result) == {"id", "blocked", "reason", "log"} and result["blocked"] == text
    assert result["reason"] == f"the tree is not clean: {odd}" and result["log"] == f"cut gamma: stopped: {result['reason']}"
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == text
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith(result["log"])
    assert not list(tmp_path.rglob("pwned")), "nothing in the text was run"
    # an ordinary blocked row: red on the board's terms, never paused, never a cut state
    assert rs.cut_stopped_of(text) == result["reason"] and rs.cut_of(text) is None and rs.pause_of(text) is None
    item = next(s for s in rs.gather_status(home, None, None, use_gh=False)["slices"] if s["id"] == "gamma")
    assert item["status"] == "blocked" and item["blocked"] == text and item["cut"] is None and item["paused"] is None
    # `--resolving` over it and `--done` leave it be; `--clear` empties it once the check is ok
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == text
    done = json.loads(run_cli(home, "cut", "gamma", "--done").stdout)
    assert done["check_ok"] is False
    (gamma / odd).unlink()
    assert _check(home)["ok"] is True
    cleared = json.loads(run_cli(home, "cut", "gamma", "--clear").stdout)
    assert cleared["cleared"] == text and rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == ""
    # a person's block is never replaced by a stop
    _set(home, "gamma", "blocked=needs a person")
    (gamma / "again.txt").write_text("x\n", encoding="utf-8")
    refused = run_cli(home, "cut", "gamma", "--stop")
    assert refused.returncode != 0 and "is blocked: needs a person" in json.loads(refused.stdout)["error"]


@needs_git
def test_cut_stop_names_a_committed_marker_and_a_merge_left_in_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch)
    assert _try_merge(gamma, "feature/delta") == 0
    assert _try_merge(gamma, "feature/beta") != 0
    stopped = json.loads(run_cli(home, "cut", "gamma", "--stop").stdout)
    assert stopped["reason"] == (
        "a merge is in progress; unmerged paths: shared.txt; not yet merged: feature/beta"
    )
    git(gamma, "add", "-A")
    git(gamma, "commit", "-q", "--no-edit")  # committed with the markers still in
    again = json.loads(run_cli(home, "cut", "gamma", "--stop").stdout)
    assert again["reason"] == "a conflict marker is left in: shared.txt"
    assert rs.slice_row(rs.load_state(home, None), "gamma")["blocked"] == again["blocked"], "the second stop replaced the first"
    long_reason = rs.cut_stopped_text("x" * 5000)
    assert len(long_reason) < 700 and rs.cut_stopped_of(long_reason) is not None
    with pytest.raises(rs.RoadmapError, match="a reason is needed"):
        rs.cut_stopped_text("  ")


@pytest.mark.parametrize("text", [
    "cut stopped: ; owner: user", "cut stopped: x", "cut stopped: x; owner: user.", "Cut stopped: x; owner: user",
    "cut stopped x; owner: user",
])
def test_cut_stopped_near_misses_are_no_stop_text(text: str) -> None:
    assert rs.cut_stopped_of(text) is None and not rs.cut_text_held(text)


@needs_git
def test_worktrees_remove_keeps_a_row_with_a_cut_stopped_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setattr(rs, "WORKTREES_DIR", tmp_path / "worktrees")
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    api_wt = (tmp_path / "worktrees" / "home-api").as_posix()
    base = _merged_worktree(home, Path(api_wt), "feature/api", "api")
    rs.apply_set(state, "slice", "api", [f"worktree={api_wt}", "branch=feature/api", f"base-sha={base}"])
    rs.save_state(state)
    _set(home, "api", f"blocked={rs.cut_stopped_text('the tree is not clean: a.txt')}")
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev")
    assert result == {"removed": [], "skipped": [{"path": api_wt, "reason": "cut in progress"}]}
    assert Path(api_wt).is_dir()


@needs_git
def test_cut_clear_empties_a_stop_text_and_still_refuses_a_pause_and_a_persons_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)
    _set(home, "gamma", f"blocked={rs.cut_stopped_text('a merge is in progress')}")
    assert rs.cut_clear(rs.load_state(home, None), "gamma")["cleared"] == "cut stopped: a merge is in progress; owner: user"
    for text in ("paused: waiting for a lead slot", "needs the owner", "cut stopped: x"):
        _set(home, "gamma", f"blocked={text}")
        with pytest.raises(rs.RoadmapError, match="is blocked: "):
            rs.cut_clear(rs.load_state(home, None), "gamma")


@needs_git
def test_cut_resolving_on_a_question_row_starts_at_one_because_the_owner_answered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)
    assert rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")["start"] == 1
    assert rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")["start"] == 2
    rs.cut_no_report(rs.load_state(home, None), "gamma", "feature/beta")
    answered = rs.cut_resolving(rs.load_state(home, None), "gamma", "feature/beta")
    assert answered["start"] == 1 and answered["log"].endswith("(start 1, owner answered)")


@needs_git
@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_cut_markers_ignore_a_marker_line_a_parent_already_quoted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eol: str) -> None:
    """notes.txt (on main) quotes a marker line; alpha and beta both edit it, in different lines: a clean
    merge that is not reported. A real leftover marker in the same merge still is."""
    home, gamma = _cut_world(tmp_path, monkeypatch, conflict=False, eol=eol)
    alpha = tmp_path / "worktrees" / "home-alpha"
    beta = tmp_path / "worktrees" / "home-beta"
    git(home, "worktree", "remove", "--force", str(gamma))
    git(home, "branch", "-D", "feature/gamma")
    quoted = ["<<<<<<< a quoted example, not a conflict"]
    for wt, lines in ((alpha, quoted + ["alpha note"]), (beta, ["beta heading"] + quoted)):
        (wt / "notes.txt").write_bytes((eol.join(lines) + eol).encode("utf-8"))
        git(wt, "commit", "-q", "-am", "edit notes")
    base = git(home, "rev-parse", "feature/alpha")
    git(home, "worktree", "add", "-q", str(gamma), "-b", "feature/gamma", "feature/alpha")
    _set(home, "gamma", f"base-sha={base}")
    for branch in ("feature/beta", "feature/delta"):
        assert _try_merge(gamma, branch) == 0, branch
    clean = _check(home)
    assert b"<<<<<<< a quoted example" in (gamma / "notes.txt").read_bytes()
    assert clean["markers"] == [] and clean["ok"] is True, clean
    # a real leftover in a file the merge changed against both parents is still found
    (gamma / "notes.txt").write_bytes((eol.join(["<<<<<<< HEAD", "ours", "=======", "theirs", ">>>>>>> feature/beta"]) + eol).encode("utf-8"))
    git(gamma, "commit", "-q", "--amend", "-a", "--no-edit")
    assert _check(home)["markers"] == ["notes.txt"]


@needs_git
def test_carried_offers_no_tip_whose_only_extra_is_another_slices_dependency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """beta depends on alpha; gamma's tip holds alpha and delta and no commit of beta's own: not offered for beta."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    (home / "a.txt").write_text("a\n", encoding="utf-8")
    git(home, "add", "-A")
    git(home, "commit", "-q", "-m", "base")
    git(home, "push", "-q", "origin", "main")
    state = make_state(home)
    state.header["merge-policy"] = "integrate"
    for sid, deps in (("alpha", ""), ("beta", "alpha"), ("delta", ""), ("gamma", "alpha,delta")):
        state.slices.append(rs._blank_slice(id=sid, title=sid.title(), **{"depends-on": deps}))
        rs.apply_set(state, "slice", sid, [f"branch=feature/{sid}"])
    rs.save_state(state)

    def work(sid: str, start: str) -> Path:
        wt = tmp_path / "worktrees" / f"home-{sid}"
        git(home, "worktree", "add", "-q", str(wt), "-b", f"feature/{sid}", start)
        (wt / f"{sid}.txt").write_text(sid + "\n", encoding="utf-8")
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", f"{sid} work")
        return wt

    work("alpha", "main")
    work("delta", "main")
    work("beta", "feature/alpha")
    gamma = tmp_path / "worktrees" / "home-gamma"
    git(home, "worktree", "add", "-q", str(gamma), "-b", "feature/gamma", "feature/alpha")
    base = git(gamma, "rev-parse", "HEAD")
    assert _try_merge(gamma, "feature/delta") == 0
    tip = git(gamma, "rev-parse", "HEAD")
    _set(home, "gamma", f"worktree={gamma.as_posix()}", f"base-sha={tip}")
    assert rs.wave_order(rs.load_state(home, None)).index("beta") < rs.wave_order(rs.load_state(home, None)).index("gamma")
    assert _carried(home, "beta")["tips"] == [], "alpha's and delta's commits are not beta's own work"
    assert [t["slice"] for t in _carried(home, "delta")["tips"]] == ["gamma"]
    # its own base-sha is excluded too: a slice cut from `base` holds `base` in its tip, but that is not its work
    _set(home, "beta", f"base-sha={base}")
    assert _carried(home, "beta")["tips"] == []


@needs_git
def test_next_brief_lists_a_cut_question_for_the_user_and_not_a_resolving_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    _building(home, tmp_path)
    assert run_cli(home, "set", "slice", "api", f"blocked={rs.cut_resolving_text('feature/beta')}").returncode == 0
    brief = _next(home)
    assert not any("Public API" in line for line in brief["todo"]), "a resolving cut needs nobody"
    question = rs.cut_question_text("feature/beta", "Which one stays?", "the dict.")
    assert run_cli(home, "set", "slice", "api", f"blocked={question}").returncode == 0
    brief = _next(home)
    line = next(item for item in brief["todo"] if "Public API" in item)
    assert "Which one stays? Recommended: the dict." in line and "is blocked" not in line
    assert "`cut api yes`" in line and "`cut api done`" in line and "`cut api <what to do instead>`" in line
    assert "/roadmap:run cut api <reply>" in line
    stopped = rs.cut_stopped_text("the tree is not clean: a.txt")
    assert run_cli(home, "set", "slice", "api", f"blocked={stopped}").returncode == 0
    assert f"Public API is blocked: {stopped}" in _next(home)["todo"], "a stop is an ordinary block"


# --------------------------------------------------------------------------
# the Log's three stores: the go switch, the roadmap's models, a gate's link (step 3, task 1)
# --------------------------------------------------------------------------


def _log_state(*lines: tuple[str, str]) -> rs.State:
    """A state file in memory whose Log holds `lines` as (stamp, text), after the line `init` writes."""
    state = rs.init_state("demo", Path("/home"), TRIAGE)
    for stamp, text in lines:
        rs.append_log(state, text, now=datetime.strptime(stamp, "%Y-%m-%d %H:%M"))
    return state


def test_a_state_file_with_none_of_the_lines_reads_as_go_off_machine_models_no_link() -> None:
    state = _log_state()
    assert rs.standing_go(state) == {"on": False, "section": None, "since": None}
    assert rs.go_took(state) == [] and rs.look_at_links(state) == {}
    assert rs.roadmap_models(state) == {"top": "top", "builder": "second", "source": "machine"}


def test_each_log_line_reads_back() -> None:
    state = _log_state(
        ("2026-11-28 10:00", "go: on section=planning"),
        ("2026-11-28 10:01", "models: top=second builder=third"),
        ("2026-11-28 10:02", "look-at keys: docs/preview/index.html"),
        ("2026-11-28 10:03", "look-at infra: https://example.com/a?b=1&c=2"),
        ("2026-11-28 10:04", "look-at none-yet: none"),
        ("2026-11-28 10:05", "go took: trunk stays dev, `x` $(y) \"z\""),
    )
    assert rs.standing_go(state) == {"on": True, "section": "planning", "since": "2026-11-28 10:00"}
    assert rs.roadmap_models(state) == {"top": "second", "builder": "third", "source": "roadmap"}
    assert rs.look_at_links(state) == {
        "keys": "docs/preview/index.html", "infra": "https://example.com/a?b=1&c=2", "none-yet": "none",
    }
    assert rs.go_took(state) == ['trunk stays dev, `x` $(y) "z"']
    # the same state file written and parsed again
    again = rs.parse_state(rs.render_state(state), "demo.md")
    assert rs.standing_go(again) == rs.standing_go(state) and rs.look_at_links(again) == rs.look_at_links(state)


def test_the_last_line_in_the_file_wins_whatever_its_stamp() -> None:
    state = _log_state(
        ("2026-11-28 12:00", "go: on section=planning"),
        ("2026-11-28 09:00", "go: off"),  # a later line with an earlier stamp (a merge mixed them)
        ("2026-11-28 12:30", "models: top=top builder=second"),
        ("2026-11-28 08:00", "models: top=inherit builder=inherit"),
        ("2026-11-28 12:40", "look-at keys: a.html"),
        ("2026-11-28 07:00", "look-at keys: b.html"),
    )
    assert rs.standing_go(state)["on"] is False
    assert rs.roadmap_models(state) == {"top": "inherit", "builder": "inherit", "source": "roadmap"}
    assert rs.look_at_links(state) == {"keys": "b.html"}
    machine = _log_state(("2026-11-28 12:00", "models: top=top builder=top"), ("2026-11-28 12:01", "models: machine"))
    assert rs.roadmap_models(machine)["source"] == "machine"


@pytest.mark.parametrize("text", [
    "go: on section=merged", "go: on section=", "go: on", "go:off", "go: on section=planning extra",
    "go: on section=planning\tx", " go: on section=planning", "go on section=planning",
])
def test_a_malformed_go_line_is_ignored(text: str) -> None:
    state = _log_state(("2026-11-28 10:00", "go: on section=run"), ("2026-11-28 10:05", text))
    assert rs.go_line(state) == {"on": True, "section": "run", "since": "2026-11-28 10:00"}


@pytest.mark.parametrize("text", [
    "models: top=fable builder=second", "models: top=top", "models: top=top builder=second extra", "models:machine",
    "models: top=top  builder=second", "models: machine now",
])
def test_a_malformed_models_line_is_ignored(text: str) -> None:
    state = _log_state(("2026-11-28 10:00", "models: top=third builder=inherit"), ("2026-11-28 10:05", text))
    assert rs.roadmap_models(state) == {"top": "third", "builder": "inherit", "source": "roadmap"}


@pytest.mark.parametrize("text", [
    "look-at keys:", "look-at keys:  ", "look-at Keys: a.html", "look-at keys a.html", "look-at : a.html", "look-at -x: a.html",
])
def test_a_malformed_look_at_line_is_ignored(text: str) -> None:
    state = _log_state(("2026-11-28 10:00", "look-at keys: first.html"), ("2026-11-28 10:05", text))
    assert rs.look_at_links(state) == {"keys": "first.html"}


@pytest.mark.parametrize("status, section", [
    ("intake", "planning"), ("setup", "planning"), ("planning", "planning"), ("manifest", "planning"),
    ("tuning", "planning"), ("running", "run"), ("merged", None), ("released", None),
])
def test_the_section_of_each_status(status: str, section: str | None) -> None:
    assert rs.go_section_of(status) == section


def test_every_status_has_a_section_decision() -> None:
    assert {s for s in rs.STATUSES if rs.go_section_of(s) is None} == {"merged", "released"}


def test_go_counts_as_on_only_while_the_roadmap_is_in_its_section() -> None:
    state = _log_state(("2026-11-28 10:00", "go: on section=planning"))
    for status in ("intake", "setup", "planning", "manifest", "tuning"):
        state.header["status"] = status
        assert rs.standing_go(state)["on"] is True, status
    for status in ("running", "merged", "released"):  # edited by hand: no `go: off` was written
        state.header["status"] = status
        assert rs.standing_go(state) == {"on": False, "section": None, "since": None}, status
    run = _log_state(("2026-11-28 10:00", "go: on section=run"))
    run.header["status"] = "running"
    assert rs.standing_go(run) == {"on": True, "section": "run", "since": "2026-11-28 10:00"}
    run.header["status"] = "planning"
    assert rs.standing_go(run)["on"] is False


def test_go_took_lists_the_answers_after_the_last_go_on_line() -> None:
    state = _log_state(
        ("2026-11-28 10:00", "go: on section=planning"),
        ("2026-11-28 10:01", "go took: first round"),
        ("2026-11-28 10:02", "go: off"),
        ("2026-11-28 10:03", "go: on section=run"),
        ("2026-11-28 10:04", "go took: a"),
        ("2026-11-28 10:05", "go took: b"),
        ("2026-11-28 10:06", "go: off"),
    )
    assert rs.go_took(state) == ["a", "b"], "still listed after the go: off that ended the section"
    assert rs.go_took(_log_state(("2026-11-28 10:00", "go took: no go on yet"))) == ["no go on yet"]


def test_the_cut_start_count_ignores_a_go_took_line() -> None:
    without = _log_state(("2026-11-28 10:00", "cut api: resolving feature/beta (start 1)"))
    taken = _log_state(
        ("2026-11-28 10:00", "cut api: resolving feature/beta (start 1)"),
        ("2026-11-28 10:01", "go took: cut api feature/beta: yes"),
    )
    assert rs.cut_starts(without, "api", "feature/beta") == rs.cut_starts(taken, "api", "feature/beta") == 1


@needs_git
def test_log_refuses_a_newline_and_every_reserved_start(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    for text in ("one\ntwo", "one\r\ntwo", "ok\n- 2026-01-01 00:00 gate keys ready", "go: on section=run", "go: off",
                 "go took: x", "models: machine", "models: top=top builder=top", "look-at keys: a.html", " go: off"):
        out = run_cli(home, "log", text)
        assert out.returncode == 1, text
        assert "log:" in out.stdout + out.stderr, (text, out.stdout, out.stderr)
    log = rs.load_state(home, None).sections["Log"]
    assert "go:" not in log and "look-at" not in log and "gate keys ready" not in log
    for text in ("go on", "gone: fine", "going home", "models were chosen", "look-atlas", "gate keys ready", "merged api PR #3"):
        assert run_cli(home, "log", text).returncode == 0, text
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith("merged api PR #3")


@needs_git
def test_set_blocked_from_and_log_from_read_the_text_from_a_file(tmp_path: Path) -> None:
    """An agent's words reach `set` and `log` by file, never inside a quoted shell argument, and meet the
    same checks as the command-line text."""
    home = make_repo(tmp_path)
    make_state(home)
    words = tmp_path / "words.txt"
    words.write_text("checks failing: lint, \"unit\" $(rm -rf x) `y`\n", encoding="utf-8")  # quotes stay text
    out = run_cli(home, "set", "slice", "api", "--blocked-from", words.as_posix())
    assert out.returncode == 0, out.stdout + out.stderr
    assert rs.slice_row(rs.load_state(home, None), "api")["blocked"] == "checks failing: lint, \"unit\" $(rm -rf x) `y`"
    assert (home / rs.STATE_DIR / "demo.you.md").is_file(), "a blocked cell rewrites the user's file, as blocked= does"
    out = run_cli(home, "log", "--from", words.as_posix())
    assert out.returncode == 0, out.stdout + out.stderr
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith("checks failing: lint, \"unit\" $(rm -rf x) `y`")
    # an agent's prose is cleaned, not refused: lines joined, `|` made `/`, cut as a reply's concerns are
    words.write_text("tests fail:\n  unit | lint\r\n\nsee CI\n", encoding="utf-8")
    assert run_cli(home, "set", "slice", "api", "--blocked-from", words.as_posix()).returncode == 0
    assert rs.slice_row(rs.load_state(home, None), "api")["blocked"] == "tests fail: unit / lint see CI"
    assert run_cli(home, "log", "--from", words.as_posix()).returncode == 0
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith(" tests fail: unit / lint see CI")
    words.write_text("x " * 400, encoding="utf-8")
    assert run_cli(home, "log", "--from", words.as_posix()).returncode == 0
    last = rs.load_state(home, None).sections["Log"].splitlines()[-1]
    assert last.endswith("...") and len(last.split(" ", 3)[3]) == rs.AGENT_REPORT_MAX
    # the command-line forms stay strict; a reserved Log start stays a refusal from a file too
    assert run_cli(home, "set", "slice", "api", "blocked=a | b").returncode == 1
    assert run_cli(home, "log", "one\ntwo").returncode == 1
    words.write_text("go: off\n", encoding="utf-8")
    assert run_cli(home, "log", "--from", words.as_posix()).returncode == 1
    words.write_text("checks failing: lint, \"unit\" $(rm -rf x) `y`\n", encoding="utf-8")
    assert run_cli(home, "set", "slice", "api", "--blocked-from", words.as_posix()).returncode == 0
    empty = tmp_path / "empty.txt"
    empty.write_text(" \n", encoding="utf-8")
    for args in (("set", "slice", "api", "--blocked-from"), ("log", "--from")):
        for path, why in ((empty, "is empty"), (tmp_path / "gone.txt", "cannot read")):
            out = run_cli(home, *args, path.as_posix())
            assert out.returncode == 1 and why in out.stdout + out.stderr, (args, path, out.stdout, out.stderr)
    words.write_text("x\n", encoding="utf-8")
    assert "not both" in run_cli(home, "set", "slice", "api", "blocked=y", "--blocked-from", words.as_posix()).stdout
    assert "goes with set slice" in run_cli(home, "set", "gate", "keys", "--blocked-from", words.as_posix()).stdout
    assert "one of them" in run_cli(home, "log", "text", "--from", words.as_posix()).stdout
    assert "one of them" in run_cli(home, "log").stdout
    assert rs.slice_row(rs.load_state(home, None), "api")["blocked"] == "checks failing: lint, \"unit\" $(rm -rf x) `y`"


@needs_git
def test_set_blocked_from_takes_pairs_before_and_after_it(tmp_path: Path) -> None:
    """The texts give the pairs first and the option last; Python 3.9 to 3.11 leave pairs after an option over,
    and `main` takes them as pairs too. Any other leftover stays the parser's error."""
    home = make_repo(tmp_path)
    make_state(home)
    words = tmp_path / "words.txt"
    words.write_text("needs a key\n", encoding="utf-8")
    out = run_cli(home, "set", "slice", "api", "lead-id=", "--blocked-from", words.as_posix())
    assert out.returncode == 0, out.stdout + out.stderr
    out = run_cli(home, "set", "slice", "ui", "--blocked-from", words.as_posix(), "lead-id=", "port=5301")
    assert out.returncode == 0, out.stdout + out.stderr
    state = rs.load_state(home, None)
    assert rs.slice_row(state, "api")["blocked"] == rs.slice_row(state, "ui")["blocked"] == "needs a key"
    assert rs.slice_row(state, "ui")["port"] == "5301"
    assert run_cli(home, "set", "slice", "ui", "--blocked-from", words.as_posix(), "--bogus").returncode == 2
    assert run_cli(home, "log", "text", "stray").returncode == 2


def test_slice_pr_fields_name_each_field_once() -> None:
    fields = rs.SLICE_PR_FIELDS.split(",")
    assert len(fields) == len(set(fields)) and {"isCrossRepository", "headRefOid"} <= set(fields)


@pytest.mark.parametrize("value", [
    "status=released", "docs/x.html status=released", "a\nb", "a\r\nb", "", "   ",
    "removed worktree C:/w/home-api", "see removed worktree /tmp/x", "x removed worktree C:/a b/c",
])
def test_a_free_value_that_a_reader_could_mistake_is_refused(value: str) -> None:
    with pytest.raises(rs.RoadmapError):
        rs.check_free_value(value, "look-at")


@pytest.mark.parametrize("value", [
    "a|b", "https://x.test/?q=`a`&r=$(b)", "docs/it's \"here\".html", "none", "path with spaces/a.html", "gate x ready",
])
def test_a_free_value_with_a_bar_or_shell_characters_passes_and_reads_back(value: str) -> None:
    assert rs.check_free_value(f"  {value}  ", "look-at") == value
    state = _log_state(("2026-11-28 10:00", f"look-at keys: {value}"), ("2026-11-28 10:01", f"go took: {value}"))
    again = rs.parse_state(rs.render_state(state), "demo.md")
    assert rs.look_at_links(again) == {"keys": value} and rs.go_took(again) == [value]
    assert again.slices == state.slices and again.gates == state.gates


def test_a_forged_value_changes_nothing_a_reader_reports() -> None:
    """Lines the validator lets through or would refuse, appended raw: none is read as the line it imitates."""
    state = _log_state(
        ("2026-11-28 10:00", "cut api: resolving feature/beta (start 2)"),
        ("2026-11-28 10:01", "look-at keys: status=released"),
        ("2026-11-28 10:02", "look-at keys: gate keys ready"),
        ("2026-11-28 10:03", "look-at keys: a|b removed worktree /w/api"),
        ("2026-11-28 10:04", "go took: set header - status=released"),
        ("2026-11-28 10:05", "go took: cut api: resolving feature/beta (start 9)"),
        ("2026-11-28 10:06", "go took: gate keys ready"),
    )
    lines = state.sections["Log"].splitlines()
    assert not any(rs.GATE_READY_LOG_RE.match(line) for line in lines)
    assert not any(rs.REMOVED_LOG_RE.match(line) for line in lines)
    assert rs.cut_starts(state, "api", "feature/beta") == 2
    announced = rs.announce_ready_gates(state, {"gates": [{"id": "keys"}], "gates_ready": ["keys"], "you_path": "y.md"})
    assert [g["id"] for g in announced["ready"]] == ["keys"], "no forged line stood for `gate keys ready`"


@needs_git
def test_a_forged_removal_record_does_not_stop_the_real_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, wt = _removal_state(tmp_path, monkeypatch)
    _no_processes(monkeypatch)
    _unregister(wt)
    rs.append_log(state, f"look-at keys: see removed worktree {wt.as_posix()}")
    rs.append_log(state, f"go took: removed worktree {wt.as_posix()}")
    rs.save_state(state)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["removed"] == [wt.as_posix()]
    lines = rs.load_state(home, None).sections["Log"].splitlines()
    assert sum(1 for line in lines if rs.REMOVED_LOG_RE.match(line)) == 1


@needs_git
def test_status_payload_carries_standing_go_and_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)

    def payload() -> dict[str, Any]:
        out = run_cli(home, "status", "--no-gh")
        assert out.returncode == 0, out.stdout + out.stderr
        return json.loads(out.stdout)

    plain = payload()
    assert plain["standing_go"] == {"on": False, "section": None, "since": None, "spoken": False}
    assert plain["models"] == {"top": "top", "builder": "second", "source": "machine"}
    rs.append_log(state, "go: on section=planning", now=datetime(2026, 11, 28, 10, 0))
    rs.append_log(state, "models: top=second builder=inherit")
    rs.save_state(state)
    mine = payload()
    assert mine["standing_go"] == {"on": True, "section": "planning", "since": "2026-11-28 10:00", "spoken": False}
    assert mine["models"] == {"top": "second", "builder": "inherit", "source": "roadmap"}
    assert run_cli(home, "set", "header", "status=running").returncode == 0
    assert payload()["standing_go"] == {"on": False, "section": None, "since": None, "spoken": False}, "the section changed"


@needs_git
def test_next_brief_carries_standing_go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _next_env(monkeypatch, tmp_path)
    home = make_repo(tmp_path)
    _init_cli(home, tmp_path)
    assert _next(home)["standing_go"] == {"on": False, "section": None, "since": None, "spoken": False}
    state = rs.load_state(home, None)
    rs.append_log(state, "go: on section=planning", now=datetime(2026, 11, 28, 10, 0))
    rs.save_state(state)
    brief = _next(home)
    assert brief["standing_go"] == {"on": True, "section": "planning", "since": "2026-11-28 10:00", "spoken": False}
    assert isinstance(brief["go"], bool), "`go` keeps its own meaning"


@needs_git
def test_the_released_script_and_board_read_a_file_with_all_three_lines_and_this_branch_reads_theirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The released script and board read a file with the go, models and look-at lines; this branch reads
    the file the released script wrote them into (its `log` refuses nothing)."""
    repo = SCRIPT.parents[3]
    if subprocess.run(["git", "cat-file", "-e", f"{RELEASED}^{{commit}}"], cwd=repo, capture_output=True).returncode != 0:
        pytest.skip(f"commit {RELEASED} is not in this clone")
    released = tmp_path / "released"
    for folder in ("plugins/roadmap/scripts/", "plugins/roadgit/scripts/"):
        for name in git(repo, "ls-tree", "--name-only", RELEASED, folder).splitlines():
            if name.endswith(".py"):
                blob = subprocess.run(["git", "show", f"{RELEASED}:{name}"], cwd=repo, capture_output=True, check=True)
                (released / name).parent.mkdir(parents=True, exist_ok=True)
                (released / name).write_bytes(blob.stdout)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    scripts = released / "plugins" / "roadmap" / "scripts"
    env = {**os.environ, "ROADMAP_PLUGIN_ROADGIT": str(released / "plugins" / "roadgit")}

    def theirs(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(scripts / "roadmap_state.py"), *args], cwd=home, capture_output=True,
                              encoding="utf-8", env=env)

    for text in ("go: on section=planning", "models: top=second builder=third", "look-at keys: docs/a.html",
                 "go took: kept dev as the trunk", "look-at infra: https://example.com/x"):
        assert theirs("log", text).returncode == 0, text
    for text in ("agent integrator-w1 started: role=integrator attempt=1", "integration wave 1: api came in through the cut of ui",
                 "integration wave 1: merged ui through the cut of api", "integration wave 1: checks ui passed"):
        assert theirs("log", text).returncode == 0, text  # the released `log` reserves nothing of the kind
    state = rs.load_state(home, None)  # this branch reads what the released script wrote
    assert [e["name"] for e in rs.gather_agents(state, {}, True)] == ["integrator-w1"]
    assert [step["kind"] for step in rs.integration_steps(state)["steps"]] == ["merged", "merged", "checks-passed"]
    assert rs.standing_go(state)["on"] is True and rs.roadmap_models(state)["top"] == "second"
    assert rs.look_at_links(state) == {"keys": "docs/a.html", "infra": "https://example.com/x"}
    assert rs.go_took(state) == ["kept dev as the trunk"]
    out = theirs("status", "--no-gh")
    assert out.returncode == 0, out.stdout + out.stderr
    assert {item["id"] for item in json.loads(out.stdout)["slices"]} == {row["id"] for row in state.slices}
    probe = (
        "import json, sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {scripts.as_posix()!r})\n"
        "import roadmap_board as bd\n"
        "state = bd.load_state_file(Path(sys.argv[1]))\n"
        "views = bd.board_payload([state], Path.cwd())['roadmaps']\n"
        "print(json.dumps([{'slug': v['slug'], 'cards': sum(len(c['cards']) for c in v['columns'])} for v in views]))\n"
    )
    board = subprocess.run([sys.executable, "-c", probe, str(state.path)], cwd=home, capture_output=True,
                           encoding="utf-8", env=env)
    assert board.returncode == 0, board.stdout + board.stderr
    views = json.loads(board.stdout)
    assert views[0]["slug"] == "demo" and views[0]["cards"] > 0


# --------------------------------------------------------------------------
# /roadmap:go and /roadmap:ask: the `go` subcommands (step 3, task 2)
# --------------------------------------------------------------------------


def _go(home: Path, *argv: str) -> dict[str, Any]:
    out = run_cli(home, "go", *argv)
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout)


def _go_error(home: Path, *argv: str) -> str:
    out = run_cli(home, "go", *argv)
    assert out.returncode != 0, out.stdout
    return json.loads(out.stdout)["error"]


def _log_text(home: Path) -> str:
    return rs.load_state(home, None).sections["Log"]


def _set_status(home: Path, status: str) -> None:
    out = run_cli(home, "set", "header", f"status={status}")
    assert out.returncode == 0, out.stdout + out.stderr


def _go_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str = "setup") -> Path:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    if status != "setup":
        _set_status(home, status)
    return home


@needs_git
@pytest.mark.parametrize("status,section", [
    ("intake", "planning"), ("setup", "planning"), ("planning", "planning"), ("manifest", "planning"),
    ("tuning", "planning"), ("running", "run"),
])
def test_go_on_derives_the_section_from_the_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, section: str,
) -> None:
    home = _go_world(tmp_path, monkeypatch, status)
    out = _go(home, "on")
    assert out["section"] == section and out["standing_go"]["on"] is True and out["standing_go"]["section"] == section
    assert f"go: on section={section}" in _log_text(home)
    again = _go(home, "on")
    assert again["standing_go"] == out["standing_go"]
    assert _log_text(home).count("go: on") == 1, "asked twice, written once"
    assert _go(home, "show")["standing_go"]["on"] is True


@needs_git
@pytest.mark.parametrize("status", ["merged", "released"])
def test_go_on_is_refused_at_merged_and_released(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    home = _go_world(tmp_path, monkeypatch, status)
    message = _go_error(home, "on")
    assert f"The roadmap is {status}: there is nothing left for go to answer." in message
    assert "go: on" not in _log_text(home)


@needs_git
def test_go_ends_in_the_save_that_moves_the_status_to_another_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    _go(home, "on")
    _set_status(home, "manifest")  # same section: go stays
    assert _go(home, "show")["standing_go"]["on"] is True and "go: off" not in _log_text(home)
    _set_status(home, "running")
    log = _log_text(home).splitlines()
    off = next(n for n, line in enumerate(log) if line.endswith("go: off"))
    assert log[off + 1].endswith("set header - status=running"), "go: off sits in the same save, before the set line"
    assert _go(home, "show")["standing_go"]["on"] is False


@needs_git
@pytest.mark.parametrize("target", ["merged", "released"])
def test_go_ends_when_the_status_moves_to_merged_or_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    _go(home, "on")
    _set_status(home, target)
    assert _log_text(home).count("go: off") == 1
    assert _go(home, "show")["standing_go"]["on"] is False


@needs_git
def test_a_run_go_stays_off_after_the_run_went_back_to_planning_and_came_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    _go(home, "on")
    _set_status(home, "planning")  # preflight's wave_planned fix
    assert _go(home, "show")["standing_go"]["on"] is False
    _set_status(home, "running")
    assert _go(home, "show")["standing_go"]["on"] is False, "the run's go does not come back"
    assert _log_text(home).count("go: off") == 1


@needs_git
def test_a_go_given_in_the_next_tune_rounds_run_is_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    _go(home, "on")
    _set_status(home, "merged")
    assert _go(home, "show")["standing_go"]["on"] is False
    _set_status(home, "tuning")
    _set_status(home, "manifest")
    _set_status(home, "running")
    assert _go(home, "show")["standing_go"]["on"] is False
    assert _go(home, "on")["section"] == "run"
    assert _go(home, "show")["standing_go"]["on"] is True


def test_the_one_status_writer_ends_a_go_only_when_the_section_changes() -> None:
    state = _log_state(("2026-11-28 10:00", "go: on section=run"))  # a stale line: the status is `setup`
    rs.set_status(state, "manifest")
    assert state.header["status"] == "manifest" and "go: off" not in state.sections["Log"]
    state = _log_state(("2026-11-28 10:00", "go: on section=planning"))
    rs.set_status(state, "tuning")
    assert "go: off" not in state.sections["Log"], "tuning is the planning section"
    rs.set_status(state, "running")
    assert state.sections["Log"].splitlines()[-1].endswith("go: off")


@needs_git
def test_a_status_edited_by_hand_reads_as_go_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    _go(home, "on")
    path = rs.load_state(home, None).path
    path.write_text(path.read_text(encoding="utf-8").replace("\nstatus: planning\n", "\nstatus: running\n"), encoding="utf-8")
    shown = _go(home, "show")
    assert shown["standing_go"]["on"] is False and "go: off" not in _log_text(home)
    assert shown["took"] == [], "nothing taken yet"


@needs_git
def test_go_off_writes_the_line_once_and_reads_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    assert _go(home, "off")["was_on"] is False and "go: off" not in _log_text(home)
    _go(home, "on")
    out = _go(home, "off")
    assert out["was_on"] is True and out["standing_go"]["on"] is False
    assert _go(home, "off")["was_on"] is False
    assert _log_text(home).count("go: off") == 1


@needs_git
@pytest.mark.parametrize("text", [
    "kept `dev` as the trunk", "joined the list: $(rm -rf x) and ${HOME}", "said \"yes\" and 'no'",
    "a | pipe, a * star, a \\ slash, éè",
])
def test_go_took_reads_the_text_from_a_file_and_returns_it_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    _go(home, "on")
    source = tmp_path / "answer.txt"
    source.write_text(text + "\n", encoding="utf-8")
    out = _go(home, "took", "--from", str(source))
    assert out["took"] == [text]
    assert _go(home, "show")["took"] == [text]
    assert rs.go_took(rs.load_state(home, None)) == [text]


@needs_git
def test_go_took_refuses_what_it_must_not_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    source = tmp_path / "answer.txt"
    source.write_text("an answer", encoding="utf-8")
    assert "go is not on" in _go_error(home, "took", "--from", str(source)), "go off"
    _go(home, "on")
    for text, fragment in (
        ("", "empty"), ("one\ntwo", "newline"), ("x" * 301, "300"), ("closed at status=released", "status="),
        ("removed worktree /a/b", "removed worktree"),
    ):
        source.write_text(text, encoding="utf-8")
        assert fragment in _go_error(home, "took", "--from", str(source)), text
    assert "go took:" not in _log_text(home)
    assert "needs --from" in _go_error(home, "took")
    source.write_text("x" * 300, encoding="utf-8")
    assert len(_go(home, "took", "--from", str(source))["took"][0]) == 300


@needs_git
def test_go_show_lists_the_answers_taken_after_the_last_go_on_even_after_go_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    _go(home, "on")
    source = tmp_path / "a.txt"
    for text in ("first answer", "second answer"):
        source.write_text(text, encoding="utf-8")
        _go(home, "took", "--from", str(source))
    _set_status(home, "running")  # go ends here
    assert _go(home, "show") == {
        "standing_go": {"on": False, "section": None, "since": None}, "took": ["first answer", "second answer"],
        "section_of_took": "planning",
    }


def _cut_question_row(home: Path, sid: str, branch: str = "feature/beta", recommended: str = "yes, merge it") -> str:
    state = rs.load_state(home, None)
    text = rs.cut_question_text(branch, "Which side wins?", recommended)
    rs.slice_row(state, sid)["blocked"] = text
    rs.save_state(state)
    return text


def _slice_id(home: Path) -> str:
    return rs.load_state(home, None).slices[0]["id"]


@needs_git
def test_take_cut_is_true_once_for_a_cut_question_and_logs_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    _cut_question_row(home, sid)
    _go(home, "on")
    out = _go(home, "take-cut", sid)
    assert out == {
        "taken": True, "id": sid, "branch": "feature/beta", "question": "Which side wins?",
        "recommended": "yes, merge it", "logged": True,
    }
    assert f"go took: cut {sid} feature/beta: yes, merge it" in _log_text(home)
    assert _go(home, "show")["took"] == [f"cut {sid} feature/beta: yes, merge it"]
    # asked again before the cut has restarted (a session died between the take and the start)
    again = _go(home, "take-cut", sid)
    assert again["taken"] is True and again["logged"] is False
    assert _log_text(home).count("go took: cut") == 1


@needs_git
def test_take_cut_is_false_once_the_cut_has_restarted_and_the_question_comes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    _cut_question_row(home, sid)
    _go(home, "on")
    assert _go(home, "take-cut", sid)["taken"] is True
    started = rs.cut_resolving(rs.load_state(home, None), sid, "feature/beta")
    assert started["start"] == 1 and started["log"].endswith("(start 1, owner answered)")
    # the same conflict asks again: the question is the owner's
    _cut_question_row(home, sid, recommended="try once more")
    out = _go(home, "take-cut", sid)
    assert out["taken"] is False and "owner" in out["reason"]
    assert _log_text(home).count("go took: cut") == 1
    # another branch is another conflict
    _cut_question_row(home, sid, branch="feature/gamma", recommended="take theirs")
    assert _go(home, "take-cut", sid)["taken"] is True


@needs_git
def test_the_cuts_start_count_is_the_same_with_and_without_a_take_in_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    state = rs.load_state(home, None)
    rs.cut_resolving(state, sid, "feature/beta")
    rs.cut_resolving(state, sid, "feature/beta")
    without = rs.cut_starts(state, sid, "feature/beta")
    rs.append_log(state, "go: on section=run")
    rs.append_log(state, f"go took: cut {sid} feature/beta: yes")
    assert without == 2 and rs.cut_starts(state, sid, "feature/beta") == 2
    assert rs.CUT_LOG_RE.match(f"- 2026-11-28 10:00 go took: cut {sid} feature/beta: yes") is None


@needs_git
def test_take_cut_is_false_in_every_other_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    _cut_question_row(home, sid)
    off = _go(home, "take-cut", sid)
    assert off["taken"] is False and off["reason"] == "go is off"
    _go(home, "on")
    state = rs.load_state(home, None)
    # a row that is not a cut question: a person's block, a resolving text, a stop, no block
    for blocked in ("waiting on the vendor", "cut: resolving feature/beta", "cut stopped: dirty tree; owner: user", ""):
        rs.slice_row(state, sid)["blocked"] = blocked
        rs.save_state(state)
        out = _go(home, "take-cut", sid)
        assert out["taken"] is False and "not a cut question" in out["reason"], blocked
    assert _go(home, "take-cut", "nope")["taken"] is False
    assert "needs a slice id" in _go_error(home, "take-cut")
    assert "go took:" not in _log_text(home)
    # go on for planning does not answer a run question
    _cut_question_row(home, sid)
    _go(home, "off")
    _set_status(home, "planning")
    _go(home, "on")
    assert "planning" in _go(home, "take-cut", sid)["reason"]
    # a recommendation that holds what a Log reader takes for its own is the owner's
    _set_status(home, "running")
    _go(home, "on")
    _cut_question_row(home, sid, recommended="close it, status=released")
    out = _go(home, "take-cut", sid)
    assert out["taken"] is False and "owner" in out["reason"]
    assert "go took:" not in _log_text(home)


@needs_git
def test_a_new_go_on_forgets_the_old_take(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    _cut_question_row(home, sid)
    _go(home, "on")
    assert _go(home, "take-cut", sid)["logged"] is True
    _go(home, "off")
    _go(home, "on")
    assert _go(home, "take-cut", sid)["logged"] is True, "a new go is a new scope"


# ---------------------------------------------------------------- models per roadmap (step 3, task 3)

def _models(cwd: Path, *argv: str, slug: str | None = None) -> dict[str, Any]:
    words = list(argv) if argv and not argv[0].startswith("-") else ["show", *argv]
    out = run_cli(cwd, *((["--slug", slug] if slug else []) + ["models", *words]))
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout)


def _models_error(cwd: Path, *argv: str, slug: str | None = None) -> str:
    words = list(argv) if argv and not argv[0].startswith("-") else ["show", *argv]
    out = run_cli(cwd, *((["--slug", slug] if slug else []) + ["models", *words]))
    assert out.returncode != 0, out.stdout
    return json.loads(out.stdout)["error"]


def _models_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """(main checkout on main, home worktree on trunk dev with the roadmap `demo` init'ed, a slice worktree)."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    main = make_repo(tmp_path, name="proj")
    git(main, "config", "roadmap.trunk", "dev")
    home = tmp_path / "home-wt"
    git(main, "worktree", "add", "-q", "-b", "dev", str(home))
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    out = run_cli(home, "init", "demo", "--home", str(home), "--from", str(triage))
    assert out.returncode == 0, out.stdout + out.stderr
    slice_wt = tmp_path / "slice-wt"
    git(main, "worktree", "add", "-q", "-b", "feature/api", str(slice_wt), "dev")
    return main, home, slice_wt


def _roles(payload: dict[str, Any]) -> tuple[Any, Any]:
    return payload["roles"]["planner"], payload["roles"]["lead"]


@needs_git
def test_models_show_reads_the_roadmaps_line_from_every_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, home, slice_wt = _models_world(tmp_path, monkeypatch)
    for cwd in (home, slice_wt, main):  # no line yet: the machine's settings
        shown = _models(cwd)
        assert shown["source"] == "machine" and _roles(shown) == ("fable", "opus"), cwd
    out = _models(home, "set", "--top", "second", "--builder", "third")
    assert out["source"] == "roadmap" and (out["top"], out["builder"]) == ("second", "third")
    assert _log_text(home).splitlines()[-1].endswith("models: top=second builder=third")
    for cwd in (home, slice_wt, main):  # the slice worktree holds no state file: home's copy is read
        shown = _models(cwd)
        assert shown["source"] == "roadmap" and _roles(shown) == ("opus", "sonnet"), cwd
        assert shown["tiers"]["top"]["tier"] == "second" and shown["tiers"]["builder"]["tier"] == "third"
        assert _models(cwd, slug="demo")["source"] == "roadmap", cwd
    # a checkout that holds an older copy of the file reads home's, not its own
    git(home, "add", "docs/roadmap")
    git(home, "commit", "-q", "-m", "roadmap")
    git(slice_wt, "merge", "-q", "dev")
    assert (slice_wt / rs.STATE_DIR / "demo.md").is_file()
    _models(home, "machine")
    assert _models(slice_wt, slug="demo")["source"] == "machine"
    assert _log_text(home).splitlines()[-1].endswith("models: machine")
    assert _roles(_models(slice_wt)) == ("fable", "opus")
    _models(home, "set", "--top", "third", "--builder", "third")
    assert _roles(_models(slice_wt, slug="demo")) == ("sonnet", "sonnet"), "home's newer line, not the merged copy"


@needs_git
def test_models_show_outside_a_repository_and_in_one_with_no_roadmap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _models(plain)["source"] == "machine"
    empty = tmp_path / "empty"
    empty.mkdir()
    repo = make_repo(empty)
    shown = _models(repo)
    assert shown["source"] == "machine" and _roles(shown) == ("fable", "opus")


@needs_git
def test_models_show_with_two_open_roadmaps_asks_for_the_slug(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, home, slice_wt = _models_world(tmp_path, monkeypatch)
    triage = tmp_path / "triage.json"
    out = run_cli(home, "init", "other", "--home", str(home), "--from", str(triage))
    assert out.returncode == 0, out.stdout + out.stderr
    _models(home, "set", "--top", "third", "--builder", "inherit", slug="demo")
    for cwd in (home, slice_wt, main):
        message = _models_error(cwd)
        assert "several roadmaps" in message and "--slug" in message, (cwd, message)
        mine = _models(cwd, slug="demo")
        assert mine["source"] == "roadmap" and _roles(mine) == ("sonnet", None), cwd
        assert _models(cwd, slug="other")["source"] == "machine"
    assert _models(home, "--machine")["source"] == "machine", "a flag needs no roadmap"
    assert _models(home, "--top", "top", "--builder", "second")["source"] == "roadmap"


@needs_git
def test_models_show_machine_flag_ignores_the_roadmap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, home, slice_wt = _models_world(tmp_path, monkeypatch)
    _models(home, "set", "--top", "third", "--builder", "third")
    for cwd in (home, slice_wt, main, tmp_path):
        shown = _models(cwd, "--machine")
        assert shown["source"] == "machine" and _roles(shown) == ("fable", "opus"), cwd
    assert "exclude" in _models_error(home, "--machine", "--top", "top", "--builder", "second")


@needs_git
def test_models_show_what_if_flags_store_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, home, slice_wt = _models_world(tmp_path, monkeypatch)
    before = (home / rs.STATE_DIR / "demo.md").read_text(encoding="utf-8")
    shown = _models(tmp_path, "--top", " Second ", "--builder", "inherit")  # no repository at all
    assert shown["source"] == "roadmap" and _roles(shown) == ("opus", None)
    assert shown["tiers"]["top"] == {"setting": "top_tier", "tier": "second", "alias": "opus"}
    assert _models(home, "--top", "top", "--builder", "third")["roles"]["implementer"] == "sonnet"
    assert (home / rs.STATE_DIR / "demo.md").read_text(encoding="utf-8") == before
    assert "go together" in _models_error(home, "--top", "top")
    assert "go together" in _models_error(home, "--builder", "second")


@needs_git
@pytest.mark.parametrize("argv,allowed", [
    (("--top", "opus", "--builder", "second"), "top, second, third, inherit"),
    (("--top", "top", "--builder", "top"), "second, third, inherit"),
    (("--top", "top", "--builder", "fable"), "second, third, inherit"),
])
def test_a_bad_tier_is_refused_with_the_values_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], allowed: str,
) -> None:
    main, home, slice_wt = _models_world(tmp_path, monkeypatch)
    before = (home / rs.STATE_DIR / "demo.md").read_text(encoding="utf-8")
    for command in ("set", "show"):
        message = _models_error(home, command, *argv)
        assert f"Fix: use one of {allowed}" in message, (command, message)
    assert (home / rs.STATE_DIR / "demo.md").read_text(encoding="utf-8") == before, "nothing is written on a refusal"


@needs_git
def test_models_set_and_machine_write_from_home_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, home, slice_wt = _models_world(tmp_path, monkeypatch)
    for cwd in (main, slice_wt):
        for words in (("set", "--top", "top", "--builder", "second"), ("machine",)):
            message = _models_error(cwd, *words, slug="demo")
            assert "not home" in message or "no roadmap file" in message, (cwd, message)
    git(home, "add", "docs/roadmap")
    git(home, "commit", "-q", "-m", "roadmap")
    git(slice_wt, "merge", "-q", "dev")  # now the slice worktree holds a copy: it is still not home
    assert "not home" in _models_error(slice_wt, "set", "--top", "top", "--builder", "second", slug="demo")
    assert "needs --top" in _models_error(home, "set", "--top", "top")
    assert "takes no tiers" in _models_error(home, "machine", "--top", "top")
    assert "goes with models show" in _models_error(home, "set", "--machine", "--top", "top", "--builder", "second")
    assert "models:" not in _log_text(home)
    _models(home, "set", "--top", "TOP", "--builder", " Third ")
    _models(home, "set", "--top", "second", "--builder", "second")
    lines = [ln.split(" ", 3)[3] for ln in _log_text(home).splitlines() if "models:" in ln]
    assert lines == ["models: top=top builder=third", "models: top=second builder=second"]
    assert rs.roadmap_models(rs.load_state(home, None))["top"] == "second", "the last line wins"
    _set_status(home, "released")
    assert "released" in _models_error(home, "set", "--top", "top", "--builder", "second")
    assert _models(home)["source"] == "machine", "a released roadmap is no open roadmap"


def test_init_logs_the_models_choice_in_the_same_save(tmp_path: Path) -> None:
    plain = rs.init_state("demo", tmp_path, TRIAGE)
    assert "models:" not in plain.sections["Log"], "a yes to the machine's defaults stores nothing"
    chosen = rs.init_state("demo", tmp_path, {**TRIAGE, "models": {"top": "second", "builder": "third"}})
    lines = chosen.sections["Log"].splitlines()
    assert len(lines) == 2 and lines[0].endswith("setup: 3 slices, 2 gates")
    assert lines[1].endswith("models: top=second builder=third")
    assert rs.roadmap_models(chosen) == {"top": "second", "builder": "third", "source": "roadmap"}
    for bad in ({"top": "top"}, {"top": "top", "builder": "top"}, {"top": "x", "builder": "second"}, "second",
                {"top": "top", "builder": "second", "extra": "x"}):
        with pytest.raises(rs.RoadmapError):
            rs.init_state("demo", tmp_path, {**TRIAGE, "models": bad})


@needs_git
def test_init_cli_saves_the_models_line_with_the_state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    triage = tmp_path / "triage.json"
    triage.write_text(json.dumps({**TRIAGE, "models": {"top": "third", "builder": "inherit"}}), encoding="utf-8")
    out = run_cli(home, "init", "demo", "--home", str(home), "--from", str(triage), "--status", "intake")
    assert out.returncode == 0, out.stdout + out.stderr
    assert _log_text(home).splitlines()[-1].endswith("models: top=third builder=inherit")
    assert _roles(_models(home, slug="demo")) == ("sonnet", None)
    triage.write_text(json.dumps({**TRIAGE, "models": {"top": "top", "builder": "top"}}), encoding="utf-8")
    bad = run_cli(home, "init", "second", "--home", str(home), "--from", str(triage))
    assert bad.returncode != 0 and "second, third, inherit" in json.loads(bad.stdout)["error"]
    assert not (home / rs.STATE_DIR / "second.md").exists()


def test_a_kickoff_rendered_after_models_set_carries_the_new_models(tmp_path: Path) -> None:
    state = planned_state(tmp_path)
    handoffs = rs.load_handoffs(state, tmp_path)
    before = " ".join(rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run").split())
    assert 'pass `model: "opus"`' in before and rs.agent_model_clause("implementer", state) == 'pass `model: "opus"`'
    rs.models_set(state, "second", "third")
    after = " ".join(rs.render_kickoff("lead", state, tmp_path, "api", handoffs, "dev", "/roadmap:run").split())
    assert 'pass `model: "sonnet"`' in after and after.count('"opus"') < before.count('"opus"')
    assert rs.agent_model_clause("implementer", state) == 'pass `model: "sonnet"`'
    assert rs.agent_model_clause("reviewer", state) == 'pass `model: "sonnet"`'
    assert rs.agent_model_clause("evaluator", state) == 'pass `model: "opus"`', "the top tier moved too"
    assert rs.agent_model_clause("plan-check", state) == 'pass `model: "opus"`'
    rs.models_set(state, "top", "inherit")
    assert rs.agent_model_clause("implementer", state) == "pass no `model`"
    rs.models_machine(state)
    assert rs.agent_model_clause("implementer", state) == 'pass `model: "opus"`', "back to the machine's"
    assert rs.agent_model_clause("implementer") == 'pass `model: "opus"`', "no state: the machine's"


# --------------------------------------------------------------------------
# the "look at" link: the lead's kickoff and report, the Log, the user's file
# --------------------------------------------------------------------------


def _look_state(tmp_path: Path, *gates: dict[str, str]) -> rs.State:
    """The planned fixture (slices api and ui) with its triage gates replaced by `gates`."""
    state = make_state(tmp_path)
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "api.md").write_text(HANDOFF, encoding="utf-8")
    (plans / "ui.md").write_text(UI_HANDOFF, encoding="utf-8")
    rs.apply_set(state, "slice", "api", ["plan=docs/plans/api.md"])
    rs.apply_set(state, "slice", "ui", ["plan=docs/plans/ui.md"])
    state.header["setup-checks"] = "npm test"
    state.gates = [rs._blank_gate(**gate) for gate in gates]
    return state


LOOK_GATE = {"id": "review", "title": "Review the report", "owner": "user", "kind": "slice", "blocks": "ui",
             "ready-when": "merged:api", "done-when": "the report reads right"}
LOOK_GATE_2 = {"id": "sign-off", "title": "Sign off the page", "owner": "user", "kind": "slice", "blocks": "ui",
               "ready-when": "merged:api,ui", "done-when": "the page matches the brief"}


def _lead_kickoff(state: rs.State, tmp_path: Path, ident: str = "api") -> str:
    return rs.render_kickoff("lead", state, tmp_path, ident, rs.load_handoffs(state, tmp_path), "dev", "")


def test_lead_kickoff_names_one_gate_its_merge_makes_ready(tmp_path: Path) -> None:
    state = _look_state(tmp_path, LOOK_GATE)
    text = _lead_kickoff(state, tmp_path)
    flat = " ".join(text.split())
    assert "`review`: Review the report (done when: the report reads right)" in flat
    assert "`- look-at: <gate id> <where>`" in flat
    report = (rs.runfiles_dir(rs.data_dir(), tmp_path, "demo") / "report-lead-api.md").as_posix()
    assert f'{rs.state_command()} look-at-check "{report}" review' in flat
    assert flat.index("look-at-check") < flat.index(f"reply with exactly two lines as the last thing you say: `report: {report}`")
    assert "$" not in text


def test_lead_kickoff_names_two_gates_and_every_id_in_the_check(tmp_path: Path) -> None:
    state = _look_state(tmp_path, LOOK_GATE, {**LOOK_GATE_2, "ready-when": "merged:api"})
    flat = " ".join(_lead_kickoff(state, tmp_path).split())
    assert "`review`: Review the report" in flat and "`sign-off`: Sign off the page" in flat
    report = (rs.runfiles_dir(rs.data_dir(), tmp_path, "demo") / "report-lead-api.md").as_posix()
    assert f'look-at-check "{report}" review sign-off' in flat


def test_lead_kickoff_names_no_gate_when_none_waits_for_the_slice(tmp_path: Path) -> None:
    state = _look_state(tmp_path, LOOK_GATE)
    text = _lead_kickoff(state, tmp_path, "ui")
    assert "look-at" not in text and "Gates your merge makes ready" not in text
    assert "\n\n\n" not in text and " \n" not in text
    bare = _look_state(tmp_path)
    assert "look-at" not in _lead_kickoff(bare, tmp_path)
    assert rs.kickoff_vars(bare, tmp_path, "api", None, "dev")["look_at"] == ""


def test_lead_kickoff_leaves_out_a_ticked_gate_an_env_gate_and_a_gate_the_agent_owns(tmp_path: Path) -> None:
    state = _look_state(
        tmp_path, {**LOOK_GATE, "ticked": "yes"},
        {**LOOK_GATE_2, "id": "key", "title": "Add the key", "done-when": "API_KEY in .env", "ready-when": "merged:api"},
        {**LOOK_GATE_2, "id": "mine", "owner": "agent", "ready-when": "merged:api"},
        {**LOOK_GATE_2, "id": "later", "ready-when": "status:merged"},
    )
    assert rs.look_at_gates(state, "api") == []
    assert "look-at" not in _lead_kickoff(state, tmp_path)


def test_lead_kickoff_names_a_release_gate_that_waits_for_the_slice(tmp_path: Path) -> None:
    state = _look_state(
        tmp_path, {"id": "go-live", "title": "Look at the release", "owner": "user", "kind": "release",
                   "ready-when": "merged:api", "done-when": "the release page loads"},
    )
    flat = " ".join(_lead_kickoff(state, tmp_path).split())
    report = (rs.runfiles_dir(rs.data_dir(), tmp_path, "demo") / "report-lead-api.md").as_posix()
    assert "`go-live`: Look at the release" in flat and f'look-at-check "{report}" go-live' in flat


LEAD_LINKS = REPORT + (
    "- look-at: review docs/out/report.md\n"
    "- look-at: sign-off https://example.com/a?b=1|2#x\n"
    "- look-at: odd `tick` $(rm -rf x) | pipe\n"
    "- look-at: none-yet none\n"
)


def test_parse_report_keeps_every_look_at_line_as_a_list() -> None:
    parsed = rs.parse_lead_report(LEAD_LINKS)
    assert parsed["look-at"] == [
        {"gate": "review", "value": "docs/out/report.md"},
        {"gate": "sign-off", "value": "https://example.com/a?b=1|2#x"},
        {"gate": "odd", "value": "`tick` $(rm -rf x) | pipe"},
        {"gate": "none-yet", "value": "none"},
    ]
    assert parsed["status"] == "done" and parsed["slice"] == "api"
    assert "look-at" not in rs.parse_lead_report(REPORT), "no line, no key"
    # a line with no gate id or no value is no entry; the planner's report never reads one
    assert "look-at" not in rs.parse_lead_report(REPORT + "- look-at: lonely\n- look-at:\n")
    assert "look-at" not in rs.parse_report(REPORTS["planner"] + "- look-at: x y\n", "planner")


def _check_files(tmp_path: Path, report: str, *gates: str) -> subprocess.CompletedProcess[str]:
    worktree = tmp_path / "wt"
    (worktree / "docs").mkdir(parents=True, exist_ok=True)
    (worktree / "docs" / "report.md").write_text("x\n", encoding="utf-8")
    (worktree / "out").mkdir(exist_ok=True)
    (tmp_path / "report.md").write_text(report, encoding="utf-8")
    return run_cli(worktree, "look-at-check", str(tmp_path / "report.md"), *gates)


def test_look_at_check_passes_a_path_a_url_and_none(tmp_path: Path) -> None:
    report = REPORT + "- look-at: a docs/report.md\n- look-at: b https://example.com/x\n- look-at: c none\n- look-at: d out/\n"
    out = _check_files(tmp_path, report, "a", "b", "c", "d")
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout)["ok"] is True and json.loads(out.stdout)["links"]["a"] == "docs/report.md"
    assert not (tmp_path / "wt" / rs.STATE_DIR).exists(), "reads no state file"


@pytest.mark.parametrize("report, gates, reason", [
    (REPORT + "- look-at: a none\n", ("a", "b"), "gate b has no look-at line"),
    (REPORT + "- look-at: a none\n- look-at: z none\n", ("a",), "gate z, which is not in the command"),
    (REPORT + "- look-at: a docs/missing.md\n", ("a",), "path 'docs/missing.md' does not exist in the worktree"),
    (REPORT + "- look-at: a /etc/hosts\n", ("a",), "not a path inside the worktree"),
    (REPORT + "- look-at: a ../outside.md\n", ("a",), "not a path inside the worktree"),
    (REPORT + "- look-at: lonely\n", (), "needs a gate id and a value"),
    (REPORT, ("a",), "gate a has no look-at line"),
])
def test_look_at_check_fails_for_each_reason(tmp_path: Path, report: str, gates: tuple[str, ...], reason: str) -> None:
    out = _check_files(tmp_path, report, *gates)
    assert out.returncode == 1 and reason in json.loads(out.stdout)["error"], out.stdout


def test_look_at_check_needs_the_lead_report_block(tmp_path: Path) -> None:
    out = _check_files(tmp_path, "nothing here\n", "a")
    assert out.returncode == 1 and "Lead report" in json.loads(out.stdout)["error"]


def _look_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    state.gates = [rs._blank_gate(**LOOK_GATE), rs._blank_gate(**{**LOOK_GATE_2, "ready-when": "merged:api"})]
    rs.save_state(state)
    return home


@needs_git
def test_record_report_logs_each_link_and_names_the_gates_left_without(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _look_home(tmp_path, monkeypatch)
    report = tmp_path / "lead.md"
    report.write_text(REPORT + "- look-at: review docs/out/report.md\n", encoding="utf-8")
    out = run_cli(home, "report", str(report))
    assert out.returncode == 0, out.stdout
    assert json.loads(out.stdout)["look-at"] == [{"gate": "review", "value": "docs/out/report.md"}]
    state = rs.load_state(home, None)
    assert rs.look_at_links(state) == {"review": "docs/out/report.md"}
    log = state.sections["Log"]
    assert re.search(r"look-at review: docs/out/report\.md$", log, re.M)
    assert re.search(r"link gap api: no link for sign-off$", log, re.M), log


@needs_git
def test_a_done_report_without_a_link_is_recorded_not_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _look_home(tmp_path, monkeypatch)
    report = tmp_path / "lead.md"
    report.write_text(REPORT, encoding="utf-8")
    out = run_cli(home, "report", str(report))
    assert out.returncode == 0 and json.loads(out.stdout)["status"] == "done"
    state = rs.load_state(home, None)
    assert rs.look_at_links(state) == {}
    assert re.search(r"link gap api: no link for review, sign-off$", state.sections["Log"], re.M)
    # a blocked report names no gate that is ready: nothing is logged
    before = state.sections["Log"]
    report.write_text(REPORT.replace("status: done", "status: blocked"), encoding="utf-8")
    assert run_cli(home, "report", str(report)).returncode == 0
    assert rs.load_state(home, None).sections["Log"] == before


@needs_git
def test_a_refused_link_value_is_a_gap_never_a_forged_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _look_home(tmp_path, monkeypatch)
    report = tmp_path / "lead.md"
    report.write_text(
        REPORT + "- look-at: review see status=released now\n- look-at: sign-off x removed worktree /y\n"
        "- look-at: ghost docs/x.md\n", encoding="utf-8",
    )
    assert run_cli(home, "report", str(report)).returncode == 0
    log = rs.load_state(home, None).sections["Log"]
    assert "look-at review" not in log and "status=released" not in log and "removed worktree" not in log
    assert re.search(r"link gap api: no link for review, sign-off; not recorded: review \(value refused\), "
                     r"sign-off \(value refused\), ghost \(no such gate\)$", log, re.M), log


@needs_git
def test_a_link_with_a_pipe_a_backtick_and_a_dollar_reads_back_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _look_home(tmp_path, monkeypatch)
    value = "https://example.com/a|b?q=`x`&r=$(id)"
    report = tmp_path / "lead.md"
    report.write_text(REPORT + f"- look-at: review {value}\n- look-at: sign-off none\n", encoding="utf-8")
    assert run_cli(home, "report", str(report)).returncode == 0
    state = rs.load_state(home, None)
    assert rs.look_at_links(state) == {"review": value, "sign-off": "none"}
    assert "link gap" not in state.sections["Log"]


def test_intake_logs_a_gates_look_at_and_refuses_a_forged_value(tmp_path: Path) -> None:
    triage = {**TRIAGE, "gates": [{**TRIAGE["gates"][0], "look_at": "https://example.com/page"}, TRIAGE["gates"][1]]}
    state = rs.init_state("demo", tmp_path, triage, status="intake")
    assert rs.look_at_links(state) == {"keys": "https://example.com/page"}
    more = {"slices": [], "gates": [{"id": "view", "title": "View it", "lane": "manual", "owner": "user",
                                     "blocks": [], "done_when": "seen", "look_at": "docs/page.html"}]}
    rs.slices_add(state, more)
    assert rs.look_at_links(state)["view"] == "docs/page.html"
    bad = {"gates": [{"id": "v2", "title": "V", "lane": "manual", "owner": "user", "blocks": [],
                      "done_when": "seen", "look_at": "x status=released"}]}
    before = rs.render_state(state)
    with pytest.raises(rs.RoadmapError, match="status="):
        rs.slices_add(state, bad)
    assert rs.render_state(state) == before, "a refused value changes nothing"
    with pytest.raises(rs.RoadmapError, match="status="):
        rs.init_state("demo", tmp_path, {**TRIAGE, "gates": bad["gates"]})


def _you_look(tmp_path: Path, link: str | None, merged: set[str], gate: dict[str, str] = LOOK_GATE) -> str:
    state = _look_state(tmp_path, gate)
    if link is not None:
        rs.append_log(state, f"look-at {gate['id']}: {link}")
    return rs.render_you(state, tmp_path, merged)


def test_the_task_file_shows_the_link_as_the_first_line_of_the_task(tmp_path: Path) -> None:
    home = tmp_path.resolve().as_posix()
    text = _you_look(tmp_path, "docs/out/report.md", {"api"})
    task = text.split("1. Review the report\n")[1]
    assert task.startswith(f"   - Look at: {home}/docs/out/report.md\n   - Holds:")
    url = _you_look(tmp_path, "https://example.com/p?x=1", {"api"})
    assert "   - Look at: https://example.com/p?x=1\n" in url
    # a link recorded while the gate still waits is shown too
    assert f"- Look at: {home}/docs/out/report.md" in _you_look(tmp_path, "docs/out/report.md", set())


def test_the_task_file_has_no_look_at_line_for_none_or_for_a_gate_not_ready(tmp_path: Path) -> None:
    assert "Look at" not in _you_look(tmp_path, "none", {"api"})
    assert "Look at" not in _you_look(tmp_path, None, set()), "no link yet: nothing to say while it waits"
    assert "Look at" not in _you_look(tmp_path, None, {"api"}, {**LOOK_GATE, "ready-when": "status:merged"})


def test_the_task_file_says_the_slice_named_no_file(tmp_path: Path) -> None:
    text = _you_look(tmp_path, None, {"api"})
    task = text.split("1. Review the report\n")[1]
    assert task.startswith("   - Look at: the slice named no file; ask in the run's session.\n")


def test_status_and_the_next_brief_carry_the_link(tmp_path: Path) -> None:
    state = _look_state(tmp_path, LOOK_GATE)
    rs.append_log(state, "look-at review: docs/out/report.md")
    items = rs.waiting_on_user(state, {"api": "merged", "ui": "planned"})
    look = items[0]["look_at"]
    assert look == f"{state.header['home']}/docs/out/report.md"
    payload = {"gates": [{"id": "review", "title": "Review the report"}], "you_path": "/h/you.md",
               "waiting_on_user": items, "slices": [], "trunk": "dev"}
    assert rs._next_todo(payload, "running", "/h") == [
        f"Review the report: the report reads right (Look at: {look}; steps in /h/you.md; then /roadmap:status tick review)"]
    unnamed = rs.waiting_on_user(_look_state(tmp_path, LOOK_GATE), {"api": "merged", "ui": "planned"})
    assert unnamed[0]["look_at"] == rs.LOOK_AT_NO_FILE
    payload["waiting_on_user"] = unnamed
    assert "(Look at: the slice named no file; ask in the run's session; steps in" in rs._next_todo(payload, "running", "/h")[0]


def test_a_gate_with_its_own_steps_keeps_its_check_line(tmp_path: Path) -> None:
    state = _look_state(tmp_path, {**LOOK_GATE, "kickoff": "Open the page; Read it", "ready-when": ""})
    text = rs.render_you(state, tmp_path, set())
    assert "1. Open the page." in text and "2. Read it." in text
    assert "   - Check: the report reads right\n" in text
    env = _look_state(tmp_path, {**LOOK_GATE, "done-when": "API_KEY in .env", "ready-when": ""})
    assert "   - Check: API_KEY in .env\n" in rs.render_you(env, tmp_path, set())


def _cut_row_state(tmp_path: Path, blocked: str, *gates: dict[str, str]) -> rs.State:
    state = _look_state(tmp_path, *gates)
    state.slices[0]["blocked"] = blocked
    return state


CUT_BLOCK = "cut conflict: feature/beta: Which side wins in shared.txt? Recommended: keep beta's line; owner: user"


def test_a_cut_question_is_a_do_now_entry_in_the_next_briefs_words(tmp_path: Path) -> None:
    state = _cut_row_state(tmp_path, CUT_BLOCK)
    text = rs.render_you(state, tmp_path, set())
    assert "Nothing waits on you." not in text and "### Do now" in text
    entry = text.split("### Do now\n\n")[1].split("\n\n")[0]
    assert entry.splitlines() == [
        "1. Public API needs your answer on a merge conflict at its cut",
        "   - Question: Which side wins in shared.txt?",
        "   - Recommended: keep beta's line",
        "   - Reply `cut api yes` to do that.",
        "   - Reply `cut api done` once you resolved it yourself.",
        "   - Reply `cut api <what to do instead>` to do something else (in a fresh session: /roadmap:run cut api <reply>).",
    ]
    brief = rs._next_todo({"gates": [], "you_path": "x", "waiting_on_user": [], "trunk": "dev", "slices": [
        {"id": "api", "title": "Public API", "status": "blocked", "blocked": CUT_BLOCK, "cut": rs.cut_of(CUT_BLOCK)}]},
        "running", "/h")[0]
    for fragment in ("needs your answer on a merge conflict at its cut", "Which side wins in shared.txt?",
                     "Recommended: keep beta's line", "`cut api yes`", "`cut api done`", "`cut api <what to do instead>`",
                     "/roadmap:run cut api <reply>"):
        assert fragment in brief and fragment in text, fragment


def test_a_cut_question_comes_before_the_gates_and_numbers_them_on(tmp_path: Path) -> None:
    state = _cut_row_state(tmp_path, CUT_BLOCK, {**LOOK_GATE, "ready-when": ""})
    text = rs.render_you(state, tmp_path, set())
    assert text.index("1. Public API needs your answer") < text.index("2. Review the report")


def test_a_cut_an_agent_resolves_is_no_entry(tmp_path: Path) -> None:
    state = _cut_row_state(tmp_path, "cut: resolving feature/beta")
    text = rs.render_you(state, tmp_path, set())
    assert "Public API" not in text and "Nothing waits on you." in text and "### Do now" not in text
    stopped = _cut_row_state(tmp_path, "cut stopped: a marker is left; owner: user")
    assert "Public API" not in rs.render_you(stopped, tmp_path, set())


@needs_git
def test_every_cut_path_rewrites_the_task_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _gamma = _cut_world(tmp_path, monkeypatch)
    you = _you(home)
    report = tmp_path / "report.md"
    report.write_text(_cut_report(), encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--resolving", "feature/beta").returncode == 0
    assert "Gamma needs your answer" not in you.read_text(encoding="utf-8"), "absent while the cut is resolving"
    assert run_cli(home, "cut", "gamma", "--question-from", str(report)).returncode == 0
    text = you.read_text(encoding="utf-8")
    assert "Gamma needs your answer on a merge conflict at its cut" in text and CUT_QUESTION in text
    assert "`cut gamma yes`" in text
    assert run_cli(home, "cut", "gamma", "--clear").returncode == 0
    assert "Gamma needs your answer" not in you.read_text(encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--no-report", "feature/beta").returncode == 0
    assert "Gamma needs your answer" in you.read_text(encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--resolving", "feature/beta").returncode == 0
    assert "Gamma needs your answer" not in you.read_text(encoding="utf-8"), "the owner answered: it is with an agent again"
    assert run_cli(home, "cut", "gamma", "--no-report", "feature/beta").returncode == 0
    assert run_cli(home, "set", "slice", "gamma", "blocked=").returncode == 0
    assert "Gamma needs your answer" not in you.read_text(encoding="utf-8"), "a hand-cleared block leaves the file too"


# --------------------------------------------------------------------------
# worktrees per repository: <worktree_root>/<repo>/<slice>
# --------------------------------------------------------------------------


def _layout_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path | None = None) -> Path:
    """The worktree root (default `<tmp_path>/wt`, not created), set through the settings file so
    the CLI and this process read the same one."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    root = root if root is not None else tmp_path / "wt"
    settings_file = tmp_path / "layout-settings.json"
    settings_file.write_text(json.dumps({"worktree_root": root.as_posix()}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(settings_file))
    return root


def _layout_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ids: tuple[str, ...] = ("a1", "a2", "a3", "a4"),
    root: Path | None = None,
) -> tuple[Path, Path, rs.State]:
    """Home (repo `home`, on trunk dev) with independent planned slices `ids`, all rows without a
    worktree cell; returns the worktree root, home and the state."""
    root = _layout_root(tmp_path, monkeypatch, root)
    home = make_repo(tmp_path, trunk="dev")
    slices = [{"id": sid, "title": f"Slice {sid}", "lane": "repo", "depends_on": [], "plan_after": "", "size": "S",
               "lead": "agent"} for sid in ids]
    state = rs.init_state("demo", home, {"concurrency": 4, "slices": slices, "gates": []})
    state.path = home / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    for sid in ids:
        _plan_and_commit(home, state, sid)
    return root, home, rs.load_state(home, None)


def _dispatch(home: Path) -> dict[str, dict[str, Any]]:
    state = rs.load_state(home, None)
    plan = rs.next_dispatch(state, rs.gather_status(home, None, None, use_gh=False), home)
    return {entry["id"]: entry for entry in plan["dispatch"]}


def _flat_worktree(home: Path, root: Path, sid: str, set_cell: bool = True) -> Path:
    """A slice worktree in the released flat layout, `<root>/home-<id>`, on `feature/<id>`."""
    wt = root / f"home-{sid}"
    base = git(home, "rev-parse", "origin/dev")
    git(home, "worktree", "add", "-q", str(wt), "-b", f"feature/{sid}", "origin/dev")
    state = rs.load_state(home, None)
    fields = [f"branch=feature/{sid}", f"base-sha={base}"] + ([f"worktree={wt.as_posix()}"] if set_cell else [])
    rs.apply_set(state, "slice", sid, fields)
    rs.save_state(state)
    return wt


@needs_git
def test_new_worktrees_go_to_the_repository_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch, ids=("a1", "a2"))
    assert not root.exists(), "neither the root nor the repository folder exists yet"
    entries = _dispatch(home)
    assert entries["a1"]["worktree"] == (root / "home" / "a1").as_posix() and entries["a1"]["existing"] == "none"
    assert rs.worktree_path(home, "a2") == root / "home" / "a2"
    # git makes both missing levels
    git(home, "worktree", "add", "-q", entries["a1"]["worktree"], "-b", "feature/a1", "origin/dev")
    assert (root / "home" / "a1" / ".git").exists()


@needs_git
def test_a_state_file_with_flat_paths_keeps_every_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch)
    flat1, flat2 = _flat_worktree(home, root, "a1"), _flat_worktree(home, root, "a2")
    flat4 = _flat_worktree(home, root, "a4", set_cell=False)  # branch checked out there, empty cell
    state = rs.load_state(home, None)
    state.header["merge-policy"] = "integrate"
    integ = root / "home-integrate-demo"
    git(home, "worktree", "add", "-q", str(integ), "-b", "feature/integrate-demo", "origin/dev")
    state.header["integration-worktree"] = integ.as_posix()
    rs.save_state(state)
    for _ in range(2):  # the second pass is a resume
        entries = _dispatch(home)
        assert entries["a1"]["worktree"] == flat1.as_posix() and entries["a1"]["existing"] == "worktree"
        assert entries["a2"]["worktree"] == flat2.as_posix() and entries["a2"]["existing"] == "worktree"
        assert entries["a4"]["worktree"] == flat4.as_posix(), "a branch checked out at a flat path takes that path"
        assert entries["a3"]["worktree"] == (root / "home" / "a3").as_posix(), "the next new slice: the new layout"
        order = json.loads(run_cli(home, "integrate", "order").stdout)
        assert order["worktree"] == integ.as_posix() and order["branch"] == "feature/integrate-demo"
    # a later wave does not take the earlier wave's folder
    state = rs.load_state(home, None)
    state.header["wave"] = "2"
    rs.save_state(state)
    assert json.loads(run_cli(home, "integrate", "order").stdout)["worktree"] == (
        root / "home" / "integrate-demo-w2").as_posix()


@needs_git
def test_worktrees_remove_keeps_flat_paths_and_the_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch, ids=("a1",))
    _no_processes(monkeypatch)
    flat = root / "home-a1"
    base = _merged_worktree(home, flat, "feature/a1", "a1")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "a1", [f"worktree={flat.as_posix()}", "branch=feature/a1", f"base-sha={base}"])
    rs.save_state(state)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["removed"] == [flat.as_posix()] and not flat.exists()
    assert root.is_dir(), "the worktree root is never taken for a repository folder"


@needs_git
def test_worktrees_remove_deletes_the_emptied_repository_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch, ids=("a1", "a2"))
    _no_processes(monkeypatch)
    folder = root / "home"
    state = rs.load_state(home, None)
    for sid in ("a1", "a2"):
        wt = folder / sid
        base = _merged_worktree(home, wt, f"feature/{sid}", sid)
        rs.apply_set(state, "slice", sid, [f"worktree={wt.as_posix()}", f"branch=feature/{sid}", f"base-sha={base}"])
    rs.save_state(state)
    # a2 is dirty: it stays, and so does the folder that holds it
    (folder / "a2" / "dirty.txt").write_text("x", encoding="utf-8")
    first = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert first["removed"] == [(folder / "a1").as_posix()] and first["skipped"][0]["reason"] == "dirty"
    assert folder.is_dir() and (folder / "a2").is_dir()
    (folder / "a2" / "dirty.txt").unlink()
    second = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert second["removed"] == [(folder / "a2").as_posix()]
    assert not folder.exists(), "the folder this layout made is gone once it is empty"
    assert root.is_dir()


@needs_git
def test_worktrees_remove_keeps_a_repository_folder_that_holds_something(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch, ids=("a1",))
    _no_processes(monkeypatch)
    wt = root / "home" / "a1"
    base = _merged_worktree(home, wt, "feature/a1", "a1")
    (root / "home" / "notes.txt").write_text("mine", encoding="utf-8")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "a1", [f"worktree={wt.as_posix()}", "branch=feature/a1", f"base-sha={base}"])
    rs.save_state(state)
    assert rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)["removed"] == [wt.as_posix()]
    assert (root / "home" / "notes.txt").is_file()


@needs_git
def test_remove_worktrees_integration_leftover_new_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _layout_root(tmp_path, monkeypatch)
    home = make_repo(tmp_path, trunk="dev")
    state = make_state(home)
    _no_processes(monkeypatch)
    integ = root / "home" / "integrate-demo"
    git(home, "worktree", "add", "-q", integ.as_posix(), "-b", "feature/integrate-demo", "origin/dev")
    (integ / "i.txt").write_text("i", encoding="utf-8"); git(integ, "add", "."); git(integ, "commit", "-q", "-m", "i")
    state.header["integration-worktree"] = integ.as_posix()
    rs.save_state(state)
    _unregister(integ)
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result["skipped"] == [{"path": integ.as_posix(), "reason": "not merged"}] and integ.is_dir()
    git(home, "merge", "-q", "--no-ff", "feature/integrate-demo", "-m", "merge integration")
    git(home, "push", "-q", "origin", "dev:dev")
    result = rs.remove_worktrees(rs.load_state(home, None), home, "dev", sleep=lambda s: None)
    assert result == {"removed": [integ.as_posix()], "skipped": []} and not integ.exists()
    assert not (root / "home").exists(), "its emptied repository folder goes too"
    assert rs.load_state(home, None).header["integration-worktree"] == ""


@needs_git
def test_the_main_checkout_is_never_adopted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch, ids=("a1",))
    # the trunk is checked out in the main checkout: not a worktree to adopt
    assert rs.checked_out_worktree(home, "dev") is None
    # nor is a slice's branch there
    git(home, "checkout", "-q", "-b", "feature/a1")
    assert rs.checked_out_worktree(home, "feature/a1") is None
    row = rs.slice_row(rs.load_state(home, None), "a1")
    assert rs.slice_worktree(row, home, "feature/a1") == (root / "home" / "a1").as_posix()
    # the probe's stop for a trunk checked out in this checkout is unchanged: it reports no other path
    git(home, "checkout", "-q", "dev")
    assert rs.gather_probe(home, None)["trunk_checked_out_in"] is None
    # a worktree that holds the branch does count
    other = tmp_path / "elsewhere" / "wt-a1"
    git(home, "checkout", "-q", "main")
    git(home, "worktree", "add", "-q", str(other), "feature/a1")
    found = rs.checked_out_worktree(home, "feature/a1")
    assert found is not None and found.samefile(other)


@needs_git
def test_the_probe_names_a_trunk_with_a_slash_without_nesting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _layout_root(tmp_path, monkeypatch)
    home = make_repo(tmp_path, trunk="release/1")
    git(home, "checkout", "-q", "main")
    probe = rs.gather_probe(home, None)
    assert probe["trunk"] == "release/1" and probe["worktree_folder_problem"] is None
    assert probe["home_path"] == (root / "home" / "release-1").as_posix()
    git(home, "worktree", "add", "-q", probe["home_path"], "release/1")
    assert (root / "home" / "release-1" / ".git").exists()
    assert rs.gather_probe(home, None)["trunk_checked_out_in"] == (root / "home" / "release-1").as_posix()


@needs_git
def test_a_worktree_root_that_holds_the_repositories_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `<root>/home` is the main checkout
    _, home, state = _layout_state(tmp_path, monkeypatch, ids=("a1",), root=tmp_path)
    state.header["merge-policy"] = "integrate"
    rs.save_state(state)
    problem = rs.gather_probe(home, None)["worktree_folder_problem"]
    assert problem and "git checkout" in problem and "/roadmap:install" in problem and "another worktree folder" in problem
    with pytest.raises(rs.RoadmapError, match="is a git checkout"):
        rs.worktree_path(home, "a1")
    with pytest.raises(rs.RoadmapError, match="is a git checkout"):
        rs.integration_target(state, home)
    for args in (("dispatch",), ("integrate", "order")):
        out = run_cli(home, *args)
        assert out.returncode != 0 and "is a git checkout" in out.stdout + out.stderr, args
    other = make_repo(tmp_path / "oth", trunk="dev")  # its folder, `<root>/home`, is the first checkout
    refused = run_cli(home, "repos", "add", "oth", "--path", other.as_posix())
    assert refused.returncode != 0 and "Fix:" in refused.stdout + refused.stderr
    assert rs.load_state(home, None).repos == []


@needs_git
def test_a_repository_named_like_an_old_flat_worktree_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home, _ = _layout_state(tmp_path, monkeypatch, ids=("api",))
    _flat_worktree(home, root, "api")  # the released layout made `<root>/home-api`
    clash = make_repo(tmp_path / "x", trunk="dev", name="home-api")  # its folder is that worktree
    probe = rs.gather_probe(clash, None)
    assert probe["worktree_folder_problem"] and "git checkout" in probe["worktree_folder_problem"]
    with pytest.raises(rs.RoadmapError, match="is a git checkout"):
        rs.worktree_path(clash, "x")


@needs_git
def test_repos_add_asked_twice_keeps_the_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _layout_root(tmp_path, monkeypatch)
    home = make_repo(tmp_path / "own", trunk="dev")
    other = make_repo(tmp_path / "oth", trunk="dev", name="theirs")
    make_state(home)
    for turn in range(2):
        out = run_cli(home, "repos", "add", "oth", "--path", other.as_posix())
        assert out.returncode == 0, out.stdout + out.stderr
        if turn == 0:  # a home that exists, not the one the layout computes
            state = rs.load_state(home, None)
            rs.apply_set(state, "repo", "oth", [f"home={other.as_posix()}"])
            rs.save_state(state)
    assert rs.repo_row(rs.load_state(home, None), "oth")["home"] == other.as_posix()
    # a home that is gone is computed again, in the new layout
    state = rs.load_state(home, None)
    rs.apply_set(state, "repo", "oth", [f"home={(tmp_path / 'gone').as_posix()}"])
    rs.save_state(state)
    assert run_cli(home, "repos", "add", "oth", "--path", other.as_posix()).returncode == 0
    assert rs.repo_row(rs.load_state(home, None), "oth")["home"] == (root / "theirs" / "dev").as_posix()


@needs_git
def test_probe_repo_takes_the_trunk_where_git_has_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _layout_root(tmp_path, monkeypatch)
    other = make_repo(tmp_path / "oth", trunk="dev", name="theirs")
    assert rs.probe_repo(other)["home_source"] == "new", "the main checkout is on dev: not adopted"
    git(other, "checkout", "-q", "main")
    flat = root / "theirs-dev"
    git(other, "worktree", "add", "-q", str(flat), "dev")
    facts = rs.probe_repo(other)
    assert facts["home"] == flat.as_posix() and facts["home_source"] == "checked-out" and facts["home_exists"]


@needs_git
def test_two_repositories_with_one_slice_id_in_one_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _layout_root(tmp_path, monkeypatch)
    one = make_repo(tmp_path / "one", trunk="dev", name="shop")
    two = make_repo(tmp_path / "two", trunk="dev", name="blog")
    assert rs.worktree_path(one, "api") == root / "shop" / "api"
    assert rs.worktree_path(two, "api") == root / "blog" / "api"
    git(one, "worktree", "add", "-q", str(rs.worktree_path(one, "api")), "-b", "feature/api", "origin/dev")
    git(two, "worktree", "add", "-q", str(rs.worktree_path(two, "api")), "-b", "feature/api", "origin/dev")
    assert (root / "shop" / "api").is_dir() and (root / "blog" / "api").is_dir()


def test_a_trunk_folder_name_never_nests() -> None:
    assert rs.trunk_folder_name("release/1") == "release-1" and rs.trunk_folder_name("dev") == "dev"


@needs_git
def test_a_kept_path_never_meets_the_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`<root>/<repo>` is a git checkout, yet a stored home, a stored cell and a stored header
    worktree are kept: only a newly computed path is refused."""
    _, home, state = _layout_state(tmp_path, monkeypatch, ids=("a1",), root=tmp_path)
    kept = tmp_path / "elsewhere" / "a1"
    git(home, "worktree", "add", "-q", str(kept), "-b", "feature/a1", "origin/dev")
    integ = tmp_path / "elsewhere" / "integ"
    git(home, "worktree", "add", "-q", str(integ), "-b", "feature/integrate-demo", "origin/dev")
    rs.apply_set(state, "slice", "a1", [f"worktree={kept.as_posix()}", "branch=feature/a1",
                                         f"base-sha={git(home, 'rev-parse', 'origin/dev')}"])
    state.header["merge-policy"] = "integrate"
    state.header["integration-worktree"] = integ.as_posix()
    rs.save_state(state)
    assert _dispatch(home)["a1"]["worktree"] == kept.as_posix()
    assert json.loads(run_cli(home, "integrate", "order").stdout)["worktree"] == integ.as_posix()
    other = make_repo(tmp_path / "oth", trunk="dev")  # folder `<root>/home` is the first checkout
    assert run_cli(home, "repos", "add", "oth", "--path", other.as_posix()).returncode != 0
    state = rs.load_state(home, None)
    state.repos.append({col: "" for col in rs.REPO_COLUMNS} | {"name": "oth", "path": other.as_posix(),
                                                              "trunk": "dev", "home": other.as_posix()})
    rs.save_state(state)
    out = run_cli(home, "repos", "add", "oth", "--path", other.as_posix())
    assert out.returncode == 0, out.stdout + out.stderr
    assert rs.repo_row(rs.load_state(home, None), "oth")["home"] == other.as_posix()


# --------------------------------------------------------------------------
# review fixes: concurrent saves, line separators, go sections, other-repo links, take-cut
# --------------------------------------------------------------------------


@needs_git
def test_a_log_line_another_session_appended_survives_this_sessions_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    _go(home, "on")
    first = rs.load_state(home, None)  # the run's command: loads, does slow work, saves
    second = rs.load_state(home, None)  # `/roadmap:ask`
    rs.append_log(second, "go: off")
    rs.save_state(second)
    rs.append_log(first, "status written")
    rs.save_state(first)
    fresh = rs.load_state(home, None)
    log = fresh.sections["Log"].splitlines()
    assert log[-2].endswith("go: off") and log[-1].endswith("status written")
    assert rs.standing_go(fresh)["on"] is False
    # a second save from the same object keeps everything, and adds nothing twice
    rs.append_log(first, "later line")
    rs.save_state(first)
    again = rs.load_state(home, None).sections["Log"].splitlines()
    assert [line.split(" ", 3)[-1] for line in again[-3:]] == ["go: off", "status written", "later line"]
    assert len(again) == len(log) + 1
    # a save with no new line of its own writes the disk's Log
    rs.save_state(first)
    assert rs.load_state(home, None).sections["Log"].splitlines() == again


@needs_git
def test_a_state_file_replaced_under_a_session_keeps_that_sessions_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    mine = rs.load_state(home, None)
    other = rs.load_state(home, None)
    other.sections["Log"] = "- 2026-11-28 09:00 a different history"  # a checkout replaced the file
    rs.save_state(other)
    rs.append_log(mine, "mine")
    rs.save_state(mine)
    log = rs.load_state(home, None).sections["Log"]
    assert log.splitlines()[-1].endswith("mine") and "a different history" not in log


@pytest.mark.parametrize("char", ["\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"])
@needs_git
def test_a_unicode_line_separator_is_refused_everywhere_a_log_line_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, char: str,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    text = f"one{char}go: off"
    with pytest.raises(rs.RoadmapError):
        rs.check_log_text(text)
    with pytest.raises(rs.RoadmapError):
        rs.check_free_value(text, "x")
    with pytest.raises(rs.RoadmapError, match="line break"):
        rs.append_log(rs.load_state(home, None), text)
    _go(home, "on")
    source = tmp_path / "a.txt"
    source.write_text(text, encoding="utf-8")
    assert "newline" in _go_error(home, "took", "--from", str(source))
    triage = {**TRIAGE, "gates": [{"id": "v2", "title": "V", "lane": "manual", "owner": "user", "blocks": [],
                                   "done_when": "seen", "look_at": text}]}
    with pytest.raises(rs.RoadmapError, match="newline"):
        rs.init_state("demo", tmp_path, triage)
    assert "go took:" not in _log_text(home)


@needs_git
def test_go_show_names_the_section_the_answers_were_taken_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    assert _go(home, "show")["section_of_took"] is None
    _go(home, "on")
    source = tmp_path / "a.txt"
    source.write_text("planning answer", encoding="utf-8")
    _go(home, "took", "--from", str(source))
    _set_status(home, "running")
    shown = _go(home, "show")
    assert shown["took"] == ["planning answer"] and shown["section_of_took"] == "planning"
    _go(home, "on")
    shown = _go(home, "show")
    assert shown["took"] == [] and shown["section_of_took"] == "run"


@needs_git
def test_go_took_refuses_a_text_that_starts_like_a_take_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    _go(home, "on")
    source = tmp_path / "a.txt"
    source.write_text(f"cut {sid} feature/beta: yes", encoding="utf-8")
    assert "go take-cut" in _go_error(home, "took", "--from", str(source))
    assert "go took:" not in _log_text(home)


@needs_git
def test_a_take_counts_once_per_conflict_across_go_on_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    sid = _slice_id(home)
    _cut_question_row(home, sid)
    _go(home, "on")
    assert _go(home, "take-cut", sid)["taken"] is True
    rs.cut_resolving(rs.load_state(home, None), sid, "feature/beta")
    _go(home, "off")  # /roadmap:ask
    _go(home, "on")  # /roadmap:go
    _cut_question_row(home, sid, recommended="try once more")
    out = _go(home, "take-cut", sid)
    assert out["taken"] is False and "owner" in out["reason"]


def _other_repo_state(tmp_path: Path) -> rs.State:
    triage = {"slices": [*TRIAGE["slices"], {"id": "reader", "title": "Reader", "lane": "other:svc", "depends_on": [],
                                             "plan_after": "", "size": "M", "lead": "agent"}],
              "gates": [{"id": "peek", "title": "Peek at it", "lane": "manual", "owner": "user", "blocks": ["ui"],
                         "done_when": "it looks right", "kind": "slice", "ready_when": "merged:reader"}]}
    state = rs.init_state("demo", tmp_path / "owner", triage)
    state.repos.append({c: "" for c in rs.REPO_COLUMNS} | {"name": "svc", "path": "/x/svc", "trunk": "release",
                                                           "home": "/w/svc-release"})
    rs.append_log(state, "look-at peek: docs/out/page.html")
    return state


def test_a_link_from_an_other_repo_slice_resolves_against_that_repos_home(tmp_path: Path) -> None:
    state = _other_repo_state(tmp_path)
    gate = rs.gate_row(state, "peek")
    assert gate["ready-when"] == "merged:reader"
    assert rs.look_at_home(state, gate, "/owner") == "/w/svc-release"
    items = rs.waiting_on_user(state, {"reader": "merged", "api": "planned", "ui": "planned"})
    assert items[0]["look_at"] == "/w/svc-release/docs/out/page.html"
    text = rs.render_you(state, tmp_path, {"reader"})
    assert "   - Look at: /w/svc-release/docs/out/page.html\n" in text
    # a gate made ready by a slice of the owning repository keeps the owner's home
    gate["ready-when"] = "merged:api"
    assert rs.look_at_home(state, gate, "/owner") == "/owner"


@needs_git
def test_a_planner_kickoff_never_meets_the_worktree_layout_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, home, state = _layout_state(tmp_path, monkeypatch, ids=("a1",), root=tmp_path)  # `<root>/home` is a checkout
    state.slices[0]["plan"] = ""
    text = rs.render_kickoff("planner", state, home, "a1", {}, "dev", "", today=date(2026, 11, 28))
    assert "a1" in text
    state.slices[0]["plan"] = "docs/plans/a1.md"
    with pytest.raises(rs.RoadmapError, match="is a git checkout"):
        rs.kickoff_vars(state, home, "a1", None, "dev", "lead")


@needs_git
def test_a_lead_report_records_only_links_this_slice_may_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _look_home(tmp_path, monkeypatch)
    state = rs.load_state(home, None)
    state.gates.append(rs._blank_gate(**{"id": "later", "title": "Later", "owner": "user", "kind": "slice",
                                         "blocks": "ui", "ready-when": "merged:ui", "done-when": "seen"}))
    rs.save_state(state)
    report = tmp_path / "lead.md"
    report.write_text(
        REPORT + "- look-at: review /etc/passwd\n- look-at: sign-off ../outside.md\n- look-at: later docs/x.md\n",
        encoding="utf-8",
    )
    assert run_cli(home, "report", str(report)).returncode == 0
    state = rs.load_state(home, None)
    assert rs.look_at_links(state) == {}
    assert re.search(r"link gap api: no link for review, sign-off; not recorded: review \(value refused\), "
                     r"sign-off \(value refused\), later \(not a gate this slice makes ready\)$",
                     state.sections["Log"], re.M), state.sections["Log"]


@needs_git
def test_saving_a_state_leaves_no_lock_file_in_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    git(home, "add", "-A")
    git(home, "commit", "-qm", "state")
    rs.save_state(rs.load_state(home, None))
    assert git(home, "status", "--porcelain") == ""
    assert not list(home.rglob("*.lock"))


@needs_git
@pytest.mark.parametrize("failure", ["path", "busy"])
def test_a_lock_that_cannot_be_had_never_stops_a_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    home = _go_world(tmp_path, monkeypatch, "planning")
    first = rs.load_state(home, None)
    second = rs.load_state(home, None)
    rs.append_log(second, "go: off")
    rs.save_state(second)
    if failure == "path":
        def refuse(path: Path) -> Path:
            raise PermissionError("not yours")
        monkeypatch.setattr(rs, "_state_lock_path", refuse)
    else:
        def busy(fd: int, what: str = "registry") -> None:
            raise rs.RoadmapError("state file lock busy for 5s")
        monkeypatch.setattr(rs, "_lock_file", busy)
    rs.append_log(first, "status written")
    rs.save_state(first)
    log = rs.load_state(home, None).sections["Log"].splitlines()
    assert log[-2].endswith("go: off") and log[-1].endswith("status written")


# --------------------------------------------------------------------------
# the agent record: `agent start|end|busy` and the payload's `agents` (step 4, task 1a)
# --------------------------------------------------------------------------


def _integrator_report(concerns: str, status: str = "blocked") -> str:
    return (
        "Done.\n\n## Integrator report\n- wave: 1\n- branch: integrate-demo\n"
        f"- status: {status}\n- resolved: none\n- concerns: {concerns}\n"
    )


def _cut_agent_report(concerns: str) -> str:
    return (
        "## Cut report\n- slice: api\n- branch: feature/api\n- status: done\n- resolved: none\n"
        f"- question: none\n- recommended: none\n- concerns: {concerns}\n"
    )


def _librarian_report(status: str, collisions: str, skipped: str = "") -> str:
    return (
        "## Librarian report\n- notes: 2\n- pages: 1\n- commits: 1\n"
        f"- collisions: {collisions}\n- status: {status}\n" + (f"- skipped: {skipped}\n" if skipped else "")
    )


def _agent_log(state: rs.State) -> list[str]:
    return [line for line in state.sections["Log"].splitlines() if " agent " in line]


def _agent_entries(state: rs.State, statuses: dict[str, str] | None = None, live: bool = True) -> dict[str, dict[str, Any]]:
    return {e["name"]: e for e in rs.gather_agents(state, statuses or {}, live)}


def test_agents_hold_an_entry_for_every_role() -> None:
    state = _log_state()
    rows = {row["id"]: row for row in state.slices}
    rows["api"].update({"lead-id": "lead-api", "started": "2026-11-28T09:00", "relaunches": "1"})
    rows["ui"]["lead-id"] = "plan-ui"
    stamp = datetime(2026, 11, 28, 10, 0)
    rs.agent_start(state, "integrator", "1", now=stamp)
    rs.agent_start(state, "librarian", "1", now=stamp)
    rs.agent_start(state, "cut", "api", now=stamp)
    rs.agent_start(state, "merge-forward", "ui", now=stamp)
    rs.agent_start(state, "planner", "docs", now=stamp)
    entries = _agent_entries(state, {"api": "building", "ui": "triaged", "docs": "triaged"}, live=True)
    assert set(entries) == {"lead-api", "plan-ui", "integrator-w1", "librarian-w1", "cut-api", "mf-ui", "plan-docs"}
    assert {name: e["role"] for name, e in entries.items()} == {
        "lead-api": "lead", "plan-ui": "planner", "integrator-w1": "integrator", "librarian-w1": "librarian",
        "cut-api": "cut", "mf-ui": "merge-forward", "plan-docs": "planner",
    }
    assert entries["lead-api"] == {
        "name": "lead-api", "role": "lead", "subject": "api", "attempt": 2, "since": "2026-11-28T09:00",
        "age": None, "stage": "", "lost": False, "restarts": 1, "helpers": [],
    }
    assert entries["integrator-w1"]["subject"] == "1" and entries["cut-api"]["subject"] == "api"
    assert entries["integrator-w1"]["since"] == "2026-11-28T10:00" and entries["integrator-w1"]["attempt"] == 1
    assert all(set(e) == {"name", "role", "subject", "attempt", "since", "age", "stage", "lost", "restarts"} | ({"helpers"} if e["role"] == "lead" else set()) for e in entries.values())
    # a planner's row and its open record are one entry, the record's
    rows["docs"]["lead-id"] = "plan-docs"
    assert [e["name"] for e in rs.gather_agents(state, {"docs": "triaged"}, True)].count("plan-docs") == 1
    rs.agent_end(state, "cut-api", "done", now=stamp)
    assert "cut-api" not in _agent_entries(state), "an agent that ended is not running"


# ---------------------------------------------------------------- the usage limit on disk (step 5, task 4)


def test_limit_back_writes_one_line_and_reads_back_inside_the_window_only() -> None:
    state = _log_state()
    assert rs.limit_back_fact(state, time.time()) is None, "a state with no such line: as the released version"
    back = datetime(2026, 11, 28, 10, 0)
    out = rs.limit_back(state, now=back)
    assert out == {"log": "limit: session back", "at": "2026-11-28 10:00"}
    assert state.sections["Log"].splitlines()[-1] == "- 2026-11-28 10:00 limit: session back"
    start = back.timestamp()
    assert rs.limit_back_fact(state, start) == {"at": "2026-11-28 10:00", "minutes": 0}
    assert rs.limit_back_fact(state, start + 59 * 60 + 59) == {"at": "2026-11-28 10:00", "minutes": 59}
    assert rs.limit_back_fact(state, start + rs.PAUSE_LIMIT_MIN * 60) is None, "past the window"
    assert rs.limit_back_fact(state, start + 3 * 3600) is None
    rs.limit_back(state, now=back + timedelta(hours=2))
    assert rs.limit_back_fact(state, start + 2 * 3600 + 5 * 60) == {"at": "2026-11-28 12:00", "minutes": 5}, (
        "the last line counts"
    )
    rs.append_log(state, "limit: session back later", now=back + timedelta(hours=3))  # no such line: ignored
    assert rs.limit_back_fact(state, start + 2 * 3600 + 6 * 60)["at"] == "2026-11-28 12:00"


def test_free_log_refuses_the_limit_line() -> None:
    for text in ("limit: session back", "limit: anything", "  limit: x"):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    for text in ("limits reached on api", "limit reached", "usage limit: noted"):
        assert rs.check_log_text(text) == text


@needs_git
def test_limit_back_through_the_cli_is_on_every_status_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    assert _status_live(home)["limit_back"] is None, "no line: None"
    assert _status_live(home, "--live", "")["limit_back"] is None
    out = run_cli(home, "limit", "back")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["log"] == "limit: session back"
    for payload in (_status_live(home), _status_live(home, "--live", "")):
        assert payload["limit_back"]["minutes"] in (0, 1) and len(payload["limit_back"]["at"]) == 16, payload["limit_back"]
    assert run_cli(home, "log", "limit: session back").returncode == 1, "only `limit back` writes it"


def test_agent_end_limit_takes_no_report_and_sets_wait_until() -> None:
    state = _log_state()
    state.header["status"] = "running"
    stamp = datetime(2026, 11, 28, 10, 0)
    rs.agent_start(state, "cut", "api", now=stamp)
    with pytest.raises(rs.RoadmapError, match="--outcome limit takes no --from"):
        rs.agent_end(state, "cut-api", "limit", _cut_agent_report("none"), now=stamp)
    out = rs.agent_end(state, "cut-api", "limit", now=stamp + timedelta(minutes=7))
    assert out["log"] == "agent cut-api ended: outcome=limit attempt=1" and out["outcome"] == "limit"
    record = rs.agent_records(state)["cut-api"]
    assert record["open"] is False and record["outcome"] == "limit" and record["wait_until"] == "2026-11-28T11:07"
    # the agent waits for its restart: listed, with its wait, never lost and never aged, without a watcher too
    for live in (True, False):
        entry = _agent_entries(state, live=live)["cut-api"]
        assert entry["wait_until"] == "2026-11-28T11:07" and entry["lost"] is False and entry["age"] is None, entry
        assert entry["attempt"] == 1 and entry["stage"] == ""
    # its restart after the wait: the attempt stays, the entry runs again and has no wait
    restarted = rs.agent_start(state, "cut", "api", cause="limit", now=stamp + timedelta(minutes=70))
    assert restarted["attempt"] == 1 and restarted["counted"] is False
    entry = _agent_entries(state)["cut-api"]
    assert "wait_until" not in entry and entry["attempt"] == 1
    # any other end: no wait, not listed
    rs.agent_end(state, "cut-api", "done", now=stamp + timedelta(minutes=80))
    assert rs.agent_records(state)["cut-api"]["wait_until"] is None
    assert "cut-api" not in _agent_entries(state)


def test_a_limit_ended_agent_is_one_entry_and_moves_on_with_its_subject() -> None:
    state = _log_state()
    rows = {row["id"]: row for row in state.slices}
    rows["docs"]["lead-id"] = "plan-docs"
    stamp = datetime(2026, 11, 28, 10, 0)
    rs.agent_start(state, "planner", "docs", now=stamp)
    rs.agent_end(state, "plan-docs", "limit", now=stamp)
    entries = rs.gather_agents(state, {"docs": "triaged"}, True)
    assert [e["name"] for e in entries].count("plan-docs") == 1, "the row and the waiting record are one entry"
    assert next(e for e in entries if e["name"] == "plan-docs")["wait_until"] == "2026-11-28T11:00"
    assert "plan-docs" not in _agent_entries(state, {"docs": "planned"}), "a planned slice needs no planner"
    state.header["wave"] = "1"
    rs.agent_start(state, "integrator", "1", now=stamp)
    rs.agent_end(state, "integrator-w1", "limit", now=stamp)
    assert "integrator-w1" in _agent_entries(state)
    state.header["wave"] = "2"
    assert "integrator-w1" not in _agent_entries(state), "the wave moved on"
    # an end line whose stamp no clock has (a hand edit): no wait is known, and nothing raises
    rs.agent_start(state, "merge-forward", "ui", now=stamp)
    state.sections["Log"] += "\n- 2026-13-45 99:99 agent mf-ui ended: outcome=limit attempt=1"
    assert rs.agent_records(state)["mf-ui"]["wait_until"] is None
    assert _agent_entries(state)["mf-ui"]["wait_until"] is None


@needs_git
def test_agent_end_limit_with_from_is_refused_by_the_cli(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
    before = _state_file(home).read_bytes()
    refused = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "limit", "--from", "x")
    assert refused.returncode == 1 and "--outcome limit takes no --from" in json.loads(refused.stdout)["error"]
    assert _state_file(home).read_bytes() == before, "nothing changed"
    ok = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "limit")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert json.loads(ok.stdout)["log"] == "agent integrator-w1 ended: outcome=limit attempt=1"


def test_the_watcher_never_ages_an_agent_that_waits_out_a_limit() -> None:
    waiting = {"name": "cut-api", "role": "cut", "subject": "api", "attempt": 1, "since": "2026-11-28T10:00",
               "age": None, "stage": "", "lost": False, "restarts": 0, "wait_until": "2026-11-28T11:00"}
    records: dict[str, dict[str, Any]] = {}
    assert rs.watch_agents({"agents": [waiting]}, records, 45, time.time()) == []
    assert rs.watch_agents({"agents": [{**waiting, "age": 500}]}, records, 45, time.time()) == []
    assert records == {}
    running = {k: v for k, v in waiting.items() if k != "wait_until"}
    assert rs.watch_agents({"agents": [{**running, "age": 500}]}, records, 45, time.time()) == ["dead agent cut-api age=500m"]


def test_the_agent_start_line_and_the_name_it_must_carry() -> None:
    state = _log_state()
    out = rs.agent_start(state, "integrator", "1", name="integrator-w1", now=datetime(2026, 11, 28, 10, 0))
    assert out["log"] == "agent integrator-w1 started: role=integrator attempt=1"
    assert state.sections["Log"].splitlines()[-1] == "- 2026-11-28 10:00 agent integrator-w1 started: role=integrator attempt=1"
    for role, subject, name in (
        ("integrator", "1", "integrator-w2"), ("cut", "api", "cut-ui"), ("planner", "nope", "plan-nope"),
        ("integrator", "0", "integrator-w0"), ("integrator", "x", "integrator-wx"), ("lead", "api", "lead-api"),
        ("cut", "A B", "cut-A B"),
    ):
        with pytest.raises(rs.RoadmapError):
            rs.agent_start(state, role, subject, name=name)
    with pytest.raises(rs.RoadmapError):
        rs.agent_start(state, "cut", "api", cause="because")
    assert len(_agent_log(state)) == 1


@pytest.mark.parametrize("shape", ["blocked wave integrated again", "merge-forward twice", "librarian rerun"])
def test_a_rerun_is_not_closed_by_the_earlier_attempts_end(shape: str) -> None:
    role, subject, name = {
        "blocked wave integrated again": ("integrator", "1", "integrator-w1"),
        "merge-forward twice": ("merge-forward", "api", "mf-api"),
        "librarian rerun": ("librarian", "1", "librarian-w1"),
    }[shape]
    state = _log_state()
    rs.agent_start(state, role, subject)
    rs.agent_end(state, name, "blocked")
    assert name not in _agent_entries(state)
    again = rs.agent_start(state, role, subject)
    assert again["attempt"] == 2
    assert _agent_entries(state)[name]["attempt"] == 2
    rs.agent_end(state, name, "done", attempt=1)  # the first run's end, said late: it is attempt 1's
    assert _agent_entries(state)[name]["attempt"] == 2, "attempt 2 is still open"
    state.sections["Log"] += f"\n- 2026-11-28 11:00 agent {name} ended: outcome=done attempt=1"  # raw, as a late writer
    assert name in _agent_entries(state)
    rs.agent_end(state, name, "done")
    assert name not in _agent_entries(state)
    with pytest.raises(rs.RoadmapError):
        rs.agent_end(state, name, "done")  # attempt 2 has ended already


def test_a_tune_rounds_wave_one_is_a_new_attempt_one() -> None:
    state = _log_state()
    rs.agent_start(state, "integrator", "1")
    rs.agent_end(state, "integrator-w1", "done")
    rs.agent_start(state, "librarian", "1")  # never ended: round 0's record
    rs.append_log(state, "tune round 1")
    assert _agent_entries(state) == {}, "the earlier round's open record is not this round's agent"
    again = rs.agent_start(state, "integrator", "1")
    assert again["attempt"] == 1, "the count restarts with the round"
    assert _agent_entries(state)["integrator-w1"]["attempt"] == 1
    state.sections["Log"] += "\n- 2026-11-28 11:00 agent integrator-w1 started: role=integrator attempt=7"
    assert _agent_entries(state)["integrator-w1"]["attempt"] == 2, "the number a line carries is not trusted"


def test_a_limit_restart_is_not_counted_and_a_dead_one_is() -> None:
    state = _log_state()
    assert rs.agent_start(state, "cut", "api")["attempt"] == 1
    limit = rs.agent_start(state, "cut", "api", cause="limit")
    assert limit["attempt"] == 1 and limit["counted"] is False and limit["log"].endswith("attempt=1 cause=limit")
    dead = rs.agent_start(state, "cut", "api", cause="dead")
    assert dead["attempt"] == 2 and dead["log"].endswith("attempt=2 cause=dead")
    assert rs.agent_start(state, "cut", "ui", cause="limit")["attempt"] == 1, "nothing to keep: the first start is 1"
    assert rs.agent_end(state, "cut-api", "no-report")["attempt"] == 2


def test_the_old_integration_blocked_line_still_ends_the_integrator() -> None:
    state = _log_state()
    state.header["wave"] = "2"  # wave 2 runs now; wave 1's integrator is the one the old line ends
    rs.agent_start(state, "integrator", "1")
    rs.agent_start(state, "integrator", "2")
    rs.append_log(state, "wave 1 integration blocked: the merge of api cannot be resolved")
    assert set(_agent_entries(state)) == {"integrator-w2"}
    assert rs.agent_records(state)["integrator-w1"]["outcome"] == "blocked"
    assert rs.agent_records(state)["integrator-w1"]["report"] == "the merge of api cannot be resolved"
    rs.append_log(state, "wave 9 integration blocked: nobody started wave 9")  # no record: nothing to close
    assert set(_agent_entries(state)) == {"integrator-w2"}


@needs_git
def test_an_agent_with_no_end_is_lost_without_a_live_watcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, _wt, state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    rs.agent_start(state, "cut", "api", now=datetime.fromtimestamp(time.time() - 15 * 60))
    rs.agent_start(state, "integrator", "1")
    rs.agent_end(state, "integrator-w1", "done")
    state.header["status"] = "running"
    rs.save_state(state)
    lease = cli_watch_file(tmp_path, home).with_suffix(".lease")
    plain = _status_live(home)
    assert "watcher" not in plain, "the field the lease facts add stays as it was"
    agents = {e["name"]: e for e in plain["agents"]}
    assert set(agents) == {"lead-api", "cut-api"}, "the ended integrator is gone"
    assert agents["cut-api"]["lost"] is True and agents["lead-api"]["lost"] is True
    # a live watcher (this test's own process) owns the session: nothing is lost
    rs.write_watch_lease(lease, time.time(), pid=os.getpid())
    owned = {e["name"]: e for e in _status_live(home)["agents"]}
    assert owned["cut-api"]["lost"] is False and owned["lead-api"]["lost"] is False
    # a lease whose process is gone is no watcher
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    rs.write_watch_lease(lease, time.time() - 11 * 60, pid=child.pid)
    assert {e["name"]: e["lost"] for e in _status_live(home)["agents"]}["cut-api"] is True


def _tree_files(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file() and ".git" not in path.relative_to(root).parts
    )


@needs_git
def test_agent_busy_from_another_repositorys_worktree_reaches_the_owning_homes_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    temp = tmp_path / "temp"
    temp.mkdir()
    private_temp_here(temp, monkeypatch)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    home = make_repo(tmp_path / "a")
    make_state(home)
    other = make_repo(tmp_path / "b", name="other")
    wt = tmp_path / "worktrees" / "other-feature"
    git(other, "worktree", "add", "-q", str(wt), "-b", "feature/x")
    rs.registry_update("home", "demo", "running", home.as_posix())
    before = (_tree_files(wt), _tree_files(home), _tree_files(other))
    started = time.time()
    out = run_cli(wt, "agent", "busy", "cut-api", "--for", "45", "--slug", "demo")
    assert out.returncode == 0, out.stdout + out.stderr
    result = json.loads(out.stdout)
    hold = Path(result["hold"])
    assert hold.parent == temp and hold.name == rs.watch_state_path(home, "demo").stem + ".hold-cut-api.json"
    assert rs.agent_hold_path(home, "demo", "cut-api") == hold, "keyed by the owning home, not the caller's repository"
    until = rs.read_agent_hold(hold)
    assert until is not None and started + 45 * 60 - 5 <= until <= time.time() + 45 * 60 + 5
    assert result["minutes"] == 45 and abs(result["until"] - until) < 1
    assert (_tree_files(wt), _tree_files(home), _tree_files(other)) == before, "nothing written in any worktree"
    assert git(wt, "status", "--porcelain") == "" and git(other, "status", "--porcelain") == ""
    assert run_cli(wt, "agent", "busy", "cut-api", "--for", "5", "--slug", "nope").returncode == 1, "an unknown roadmap"


@needs_git
@pytest.mark.parametrize("value", ["121", "0", "-5", "abc", "1.5", "", " 5", "٣", "999999999999"])
def test_agent_busy_refuses_a_value_that_is_no_whole_number_of_minutes_up_to_120(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    temp = tmp_path / "temp"
    temp.mkdir()
    private_temp(temp, monkeypatch)
    (tmp_path / "a").mkdir()
    home = make_repo(tmp_path / "a")
    make_state(home)
    rs.registry_update("home", "demo", "running", home.as_posix())
    out = run_cli(home, "agent", "busy", "cut-api", "--for", value, "--slug", "demo")
    assert out.returncode == 1 and "error" in json.loads(out.stdout), out.stdout + out.stderr
    assert list(temp.iterdir()) == [], "no hold was written"
    assert run_cli(home, "agent", "busy", "cut-api", "--for", "120", "--slug", "demo").returncode == 0
    assert run_cli(home, "agent", "busy", "cut-api", "--for", "1", "--slug", "demo").returncode == 0


@pytest.mark.parametrize("text", [
    "a `tick` stayed in the report",
    "$(touch pwned) and ${HOME} and $x",
    "concerns: a|b; \"quoted\" and 'single'",
])
def test_a_report_text_with_shell_characters_is_stored_unchanged_and_read_as_one_line(text: str) -> None:
    state = _log_state()
    rs.agent_start(state, "integrator", "1")
    out = rs.agent_end(state, "integrator-w1", "blocked", _integrator_report(text))
    assert out["log"] == f"agent integrator-w1 ended: outcome=blocked attempt=1 report: {text}"
    again = rs.parse_state(rs.render_state(state), "demo.md")
    assert rs.agent_records(again)["integrator-w1"]["report"] == text
    assert rs.agent_records(again)["integrator-w1"]["open"] is False


@pytest.mark.parametrize("text,stored", [
    ("status=released", "status =released"), ("see docs status=released", "see docs status =released"),
    ("removed worktree C:/w/home-api", "removed-worktree C:/w/home-api"), ("x removed worktree /tmp/a", "x removed-worktree /tmp/a"),
])
def test_a_report_text_a_reader_could_mistake_is_stored_neutralised(text: str, stored: str) -> None:
    state = _log_state()
    rs.agent_start(state, "integrator", "1")
    out = rs.agent_end(state, "integrator-w1", "blocked", _integrator_report(text))
    assert out["log"] == f"agent integrator-w1 ended: outcome=blocked attempt=1 report: {stored}"
    lines = state.sections["Log"].splitlines()
    assert not any(rs.REMOVED_LOG_RE.match(line) for line in lines) and "status=" not in lines[-1]
    assert rs.agent_records(state)["integrator-w1"]["report"] == stored


def test_a_report_text_over_the_limit_is_cut_with_an_ellipsis_and_still_closes_the_record() -> None:
    state = _log_state()
    rs.agent_start(state, "integrator", "1")
    out = rs.agent_end(state, "integrator-w1", "blocked", _integrator_report("word " * 200))
    report = out["log"].split(" report: ", 1)[1]
    assert len(report) == rs.AGENT_REPORT_MAX and report.endswith("...")
    assert rs.agent_records(state)["integrator-w1"]["open"] is False
    exact = "y" * rs.AGENT_REPORT_MAX
    rs.agent_start(state, "integrator", "1")
    assert rs.agent_end(state, "integrator-w1", "blocked", _integrator_report(exact))["log"].endswith(f"report: {exact}")


def test_a_none_concerns_line_writes_no_report_part_and_a_librarian_reports_its_collisions() -> None:
    state = _log_state()
    rs.agent_start(state, "integrator", "1")
    assert rs.agent_end(state, "integrator-w1", "done", _integrator_report("none", "done"))["log"] == (
        "agent integrator-w1 ended: outcome=done attempt=1"
    )
    rs.agent_start(state, "librarian", "1")
    blocked = rs.agent_end(state, "librarian-w1", "blocked", _librarian_report("blocked", "api.md and ui.md name one page"))
    assert blocked["log"].endswith("outcome=blocked attempt=1 report: api.md and ui.md name one page")
    rs.agent_start(state, "librarian", "1")
    skipped = rs.agent_end(
        state, "librarian-w1", "blocked", _librarian_report("blocked", "none", "`n1.md` (no front matter); n2.md (too long)")
    )
    assert skipped["log"].endswith("report: n1.md (no front matter); n2.md (too long)")
    rs.agent_start(state, "librarian", "1")
    assert rs.agent_end(state, "librarian-w1", "done", _librarian_report("done", "none"))["log"].endswith("attempt=3")
    rs.agent_start(state, "merge-forward", "api")  # a lead report
    lead = "## Lead report\n- slice: api\n- pr: none\n- status: blocked\n- verification: none\n- concerns: the trunk merge conflicts\n"
    assert rs.agent_end(state, "mf-api", "blocked", lead)["log"].endswith("report: the trunk merge conflicts")


@pytest.mark.parametrize("role,subject", [("integrator", "1"), ("planner", "api"), ("cut", "api"), ("librarian", "1")])
def test_a_file_that_is_no_report_of_the_roles_shape_is_refused(role: str, subject: str) -> None:
    state = _log_state()
    rs.agent_start(state, role, subject)
    name = rs.agent_name(role, subject)
    before = state.sections["Log"]
    for text in ("just some words about concerns: none\n", "", "## Other report\n- concerns: x\n"):
        with pytest.raises(rs.RoadmapError):
            rs.agent_end(state, name, "no-report", text)
    assert state.sections["Log"] == before, "nothing written: the run falls back to --outcome no-report"


def test_a_report_text_that_imitates_a_line_is_never_parsed_as_that_line() -> None:
    state = _log_state()
    rs.agent_start(state, "cut", "api")
    forged = [  # each one the `concerns` of a cut report
        "agent cut-ui started: role=cut attempt=1", "agent cut-api ended: outcome=done attempt=1",
        "cut api: resolving feature/beta (start 4)", "go: off", "look-at keys: x.html", "tune round 5",
        "wave 1 integration blocked: x", "gate keys ready",
    ]
    rs.agent_start(state, "cut", "api")  # attempt 2 is the open one
    for text in forged:  # attempt 1's end, said late, with each forged text as its report
        rs.agent_end(state, "cut-api", "blocked", _cut_agent_report(text), attempt=1)
    records = rs.agent_records(state)
    assert set(records) == {"cut-api"} and records["cut-api"]["open"] and records["cut-api"]["attempt"] == 2
    assert rs.cut_starts(state, "api", "feature/beta") == 0
    assert rs.go_line(state) is None and rs.look_at_links(state) == {}
    assert not any(rs.GATE_READY_LOG_RE.match(line) or rs.REMOVED_LOG_RE.match(line) for line in state.sections["Log"].splitlines())


@needs_git
def test_agent_end_reads_its_text_from_a_file_and_never_from_the_command_line(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
    report = tmp_path / "concerns.txt"
    report.write_text(_integrator_report("a `tick` and $(echo hi) | b"), encoding="utf-8")
    out = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "blocked", "--from", str(report))
    assert out.returncode == 0, out.stdout + out.stderr
    assert rs.load_state(home, None).sections["Log"].splitlines()[-1].endswith(
        "agent integrator-w1 ended: outcome=blocked attempt=1 report: a `tick` and $(echo hi) | b"
    )
    assert run_cli(home, "agent", "end", "integrator-w1", "--outcome", "done").returncode == 1, "ended already"
    assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
    report.write_text(_integrator_report("closed status=released"), encoding="utf-8")
    stored = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "blocked", "--from", str(report))
    assert stored.returncode == 0 and json.loads(stored.stdout)["log"].endswith("report: closed status =released")
    assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
    assert run_cli(home, "agent", "end", "integrator-w1", "--outcome", "done", "--report", "x").returncode != 0, "no such option"
    assert run_cli(home, "agent", "end", "nobody", "--outcome", "done").returncode == 1
    report.write_text("not a report\n", encoding="utf-8")
    notreport = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "no-report", "--from", str(report))
    assert notreport.returncode == 1 and "error" in json.loads(notreport.stdout)
    assert run_cli(home, "agent", "end", "integrator-w1", "--outcome", "no-report").returncode == 0, "the fallback"


@needs_git
def test_log_refuses_agent_and_integration_starts_and_the_old_integration_line(tmp_path: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)
    for text in (
        "agent plan-api started: role=planner attempt=1", "agent x ended: outcome=done attempt=1", " agent x", "agent ",
        "integration PR #3 merged integrate-demo (wave 1)", "integration wave 1: started",
        "integration wave 1: api came in through the cut of ui; and more", "integration wave 1: api came in through the cut of ",
        "integration ", "tune round 3", " tune round 1", "wave 1 integration blocked: x", "wave 12 integration blocked: y",
    ):
        out = run_cli(home, "log", text)
        assert out.returncode == 1 and "log:" in out.stdout + out.stderr, (text, out.stdout, out.stderr)
    log = rs.load_state(home, None).sections["Log"]
    assert "agent " not in log and "integration " not in log
    for text in ("agents were fine", "agentless", "integrations later", "integrated api", "wave 1 integration was fine", "tuned round 3"):
        assert run_cli(home, "log", text).returncode == 0, text
    assert run_cli(home, "log", "integration wave 2: api came in through the cut of ui").returncode == 1, "its writer is `integrate step` now"


# --------------------------------------------------------------------------
# the agents' signs of life (step 4, task 1b)
# --------------------------------------------------------------------------


def _agent_world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, rs.State, float]:
    """A real home with state `demo`, and the wall clock `now`; every test starts its agent at
    `now - 10 min` and reads ages at `now + 60 min`, so a sign that counts is at most 70 minutes old
    and one that does not shows as 70 or more."""
    private_temp_here(tmp_path, monkeypatch)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = make_state(home)
    return home, state, float(int(time.time()) // 60 * 60)


def _age(state: rs.State, name: str, clock: float) -> int | None:
    return rs.agent_age(state, rs.agent_records(state)[name], clock)


def _started(state: rs.State, role: str, subject: str, at: float) -> str:
    rs.agent_start(state, role, subject, now=datetime.fromtimestamp(at))
    return rs.agent_name(role, subject)


@needs_git
def test_a_bookkeeping_commit_in_home_is_no_sign_of_life_for_a_planner_or_a_librarian(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    planner = _started(state, "planner", "api", now - 600)
    librarian = _started(state, "librarian", "1", now - 600)
    (home / "docs" / "roadmap").mkdir(parents=True, exist_ok=True)
    (home / "notes.md").write_text("bookkeeping\n", encoding="utf-8")
    git(home, "add", "notes.md")
    git(home, "commit", "-q", "-m", "Update roadmap demo")  # a commit dated now, in home
    clock = now + 3600
    assert _age(state, planner, clock) >= 70 and _age(state, librarian, clock) >= 70
    assert rs.agent_age(state, {**rs.agent_records(state)[planner], "since": ""}, clock) is None, "no start, no stamp"


@needs_git
def test_a_merged_slices_checklist_in_the_integration_worktree_is_no_sign_for_the_integrator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    state.header["merge-policy"] = "integrate"
    wt = tmp_path / "worktrees" / "integrate-demo"
    git(home, "worktree", "add", "-q", str(wt), "-b", rs.integration_branch_name("demo", 1))
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.parent.mkdir(parents=True)
    checklist.write_text("- [x] task 1\n", encoding="utf-8")
    git(wt, "add", "-A")
    subprocess.run(["git", "commit", "-q", "-m", "merge api"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    set_mtime(checklist, now)  # written just now by a checkout: clean, committed, a merged slice's
    name = _started(state, "integrator", "1", now - 600)
    clock = now + 3600
    assert rs.agent_folder(state, "integrator", "1") == wt
    assert _age(state, name, clock) >= 70, "a clean checklist and an old commit are nobody's work"
    (wt / "resolved.txt").write_text("x\n", encoding="utf-8")
    set_mtime(wt / "resolved.txt", now - 300)
    assert 64 <= _age(state, name, clock) <= 66, "a change made while the attempt runs"


@needs_git
def test_a_change_from_before_the_attempts_start_is_not_counted_and_a_restart_forgets_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api"])
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "old"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    (wt / "early.txt").write_text("x\n", encoding="utf-8")
    set_mtime(wt / "early.txt", now - 3600)  # an hour before the attempt
    name = _started(state, "merge-forward", "api", now - 600)
    assert _age(state, name, now + 3600) >= 70
    (wt / "late.txt").write_text("x\n", encoding="utf-8")
    set_mtime(wt / "late.txt", now - 120)
    assert 61 <= _age(state, name, now + 3600) <= 63
    again = _started(state, "merge-forward", "api", now + 1800)  # attempt 2: the earlier attempt's work is not its own
    assert rs.agent_records(state)[again]["attempt"] == 2
    assert _age(state, again, now + 3600) >= 30


@needs_git
def test_a_planners_spec_plan_and_codex_files_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    name = _started(state, "planner", "api", now - 600)
    day = date.fromtimestamp(now - 600).isoformat()
    spec, plan = rs.planner_files(home, "api", day)
    assert spec.name == f"{day}-api-design.md" and plan.name == f"{day}-api.md"
    for path in (spec, plan):
        path.parent.mkdir(parents=True, exist_ok=True)
    clock = now + 3600
    assert _age(state, name, clock) >= 70
    spec.write_text("spec\n", encoding="utf-8")
    set_mtime(spec, now - 300)
    assert 64 <= _age(state, name, clock) <= 66, "the spec"
    plan.write_text("plan\n", encoding="utf-8")
    set_mtime(plan, now - 180)
    assert 62 <= _age(state, name, clock) <= 64, "the plan"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    out = scratch / "codex-api.md"
    rs.codex_record_write(home, "demo", "api", out, now=now - 3000)
    set_mtime(rs.codex_record_path(home, "demo", "api"), now - 3000)  # the record is older than the attempt
    assert 62 <= _age(state, name, clock) <= 64
    Path(f"{out}.prompt.md").write_text("prompt\n", encoding="utf-8")
    set_mtime(Path(f"{out}.prompt.md"), now - 60)
    assert 60 <= _age(state, name, clock) <= 62, "the Codex prompt file"
    out.write_text("review\n", encoding="utf-8")
    set_mtime(out, now - 30)
    assert 60 <= _age(state, name, clock) <= 61, "the Codex output file"


@needs_git
def test_codex_run_notes_its_out_file_where_the_watcher_finds_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    monkeypatch.setenv("ROADMAP_CODEX_CMD", "nonexistent-codex-command")
    out = tmp_path / "scratch" / "codex-api.md"
    run_cli(home, "codex", "run", "api", "--out", str(out))
    record = rs.codex_record_files(home, "demo", "api")
    assert [path.as_posix() for path in record[1:]] == [out.as_posix(), f"{out.as_posix()}.prompt.md"]
    assert record[0].parent == tmp_path and record[0].name.startswith("roadmap-watch-")


@needs_git
def test_a_librarian_counts_a_wiki_page_but_not_the_compile_lock_or_a_raw_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    name = _started(state, "librarian", "1", now - 600)
    clock = now + 3600
    wiki = home / "docs" / "wiki"
    (wiki / "raw").mkdir(parents=True)
    (wiki / "entities").mkdir()
    (wiki / "raw" / "note.md").write_text("n\n", encoding="utf-8")
    set_mtime(wiki / "raw" / "note.md", now - 60)
    lock = home / ".git" / "roadwiki-compile.lock"
    lock.write_text("token 1\n", encoding="utf-8")
    set_mtime(lock, now - 60)
    assert _age(state, name, clock) >= 70, "neither a raw note nor the lock is the librarian's page"
    page = wiki / "entities" / "api.md"
    page.write_text("page\n", encoding="utf-8")
    set_mtime(page, now - 120)
    assert 61 <= _age(state, name, clock) <= 63
    old = wiki / "concepts"
    old.mkdir()
    (old / "older.md").write_text("old\n", encoding="utf-8")
    set_mtime(old / "older.md", now - 7200)
    assert 61 <= _age(state, name, clock) <= 63, "a page from before the attempt adds nothing"


@needs_git
def test_a_cut_agents_unmerged_file_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    wt = tmp_path / "worktrees" / "home-api"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/api")
    git(home, "branch", "feature/dep", "main")
    env = {**os.environ, **OLD_GIT_DATES}
    (wt / "README.md").write_text("mine\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "mine"], cwd=wt, check=True, env=env)
    dep = tmp_path / "worktrees" / "home-dep"
    git(home, "worktree", "add", "-q", str(dep), "feature/dep")
    (dep / "README.md").write_text("theirs\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "theirs"], cwd=dep, check=True, env=env)
    rs.apply_set(state, "slice", "api", [f"worktree={wt.as_posix()}", "branch=feature/api"])
    name = _started(state, "cut", "api", now - 600)
    clock = now + 3600
    assert _age(state, name, clock) >= 70
    merge = subprocess.run(["git", "merge", "feature/dep"], cwd=wt, capture_output=True, encoding="utf-8")
    assert merge.returncode != 0 and "CONFLICT" in merge.stdout
    set_mtime(wt / "README.md", now - 120)  # the markers the cut agent is resolving
    assert 61 <= _age(state, name, clock) <= 63


@needs_git
def test_an_agent_busy_hold_keeps_the_age_at_zero_and_its_end_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, now = _agent_world(tmp_path, monkeypatch)
    rs.registry_update("home", "demo", "running", home.as_posix())
    name = _started(state, "cut", "api", now - 3000)
    assert _age(state, name, now + 600) == 60
    result = rs.agent_busy(home, name, "30", "demo", now=now)
    assert result["until"] == now + 1800
    assert _age(state, name, now + 600) == 0, "held: no age, whatever is quiet"
    assert _age(state, name, now + 1799) == 0
    assert _age(state, name, now + 1800 + 300) == 5, "the hold's end is a sign of life, like busy-until"
    assert _age(state, name, now + 1800 + 3000) == 50
    again = _started(state, "cut", "api", now + 2400)  # a new attempt: the old hold is not its own
    assert _age(state, again, now + 2400 + 600) == 10


@needs_git
def test_a_planners_paths_across_midnight_are_the_ones_it_was_given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, state, _now = _agent_world(tmp_path, monkeypatch)
    start = datetime(2026, 11, 27, 23, 58)
    rs.agent_start(state, "planner", "api", now=start)
    rs.save_state(state)
    assert rs.planner_day(state, "api") == date(2026, 11, 27)
    clock = datetime(2026, 11, 28, 0, 20).timestamp()
    spec, plan = rs.planner_files(home, "api", "2026-11-27")
    wrong = rs.planner_files(home, "api", "2026-11-28")
    for path in (spec, *wrong):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    set_mtime(spec, datetime(2026, 11, 28, 0, 5).timestamp())
    set_mtime(wrong[0], datetime(2026, 11, 28, 0, 15).timestamp())
    set_mtime(wrong[1], datetime(2026, 11, 28, 0, 15).timestamp())
    assert _age(state, "plan-api", clock) == 15, "day D+1's files are not the planner's; day D's spec is"
    out = run_cli(home, "kickoff", "planner", "api")
    assert out.returncode == 0, out.stdout + out.stderr
    text = json.loads(out.stdout)["text"]
    assert "docs/specs/2026-11-27-api-design.md" in text and "docs/plans/2026-11-27-api.md" in text
    rs.agent_end(state, "plan-api", "done")
    rs.save_state(state)
    ended = json.loads(run_cli(home, "kickoff", "planner", "api").stdout)["text"]
    assert f"docs/plans/{date.today().isoformat()}-api.md" in ended, "no open record: today, as before"


def test_a_new_attempt_has_its_own_watch_key() -> None:
    assert rs.agent_watch_key("cut-api", 1) == "agent:cut-api:1"
    assert rs.agent_watch_key("cut-api", 2) != rs.agent_watch_key("cut-api", 1)


# --------------------------------------------------------------------------
# run liveness: the lease debounce and the bounded grace (step 4, task 1c)
# --------------------------------------------------------------------------


def _gone_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _iso_minute(at: float) -> str:
    return datetime.fromtimestamp(at).strftime(rs.MINUTE_FORMAT)


@needs_git
def test_lead_lost_waits_out_its_first_ten_minutes_and_a_lease_that_flickers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_temp_here(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    lease = rs.watch_lease_path(home, "demo")
    now = float(int(time.time()) // 60 * 60)  # minute-aligned, and injected into every read below

    def flags() -> list[str]:
        return _api(rs.gather_status(home, "demo", [], False, now=now))["flags"]

    _set(home, "api", f"started={_iso_minute(now)}")
    assert flags() == ["orphaned"], "started this minute, no lease yet: not lost at 0 minutes"
    _set(home, "api", f"started={_iso_minute(now - 9 * 60)}")
    assert flags() == ["orphaned"], "nine minutes in"
    _set(home, "api", f"started={_iso_minute(now - 11 * 60)}")
    assert flags() == ["orphaned", "lead-lost"], "eleven minutes with no lease at all: a loss"
    # a lease written since the start ends the grace: the normal rules decide, with the debounce
    pid = _gone_pid()
    rs.write_watch_lease(lease, now - 5 * 60, pid=pid)
    assert flags() == ["orphaned"], "the lease went quiet five minutes ago: still live"
    rs.write_watch_lease(lease, now - 9 * 60 - 30, pid=pid)
    assert flags() == ["orphaned"], "nine and a half minutes: not yet gone"
    _set(home, "api", f"started={_iso_minute(now - 30 * 60)}")
    rs.write_watch_lease(lease, now - 11 * 60, pid=pid)
    assert flags() == ["orphaned", "lead-lost"], "a lease written since the start, gone for eleven minutes"
    # a lease from before this lead's start does not end its grace
    _set(home, "api", f"started={_iso_minute(now - 3 * 60)}")
    rs.write_watch_lease(lease, now - 20 * 60, pid=pid)
    assert flags() == ["orphaned"], "an old lease, a lead started three minutes ago"


@needs_git
def test_a_lease_gone_five_minutes_is_live_and_gone_eleven_minutes_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_temp(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    lease = cli_watch_file(tmp_path, home).with_suffix(".lease")
    pid = _gone_pid()
    for minutes, live in ((5, True), (9, True), (11, False), (60, False)):
        rs.write_watch_lease(lease, time.time() - minutes * 60, pid=pid)
        assert _status_live(home, "--live", "")["watcher"]["live"] is live, minutes
    lease.unlink()
    assert _status_live(home, "--live", "")["watcher"] == {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}


@needs_git
def test_an_agents_lost_follows_the_same_grace_and_only_while_the_roadmap_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_temp(tmp_path, monkeypatch)
    home, _wt, state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    now = time.time()
    lease = cli_watch_file(tmp_path, home).with_suffix(".lease")
    rs.agent_start(state, "cut", "api", now=datetime.fromtimestamp(now - 3 * 60))
    rs.agent_start(state, "librarian", "1", now=datetime.fromtimestamp(now - 11 * 60))
    row = next(r for r in state.slices if r["id"] == "api")
    row["started"] = _iso_minute(now - 3 * 60)
    state.header["status"] = "running"
    rs.save_state(state)

    def lost() -> dict[str, bool]:
        return {e["name"]: e["lost"] for e in _status_live(home)["agents"]}

    assert lost() == {"lead-api": False, "cut-api": False, "librarian-w1": True}, "grace for the new, a loss for the old"
    rs.write_watch_lease(lease, now, pid=os.getpid())
    assert lost() == {"lead-api": False, "cut-api": False, "librarian-w1": False}, "a live watcher owns them all"
    lease.unlink()
    state.header["status"] = "planning"
    rs.save_state(state)
    assert lost()["librarian-w1"] is False, "before the run no watcher is expected"
    state.header["status"] = "running"
    row["started"] = _iso_minute(now - 30 * 60)
    row["lead-id"] = "plan-api"
    row["lead"] = "agent"
    row["worktree"] = ""
    row["branch"] = ""
    rs.save_state(state)
    entries = {e["name"]: e for e in _status_live(home)["agents"]}
    assert entries["plan-api"]["role"] == "planner" and entries["plan-api"]["since"] is None
    assert entries["plan-api"]["lost"] is False, "a planner known only from its row has no start: never lost"


@needs_git
def test_the_boards_payload_carries_the_lease_facts_and_lost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import roadmap_board as bd

    private_temp_here(tmp_path, monkeypatch)
    home, _wt, state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")
    now = time.time()
    state.header["status"] = "running"
    next(r for r in state.slices if r["id"] == "api")["started"] = _iso_minute(now - 30 * 60)
    rs.save_state(state)
    payload = bd.collect_status(rs.load_state(home, None), home, False)
    assert payload["watcher"] == {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}
    assert {e["name"]: e["lost"] for e in payload["agents"]} == {"lead-api": True}
    assert "orphaned" not in _api(payload)["flags"], "the board still passes no lead ids"
    rs.write_watch_lease(rs.watch_lease_path(home, "demo"), now, pid=os.getpid())
    payload = bd.collect_status(rs.load_state(home, None), home, False)
    assert payload["watcher"]["live"] is True and payload["agents"][0]["lost"] is False
    assert "watcher" not in _status_live(home), "plain status keeps its payload"


# --------------------------------------------------------------------------
# the watcher walks the agents (step 4, task 2)
# --------------------------------------------------------------------------


def _integrator_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, rs.State, float]:
    """`watched_slice` (lead `api`, stale after 45m) plus an integration worktree, and the integrator of
    wave 1 started at `t0`. Returns home, the integration worktree, the state and `t0`."""
    private_temp_here(tmp_path, monkeypatch)
    home, _wt, state, t0 = watched_slice(tmp_path, monkeypatch, "45m")
    state.header["merge-policy"] = "integrate"
    wt = tmp_path / "worktrees" / "integrate-demo"
    git(home, "worktree", "add", "-q", str(wt), "-b", rs.integration_branch_name("demo", 1))
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "old"], cwd=wt, check=True, env={**os.environ, **OLD_GIT_DATES})
    rs.agent_start(state, "integrator", "1", now=datetime.fromtimestamp(t0))
    rs.save_state(state)
    return home, wt, state, t0


def _agent_lines(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(m, line) for m, line in lines if " agent " in line]


def _sparse(first: int, last: int, *around: int) -> list[int]:
    """The injected minutes worth polling between `first` and `last`: every tenth, and the minutes just
    before, at and after each of `around` (a stage boundary or a repeat). Each poll runs git, which is the
    slow part of a watch test, so a two-hour span costs a few dozen polls instead of a hundred and seventy."""
    minutes = set(range(first - first % 10, last + 1, 10)) | {first, last}
    for centre in around:
        minutes |= {centre - 1, centre, centre + 1}
    return sorted(m for m in minutes if first <= m <= last)


# a lead-style ladder at stale-after 45m, from a start at minute 0: stale 46, 76 (repeat), dead 91, 121, 151
LADDER = (46, 76, 91, 121, 151)


@needs_git
def test_watch_an_idle_integrator_goes_stale_then_dead_once_per_30_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, t0 = _integrator_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    lines = _agent_lines(poll_lines(home, records, t0, _sparse(0, 170, *LADDER)))
    assert lines == [
        (46, "stale agent integrator-w1 age=46m"), (76, "stale agent integrator-w1 age=76m"),
        (91, "dead agent integrator-w1 age=91m"), (121, "dead agent integrator-w1 age=121m"),
        (151, "dead agent integrator-w1 age=151m"),
    ], lines
    assert "agent:integrator-w1:1" in records and "integrator-w1" not in records


@needs_git
def test_watch_a_working_integrator_is_silent_and_an_edit_after_stale_prints_one_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, wt, _state, t0 = _integrator_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    quiet: list[tuple[int, str]] = []
    for minute in _sparse(0, 120, 45, 46, 90, 91):
        if minute % 20 == 0 and minute:
            edit_file(wt, t0 + minute * 60, f"resolved-{minute}.txt")  # the integrator's work, in its own worktree
        quiet += _agent_lines([(minute, line) for line in rs.watch_once(home, None, records, now=t0 + minute * 60)])
    assert quiet == [], quiet
    # it goes quiet at minute 120 and is nudged, then an edit ends the stage with one heartbeat
    later = _agent_lines(poll_lines(home, records, t0, _sparse(121, 174, 166)))
    assert later and later[0] == (166, "stale agent integrator-w1 age=46m"), later
    edit_file(wt, t0 + 175 * 60, "again.txt")
    assert _agent_lines(poll_lines(home, records, t0, [175])) == [(175, "heartbeat agent integrator-w1 age=0m")]


@needs_git
def test_watch_a_held_integrator_is_silent_until_its_hold_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, t0 = _integrator_world(tmp_path, monkeypatch)
    rs.registry_update("home", "demo", "running", home.as_posix())
    rs.agent_busy(home, "integrator-w1", "60", "demo", now=t0)  # until t0 + 60 minutes
    records: dict[str, dict[str, Any]] = {}
    lines = _agent_lines(poll_lines(home, records, t0, _sparse(0, 170, 59, 60, 106, 136, 151)))
    assert lines == [
        (106, "stale agent integrator-w1 age=46m"), (136, "stale agent integrator-w1 age=76m"),
        (151, "dead agent integrator-w1 age=91m"),
    ], lines  # the hold's end at minute 60 is the last sign of life


@needs_git
def test_a_new_attempts_watch_record_is_clean_and_the_old_one_is_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _integrator_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    first = _agent_lines(poll_lines(home, records, t0, _sparse(0, 91, 46, 91)))
    assert first[-1] == (91, "dead agent integrator-w1 age=91m")
    assert records["agent:integrator-w1:1"]["stage"] == "dead"
    state = rs.load_state(home, None)
    rs.agent_start(state, "integrator", "1", cause="dead", now=datetime.fromtimestamp(t0 + 95 * 60))
    rs.save_state(state)
    again = _agent_lines(poll_lines(home, records, t0, _sparse(92, 139, 95)))
    assert again == [], "attempt 2 starts at age 0: nothing is said for it, and nothing for the old attempt"
    assert "agent:integrator-w1:1" not in records and records["agent:integrator-w1:2"]["stage"] == ""
    assert _agent_lines(poll_lines(home, records, t0, [141])) == [(141, "stale agent integrator-w1 age=46m")]


def test_a_watch_file_without_agent_keys_loads_and_one_with_them_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "roadmap-watch-abc-demo.json"
    path.write_text(json.dumps({"version": 2, "slices": {"api": {"stage": "stale", "printed": 5.0, "seen": "x"}}}), encoding="utf-8")
    assert set(rs.load_watch_state(path)) == {"api"}
    records = rs.load_watch_state(path)
    records["agent:cut-api:2"] = {"stage": "dead", "printed": 9.0, "seen": ""}
    rs.save_watch_state(path, records)
    assert rs.load_watch_state(path)["agent:cut-api:2"] == {"stage": "dead", "printed": 9.0, "seen": ""}


@needs_git
def test_the_restart_count_comes_from_the_log_across_a_fresh_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")

    def restarts(name: str) -> int:
        entries = {e["name"]: e for e in _status_live(home)["agents"]}
        return entries[name]["restarts"]

    def start(*extra: str) -> None:
        out = run_cli(home, "agent", "start", "librarian-w1", "--role", "librarian", "--subject", "1", *extra)
        assert out.returncode == 0, out.stdout + out.stderr

    start()
    assert restarts("librarian-w1") == 0
    start("--cause", "limit")
    assert restarts("librarian-w1") == 0, "a usage-limit restart is not counted"
    start("--cause", "dead")
    assert restarts("librarian-w1") == 1
    start("--cause", "no-report")
    assert restarts("librarian-w1") == 2, "no usable report counts with dead"
    assert {e["name"]: e["attempt"] for e in _status_live(home)["agents"]}["librarian-w1"] == 3


# --------------------------------------------------------------------------
# the integration's steps (step 4, task 3)
# --------------------------------------------------------------------------


def _steps(state: rs.State) -> list[tuple[str, Any]]:
    found = rs.integration_steps(state)
    return [(step["kind"], step["id"]) for step in found["steps"]] if found else []


def test_every_integration_step_kind_is_written_and_read_back() -> None:
    state = _log_state()
    stamp = datetime(2026, 11, 28, 10, 0)
    written = [
        rs.integrate_step(state, "1", "started", now=stamp)["log"],
        rs.integrate_step(state, "1", "merging", "api", now=stamp)["log"],
        rs.integrate_step(state, "1", "merged", "api", now=stamp)["log"],
        rs.integrate_step(state, "1", "checks-passed", "api", now=stamp)["log"],
        rs.integrate_step(state, "1", "merging", "ui", now=stamp)["log"],
        rs.integrate_step(state, "1", "conflict", "ui", now=stamp)["log"],
        rs.integrate_step(state, "1", "merged", "ui", via="api", now=stamp)["log"],
        rs.integrate_step(state, "1", "checks-failed", "ui", now=stamp)["log"],
        rs.integrate_step(state, "1", "opened", pr=12, now=stamp)["log"],
    ]
    assert written == [
        "integration wave 1: started", "integration wave 1: merging api", "integration wave 1: merged api",
        "integration wave 1: checks api passed", "integration wave 1: merging ui",
        "integration wave 1: conflict on ui: integrator started", "integration wave 1: merged ui through the cut of api",
        "integration wave 1: checks ui failed", "integration wave 1: PR #12 opened",
    ]
    assert state.sections["Log"].splitlines()[-1] == "- 2026-11-28 10:00 integration wave 1: PR #12 opened"
    found = rs.integration_steps(rs.parse_state(rs.render_state(state), "demo.md"))
    assert [step["kind"] for step in found["steps"]] == [
        "started", "merging", "merged", "checks-passed", "merging", "conflict", "merged", "checks-failed", "opened",
    ]
    assert found["steps"][6] == {"kind": "merged", "id": "ui", "via": "api", "pr": None, "stamp": "2026-11-28T10:00"}
    assert found["steps"][8]["pr"] == 12 and found["current"]["kind"] == "opened"
    assert found["wave"] == 1 and found["started"] is True and found["landed"] is None and found["blocked"] is False


def test_a_step_outside_the_vocabulary_is_refused_and_writes_nothing() -> None:
    state = _log_state()
    before = state.sections["Log"]
    bad: list[tuple[Any, ...]] = [
        ("1", "finished", "api"), ("1", "merged"), ("1", "started", "api"), ("1", "opened"), ("0", "started"),
        ("x", "started"), ("2", "started"), ("1", "merged", "nope"), ("1", "merging", "A B"), ("1", "checks-passed"),
    ]
    for args in bad:
        with pytest.raises(rs.RoadmapError):
            rs.integrate_step(state, *args)
    for kwargs in ({"via": "api"}, {"pr": 3}):  # --via only on merged, --pr only on opened
        with pytest.raises(rs.RoadmapError):
            rs.integrate_step(state, "1", "merging", "api", **kwargs)
    with pytest.raises(rs.RoadmapError):
        rs.integrate_step(state, "1", "merged", "api", via="nope")
    with pytest.raises(rs.RoadmapError):
        rs.integrate_step(state, "1", "opened", pr=0)
    with pytest.raises(rs.RoadmapError):
        rs.integrate_step(state, "1", "opened")
    assert state.sections["Log"] == before


def test_a_merged_step_without_checks_passed_after_it_needs_its_checks_again() -> None:
    state = _log_state()
    rs.integrate_step(state, "1", "started")
    for sid in ("api", "ui"):  # a clean merge needs no run of its own: the tip run covers it
        rs.integrate_step(state, "1", "merging", sid)
        rs.integrate_step(state, "1", "merged", sid)
    assert rs.integration_steps(state)["needs_checks"] == []
    rs.integrate_step(state, "1", "conflict", "ui")  # a merge that needed a resolution does
    assert rs.integration_steps(state)["needs_checks"] == ["ui"]
    rs.integrate_step(state, "1", "checks-failed", "ui")
    assert rs.integration_steps(state)["needs_checks"] == ["ui"], "a failed check is no pass"
    rs.integrate_step(state, "1", "checks-passed", "ui")
    assert rs.integration_steps(state)["needs_checks"] == []
    rs.integrate_step(state, "1", "checks-passed", "api")  # a plain run after a clean merge lists nothing either
    assert rs.integration_steps(state)["needs_checks"] == []
    rs.integrate_step(state, "1", "merged", "api", via="ui")  # merged again through a cut: its checks must pass again
    assert rs.integration_steps(state)["needs_checks"] == ["api"]


def test_a_tune_rounds_wave_one_does_not_mix_with_the_rounds_before() -> None:
    state = _log_state()
    rs.integrate_step(state, "1", "started")
    rs.integrate_step(state, "1", "merged", "api")
    rs.append_log(state, "integration PR #4 merged feature/integrate-demo (wave 1)")
    assert _steps(state) == [("started", None), ("merged", "api"), ("landed", None)]
    assert rs.integration_steps(state)["landed"] == 4
    rs.append_log(state, "tune round 1")
    assert rs.integration_steps(state) is None, "the earlier round's wave 1 is not this round's"
    rs.integrate_step(state, "1", "started")
    found = rs.integration_steps(state)
    assert [step["kind"] for step in found["steps"]] == ["started"] and found["needs_checks"] == []
    state.header["wave"] = "2"
    assert rs.integration_steps(state) is None, "the header wave's lines only"


def test_the_old_came_in_through_the_cut_line_and_an_integrators_blocked_end_are_still_read() -> None:
    state = _log_state()
    rs.append_log(state, "integration wave 1: api came in through the cut of ui")
    found = rs.integration_steps(state)
    assert found["steps"][0]["kind"] == "merged" and found["steps"][0]["via"] == "ui" and found["needs_checks"] == ["api"]
    rs.agent_start(state, "integrator", "1")
    rs.agent_end(state, "integrator-w1", "blocked")
    assert rs.integration_steps(state)["blocked"] is True
    rs.agent_start(state, "integrator", "1")
    assert rs.integration_steps(state)["blocked"] is False, "a new attempt is running again"


@needs_git
def test_integrate_step_through_the_cli_and_the_payload_and_log_refuses_the_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    assert "integration" not in json.loads(run_cli(home, "status", "--no-gh").stdout), "absent while none ran"
    for argv in (
        ("1", "started"), ("1", "merging", "api"), ("1", "merged", "api"), ("1", "checks-passed", "api"),
        ("1", "merged", "ui", "--via", "api"), ("1", "opened", "--pr", "7"),
    ):
        out = run_cli(home, "integrate", "step", *argv)
        assert out.returncode == 0, (argv, out.stdout, out.stderr)
    assert run_cli(home, "integrate", "step", "1", "bogus").returncode == 1
    assert run_cli(home, "integrate", "step", "1").returncode == 1
    payload = json.loads(run_cli(home, "status", "--no-gh").stdout)["integration"]
    assert payload["wave"] == 1 and payload["current"]["kind"] == "opened" and payload["current"]["pr"] == 7
    assert payload["needs_checks"] == ["ui"] and [s["kind"] for s in payload["steps"]][:3] == ["started", "merging", "merged"]
    assert set(payload["steps"][0]) == {"kind", "id", "via", "pr", "stamp"}
    shown = json.loads(run_cli(home, "integrate", "steps").stdout)  # the command adds the git-dependent `probe_at`
    assert {key: shown[key] for key in payload} == payload and shown["probe_at"] is None
    for text in ("integration wave 1: started", "integration wave 1: api came in through the cut of ui",
                 "integration PR #3 merged x (wave 1)", "integration wave 1: merged api"):
        assert run_cli(home, "log", text).returncode == 1, text
    state = rs.load_state(home, None)
    state.header["merge-policy"] = "integrate"
    rs.save_state(state)
    assert run_cli(home, "integrate", "record", "--pr", "7").returncode == 0
    landed = json.loads(run_cli(home, "integrate", "steps").stdout)
    assert landed["landed"] == 7 and landed["current"]["kind"] == "landed"
    empty = rs.load_state(home, None)
    empty.sections["Log"] = ""
    rs.save_state(empty)
    assert json.loads(run_cli(home, "integrate", "steps").stdout)["steps"] == []


# --------------------------------------------------------------------------
# the lead's helpers, from its checklist (step 4, task 5)
# --------------------------------------------------------------------------


def _checklist(tmp_path: Path, *lines: str) -> Path:
    folder = tmp_path / "wt" / "tasks" / "roadmap"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "api.md").write_text("\n".join(["model: test", "- [ ] task 1", *lines]) + "\n", encoding="utf-8")
    return tmp_path / "wt"


def test_checklist_helpers_started_and_ended(tmp_path: Path) -> None:
    wt = _checklist(
        tmp_path,
        "- helper impl-1 started 2026-11-28T10:00", "- helper reviewer started 2026-11-28T10:30",
        "- helper impl-1 ended 2026-11-28T10:45", "- helper impl-2 started 2026-11-28T10:50",
    )
    assert rs.checklist_helpers(wt, "api", "2026-11-28T09:00") == [
        {"name": "reviewer", "since": "2026-11-28T10:30"}, {"name": "impl-2", "since": "2026-11-28T10:50"},
    ]
    assert rs.checklist_helpers(wt, "api") == rs.checklist_helpers(wt, "api", ""), "no start: no floor"
    assert rs.checklist_helpers(tmp_path / "nowhere", "api") == []
    assert rs.checklist_progress(wt, "api") == {"done": 0, "total": 1}, "a helper line is no task"


def test_checklist_helpers_ignore_a_line_before_the_leads_start_and_a_malformed_one(tmp_path: Path) -> None:
    wt = _checklist(
        tmp_path,
        "- helper old-one started 2026-11-28T08:00",  # the lead before this one's
        "- helper impl-1 started 2026-11-28T10:00",
        "- helper impl-1 started 2026-11-28T09:59 and more", "- helper started 2026-11-28T10:00",
        "- helper Bad_Name started 2026-11-28T10:00", "- helper impl-3 begun 2026-11-28T10:00",
        "- helper impl-4 started 2026-11-28 10:00", "- helper impl-5 started 2026-13-45T10:00",
        "helper impl-6 started 2026-11-28T10:00", "- helper impl-7 started 2026-11-28T10:00 ",
        "- helper impl-8 started 2026-11-28T10:00 extra",
    )
    got = rs.checklist_helpers(wt, "api", "2026-11-28T09:30")
    assert [h["name"] for h in got] == ["impl-1", "impl-7"], got
    assert rs.checklist_helpers(wt, "api", "2026-11-28T07:00")[0] == {"name": "old-one", "since": "2026-11-28T08:00"}


def test_checklist_helpers_an_end_without_a_start_changes_nothing_and_a_second_start_is_one_helper(tmp_path: Path) -> None:
    wt = _checklist(
        tmp_path,
        "- helper ghost ended 2026-11-28T10:00",
        "- helper impl-1 started 2026-11-28T10:01", "- helper impl-1 started 2026-11-28T10:20",
        "- helper impl-2 started 2026-11-28T10:05", "- helper impl-2 ended 2026-11-28T10:06",
        "- helper impl-2 ended 2026-11-28T10:07", "- helper impl-2 started 2026-11-28T10:30",
    )
    assert rs.checklist_helpers(wt, "api", "2026-11-28T10:00") == [
        {"name": "impl-1", "since": "2026-11-28T10:20"}, {"name": "impl-2", "since": "2026-11-28T10:30"},
    ]


@needs_git
def test_a_leads_agents_entry_and_its_slice_carry_the_open_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private_temp(tmp_path, monkeypatch)
    home, wt, _state, t0 = watched_slice(tmp_path, monkeypatch, "45m")
    started = datetime.fromtimestamp(t0 - 3600).strftime(rs.MINUTE_FORMAT)
    inside = datetime.fromtimestamp(t0 - 1800).strftime(rs.MINUTE_FORMAT)
    before = datetime.fromtimestamp(t0 - 7200).strftime(rs.MINUTE_FORMAT)
    _set(home, "api", f"started={started}")
    checklist = wt / "tasks" / "roadmap" / "api.md"
    checklist.write_text(
        f"model: test\n- [ ] task 1\n- helper impl-1 started {inside}\n- helper stale-one started {before}\n"
        f"- helper reviewer started {inside}\n- helper reviewer ended {inside}\n", encoding="utf-8",
    )
    set_mtime(checklist, t0)
    payload = _status_live(home)
    lead = next(e for e in payload["agents"] if e["name"] == "lead-api")
    assert lead["helpers"] == [{"name": "impl-1", "since": inside}]
    assert _api(payload)["helpers"] == [{"name": "impl-1", "since": inside}]
    assert all("helpers" not in e for e in payload["agents"] if e["role"] != "lead")
    _set(home, "api", "blocked=stop")  # not building: no helpers listed
    assert _api(_status_live(home))["helpers"] == []


@pytest.mark.parametrize("role,subject,name", [
    ("merge-forward", "api", "mf-api"), ("integrator", "1", "integrator-w1"), ("planner", "api", "plan-api"),
    ("librarian", "1", "librarian-w1"), ("cut", "api", "cut-api"),
])
def test_a_rerun_does_not_inherit_the_earlier_runs_restarts(role: str, subject: str, name: str) -> None:
    state = _log_state()
    rs.agent_start(state, role, subject)
    rs.agent_start(state, role, subject, cause="dead")
    assert rs.agent_records(state)[name]["restarts"] == 1
    rs.agent_start(state, role, subject, cause="limit")
    assert rs.agent_records(state)[name]["restarts"] == 1, "a usage-limit restart keeps the chain"
    rs.agent_end(state, name, "done")
    rs.agent_start(state, role, subject)  # a second run of the same agent: a new chain
    assert rs.agent_records(state)[name]["restarts"] == 0
    rs.agent_start(state, role, subject, cause="no-report")
    assert rs.agent_records(state)[name]["restarts"] == 1 and rs.agent_records(state)[name]["attempt"] == 4


def test_an_open_record_whose_subject_moved_on_is_no_running_agent() -> None:
    state = _log_state()
    rs.agent_start(state, "planner", "api")
    rs.agent_start(state, "planner", "ui")
    rs.agent_start(state, "integrator", "1")
    rs.agent_start(state, "librarian", "1")
    rs.agent_start(state, "cut", "api")
    statuses = {"api": "planned", "ui": "triaged"}  # api's plan was adopted with no reply: no `agent end`
    assert set(_agent_entries(state, statuses)) == {"plan-ui", "integrator-w1", "librarian-w1", "cut-api"}
    assert "plan-api" in rs.agent_records(state) and rs.agent_records(state)["plan-api"]["open"], "the record is still there"
    state.header["wave"] = "2"  # the wave boundary: after the compile
    assert set(_agent_entries(state, statuses)) == {"plan-ui", "cut-api"}, "wave 1's integrator and librarian are over"
    rs.agent_start(state, "librarian", "2")
    assert "librarian-w2" in _agent_entries(state, statuses)


# --------------------------------------------------------------------------
# answers on disk: `cut <id> --answer-from`, `go spoken` (step 5, task 5)
# --------------------------------------------------------------------------


def _answer_state(*lines: str) -> rs.State:
    """A state in memory with slice gamma blocked on a cut question and `lines` appended to its Log."""
    state = _log_state()
    state.slices.append(rs._blank_slice(id="gamma", title="Gamma"))
    rs.slice_row(state, "gamma")["blocked"] = rs.cut_question_text("feature/beta", "Which side wins?", "keep beta")
    for text in lines:
        rs.append_log(state, text)
    return state


def test_cut_answer_of_reads_the_last_answer_until_a_new_question_or_a_done() -> None:
    assert rs.cut_answer_of(_answer_state(), "gamma") is None, "no answer line: as the released version"
    held = _answer_state("cut gamma: question on feature/beta: Which side wins?", "cut gamma answer: keep beta")
    assert rs.cut_answer_of(held, "gamma") == "keep beta"
    assert rs.cut_answer_of(held, "alpha") is None
    # a start, a clear, a stop and another slice's lines leave it standing: a fresh session still needs it
    for text in ("cut gamma: resolving feature/beta (start 1, owner answered)", "cut gamma: cleared (resolved: kept beta)",
                 "cut gamma: cleared", "cut gamma: stopped: a conflict marker is left in: a.txt",
                 "cut alpha: question on feature/x: Q", "cut alpha answer: other",
                 "go took: cut gamma feature/beta: keep beta", "cut gamma: resolving feature/delta (after limit)"):
        rs.append_log(held, text)
        assert rs.cut_answer_of(held, "gamma") == "keep beta", text
    assert rs.cut_answer_of(held, "alpha") == "other"
    # the last answer wins
    rs.append_log(held, "cut gamma answer: take the side of alpha")
    assert rs.cut_answer_of(held, "gamma") == "take the side of alpha"
    # each line of `--question-from`, `--no-report` and `--done` ends it
    for ending in (
        "cut gamma: question on feature/delta: Another?", "cut gamma: no report on feature/beta",
        "cut gamma: done, base-sha 0123456789ab to ba9876543210",
        "cut gamma: done, base-sha 0123456789ab to ba9876543210, cleared the cut text",
        "cut gamma: base-sha 0123456789ab kept, commit 0123 between base-sha and the head is no merge of a dependency",
        "cut gamma: base-sha none kept, the row has no base-sha, cleared the cut text",
        "cut gamma: cleared, cleared the cut text",
    ):
        state = _answer_state("cut gamma answer: keep beta", ending)
        assert rs.cut_answer_of(state, "gamma") is None, ending
        rs.append_log(state, "cut gamma answer: again")
        assert rs.cut_answer_of(state, "gamma") == "again", ending


def test_cut_answer_stores_one_checked_line_for_a_question_row() -> None:
    state = _answer_state()
    out = rs.cut_answer(state, "gamma", "  take the recommended side, then run the checks\n")
    assert out == {"id": "gamma", "answer": "take the recommended side, then run the checks",
                   "log": "cut gamma answer: take the recommended side, then run the checks"}
    assert rs._log_lines(state)[-1].endswith("cut gamma answer: take the recommended side, then run the checks")
    assert rs.cut_answer_of(state, "gamma") == "take the recommended side, then run the checks"
    assert rs.slice_row(state, "gamma")["blocked"].startswith("cut conflict: "), "the question stays until it is applied"
    # never cut short: 300 characters are stored whole, 301 are refused and nothing is written
    whole = "w" * 299 + "."
    assert rs.cut_answer(_answer_state(), "gamma", whole)["answer"] == whole
    assert rs.cut_answer(_answer_state(), "gamma", "word " * 60)["answer"] == ("word " * 60).strip(), "299 characters"
    for text in ("w" * 301, "word " * 100):
        over = _answer_state()
        before = list(rs._log_lines(over))
        with pytest.raises(rs.RoadmapError, match=r"over the limit of 300 characters.*; nothing changed$"):
            rs.cut_answer(over, "gamma", text)
        assert rs._log_lines(over) == before
    # refused, nothing written: a line separator of any kind, `status=`, a removal record, an empty text
    for text in ("first\nsecond", "one two", "a\rb", "status=released", "removed worktree /x", "", "  \n"):
        refused = _answer_state()
        before = list(rs._log_lines(refused))
        with pytest.raises(rs.RoadmapError):
            rs.cut_answer(refused, "gamma", text)
        assert rs._log_lines(refused) == before, repr(text)
    # only a `cut conflict:` row is answered; a person's block is not the cut's
    for blocked in ("", "cut: resolving feature/beta", "needs a person", "cut stopped: a marker; owner: user"):
        other = _answer_state()
        rs.slice_row(other, "gamma")["blocked"] = blocked
        with pytest.raises(rs.RoadmapError):
            rs.cut_answer(other, "gamma", "yes")
        assert rs.cut_answer_of(other, "gamma") is None, blocked
    with pytest.raises(rs.RoadmapError, match="no slice"):
        rs.cut_answer(_answer_state(), "nope", "yes")


def test_free_log_refuses_the_answer_line_narrowly() -> None:
    for text in ("cut gamma answer: yes", "cut api answer: take the other side"):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    # `go: spoken` is reserved by the `go:` start that is there already
    for text in (f"go: spoken by={_identity()}", "go: spoken by=unknown", "go: spoken end"):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    for text in ("cut gamma: merged by hand", "cut over to the new trunk", "answer: the owner replied", "spoken go noted"):
        assert rs.check_log_text(text) == text


@needs_git
def test_cut_answer_from_survives_a_fresh_process_and_ends_at_the_next_question_or_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, gamma = _cut_world(tmp_path, monkeypatch)
    assert _try_merge(gamma, "feature/delta") == 0
    assert _try_merge(gamma, "feature/beta") != 0
    git(gamma, "add", "-A")
    git(gamma, "merge", "--abort")
    report = tmp_path / "report.md"
    report.write_text(_cut_report(), encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--resolving", "feature/beta").returncode == 0
    assert run_cli(home, "cut", "gamma", "--question-from", str(report)).returncode == 0

    def gamma_cut() -> dict[str, Any] | None:
        out = run_cli(home, "status", "--no-gh")
        assert out.returncode == 0, out.stdout + out.stderr
        return next(s for s in json.loads(out.stdout)["slices"] if s["id"] == "gamma")["cut"]

    def checked() -> dict[str, Any]:
        out = run_cli(home, "cut-check", "gamma")
        assert out.returncode == 0, out.stdout + out.stderr
        return json.loads(out.stdout)

    assert gamma_cut()["answer"] is None and checked()["answer"] is None
    answer = tmp_path / "answer.md"
    answer.write_text(f"{CUT_RECOMMENDED}\n", encoding="utf-8-sig")
    out = run_cli(home, "cut", "gamma", "--answer-from", str(answer))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"id": "gamma", "answer": CUT_RECOMMENDED, "log": f"cut gamma answer: {CUT_RECOMMENDED}"}
    assert not list(tmp_path.rglob("pwned")), "nothing in the text was run"
    # each call below is a fresh process: the answer is read from the state file
    blocked = rs.slice_row(rs.load_state(home, None), "gamma")["blocked"]
    assert gamma_cut() == {**rs.cut_of(blocked), "answer": CUT_RECOMMENDED}
    assert checked()["answer"] == CUT_RECOMMENDED
    # applied: the start keeps it, for a fresh session that writes the problem file again
    assert run_cli(home, "cut", "gamma", "--resolving", "feature/beta").returncode == 0
    assert gamma_cut()["answer"] == CUT_RECOMMENDED and checked()["answer"] == CUT_RECOMMENDED
    # the cut's exclusive group: --answer-from goes alone
    both = run_cli(home, "cut", "gamma", "--answer-from", str(answer), "--clear")
    assert both.returncode != 0 and "not allowed with argument" in both.stderr
    # refused through the CLI, nothing written: a row that holds no question, then a missing file, an empty one
    def refused(path: Path, words: str) -> None:
        written = _state_file(home).read_bytes()
        out = run_cli(home, "cut", "gamma", "--answer-from", str(path))
        assert out.returncode == 1 and words in json.loads(out.stdout)["error"], out.stdout
        assert _state_file(home).read_bytes() == written

    refused(answer, "no cut question")
    # a new question ends it; an answer to that one is read
    assert run_cli(home, "cut", "gamma", "--question-from", str(report)).returncode == 0
    assert gamma_cut()["answer"] is None and checked()["answer"] is None
    empty = tmp_path / "empty.md"
    empty.write_text("\n", encoding="utf-8")
    refused(tmp_path / "missing.md", "")
    refused(empty, "empty")
    over = tmp_path / "over.md"
    over.write_text("w" * 301 + "\n", encoding="utf-8")
    refused(over, "over the limit of 300 characters")
    over.write_text("w" * 300 + "\n", encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--answer-from", str(over)).returncode == 0
    assert gamma_cut()["answer"] == "w" * 300, "stored whole"
    answer.write_text("done\n", encoding="utf-8")
    assert run_cli(home, "cut", "gamma", "--answer-from", str(answer)).returncode == 0
    assert gamma_cut()["answer"] == "done"
    # `--done` ends it once the cut is complete (the owner resolved it by hand)
    assert _try_merge(gamma, "feature/beta") != 0
    git(gamma, "checkout", "--theirs", "shared.txt")
    git(gamma, "add", "-A")
    git(gamma, "commit", "-q", "--no-edit")
    done = run_cli(home, "cut", "gamma", "--done")
    assert done.returncode == 0 and json.loads(done.stdout)["moved"] is True, done.stdout
    assert gamma_cut() is None and checked()["answer"] is None


def _spoken_state(status: str, *lines: str) -> rs.State:
    state = _log_state()
    state.header["status"] = status
    for text in lines:
        rs.append_log(state, text)
    return state


def test_spoken_go_by_reads_the_open_line() -> None:
    me = _identity()
    assert rs.spoken_go_by(_spoken_state("running")) is None
    assert rs.spoken_go_by(_spoken_state("running", f"go: spoken by={me}")) == me
    assert rs.spoken_go_by(_spoken_state("running", "go: spoken by=unknown")) == "unknown"
    assert rs.spoken_go_by(_spoken_state("running", f"go: spoken by={me}", "go: spoken end")) is None
    assert rs.spoken_go_by(_spoken_state("running", f"go: spoken by={me}", "go: off")) is None
    assert rs.spoken_go_by(_spoken_state("running", f"go: spoken by={me}", "go: on section=run")) == me
    assert rs.spoken_go_by(_spoken_state("running", "go: spoken by=1@2", f"go: spoken by={me}")) == me, "the last one"
    assert rs.spoken_go_by(_spoken_state("running", f"go: spoken by={me}", "go: spoken end", "go: spoken by=1@2")) == "1@2"
    assert rs.spoken_go_by(_spoken_state("running", "go: spoken by=someone")) is None, "not a line `go spoken` writes"


def test_spoken_go_is_this_process_only() -> None:
    mine = _snap(*_launcher_chain())
    fresh = _snap(*_launcher_chain(claude_pid=OTHER_CLAUDE_PID, start=CLAUDE_START + 3600))
    opened = _spoken_state("running", f"go: spoken by={_identity()}")
    assert rs.spoken_go_of(rs.spoken_go_by(opened), mine) is True
    assert rs.spoken_go_of(rs.spoken_go_by(opened), fresh) is False, "another session (a new process) reads false"
    assert rs.spoken_go_of(rs.spoken_go_by(opened), NO_PROCESSES) is False
    assert rs.spoken_go_of(rs.spoken_go_by(_spoken_state("running", "go: spoken by=unknown")), mine) is False
    assert rs.spoken_go_of(rs.spoken_go_by(_spoken_state("running", f"go: spoken by={_identity()}", "go: spoken end")), mine) is False
    assert rs.spoken_go_of(rs.spoken_go_by(_spoken_state("running", f"go: spoken by={_identity()}", "go: off")), mine) is False


def test_spoken_go_never_turns_the_sections_go_on() -> None:
    """With only spoken lines, the section's go reads as without them: off, nothing to record, no cut take."""
    for status in ("setup", "running"):
        plain = _spoken_state(status)
        spoken = _spoken_state(status, f"go: spoken by={_identity()}")
        assert rs.standing_go(spoken) == rs.standing_go(plain) == {"on": False, "section": None, "since": None}
        assert rs.go_show(spoken) == rs.go_show(plain)
        with pytest.raises(rs.RoadmapError, match="go is not on"):
            rs.go_record(spoken, "an answer")
    run = _spoken_state("running", f"go: spoken by={_identity()}")
    run.slices.append(rs._blank_slice(id="gamma", title="Gamma"))
    rs.slice_row(run, "gamma")["blocked"] = rs.cut_question_text("feature/beta", "Which side wins?", "keep beta")
    assert rs.go_take_cut(run, "gamma") == {"taken": False, "id": "gamma", "reason": "go is off"}
    # and a section's go reads as before beside an open spoken line
    both = _spoken_state("running", "go: on section=run", f"go: spoken by={_identity()}")
    assert rs.standing_go(both)["on"] is True and rs.go_show(both)["took"] == []


@needs_git
def test_go_spoken_writes_this_process_and_end_closes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")
    taken: list[int] = []

    def snapshot(listing: rs.ProcessSnapshot | None) -> None:
        def take(ports: set[int]) -> rs.ProcessSnapshot | None:
            taken.append(1)
            return listing
        monkeypatch.setattr(rs, "_process_snapshot", take)

    snapshot(_snap(*_launcher_chain()))
    code, out = _main(home, monkeypatch, capsys, "go", "spoken")
    assert code == 0, out
    assert out == {"by": _identity(), "logged": True,
                   "standing_go": {"on": False, "section": None, "since": None, "spoken": True}}
    assert _log_lines(home)[-1].endswith(f"go: spoken by={_identity()}") and len(taken) == 1, "one process list"
    code, again = _main(home, monkeypatch, capsys, "go", "spoken")
    assert code == 0 and again["logged"] is False and again["standing_go"]["spoken"] is True
    assert _log_text(home).count("go: spoken") == 1, "asked twice, written once"
    taken.clear()
    code, status = _main(home, monkeypatch, capsys, "status", "--no-gh")
    assert code == 0 and status["standing_go"] == {"on": False, "section": None, "since": None, "spoken": True}
    assert len(taken) == 1
    # another process (a fresh session), an unreadable list: false
    snapshot(_snap(*_launcher_chain(claude_pid=OTHER_CLAUDE_PID, start=CLAUDE_START + 3600)))
    assert _main(home, monkeypatch, capsys, "status", "--no-gh")[1]["standing_go"]["spoken"] is False
    snapshot(None)
    assert _main(home, monkeypatch, capsys, "status", "--no-gh")[1]["standing_go"]["spoken"] is False
    # the end: one line, then nothing to end
    snapshot(_snap(*_launcher_chain()))
    code, end = _main(home, monkeypatch, capsys, "go", "spoken", "--end")
    assert code == 0 and end == {"logged": True, "standing_go": {"on": False, "section": None, "since": None, "spoken": False}}
    assert _log_lines(home)[-1].endswith("go: spoken end")
    code, end = _main(home, monkeypatch, capsys, "go", "spoken", "--end")
    assert code == 0 and end["logged"] is False and _log_text(home).count("go: spoken end") == 1
    assert _main(home, monkeypatch, capsys, "status", "--no-gh")[1]["standing_go"]["spoken"] is False
    # no identity: written as unknown, which no process reads as its own
    snapshot(None)
    code, unknown = _main(home, monkeypatch, capsys, "go", "spoken")
    assert code == 0 and unknown["by"] == "unknown" and unknown["logged"] is True
    assert unknown["standing_go"]["spoken"] is False and _log_lines(home)[-1].endswith("go: spoken by=unknown")
    snapshot(_snap(*_launcher_chain()))
    assert _main(home, monkeypatch, capsys, "status", "--no-gh")[1]["standing_go"]["spoken"] is False
    # --end goes with spoken only
    code, refused = _main(home, monkeypatch, capsys, "go", "on", "--end")
    assert code == 1 and "--end goes with spoken" in refused["error"]
    assert "go: on" not in _log_text(home)


@needs_git
def test_spoken_go_takes_no_process_list_unless_a_line_is_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _go_world(tmp_path, monkeypatch, "running")

    def refuse(ports: set[int]) -> None:
        raise AssertionError("no process list is needed")

    monkeypatch.setattr(rs, "_process_snapshot", refuse)
    for lines in ((), (f"go: spoken by={_identity()}", "go: spoken end"), ("go: spoken by=unknown",),
                  (f"go: spoken by={_identity()}", "go: off")):
        state = rs.load_state(home, None)
        for text in lines:
            rs.append_log(state, text)
        rs.save_state(state)
        assert rs.gather_status(home, None, None, use_gh=False)["standing_go"]["spoken"] is False, lines
    # the board (`launchers=False`) is not the session: an open line takes no list there and reads false
    state = rs.load_state(home, None)
    rs.append_log(state, f"go: spoken by={_identity()}")
    rs.save_state(state)
    assert rs.gather_status(home, None, None, use_gh=False, launchers=False)["standing_go"]["spoken"] is False


@needs_git
def test_a_released_version_state_reads_no_answer_and_no_spoken_go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A state with none of the new lines, as the released version writes it: the same keys and values as
    today, `answer` None beside a cut, `spoken` false, `go show` unchanged, and no process list taken."""
    home = _go_world(tmp_path, monkeypatch, "planning")
    state = rs.load_state(home, None)
    state.slices.append(rs._blank_slice(id="gamma", title="Gamma"))
    rs.slice_row(state, "gamma")["blocked"] = rs.cut_question_text("feature/beta", "Which side wins?", "keep beta")
    rs.append_log(state, "go: on section=planning", now=datetime(2026, 11, 28, 10, 0))
    rs.append_log(state, "cut gamma: question on feature/beta: Which side wins?")
    rs.save_state(state)
    assert not any("answer:" in line or "spoken" in line for line in _log_lines(home))

    def refuse(ports: set[int]) -> None:
        raise AssertionError("no process list is needed")

    monkeypatch.setattr(rs, "_process_snapshot", refuse)
    payload = rs.gather_status(home, None, None, use_gh=False)
    item = next(s for s in payload["slices"] if s["id"] == "gamma")
    assert item["cut"] == {"state": "question", "branch": "feature/beta", "question": "Which side wins?",
                           "recommended": "keep beta", "answer": None}
    assert payload["standing_go"] == {"on": True, "section": "planning", "since": "2026-11-28 10:00", "spoken": False}
    shown = _go(home, "show")
    assert shown == {"standing_go": {"on": True, "section": "planning", "since": "2026-11-28 10:00"}, "took": [],
                     "section_of_took": "planning"}, "go show: the keys and values of today"


# --------------------------------------------------------------------------
# marks, the `closed` integration step, a lead report's flaky ids (step 5, task 6)
# --------------------------------------------------------------------------


def test_mark_writes_each_name_and_refuses_any_other() -> None:
    state = _log_state()
    stamp = datetime(2026, 11, 29, 10, 0)
    for name, value, line in (
        ("smoke-start", "0123abc", "mark smoke-start: 0123abc"),
        ("memory-w1", None, "mark memory-w1: done"),
        ("memory-w12", "slash ran: ok", "mark memory-w12: slash ran: ok"),
        ("tail-changelog", "CHANGELOG.md", "mark tail-changelog: CHANGELOG.md"),
        ("tail-note", "docs/wiki/raw/2026-11-29-x.md", "mark tail-note: docs/wiki/raw/2026-11-29-x.md"),
    ):
        out = rs.mark(state, name, value, now=stamp)
        assert out["log"] == line and out["name"] == name, out
        assert state.sections["Log"].splitlines()[-1] == f"- 2026-11-29 10:00 {line}"
    before = state.sections["Log"]
    for name in ("memory", "memory-w", "memory-w0", "memory-wx", "memory-w1x", "smoke", "Smoke-start", "tail-changelog2",
                 "tail", "go", "", "tail-note "):
        with pytest.raises(rs.RoadmapError, match="nothing written$"):
            rs.mark(state, name, "x", now=stamp)
    for value in ("a\nb", "a\r\nb", "x status=merged", "", "   ", "removed worktree C:/w/x"):
        with pytest.raises(rs.RoadmapError):
            rs.mark(state, "tail-note", value, now=stamp)
    assert state.sections["Log"] == before, "a refused mark writes nothing"
    long = rs.mark(state, "tail-note", "p" * 400, now=stamp)
    assert len(long["value"]) == rs.AGENT_REPORT_MAX and long["value"].endswith("..."), "cut at 300 characters"


def test_marks_read_the_last_value_per_name_since_the_last_tune_round() -> None:
    state = _log_state()
    assert rs.marks_of(state) == {}, "a state with no mark line: an empty dict"
    rs.mark(state, "smoke-start", "aaa")
    rs.mark(state, "tail-changelog", "CHANGELOG.md")
    rs.mark(state, "smoke-start", "bbb")
    rs.append_log(state, "mark smoke-start bogus")  # not the grammar: ignored
    assert rs.marks_of(rs.parse_state(rs.render_state(state), "demo.md")) == {
        "smoke-start": "bbb", "tail-changelog": "CHANGELOG.md"}
    rs.append_log(state, "tune round 1")
    assert rs.marks_of(state) == {}, "a tune round's tail writes its own changelog entry and note"
    rs.mark(state, "tail-note", "docs/wiki/raw/n.md")
    assert rs.marks_of(state) == {"tail-note": "docs/wiki/raw/n.md"}


def test_free_log_refuses_the_mark_and_flaky_lines_narrowly() -> None:
    for text in ("mark smoke-start: abc", "mark memory-w3: done", "mark tail-changelog: x", "mark tail-note: y",
                 "  mark tail-note: y", "flaky api: tests/a.py::t", "flaky ui-2: none"):
        with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
            rs.check_log_text(text)
    for text in ("marked api done", "mark smoke-start", "mark the spot: here", "flaky tests seen in api",
                 "flaky: none", "smoke passed", "wave 2 started", "memory command failed: x"):
        assert rs.check_log_text(text) == text


@needs_git
def test_mark_through_the_cli_reads_back_in_a_fresh_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    assert _status_live(home)["marks"] == {}
    out = run_cli(home, "mark", "smoke-start", "--value", "0123abc")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"name": "smoke-start", "value": "0123abc", "log": "mark smoke-start: 0123abc"}
    assert run_cli(home, "mark", "memory-w1").returncode == 0
    assert _status_live(home)["marks"] == {"smoke-start": "0123abc", "memory-w1": "done"}
    before = rs.load_state(home, None).sections["Log"]
    for argv in (("smoke",), ("memory-w0",), ("tail-note", "--value", "a status=b")):
        refused = run_cli(home, "mark", *argv)
        assert refused.returncode == 1, argv
    assert run_cli(home, "log", "mark tail-note: x").returncode == 1, "only `mark` writes it"
    assert rs.load_state(home, None).sections["Log"] == before


def test_closed_is_an_integration_step_with_no_id() -> None:
    state = _log_state()
    stamp = datetime(2026, 11, 29, 10, 0)
    rs.integrate_step(state, "1", "started", now=stamp)
    rs.integrate_step(state, "1", "opened", pr=12, now=stamp)
    rs.append_log(state, "integration PR #12 merged abc (wave 1)", now=stamp)
    out = rs.integrate_step(state, "1", "closed", now=stamp)
    assert out["log"] == "integration wave 1: slice PRs closed" and out["kind"] == "closed"
    with pytest.raises(rs.RoadmapError, match="takes no slice id"):
        rs.integrate_step(state, "1", "closed", "api", now=stamp)
    found = rs.integration_steps(rs.parse_state(rs.render_state(state), "demo.md"))
    assert [step["kind"] for step in found["steps"]] == ["started", "opened", "landed", "closed"]
    assert found["steps"][-1] == {"kind": "closed", "id": None, "via": None, "pr": None, "stamp": "2026-11-29T10:00"}
    assert found["landed"] == 12 and found["current"]["kind"] == "closed"
    with pytest.raises(rs.RoadmapError, match="starts like a line a subcommand owns"):
        rs.check_log_text("integration wave 1: slice PRs closed")


def test_lead_report_flaky_line_is_optional_and_pinned_in_the_kickoff() -> None:
    assert "flaky" not in rs.parse_report(REPORT, "lead"), "a report without it parses as today"
    parsed = rs.parse_report(REPORT + "- flaky: tests/a.py::test_x[a;b], tests/b.py\n", "lead")
    assert parsed["flaky"] == "tests/a.py::test_x[a;b], tests/b.py"
    assert "    - flaky: <test ids that failed and then passed on a rerun, comma-separated, or none>" in (
        rs.REFERENCES / "lead-kickoff.md").read_text(encoding="utf-8")


@needs_git
def test_record_report_logs_the_flaky_ids_and_status_reads_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    report = tmp_path / "lead.md"
    report.write_text(REPORT + "- flaky: none\n", encoding="utf-8")
    before = rs.load_state(home, None).sections["Log"]
    assert run_cli(home, "report", str(report)).returncode == 0
    assert rs.load_state(home, None).sections["Log"] == before, "none, and no earlier line: nothing logged"
    report.write_text(REPORT + "- flaky: tests/a.py::test_x[a;b], tests/b.py\n", encoding="utf-8")
    out = run_cli(home, "report", str(report))
    assert out.returncode == 0 and json.loads(out.stdout)["flaky"] == "tests/a.py::test_x[a;b], tests/b.py"
    assert _log_lines(home)[-1].endswith(" flaky api: tests/a.py::test_x[a;b], tests/b.py")
    assert _status_live(home)["flaky"] == {"api": ["tests/a.py::test_x[a;b]", "tests/b.py"]}
    # a value that would forge a Log line is stored neutralised, never refused; an id too long to fit is dropped
    report.write_text(REPORT + "- flaky: t1 status=released, " + "x" * 400 + "\n", encoding="utf-8")
    out = run_cli(home, "report", str(report))
    assert out.returncode == 0, out.stdout + out.stderr
    last = _log_lines(home)[-1]
    assert "status=" not in last and last.endswith(" flaky api: t1 status =released")
    # `none` after a line: the slice's ids are cleared
    report.write_text(REPORT + "- flaky: none\n", encoding="utf-8")
    assert run_cli(home, "report", str(report)).returncode == 0
    assert _log_lines(home)[-1].endswith(" flaky api: none")
    assert _status_live(home)["flaky"] == {}
    assert run_cli(home, "log", "flaky api: x").returncode == 1, "only `report` writes it"


@needs_git
def test_a_released_version_state_reads_no_marks_and_no_flaky(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A state with none of the new lines, as the released version writes it: `marks` and `flaky` are empty,
    no integration is shown, and no process list is taken."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    assert not any(" mark " in line or " flaky " in line for line in _log_lines(home))

    def refuse(ports: set[int]) -> None:
        raise AssertionError("no process list is needed")

    monkeypatch.setattr(rs, "_process_snapshot", refuse)
    payload = rs.gather_status(home, None, None, use_gh=False)
    assert payload["marks"] == {} and payload["flaky"] == {} and "integration" not in payload


@needs_git
def test_the_board_and_the_status_payload_render_marks_flaky_and_a_closed_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import roadmap_board as bd

    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    make_state(home)
    assert run_cli(home, "mark", "smoke-start", "--value", "0123abc").returncode == 0
    for argv in (("1", "started"), ("1", "opened", "--pr", "7")):
        assert run_cli(home, "integrate", "step", *argv).returncode == 0
    state = rs.load_state(home, None)
    rs.append_log(state, "integration PR #7 merged abc (wave 1)")
    rs.save_state(state)
    assert run_cli(home, "integrate", "step", "1", "closed").returncode == 0
    report = tmp_path / "lead.md"
    report.write_text(REPORT + "- flaky: tests/b.py\n", encoding="utf-8")
    assert run_cli(home, "report", str(report)).returncode == 0
    payload = _status_live(home)
    assert payload["marks"] == {"smoke-start": "0123abc"} and payload["flaky"] == {"api": ["tests/b.py"]}
    assert payload["integration"]["current"]["kind"] == "closed" and payload["map_ascii"]
    state = rs.load_state(home, None)
    view = bd.board_payload([state], home, statuses=[payload], now=0)["roadmaps"][0]
    assert [step["kind"] for step in view["integration"]["steps"]] == ["started", "opened", "landed", "closed"]
    assert view["integration"]["landed"] == 7


def test_flaky_ids_that_overflow_the_line_are_kept_whole_or_dropped() -> None:
    state = _log_state()
    state.slices = [rs._blank_slice(id="api", title="Public API")]
    given = [f"tests/test_mod_{n:02d}.py::test_case_number_{n:02d}" for n in range(12)]
    assert len(", ".join(given)) > rs.AGENT_REPORT_MAX
    assert rs._record_flaky_ids(state, "api", ", ".join(given)) is True
    read = rs.flaky_of(state)["api"]
    assert read and all(item in given for item in read), "every id read back is one given, whole"
    assert read == given[:len(read)] and len(read) < len(given), "the ids that fit, in order; the rest dropped"
    assert len(state.sections["Log"].splitlines()[-1].split(" flaky api: ", 1)[1]) <= rs.AGENT_REPORT_MAX


# --------------------------------------------------------------------------
# brief: the short resume command, plain text (step 5, task 8)
# --------------------------------------------------------------------------

BRIEF_NOW = datetime(2026, 11, 29, 10, 0).timestamp()
BRIEF_READ_TAIL_RE = re.compile(r" (§\d+(?:\.\d+)*|step \d+ \([^)]+\))$")


def _brief_world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, triage: dict[str, Any] | None = None, status: str = "running",
) -> Path:
    """A home with a roadmap `demo` at `status`, as the released version writes it (none of this step's lines)."""
    private_temp_here(tmp_path, monkeypatch)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    home = make_repo(tmp_path)
    state = rs.init_state("demo", home, TRIAGE if triage is None else triage)
    rs.apply_set(state, "header", "-", [f"status={status}"])
    state.path = home / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    return home


def _brief_payload(home: Path) -> dict[str, Any]:
    return rs.gather_status(home, None, None, use_gh=False, with_lease=True)


def _brief_slice(payload: dict[str, Any], ident: str, **values: Any) -> dict[str, Any]:
    item = next(s for s in payload["slices"] if s["id"] == ident)
    item.update(values)
    return item


@needs_git
def test_brief_prints_each_line_in_order_and_leaves_the_empty_ones_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _brief_world(tmp_path, monkeypatch)
    payload = _brief_payload(home)
    reads = rs.brief_reads()
    models = f"models: top={payload['models']['top']} builder={payload['models']['builder']} source=machine"
    # the slices and the gate ready for the user: no go, agent, pause, limit or mark line; no lease: `watcher: none`
    assert rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines() == [
        "roadmap demo status=running wave=1 trunk=main",
        models,
        'api triaged "Public API"',
        'ui triaged "Dashboard UI"',
        'docs parked "Docs site"',
        "waiting: keys gate: key in .env",
        "watcher: none",
        f"next: {rs.BRIEF_NEXT['resume']}, read {reads['resume']}",
    ]
    # every line filled
    payload["standing_go"] = {"on": True, "section": "run", "since": "2026-11-29 09:00", "spoken": True}
    _brief_slice(payload, "api", status="building", flags=["stale"], age_min=50, pr_number=None, launcher="this")
    question = rs.cut_question_text("feature/api", "Which side wins?", "keep api")
    _brief_slice(payload, "ui", status="blocked", blocked=question, age_min=None, pr_number=12, launcher=None,
                 cut={**rs.cut_of(question), "answer": None})
    first = payload["slices"][0]
    extra = [
        {**first, "id": "done1", "status": "merged", "flags": [], "title": "Merged one"},
        {**first, "id": "late", "status": "paused", "flags": [], "age_min": 70, "launcher": None,
         "title": "Late one", "blocked": "paused: usage limit, retry after 2026-11-29T10:12"},
        {**first, "id": "cutting", "status": "blocked", "flags": [], "age_min": None, "launcher": None,
         "title": "Cutting", "blocked": "cut: resolving feature/api",
         "cut": {**rs.cut_of("cut: resolving feature/api"), "answer": None}},
        {**first, "id": "told", "status": "blocked", "flags": [], "age_min": None, "launcher": None,
         "title": "Told", "blocked": "CI red after rerun: lint", "cut": None},
        {**first, "id": "asked", "status": "blocked", "flags": [], "age_min": None, "launcher": None,
         "title": "Asked", "blocked": question, "cut": {**rs.cut_of(question), "answer": "keep both sides"}},
    ]
    payload["slices"] = payload["slices"] + extra
    payload["agents"] = [
        {"name": "lead-api", "role": "lead", "subject": "api", "attempt": 1, "since": None, "age": 50, "stage": "",
         "lost": False, "restarts": 0, "helpers": []},
        {"name": "plan-ui", "role": "planner", "subject": "ui", "attempt": 2, "since": None, "age": 5, "stage": "",
         "lost": True, "restarts": 1},
        {"name": "cut-ui", "role": "cut", "subject": "ui", "attempt": 1, "since": None, "age": None, "stage": "",
         "lost": False, "restarts": 0, "wait_until": "2026-11-29T11:00"},
    ]
    payload["paused"] = [{"id": "late", "cause": "limit", "retry_after": "2026-11-29T10:12", "due": False},
                         {"id": "slot1", "cause": "slot", "retry_after": None, "due": True}]
    payload["waiting_on_user"] = [{"id": "keys", "done_when": "key in .env", "holds": "api", "reply": "done keys",
                                   "look_at": ""}]
    payload["watcher"] = {"live": True, "pid": 4242, "age_min": 1, "gh": True, "mine": True}
    payload["limit_back"] = {"at": "2026-11-29 09:53", "minutes": 7}
    payload["marks"] = {"smoke-start": "0123abc", "memory-w1": "done"}
    assert rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines() == [
        "roadmap demo status=running wave=1 trunk=main",
        "go: on (run)",
        models,
        'api building stale age=50m launcher=this "Public API"',
        'ui blocked pr=12 "Dashboard UI"',
        'docs parked "Docs site"',
        'late paused age=70m "Late one"',
        'cutting blocked cut=resolving "Cutting"',
        'told blocked "Told"',
        'asked blocked "Asked"',
        "agents: plan-ui attempt=2 age=5m restarts=1 lost; cut-ui attempt=1 wait_until=2026-11-29T11:00",
        "paused: late limit retry=12m due=false; slot1 slot due=true",
        "waiting: keys gate: key in .env; ui cut question: Which side wins?; told blocked: CI red after rerun: lint;"
        " asked cut answered: apply it",
        "watcher: runs mine gh=true pid=4242",
        "limit: back 7m ago",
        "marks: smoke-start=0123abc; memory-w1=done",
        f"next: {rs.BRIEF_NEXT['loop']}, read {reads['loop']}",
    ]
    # a go given in plain words only; a watcher whose session cannot be told (a lease of the released version)
    payload["standing_go"] = {"on": False, "section": None, "since": None, "spoken": True}
    payload["watcher"] = {"live": True, "pid": 4242, "age_min": 1, "gh": None, "mine": None}
    lines = rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines()
    assert "go: spoken" in lines and "watcher: runs unknown gh=unknown pid=4242" in lines
    assert lines[-1] == f"next: {rs.BRIEF_NEXT['unknown-watcher']}, read {reads['unknown-watcher']}"
    # another session's watcher: `other` only when both identities are known and differ
    payload["watcher"] = {"live": True, "pid": 4242, "age_min": 1, "gh": False, "mine": False}
    lines = rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines()
    assert "watcher: runs other gh=false pid=4242" in lines
    assert lines[-1] == f"next: {rs.BRIEF_NEXT['other-session']}, read {reads['other-session']}"
    payload["standing_go"] = {"on": False, "section": None, "since": None, "spoken": False}
    assert not any(line.startswith("go:") for line in rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines())


@needs_git
def test_brief_of_17_slices_with_long_titles_stays_under_3000_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    long_title = "Überarbeitung der Zahlungsabwicklung für wiederkehrende Abonnements, Rückerstattungen und Mahnläufe"
    triage = {"concurrency": 4, "gates": [], "slices": [
        {"id": f"slice-number-{n:02d}", "title": f"{long_title} {n:02d}", "lane": "repo", "depends_on": [],
         "plan_after": "", "size": "M", "lead": "agent"} for n in range(1, 18)
    ]}
    home = _brief_world(tmp_path, monkeypatch, triage)
    payload = _brief_payload(home)
    long_text = "Ünïcode " * 60  # 480 characters: cut per field
    question = rs.cut_question_text("feature/slice-number-01", long_text.strip()[:300], "keep the trunk side")
    for n, item in enumerate(payload["slices"]):
        if n < 6:
            item.update(status="building", flags=["stale"], age_min=9999, pr_number=12345, launcher="other")
        elif n < 10:
            item.update(status="blocked", blocked=question, age_min=None,
                        cut={**rs.cut_of(question), "answer": long_text if n % 2 else None})
        elif n < 13:
            item.update(status="blocked", blocked=long_text, cut=None, age_min=None)
        elif n < 16:
            item.update(status="paused", blocked="paused: usage limit, retry after 2026-11-29T10:59", age_min=120)
    payload["agents"] = [
        {"name": f"plan-slice-number-{n:02d}", "role": "planner", "subject": f"slice-number-{n:02d}", "attempt": 3,
         "since": None, "age": 999, "stage": "", "lost": True, "restarts": 2, "wait_until": "2026-11-29T11:00"}
        for n in range(1, 4)
    ]
    payload["paused"] = [{"id": item["id"], "cause": "limit", "retry_after": "2026-11-29T10:59", "due": False}
                         for item in payload["slices"] if item["status"] == "paused"]
    payload["waiting_on_user"] = [{"id": f"gate-{n}", "done_when": long_text, "holds": "", "reply": "", "look_at": ""}
                                  for n in range(3)]
    payload["watcher"] = {"live": True, "pid": 123456, "age_min": 1, "gh": False, "mine": False}
    payload["limit_back"] = {"at": "2026-11-29 09:00", "minutes": 59}
    payload["marks"] = {name: long_text for name in ("smoke-start", "memory-w1", "tail-changelog", "tail-note")}
    payload["standing_go"] = {"on": True, "section": "run", "since": "2026-11-29 09:00", "spoken": True}
    # an install path of 120 characters, so the bound does not hang on where this checkout lives
    reads = rs.brief_reads(Path("C:/" + "p" * 117))
    text = rs.brief_text(payload, reads, now=BRIEF_NOW)
    assert len(text) < 3000 and len(text.encode("utf-8")) < 3 * 1024, (len(text), len(text.encode("utf-8")), text)
    # the longest flags `brief --live` gives a building row: with another session's live watcher, and with none
    for flags, watcher in ((["orphaned", "stale"], payload["watcher"]),
                           (["orphaned", "lead-lost", "stale"], {"live": False, "pid": None, "age_min": None, "gh": None, "mine": None})):
        live = {**payload, "watcher": watcher,
                "slices": [{**item, "flags": flags} if item["status"] == "building" else item for item in payload["slices"]]}
        live_text = rs.brief_text(live, reads, now=BRIEF_NOW)
        assert len(live_text) < 3000 and len(live_text.encode("utf-8")) < 3 * 1024, (len(live_text), live_text)
    assert len([line for line in text.splitlines() if line.startswith("slice-number-")]) == 17
    assert long_text.strip() not in text and long_title not in text, "a free text is cut per field"
    assert f'"{long_title[:rs.BRIEF_TITLE_MAX - 3].rstrip()}..."' in text


@needs_git
def test_brief_names_a_next_line_for_every_situation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _brief_world(tmp_path, monkeypatch)
    base = _brief_payload(home)
    reads = rs.brief_reads()
    seen: set[str] = set()

    def situation(**values: Any) -> str:
        payload = {**base, **values}
        found = rs.brief_situation(payload)
        assert found in rs.BRIEF_READS and found in rs.BRIEF_NEXT, (values, found)
        last = rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines()[-1]
        assert last == f"next: {rs.BRIEF_NEXT[found]}, read {reads[found]}", last
        seen.add(found)
        return found

    for status in rs.STATUSES:
        situation(status=status)
    assert situation(status="flying") == "start", "an unknown status points at §1"
    live = {"live": True, "pid": 1, "age_min": 0, "gh": True}
    assert situation(watcher={**live, "mine": True}) == "loop"
    assert situation(watcher={**live, "mine": False}) == "other-session"
    assert situation(watcher={**live, "mine": None}) == "unknown-watcher", "whose it is cannot be told: never another's"
    assert situation(watcher={"live": False, "pid": None, "age_min": None, "gh": None, "mine": None}) == "resume"
    assert situation(next_command="/roadmap:done", watcher={**live, "mine": True}) == "tail"
    assert situation(next_command="/roadmap:done", watcher={**live, "mine": False}) == "other-session"
    assert situation(next_command="/roadmap:done", watcher={**live, "mine": None}) == "unknown-watcher"
    assert situation(wave_done=True, last_wave=2, wave=1) == "wave-boundary"
    assert seen == set(rs.BRIEF_READS) == set(rs.BRIEF_NEXT), "every situation is reached, and none is left over"
    for value in reads.values():
        assert "\\" not in value and BRIEF_READ_TAIL_RE.search(value), value
        assert Path(BRIEF_READ_TAIL_RE.sub("", value)).is_absolute(), value
    for sentence in rs.BRIEF_NEXT.values():
        assert "\n" not in sentence and not sentence.endswith(".") and ". " not in sentence, sentence
    assert rs.BRIEF_NEXT["resume"] == ('no session watches this roadmap: resume each row by its flags from brief --live "",'
                                      " then arm the watchdog")
    assert rs.BRIEF_NEXT["unknown-watcher"] == (
        "a watcher's lease is live and whose it is cannot be told: at a monitor expiry of this session it is this"
        " session's own, go on with the loop; on a start or a resume, follow the resume")


# the run skill's core and every reference file that holds its sections
RUN_FILES = ("skills/run/SKILL.md", *sorted(f"references/{p.name}" for p in (rs.PLUGIN_ROOT / "references").glob("run-*.md")))


def test_brief_reads_name_the_file_that_holds_each_section() -> None:
    """Step 5, task 11: after the split of the run skill, each `next:` line names the file that holds its heading."""
    for situation, (file, heading) in rs.BRIEF_READS.items():
        path = rs.PLUGIN_ROOT / file
        assert path.is_file(), (situation, file)
        lines = path.read_text(encoding="utf-8").splitlines()
        assert any(line == heading or line.startswith(heading + " ") for line in lines), (situation, heading)
        if heading.startswith("#"):  # a section heading of the run: no other run file holds it
            others = [f for f in RUN_FILES if f != file and heading in (rs.PLUGIN_ROOT / f).read_text(encoding="utf-8").splitlines()]
            assert not others, (situation, others)
    assert rs.BRIEF_READS["resume"] == ("references/run-start.md", "### 11.2 Resume")
    assert rs.BRIEF_READS["manifest"] == ("references/run-start.md", "## 2. Preflight, from the repo at this moment")
    assert rs.BRIEF_READS["wave-boundary"] == ("references/run-wave.md", "## 12. Compile (librarian)")
    assert rs.BRIEF_READS["loop"] == ("skills/run/SKILL.md", "## 9. The PM loop")
    reads = rs.brief_reads()
    assert reads["resume"].endswith("/references/run-start.md §11.2")
    assert reads["manifest"].endswith("/references/run-start.md §2")
    assert reads["wave-boundary"].endswith("/references/run-wave.md §12")
    assert reads["loop"].endswith("/skills/run/SKILL.md §9")


def _brief_bytes(home: Path, *extra: str, encoding: str = "cp1252") -> subprocess.CompletedProcess[bytes]:
    """`brief --no-gh` through the CLI under a console of that code page: raw bytes, never decoded here."""
    env = {**os.environ, "PYTHONIOENCODING": encoding}
    return subprocess.run([sys.executable, str(SCRIPT), "brief", "--no-gh", *extra], cwd=home, capture_output=True,
                          env=env)


@needs_git
def test_brief_writes_utf8_bytes_whatever_the_console_code_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    title = "Café ✓ Überblick"  # the check mark has no cp1252 byte
    triage = {**TRIAGE, "slices": [{**TRIAGE["slices"][0], "title": title}, *TRIAGE["slices"][1:]]}
    home = _brief_world(tmp_path, monkeypatch, triage)
    out = _brief_bytes(home)
    assert out.returncode == 0, out.stdout + out.stderr
    text = out.stdout.decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "roadmap demo status=running wave=1 trunk=main"
    assert f'api triaged "{title}"' in lines
    assert lines[-1] == f"next: {rs.BRIEF_NEXT['resume']}, read {rs.brief_reads()['resume']}"
    assert text.endswith("\n") and "{" not in text, "plain text, a final newline"
    assert Path(BRIEF_READ_TAIL_RE.sub("", rs.brief_reads()["resume"])).is_file()
    # an error is still the one JSON line, with the usual exit status
    elsewhere = make_repo(tmp_path / "other")
    out = _brief_bytes(elsewhere)
    assert out.returncode == 1 and "error" in json.loads(out.stdout.decode("utf-8")), out.stdout
    state = rs.load_state(home, None)
    rs.apply_set(state, "header", "-", [f"home={(tmp_path / 'elsewhere').as_posix()}"])
    rs.save_state(state)
    out = _brief_bytes(home)
    assert out.returncode == 1 and json.loads(out.stdout.decode("utf-8"))["error"].startswith("not home"), out.stdout


@needs_git
def test_brief_live_prints_the_orphaned_and_lost_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`brief --live <ids>` takes the ids as `status --live` does (`""`: none alive): a lead not among
    them is `orphaned`, and an agent lead with no live lease `lead-lost`; without `--live`, as before."""
    private_temp(tmp_path, monkeypatch)
    home, _wt, _state, _t0 = watched_slice(tmp_path, monkeypatch, "45m")

    def api_line(text: str) -> str:
        return next(line for line in text.splitlines() if line.startswith("api "))

    assert api_line(rs.brief_of(home, None, use_gh=False, live_ids=[])).startswith("api building orphaned,lead-lost ")
    assert "orphaned" not in api_line(rs.brief_of(home, None, use_gh=False, live_ids=["lead-api"]))
    assert "orphaned" not in api_line(rs.brief_of(home, None, use_gh=False)), "no --live: the plain flags"
    # through the CLI, the same argument form as `status --live`
    for extra, orphaned in ((("--live", ""), True), (("--live", "lead-api,lead-ui"), False), ((), False)):
        out = _brief_bytes(home, *extra)
        assert out.returncode == 0, out.stdout + out.stderr
        text = out.stdout.decode("utf-8")
        assert ("orphaned,lead-lost" in api_line(text)) is orphaned, (extra, text)
        assert "watcher: none" in text.splitlines(), (extra, text)


@needs_git
def test_brief_prints_the_models_in_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The models of the status payload, so `brief` is a source for the rule that compares them; left out
    when the payload has none."""
    home = _brief_world(tmp_path, monkeypatch)
    payload = _brief_payload(home)
    reads = rs.brief_reads()
    machine = rs.machine_models()
    lines = rs.brief_text(payload, reads, now=BRIEF_NOW).splitlines()
    assert f"models: top={machine['top']} builder={machine['builder']} source=machine" in lines
    state = rs.load_state(home, None)
    rs.append_log(state, "models: top=top builder=top")
    rs.save_state(state)
    assert "models: top=top builder=top source=roadmap" in rs.brief_of(home, None, use_gh=False).splitlines()
    for none in ({}, {"models": None}, {"models": {"top": None, "builder": None, "source": "machine"}}):
        bare = {key: value for key, value in payload.items() if key != "models"}
        assert not any(line.startswith("models:") for line in rs.brief_text({**bare, **none}, reads, now=BRIEF_NOW).splitlines())


@needs_git
def test_brief_of_a_released_version_state_prints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A state with none of this step's lines and a lease of the released version (no `gh`, no start, no
    launcher): `brief` prints, takes no process list, and reads every new fact as unknown."""
    home = _brief_world(tmp_path, monkeypatch)
    assert not any(word in line for line in _log_lines(home)
                   for word in (" launched", " mark ", " flaky ", "limit:", "go: spoken", " answer:"))

    def refuse(ports: set[int]) -> None:
        raise AssertionError("no process list is needed")

    monkeypatch.setattr(rs, "_process_snapshot", refuse)
    reads = rs.brief_reads()
    assert rs.brief_of(home, None, use_gh=False).splitlines()[-2:] == [
        "watcher: none", f"next: {rs.BRIEF_NEXT['resume']}, read {reads['resume']}",
    ]
    rs.write_watch_lease(rs.watch_lease_path(home, "demo"), time.time(), pid=OTHER_WATCHER_PID)
    machine = rs.machine_models()
    assert rs.brief_of(home, None, use_gh=False).splitlines() == [
        "roadmap demo status=running wave=1 trunk=main",
        f"models: top={machine['top']} builder={machine['builder']} source=machine",
        'api triaged "Public API"',
        'ui triaged "Dashboard UI"',
        'docs parked "Docs site"',
        "waiting: keys gate: key in .env",
        f"watcher: runs unknown gh=unknown pid={OTHER_WATCHER_PID}",
        f"next: {rs.BRIEF_NEXT['unknown-watcher']}, read {reads['unknown-watcher']}",
    ]


# --------------------------------------------------------------------------
# the compaction window: preflight's `compact window` row and its fix (step 5, task 14)
# --------------------------------------------------------------------------

# a model id with brackets, as a session on a 1M window names it: the fix line must quote it
WINDOW_MODEL = "claude-opus-5-5[1m]"
# the key the fix writes: Claude Code matches a modelSettings key on the id without its `[...]` suffix
WINDOW_BASE = "claude-opus-5-5"
OTHER_MODEL = "claude-sonnet-5-5"
WINDOW_FILE = ".claude/settings.local.json"
# preflight's rows on a state the released version wrote (`_brief_world`), as `preflight` printed them
# at the base of task 14 (recorded from the fixture's real output, not from memory)
RELEASED_PREFLIGHT_ROWS = [
    ("trunk", ["detail", "name", "ok"]), ("home", ["detail", "name", "ok"]),
    ("on_trunk", ["detail", "name", "ok"]), ("clean", ["detail", "name", "ok"]),
    ("trunk_synced", ["detail", "name", "ok"]), ("wave_planned", ["detail", "fix", "name", "ok"]),
    ("gates", ["detail", "fix", "name", "ok"]), ("gh", ["detail", "fix", "name", "ok"]),
    ("policy", ["detail", "name", "ok"]), ("wiki", ["detail", "name", "ok"]),
]


def _window_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home as the released version leaves it, with no window from the environment and no global git
    ignore file (the machine's own may already ignore `.claude/settings.local.json`)."""
    monkeypatch.delenv(rs.COMPACT_ENV, raising=False)
    # a global config of its own whose excludes file does not exist: the default one is not read either
    own = tmp_path / "gitconfig"
    own.write_text("[core]\n\texcludesFile = " + (tmp_path / "no-ignore").as_posix() + "\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(own))
    return _brief_world(tmp_path, monkeypatch)


def _window_option(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str) -> None:
    store = tmp_path / "window-settings.json"
    store.write_text(json.dumps({**rs.settings.DEFAULTS, "compact_window": value}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(store))


def _preflight_rows(home: Path, *extra: str) -> dict[str, dict[str, Any]]:
    out = run_cli(home, "preflight", *extra)
    assert out.returncode == 0, out.stdout + out.stderr
    return {c["name"]: c for c in json.loads(out.stdout)["checks"]}


def _window_row(home: Path, model: str = WINDOW_MODEL) -> dict[str, Any]:
    return _preflight_rows(home, "--model", model)[rs.COMPACT_ROW]


def _run_fix_line(row: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    """The row's own fix, as `preflight --fix ask` runs it: its one shell line, from its `cwd`."""
    (command,) = row["fix"]["commands"]
    assert rs.unsafe_fix_reason(command) is None, command
    return subprocess.run(shlex.split(command), cwd=row["fix"]["cwd"], capture_output=True, encoding="utf-8")


def _write_settings(home: Path, rel: str, data: Any, bom: bool = False) -> Path:
    path = home / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + json.dumps(data).encode("utf-8"))
    return path


def _porcelain(cwd: Path) -> list[str]:
    return [line for line in git(cwd, "status", "--porcelain", "--untracked-files=all").splitlines() if line.strip()]


@needs_git
def test_preflight_compact_window_row_states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _window_world(tmp_path, monkeypatch)
    # no --model: a session that holds the released skill sees no new row
    assert rs.COMPACT_ROW not in _preflight_rows(home)
    # ask: nothing set; its fix is this script's own command for this model, run in home
    row = _window_row(home)
    assert row["ok"] is False and row["fix"]["kind"] == "ask" and row["fix"]["cwd"] == home.as_posix()
    (command,) = row["fix"]["commands"]
    assert shlex.split(command)[2:] == ["compact-window", "write", "--model", WINDOW_MODEL]
    assert rs.unsafe_fix_reason(command) is None
    note = row["fix"]["note"]
    for words in (WINDOW_FILE, f"modelSettings.{WINDOW_BASE}.autoCompactWindow = 250000", "217k",
                  "next start of a session", "agents on another model keep their window", "share it",
                  "compact_window=off"):
        assert words in note, words
    assert row["detail"] == f"no window set for {WINDOW_BASE}: the fix writes 250000"
    # ok from each source, with the value as written and where it comes from; nothing is changed
    monkeypatch.setenv(rs.COMPACT_ENV, "300000")
    row = _window_row(home)
    assert row["ok"] is True and "fix" not in row
    assert row["detail"].startswith("300000 from the environment variable CLAUDE_CODE_AUTO_COMPACT_WINDOW")
    monkeypatch.delenv(rs.COMPACT_ENV)
    local = _write_settings(home, WINDOW_FILE, {"modelSettings": {WINDOW_MODEL: {"autoCompactWindow": 400000}}})
    row = _window_row(home)
    assert row["ok"] is True
    assert row["detail"].startswith(f"400000 from {WINDOW_FILE} (modelSettings.{WINDOW_MODEL}.autoCompactWindow)")
    local.unlink()
    tracked = _write_settings(home, ".claude/settings.json", {"autoCompactWindow": 500000})
    before = tracked.read_bytes()
    row = _window_row(home)
    assert row["ok"] is True and row["detail"].startswith("500000 from .claude/settings.json (autoCompactWindow)")
    assert tracked.read_bytes() == before and not local.exists(), "a window the user set is left alone"
    tracked.unlink()
    # absent when the option is off, or not valid (reported by /roadmap:install, treated as off)
    for value in ("off", "abc", "99999"):
        _window_option(monkeypatch, tmp_path, value)
        assert rs.COMPACT_ROW not in _preflight_rows(home, "--model", WINDOW_MODEL), value
    _window_option(monkeypatch, tmp_path, "300000")
    assert "300000" in _window_row(home)["fix"]["note"] and "267k" in _window_row(home)["fix"]["note"]
    # user: the file cannot take the window safely; nothing to run, the reason given
    _write_settings(home, WINDOW_FILE, [1, 2])
    row = _window_row(home)
    assert row["ok"] is False and row["fix"]["kind"] == "user" and row["fix"]["commands"] == []
    assert "is not a JSON object" in row["detail"] and "compact_window=off" in row["fix"]["note"]
    # a model id that is not one token is refused before any row or fix is built
    for bad in ("a b", "x'; rm -rf ~", "", "m\"q"):
        out = run_cli(home, "preflight", "--model", bad)
        assert out.returncode == 1 and "Traceback" not in out.stderr, bad
        assert "model id" in json.loads(out.stdout)["error"], bad
        out = run_cli(home, "compact-window", "write", "--model", bad)
        assert out.returncode == 1 and "model id" in json.loads(out.stdout)["error"], bad
    # an id that starts with a dash would read as an option in the fix line: refused (given as --model=<id>,
    # since argparse itself takes `--model -x` for a missing value)
    for bad in ("-x", "--x", "-"):
        for command in (("preflight",), ("compact-window", "write")):
            out = run_cli(home, *command, f"--model={bad}")
            assert out.returncode == 1 and "Traceback" not in out.stderr, (command, bad)
            assert "model id" in json.loads(out.stdout)["error"], (command, bad)
            assert len(out.stdout.strip().splitlines()) == 3, "the usual error object"


@needs_git
def test_compact_window_report_follows_the_order_env_local_tracked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _window_world(tmp_path, monkeypatch)
    _write_settings(home, ".claude/settings.json", {
        "autoCompactWindow": 600000, "modelSettings": {WINDOW_MODEL: {"autoCompactWindow": 610000}}})
    _write_settings(home, WINDOW_FILE, {
        "autoCompactWindow": "250k", "modelSettings": {WINDOW_MODEL: {"autoCompactWindow": 90000}}})
    monkeypatch.setenv(rs.COMPACT_ENV, "777777")
    assert rs.compact_window_set(home, WINDOW_MODEL) == ("777777", "the environment variable CLAUDE_CODE_AUTO_COMPACT_WINDOW")
    assert _window_row(home)["detail"].startswith("777777 from the environment variable")
    monkeypatch.delenv(rs.COMPACT_ENV)
    # the local file before settings.json; within a file the model's entry before the top-level key;
    # the value as written, whatever it is (a number below 100000, a string)
    assert rs.compact_window_set(home, WINDOW_MODEL) == (
        "90000", f"{WINDOW_FILE} (modelSettings.{WINDOW_MODEL}.autoCompactWindow)")
    row = _window_row(home)
    assert row["ok"] is True and row["detail"].startswith(f"90000 from {WINDOW_FILE} (modelSettings.")
    # another model's entry does not count: that model reads the top-level key of the same file
    assert rs.compact_window_set(home, OTHER_MODEL) == ('"250k"', f"{WINDOW_FILE} (autoCompactWindow)")
    assert _window_row(home, OTHER_MODEL)["detail"].startswith(f'"250k" from {WINDOW_FILE} (autoCompactWindow)')
    _write_settings(home, WINDOW_FILE, {"modelSettings": {OTHER_MODEL: {"autoCompactWindow": 300000}}, "x": 1})
    assert rs.compact_window_set(home, WINDOW_MODEL) == (
        "610000", f".claude/settings.json (modelSettings.{WINDOW_MODEL}.autoCompactWindow)")
    _write_settings(home, ".claude/settings.json", {"autoCompactWindow": None, "modelSettings": {OTHER_MODEL: {}}})
    assert rs.compact_window_set(home, WINDOW_MODEL) == ("null", ".claude/settings.json (autoCompactWindow)"), \
        "a key that is present counts, whatever its value"
    _write_settings(home, ".claude/settings.json", {"modelSettings": {OTHER_MODEL: {"autoCompactWindow": 1}}})
    assert rs.compact_window_set(home, WINDOW_MODEL) is None
    assert _window_row(home)["fix"]["kind"] == "ask"
    # the base id decides: a suffixed key counts for the plain id, a plain key for the suffixed id; the
    # base key first within a file; another model with the same suffix still does not count
    _write_settings(home, ".claude/settings.json", {"modelSettings": {
        WINDOW_MODEL: {"autoCompactWindow": 320000}, f"{OTHER_MODEL}[1m]": {"autoCompactWindow": 1}}})
    assert rs.compact_window_set(home, WINDOW_BASE) == (
        "320000", f".claude/settings.json (modelSettings.{WINDOW_MODEL}.autoCompactWindow)")
    row = _window_row(home, WINDOW_BASE)
    assert row["ok"] is True and "fix" not in row, "not offered again"
    _write_settings(home, ".claude/settings.json", {"modelSettings": {
        WINDOW_MODEL: {"autoCompactWindow": 320000}, WINDOW_BASE: {"autoCompactWindow": 330000}}})
    assert rs.compact_window_set(home, WINDOW_BASE)[0] == "330000"
    assert rs.compact_window_set(home, WINDOW_MODEL)[0] == "330000", "the base key first"
    _write_settings(home, ".claude/settings.json", {"modelSettings": {WINDOW_BASE: {"autoCompactWindow": 340000}}})
    assert rs.compact_window_set(home, WINDOW_MODEL) == (
        "340000", f".claude/settings.json (modelSettings.{WINDOW_BASE}.autoCompactWindow)")
    row = _window_row(home, WINDOW_MODEL)
    assert row["ok"] is True and "fix" not in row, "not offered again"
    _write_settings(home, ".claude/settings.json", {"modelSettings": {f"{OTHER_MODEL}[1m]": {"autoCompactWindow": 1}}})
    assert rs.compact_window_set(home, WINDOW_MODEL) is None and rs.compact_window_set(home, WINDOW_BASE) is None
    # a broken local file hides nothing: a window in settings.json still reads as set
    (home / WINDOW_FILE).write_text("{broken", encoding="utf-8")
    _write_settings(home, ".claude/settings.json", {"autoCompactWindow": 300000})
    row = _window_row(home)
    assert row["ok"] is True and row["detail"].startswith("300000 from .claude/settings.json")


@needs_git
def test_compact_window_fix_merges_and_keeps_other_keys_and_a_bom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _window_world(tmp_path, monkeypatch)
    before = {
        "permissions": {"allow": ["Bash(git status)"]}, "env": {"A": "1"},
        "modelSettings": {WINDOW_BASE: {"effort": "high"}, OTHER_MODEL: {"autoCompactWindow": 500000}},
    }
    path = _write_settings(home, WINDOW_FILE, before, bom=True)
    row = _window_row(home)
    assert row["fix"]["kind"] == "ask", row
    out = _run_fix_line(row)
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["written"] is True
    after = json.loads(path.read_bytes().decode("utf-8-sig"))
    assert after == {
        "permissions": {"allow": ["Bash(git status)"]}, "env": {"A": "1"},
        "modelSettings": {WINDOW_BASE: {"effort": "high", "autoCompactWindow": 250000},
                          OTHER_MODEL: {"autoCompactWindow": 500000}},
    }
    assert type(after["modelSettings"][WINDOW_BASE]["autoCompactWindow"]) is int
    assert "autoCompactWindow" not in after, "no top-level window"
    assert _window_row(home)["ok"] is True
    # written through a temporary file in the same folder and a replace
    path.unlink()
    replaced: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy(src: Any, dst: Any) -> None:
        replaced.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(rs.os, "replace", spy)
    result = rs.compact_window_write(home, WINDOW_MODEL)
    assert result["written"] is True and result["autoCompactWindow"] == 250000
    ((src, dst),) = replaced
    assert dst == path and src.parent == path.parent and src != dst and not src.exists()
    assert sorted(p.name for p in path.parent.iterdir()) == ["settings.local.json"]
    # a second run finds the window set and writes nothing
    stamp = path.read_bytes()
    assert rs.compact_window_write(home, WINDOW_MODEL)["written"] is False and path.read_bytes() == stamp
    # the BOM is not kept: UTF-8 without it, LF, indent 2, one closing line break
    assert not stamp.startswith(b"\xef\xbb\xbf") and stamp.endswith(b"}\n") and not stamp.endswith(b"\n\n")
    assert b"\r" not in stamp and json.loads(stamp.decode("utf-8"))["modelSettings"][WINDOW_BASE]
    # an existing file keeps its permission bits: the temporary file gets them before the replace
    import stat

    path.write_text(json.dumps({"x": 1}), encoding="utf-8")
    if os.name != "nt":
        os.chmod(path, 0o644)
    old = stat.S_IMODE(os.stat(path).st_mode)
    chmods: list[tuple[Path, int]] = []
    real_chmod = os.chmod

    def chmod_spy(target: Any, mode: int, *args: Any, **kwargs: Any) -> None:
        chmods.append((Path(target), mode))
        real_chmod(target, mode, *args, **kwargs)

    monkeypatch.setattr(rs.os, "chmod", chmod_spy)
    replaced.clear()
    assert rs.compact_window_write(home, WINDOW_MODEL)["written"] is True
    assert chmods == [(replaced[0][0], old)], "the old mode, on the temporary file"
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o644
    # a new file keeps what mkstemp gives: no chmod
    path.unlink()
    chmods.clear()
    assert rs.compact_window_write(home, WINDOW_MODEL)["written"] is True and chmods == []


@needs_git
def test_compact_window_fix_writes_under_the_sessions_model_and_keeps_other_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _window_world(tmp_path, monkeypatch)
    path = _write_settings(home, WINDOW_FILE, {"modelSettings": {OTHER_MODEL: {"autoCompactWindow": 400000, "k": 1}}})
    shared = _write_settings(home, ".claude/settings.json", {"model": "x"})
    shared_bytes = shared.read_bytes()
    assert _window_row(home, OTHER_MODEL)["ok"] is True, "the other model already has its window"
    out = run_cli(home, "preflight", "--fix", "ask", "--model", WINDOW_MODEL)
    assert out.returncode == 0, out.stdout + out.stderr
    payload = json.loads(out.stdout)
    assert [f["name"] for f in payload["fixed"]] == [rs.COMPACT_ROW] and payload["failed"] == []
    assert {c["name"]: c for c in payload["checks"]}[rs.COMPACT_ROW]["ok"] is True, "the re-check reads it"
    assert json.loads(path.read_text(encoding="utf-8")) == {"modelSettings": {
        OTHER_MODEL: {"autoCompactWindow": 400000, "k": 1}, WINDOW_BASE: {"autoCompactWindow": 250000}}}
    assert WINDOW_MODEL not in json.loads(path.read_text(encoding="utf-8"))["modelSettings"], "no suffixed key"
    assert shared.read_bytes() == shared_bytes, "settings.json is never written"
    for model in (WINDOW_MODEL, WINDOW_BASE, OTHER_MODEL):
        assert _window_row(home, model)["ok"] is True
    # the write itself, with a suffixed id: the base key, its result naming the base id
    path.write_text(json.dumps({"modelSettings": {OTHER_MODEL: {"autoCompactWindow": 400000}}}), encoding="utf-8")
    out = run_cli(home, "compact-window", "write", "--model", WINDOW_MODEL)
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["model"] == WINDOW_BASE
    assert sorted(json.loads(path.read_text(encoding="utf-8"))["modelSettings"]) == sorted([OTHER_MODEL, WINDOW_BASE])
    for refused in ("[1m]", "x y[1m]"):
        out = run_cli(home, "compact-window", "write", "--model", refused)
        assert out.returncode == 1 and "model id" in json.loads(out.stdout)["error"], refused
    assert _window_row(home, "a-third-model")["fix"]["kind"] == "ask", "a third model has no window yet"


@needs_git
def test_compact_window_fix_leaves_nothing_for_git_to_see(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _window_world(tmp_path, monkeypatch)
    assert not (home / ".claude").exists(), "neither the file nor its folder exists"
    before = _porcelain(home)
    row = _window_row(home)
    out = _run_fix_line(row)
    assert out.returncode == 0, out.stdout + out.stderr
    written = json.loads((home / WINDOW_FILE).read_text(encoding="utf-8"))
    assert written == {"modelSettings": {WINDOW_BASE: {"autoCompactWindow": 250000}}}
    assert _porcelain(home) == before and not any(".claude" in line for line in _porcelain(home))
    assert git(home, "check-ignore", WINDOW_FILE) == WINDOW_FILE
    rows = _preflight_rows(home, "--model", WINDOW_MODEL)
    assert rows[rs.COMPACT_ROW]["ok"] is True and rows["clean"]["ok"] is True
    # the same through preflight --fix ask, the path the run skill takes after a yes
    (home / WINDOW_FILE).unlink()
    (home / ".claude").rmdir()
    out = run_cli(home, "preflight", "--fix", "ask", "--model", OTHER_MODEL)
    assert out.returncode == 0, out.stdout + out.stderr
    assert [f["name"] for f in json.loads(out.stdout)["fixed"]] == [rs.COMPACT_ROW]
    assert not any(".claude" in line for line in _porcelain(home))
    assert _window_row(home, OTHER_MODEL)["ok"] is True


@needs_git
@pytest.mark.parametrize("case", ["list", "broken", "tracked", "model-settings-list", "model-entry-number",
                                  "model-settings-null", "model-entry-null"])
def test_compact_window_fix_leaves_a_list_a_broken_or_a_tracked_file_alone(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _window_world(tmp_path, monkeypatch)
    path = home / WINDOW_FILE
    path.parent.mkdir()
    content, reason = {
        "list": (b'[{"autoCompactWindow": 1}]', "is not a JSON object"),
        "broken": (b'{"permissions": ', "does not parse as JSON"),
        "tracked": (b'{"permissions": {}}\n', "is tracked by git"),
        "model-settings-list": (b'{"modelSettings": []}', "modelSettings that is not an object"),
        "model-entry-number": (json.dumps({"modelSettings": {WINDOW_MODEL: 5}}).encode(), "not an object"),
        "model-settings-null": (b'{"modelSettings": null}', "modelSettings that is not an object"),
        "model-entry-null": (json.dumps({"modelSettings": {WINDOW_BASE: None}}).encode(),
                             f"modelSettings.{WINDOW_BASE} that is not an object"),
    }[case]
    path.write_bytes(content)
    if case == "tracked":
        git(home, "add", "-f", WINDOW_FILE)
        git(home, "commit", "-q", "-m", "track the settings")
    exclude = home / ".git" / "info" / "exclude"
    exclude_before = exclude.read_bytes() if exclude.exists() else None
    row = _window_row(home)
    assert row["ok"] is False and row["fix"] == {
        "kind": "user", "commands": [], "cwd": home.as_posix(), "note": row["fix"]["note"]}
    assert reason in row["detail"] and reason in row["fix"]["note"]
    out = run_cli(home, "compact-window", "write", "--model", WINDOW_MODEL)
    assert out.returncode == 1 and "Traceback" not in out.stderr, out.stderr
    assert reason in json.loads(out.stdout)["error"]
    out = run_cli(home, "preflight", "--fix", "ask", "--model", WINDOW_MODEL)
    assert out.returncode == 0 and "Traceback" not in out.stderr, out.stderr
    assert rs.COMPACT_ROW not in [f["name"] for f in json.loads(out.stdout)["fixed"]]
    assert path.read_bytes() == content, "what was there is the same after"
    assert (exclude.read_bytes() if exclude.exists() else None) == exclude_before
    if case == "tracked":
        assert _porcelain(home) == [line for line in _porcelain(home) if ".claude" not in line]


def _hold_against_writers(path: Path) -> Any:
    """On Windows, a second handle on `path` that lets others read but not write (a real lock, as an
    editor or a sync client holds one): the release function; None where the platform gives none."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    # GENERIC_READ, FILE_SHARE_READ only, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
    handle = k32.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0x80, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return None
    return lambda: k32.CloseHandle(handle)


@needs_git
@pytest.mark.parametrize("case", ["folder", "link", "unwritable", "locked", "no-new-file", "replace-raises"])
def test_compact_window_fix_leaves_a_folder_a_link_or_an_unwritable_file_alone(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import stat

    home = _window_world(tmp_path, monkeypatch)
    path = home / WINDOW_FILE
    path.parent.mkdir()
    content = b'{"permissions": {}}'

    def same() -> bytes:
        return b"" if path.is_dir() else path.read_bytes()

    if case == "folder":
        path.mkdir()
        reason = "is a folder"
    elif case == "link":
        target = tmp_path / "elsewhere.json"
        target.write_bytes(content)
        try:
            os.symlink(target, path)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"this platform makes no symbolic link here: {exc}")
        reason = "is a symbolic link"
    elif case == "unwritable":
        path.write_bytes(content)
        os.chmod(path, stat.S_IREAD)
        if os.access(path, os.W_OK):
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            pytest.skip("this user writes a read-only file (root)")
        reason = "cannot be written"
    elif case == "no-new-file":
        # an existing file that opens for writing, in a folder where no new file can be made: the fix's
        # temporary file would fail, so the row is a user row
        path.write_bytes(content)
        real_mkstemp = rs.tempfile.mkstemp

        def no_file(*args: Any, **kwargs: Any) -> Any:
            if Path(kwargs.get("dir") or ".") == path.parent:
                raise PermissionError(13, "no file may be made here")
            return real_mkstemp(*args, **kwargs)

        with monkeypatch.context() as patched:
            patched.setattr(rs.tempfile, "mkstemp", no_file)
            ok, detail, fix = rs.compact_window_row(home, WINDOW_MODEL)
        assert ok is False and fix is not None and fix["kind"] == "user" and fix["commands"] == []
        assert detail == f"{WINDOW_FILE} cannot be written (no file may be made here): nothing is written"
        assert path.read_bytes() == content and sorted(p.name for p in path.parent.iterdir()) == ["settings.local.json"]
        return
    elif case == "locked":
        path.write_bytes(content)
        # opening the file for writing raises (as under a lock or an ACL that denies it): a user row
        real_open = Path.open

        def refuse(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            if self == path and mode == "r+b":
                raise PermissionError(13, "the file is in use by another process")
            return real_open(self, mode, *args, **kwargs)

        with monkeypatch.context() as patched:
            patched.setattr(Path, "open", refuse)
            ok, detail, fix = rs.compact_window_row(home, WINDOW_MODEL)
        assert ok is False and fix is not None and fix["kind"] == "user" and fix["commands"] == []
        assert detail == f"{WINDOW_FILE} cannot be written (the file is in use by another process): nothing is written"
        assert detail in fix["note"] and path.read_bytes() == content
        # a real lock, where the platform gives one: the row through the CLI, and the fix refused
        release = _hold_against_writers(path)
        if release is not None:
            try:
                row = _window_row(home)
                assert row["ok"] is False and row["fix"]["kind"] == "user" and row["fix"]["commands"] == []
                assert "cannot be written" in row["detail"], row["detail"]
                out = run_cli(home, "compact-window", "write", "--model", WINDOW_MODEL)
                assert out.returncode == 1 and "Traceback" not in out.stderr, out.stderr
                assert "cannot be written" in json.loads(out.stdout)["error"]
            finally:
                release()
        assert path.read_bytes() == content and sorted(p.name for p in path.parent.iterdir()) == ["settings.local.json"]
        assert _window_row(home)["fix"]["kind"] == "ask", "the lock gone, the window is offered again"
        return
    else:
        path.write_bytes(content)
        # nothing can tell beforehand that the replace will fail: the row is ask
        row = _window_row(home)
        assert row["ok"] is False and row["fix"]["kind"] == "ask", row

        def boom(src: Any, dst: Any) -> None:
            raise PermissionError(13, "the file is locked")

        monkeypatch.setattr(rs.os, "replace", boom)
        with pytest.raises(rs.RoadmapError) as caught:
            rs.compact_window_write(home, WINDOW_MODEL)
        unchanged = f"{WINDOW_FILE} cannot be written (the file is locked): it is unchanged"
        assert str(caught.value) == (f"{unchanged}; info/exclude gained a line for it, which stays and only keeps it"
                                     " out of git")
        assert path.read_bytes() == content and sorted(p.name for p in path.parent.iterdir()) == ["settings.local.json"]
        exclude = home / ".git" / "info" / "exclude"
        assert exclude.read_text(encoding="utf-8").splitlines().count(WINDOW_FILE) == 1, "the line stays, once"
        # the command itself, as the fix line runs it: exit 1, one JSON object with the error, no traceback
        monkeypatch.chdir(home)
        capsys.readouterr()
        assert rs.main(["compact-window", "write", "--model", WINDOW_MODEL]) == 1
        printed = capsys.readouterr()
        assert json.loads(printed.out) == {"error": unchanged}, "the exclude line was there already"
        assert "Traceback" not in printed.err and "Traceback" not in printed.out
        assert path.read_bytes() == content and sorted(p.name for p in path.parent.iterdir()) == ["settings.local.json"]
        # through preflight's own fix path (its line run in this process, so the failing replace holds):
        # the row is ask, the fix is reported in `failed` with the reason, nothing is written
        def in_process(command: str, cwd: Path) -> subprocess.CompletedProcess[str]:
            argv = shlex.split(command)[2:]
            monkeypatch.chdir(cwd)
            capsys.readouterr()
            code = rs.main(argv)
            printed = capsys.readouterr()
            return subprocess.CompletedProcess(argv, code, printed.out, printed.err)

        monkeypatch.setattr(rs, "_run_fix_command", in_process)
        report = rs.preflight(home, rs.load_state(home, None), rs.gather_status(home, None, None, use_gh=True),
                              WINDOW_MODEL)
        window = {c["name"]: c for c in report["checks"]}[rs.COMPACT_ROW]
        assert window["ok"] is False and window["fix"]["kind"] == "ask"
        result = rs.apply_fixes(report, "ask")
        assert result["fixed"] == []
        assert result["failed"] == [{"name": rs.COMPACT_ROW, "command": window["fix"]["commands"][0],
                                     "error": unchanged}]
        assert path.read_bytes() == content and sorted(p.name for p in path.parent.iterdir()) == ["settings.local.json"]
        assert exclude.read_text(encoding="utf-8").splitlines().count(WINDOW_FILE) == 1
        return
    try:
        before = same()
        row = _window_row(home)
        assert row["ok"] is False and row["fix"]["kind"] == "user" and row["fix"]["commands"] == []
        assert reason in row["detail"], row["detail"]
        out = run_cli(home, "compact-window", "write", "--model", WINDOW_MODEL)
        assert out.returncode == 1 and "Traceback" not in out.stderr, out.stderr
        assert reason in json.loads(out.stdout)["error"]
        assert same() == before and (case != "link" or (path.is_symlink() and target.read_bytes() == content))
        assert (case == "folder") == path.is_dir()
        # the fix line run anyway (the file changed after the row was read): a failed fix names the reason
        command = rs._cmd(Path(sys.executable).as_posix(), rs.SCRIPT_PATH.as_posix(),
                          "compact-window", "write", "--model", WINDOW_MODEL)
        report = {"checks": [{"name": rs.COMPACT_ROW, "ok": False, "fix": rs.make_fix("ask", [command], home, "n")}]}
        result = rs.apply_fixes(report, "ask")
        assert result["fixed"] == [] and [f["name"] for f in result["failed"]] == [rs.COMPACT_ROW]
        assert result["failed"][0]["error"] == json.loads(out.stdout)["error"], "the script's error, not `{`"
        assert reason in result["failed"][0]["error"] and same() == before
    finally:
        if case == "unwritable":
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)


@needs_git
def test_compact_window_exclude_written_once_and_found_in_a_linked_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _window_world(tmp_path, monkeypatch)
    shutil.rmtree(home / ".git" / "info", ignore_errors=True)  # no info/ folder yet: it is made
    worktree = tmp_path / "wt"
    git(home, "worktree", "add", "-q", str(worktree), "-b", "feature/wt")
    assert (worktree / ".git").is_file(), "a linked worktree: .git is a file"
    out = run_cli(worktree, "compact-window", "write", "--model", WINDOW_MODEL)
    assert out.returncode == 0, out.stdout + out.stderr
    exclude = home / ".git" / "info" / "exclude"
    assert Path(json.loads(out.stdout)["exclude"]).resolve() == exclude.resolve()
    assert exclude.read_text(encoding="utf-8").splitlines().count(WINDOW_FILE) == 1
    assert not any(".claude" in line for line in _porcelain(worktree))
    # never twice: the main checkout's own fix finds the line (git already ignores the file)
    row = _window_row(home)
    out = _run_fix_line(row)
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["exclude"] is None
    assert exclude.read_text(encoding="utf-8").splitlines().count(WINDOW_FILE) == 1
    assert not any(".claude" in line for line in _porcelain(home))
    # an exclude file without a last line break gets one before the path
    exclude.write_bytes(b"# mine\n*.log")
    (home / WINDOW_FILE).unlink()
    assert rs.compact_window_write(home, WINDOW_MODEL)["exclude"] == exclude.as_posix()
    assert exclude.read_bytes() == b"# mine\n*.log\n" + WINDOW_FILE.encode() + b"\n"
    (home / WINDOW_FILE).unlink()
    assert rs.compact_window_write(home, WINDOW_MODEL)["exclude"] is None
    assert exclude.read_text(encoding="utf-8").splitlines().count(WINDOW_FILE) == 1


@needs_git
def test_compact_window_exclude_not_written_when_git_ignores_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _window_world(tmp_path, monkeypatch)
    (home / ".gitignore").write_text(".claude/\n", encoding="utf-8")
    git(home, "add", ".gitignore")
    git(home, "commit", "-q", "-m", "ignore .claude")
    exclude = home / ".git" / "info" / "exclude"
    before = exclude.read_bytes() if exclude.exists() else None
    out = _run_fix_line(_window_row(home))
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["exclude"] is None
    assert (exclude.read_bytes() if exclude.exists() else None) == before
    assert not any(".claude" in line for line in _porcelain(home))
    assert _window_row(home)["ok"] is True


@needs_git
def test_preflight_of_a_released_version_state_gains_only_the_window_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = _window_world(tmp_path, monkeypatch)
    assert not any(word in line for line in _log_lines(home)
                   for word in (" launched", " mark ", " flaky ", "limit:", "go: spoken", " answer:"))
    out = run_cli(home, "preflight")
    assert out.returncode == 0, out.stdout + out.stderr
    bare = json.loads(out.stdout)
    assert sorted(bare) == ["checks", "ok"]
    assert [(c["name"], sorted(c)) for c in bare["checks"]] == RELEASED_PREFLIGHT_ROWS
    out = run_cli(home, "preflight", "--model", "x")
    assert out.returncode == 0, out.stdout + out.stderr
    window = json.loads(out.stdout)
    assert sorted(window) == ["checks", "ok"]
    assert [c["name"] for c in window["checks"]] == [name for name, _ in RELEASED_PREFLIGHT_ROWS] + [rs.COMPACT_ROW]
    assert window["checks"][:-1] == bare["checks"], "no existing row changes"
    assert window["checks"][-1]["fix"]["kind"] == "ask"
    # the fixes of a session that holds the released skill: `--fix auto` with no model runs as before
    out = run_cli(home, "preflight", "--fix", "auto")
    assert out.returncode == 0, out.stdout + out.stderr
    assert rs.COMPACT_ROW not in [c["name"] for c in json.loads(out.stdout)["checks"]]
    assert not (home / ".claude").exists()


# the kickoffs tell an agent to write each failed attempt into its report file when it happens,
# and its closing block below those lines: the field-like ones among them must not leak
FAILED_ATTEMPT_LINES = (
    "- failed: the fix in api/routes.py did not hold; status: blocked until the import is moved\n"
    "status: blocked\n"
    "- concerns: x\n"
    "- status: blocked\n"
)


@needs_git
def test_a_report_file_with_failed_attempt_lines_above_its_block_still_parses(tmp_path: Path, _private_data: Path) -> None:
    home = make_repo(tmp_path)
    make_state(home)

    def files(name: str, block: str) -> tuple[Path, Path]:
        alone, noted = tmp_path / f"{name}-alone.md", tmp_path / f"{name}-noted.md"
        alone.write_text(block, encoding="utf-8")
        noted.write_text(FAILED_ATTEMPT_LINES + "\n" + block, encoding="utf-8")
        return alone, noted

    # a lead's report, through `report <path>`, and a cut agent's, through `report <path> --kind cut`
    for name, block, kind in (("lead", REPORT, ()), ("cut", _cut_agent_report("none"), ("--kind", "cut"))):
        alone, noted = files(name, block)
        first, second = run_cli(home, "report", str(alone), *kind), run_cli(home, "report", str(noted), *kind)
        assert first.returncode == 0 and second.returncode == 0, first.stdout + second.stdout + second.stderr
        parsed = json.loads(second.stdout)
        assert parsed == json.loads(first.stdout), name
        assert parsed["status"] == "done" and parsed["concerns"] == "none", (name, parsed)
        assert "failed" not in parsed and "x" not in parsed.values(), (name, parsed)
    # an agent's own record, through `agent end <name> --outcome done --from <path>`
    alone, noted = files("integrator", _integrator_report("none", status="done"))
    logs = []
    for path in (alone, noted):
        assert run_cli(home, "agent", "start", "integrator-w1", "--role", "integrator", "--subject", "1").returncode == 0
        out = run_cli(home, "agent", "end", "integrator-w1", "--outcome", "done", "--from", str(path))
        assert out.returncode == 0, out.stdout + out.stderr
        logs.append(json.loads(out.stdout)["log"])
    assert logs[0].endswith(" attempt=1") and logs[1] == logs[0][: -len("1")] + "2", logs  # the same line, one attempt on
    assert "x" not in logs[1].split() and "blocked" not in logs[1], logs[1]


# ---------------------------------------------------------------- watchdog extensions

def _claude_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A private Claude config folder. On Windows in the long form (`\\\\?\\`): an activity file's path holds the
    home's whole path again, past the 260 characters of a plain one."""
    folder = Path(("\\\\?\\" if sys.platform == "win32" else "") + str(tmp_path / "claude"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    return folder


def _lead_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, rs.State, float]:
    """`watched_slice` at 45m with a private temp folder (an extension is a file there) and a private
    Claude config folder (an agent's activity is read there)."""
    private_temp_here(tmp_path, monkeypatch)
    _claude_folder(tmp_path, monkeypatch)
    return watched_slice(tmp_path, monkeypatch, "45m")


@needs_git
def test_an_extension_silences_the_watcher_and_its_end_speaks_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    assert poll_lines(home, records, t0, _sparse(0, 50, 46)) == [(46, "stale id=api age=46m")]
    out = rs.agent_extend(state, "lead-api", 45, "reply", now=t0 + 50 * 60)
    assert out == {"name": "lead-api", "granted": True, "minutes": 45, "until": t0 + 95 * 60, "used": 1, "reason": ""}
    assert poll_lines(home, records, t0, _sparse(51, 94, 76, 91)) == []
    payload = rs.gather_status(home, None, None, use_gh=False, now=t0 + 94 * 60)
    assert _api(payload)["extended_until"] == t0 + 95 * 60 and _api(payload)["age_min"] == 94, "the age keeps counting"
    assert next(e for e in payload["agents"] if e["name"] == "lead-api")["extended_until"] == t0 + 95 * 60
    assert poll_lines(home, records, t0, [95]) == [(95, "dead id=api age=95m")]


@needs_git
def test_the_end_of_an_extension_does_not_wait_for_the_30_minute_repeat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    assert poll_lines(home, records, t0, _sparse(0, 92, 46, 91))[-1] == (91, "dead id=api age=91m")
    assert rs.agent_extend(state, "lead-api", 10, "reply", now=t0 + 92 * 60)["granted"] is True
    assert poll_lines(home, records, t0, range(93, 104)) == [(102, "dead id=api age=102m")]


@needs_git
def test_an_extension_is_capped_at_60_minutes_and_two_per_silent_stretch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    first = rs.agent_extend(state, "lead-api", 120, "reply", now=t0 + 50 * 60)
    assert (first["granted"], first["minutes"], first["until"], first["used"]) == (True, 60, t0 + 110 * 60, 1)
    second = rs.agent_extend(state, "lead-api", 60, "reply", now=t0 + 111 * 60)
    assert (second["granted"], second["used"]) == (True, 2)
    path = rs.agent_extension_path(home, "demo", "lead-api")
    written = path.read_bytes()
    third = rs.agent_extend(state, "lead-api", 5, "reply", now=t0 + 172 * 60)
    assert third == {"name": "lead-api", "granted": False, "minutes": 0, "until": None, "used": 2, "reason": "no extension left"}
    assert path.read_bytes() == written
    # an end the file claims past the 60 minutes does not count
    path.write_text(json.dumps({"version": 1, "name": "lead-api", "grants": [
        {"set": t0 + 50 * 60, "until": t0 + 9999 * 60, "by": "reply"}]}), encoding="utf-8")
    assert rs.extension_until(home, "demo", "lead-api", 60, t0 + 60 * 60) == t0 + 110 * 60


@needs_git
def test_a_sign_of_life_gives_both_extensions_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    poll_lines(home, records, t0, [46])
    for minute in (50, 60):
        assert rs.agent_extend(state, "lead-api", 60, "reply", now=t0 + minute * 60)["granted"] is True
    edit_file(wt, t0 + 70 * 60)
    assert poll_lines(home, records, t0, [70]) == [(70, "heartbeat id=api age=0m")], "a sign of life still speaks"
    assert poll_lines(home, records, t0, [116]) == [(116, "stale id=api age=46m")]
    out = rs.agent_extend(state, "lead-api", 30, "reply", now=t0 + 116 * 60)
    assert out["granted"] is True and out["used"] == 1
    assert len(rs.read_agent_grants(rs.agent_extension_path(home, "demo", "lead-api"))) == 1, "older grants are dropped"


@needs_git
def test_a_new_attempt_has_its_own_extensions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _claude_folder(tmp_path, monkeypatch)
    home, _wt, state, t0 = _integrator_world(tmp_path, monkeypatch)
    for name in ("lead-api", "integrator-w1"):
        for minute in (50, 60):
            assert rs.agent_extend(state, name, 60, "reply", now=t0 + minute * 60)["granted"] is True, name
    again = datetime.fromtimestamp(t0 + 130 * 60)
    rs.slice_row(state, "api")["started"] = _minute(again)
    rs.agent_start(state, "integrator", "1", cause="dead", now=again)
    for name in ("lead-api", "integrator-w1"):
        assert rs.extension_until(home, "demo", name, 0, t0 + 130 * 60) is None, name
        out = rs.agent_extend(state, name, 60, "reply", now=t0 + 180 * 60)
        assert out["granted"] is True and out["used"] == 1, (name, out)


@needs_git
def test_no_extension_for_an_agent_that_is_not_silent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    for minute in (10, 45):
        out = rs.agent_extend(state, "lead-api", 30, "reply", now=t0 + minute * 60)
        assert (out["granted"], out["reason"], out["used"], out["until"]) == (False, "not silent", 0, None)
    assert not rs.agent_extension_path(home, "demo", "lead-api").exists()
    for name in ("lead-ui", "lead-nope", "integrator-w1", "../x"):
        with pytest.raises(rs.RoadmapError, match="neither a slice's lead nor an agent with an open record"):
            rs.agent_extend(state, name, 30, "reply", now=t0 + 50 * 60)


@needs_git
def test_an_extended_integrator_prints_nothing_until_it_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _integrator_world(tmp_path, monkeypatch)
    records: dict[str, dict[str, Any]] = {}
    assert _agent_lines(poll_lines(home, records, t0, [46])) == [(46, "stale agent integrator-w1 age=46m")]
    assert rs.agent_extend(state, "integrator-w1", 50, "reply", now=t0 + 50 * 60)["granted"] is True
    lines = _agent_lines(poll_lines(home, records, t0, _sparse(51, 101, 76, 91, 100)))
    assert lines == [(100, "dead agent integrator-w1 age=100m")], lines


@needs_git
def test_an_unreadable_extension_file_reads_as_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    path = rs.agent_extension_path(home, "demo", "lead-api")
    grant = {"set": t0 + 50 * 60, "until": t0 + 80 * 60}
    for text in ("{", "[]", '{"version": 2, "grants": []}', '{"version": 1, "grants": 5}', '{"version": 1, "grants": [7]}',
                 json.dumps({"version": 9, "grants": [grant]}), json.dumps({"version": 1, "grants": [{**grant, "until": "x"}]})):
        path.write_text(text, encoding="utf-8")
        assert rs.extension_until(home, "demo", "lead-api", 60, t0 + 60 * 60) is None, text
    assert poll_lines(home, {}, t0, [60]) == [(60, "stale id=api age=60m")]
    assert rs.agent_extend(state, "lead-api", 30, "reply", now=t0 + 60 * 60)["used"] == 1


@needs_git
def test_agent_extend_cli_writes_no_state_and_refuses_a_bad_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    home, wt, _state, _t0 = _lead_world(tmp_path, monkeypatch)
    set_mtime(wt / "tasks" / "roadmap" / "api.md", time.time() - 50 * 60)
    written = _state_file(home).read_bytes()
    for tail in (["--for", "0"], ["--for", "x"], ["--for", "-5"], [], ["--for", "5", "--role", "cut"], ["--for", "5", "--outcome", "done"]):
        code, out = _main(home, monkeypatch, capsys, "agent", "extend", "lead-api", *tail)
        assert code == 1 and "error" in out, (tail, out)
    assert not rs.agent_extension_path(home, "demo", "lead-api").exists()
    code, out = _main(home, monkeypatch, capsys, "agent", "extend", "lead-api", "--for", "30")
    assert code == 0 and out["granted"] is True and out["minutes"] == 30, out
    assert _state_file(home).read_bytes() == written
    assert git(wt, "status", "--porcelain") == "?? tasks/", "nothing new in the worktree"


# ---------------------------------------------------------------- the last check before a kill

def _said(at: float, kind: str = "assistant", **extra: Any) -> dict[str, Any]:
    """One entry of an activity file, dated as Claude Code dates it (`2026-11-27T23:58:02.380Z`)."""
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + ".380Z"
    return {"type": kind, "timestamp": stamp, "message": {"role": kind, "content": []}, **extra}


def write_activity(
    home: Path, name: str, entries: list[Any], parent: Path | None = None, run: str = "0123456789abcdef", headless: bool = False,
) -> Path:
    """An activity file under the fake Claude config folder: of the agent started as `name`, or with
    `parent` (a lead's file) of a helper that lead started, which has no name of its own. A `headless`
    session's named agent has its name in the `.meta.json` only."""
    folder = rs.config_dir() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(home)) / "session-1" / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (f"agent-a{name}-{run}.jsonl" if parent is None and not headless else f"agent-a{run}.jsonl")
    path.write_text("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in entries), encoding="utf-8")
    meta = {"name": name} if parent is None else {"description": name, "parentAgentId": parent.stem[len("agent-"):]}
    path.with_name(f"{path.stem}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return path


def _at(t0: float, minute: int) -> float:
    return t0 + minute * 60


def test_the_activity_folder_is_homes_path_with_hyphens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    folder = tmp_path / "projects" / "-srv-My-Code-demo-app-v1-2" / "s" / "subagents"
    folder.mkdir(parents=True)
    (folder / "agent-alead-api-0123456789abcdef.jsonl").write_text(
        '{"type": "assistant", "timestamp": "2026-11-27T23:58:02.380Z"}\n', encoding="utf-8")
    seen = rs.last_activity(Path("/srv/My Code/demo_app.v1-2"), "lead-api", None)
    assert seen is not None and abs(seen - datetime(2026, 11, 27, 23, 58, 2, tzinfo=timezone.utc).timestamp()) < 1


@needs_git
def test_check_extends_an_agent_with_output_in_the_last_15_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    write_activity(home, "lead-api", [_said(_at(t0, 20)), _said(_at(t0, 80))])
    assert rs.agent_check(state, "lead-api", now=_at(t0, 90))["verdict"] == "alive", "not past twice stale-after"
    late = rs.agent_check(state, "lead-api", now=_at(t0, 96))
    assert (late["verdict"], late["age"], late["until"]) == ("stop", 96, None), late
    assert not rs.agent_extension_path(home, "demo", "lead-api").exists()
    out = rs.agent_check(state, "lead-api", now=_at(t0, 94))
    assert (out["verdict"], out["age"], out["until"]) == ("extended", 94, _at(t0, 154)), out
    grants = rs.read_agent_grants(rs.agent_extension_path(home, "demo", "lead-api"))
    assert [g["by"] for g in grants] == ["activity"]
    again = rs.agent_check(state, "lead-api", now=_at(t0, 120))
    assert (again["verdict"], again["until"]) == ("extended", _at(t0, 154)), "a running extension costs no second one"
    assert len(rs.read_agent_grants(rs.agent_extension_path(home, "demo", "lead-api"))) == 1


@needs_git
def test_a_nudge_in_the_activity_file_is_no_activity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    path = write_activity(home, "lead-api", [
        _said(_at(t0, 20)), _said(_at(t0, 99), "user"), _said(_at(t0, 99), isApiErrorMessage=True)])
    set_mtime(path, _at(t0, 99))
    assert rs.agent_check(state, "lead-api", now=_at(t0, 100))["verdict"] == "stop"


@needs_git
def test_a_slice_whose_name_starts_like_anothers_is_not_mixed_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    other = write_activity(home, "lead-api-v2", [_said(_at(t0, 99))])
    write_activity(home, "reviewer", [_said(_at(t0, 99))], parent=other, run="fedcba9876543210")
    with (wt / "tasks" / "roadmap" / "api.md").open("a", encoding="utf-8") as handle:
        handle.write(f"- helper reviewer started {_minute(datetime.fromtimestamp(t0))}\n")
    set_mtime(wt / "tasks" / "roadmap" / "api.md", t0)
    assert rs.last_activity(home, "lead-api-v2", None) is not None
    assert rs.last_activity(home, "lead-api", None) is None
    assert rs.agent_check(state, "lead-api", now=_at(t0, 100))["verdict"] == "stop"


@needs_git
@pytest.mark.parametrize("headless", [False, True])
def test_an_open_helpers_activity_counts_for_its_lead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, headless: bool) -> None:
    home, wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    lead = write_activity(home, "lead-api", [_said(_at(t0, 5))], headless=headless)
    write_activity(home, "the reviewer", [_said(_at(t0, 99))], parent=lead, run="fedcba9876543210")
    checklist = wt / "tasks" / "roadmap" / "api.md"
    minute = _minute(datetime.fromtimestamp(t0))
    for lines, verdict in (
        ("", "stop"),
        (f"- helper reviewer started {minute}\n- helper reviewer ended {minute}\n", "stop"),
        (f"- helper reviewer started {minute}\n", "extended"),
    ):
        checklist.write_text("model: test\n- [ ] task 1\n" + lines, encoding="utf-8")
        set_mtime(checklist, t0)
        assert rs.agent_check(state, "lead-api", now=_at(t0, 100))["verdict"] == verdict, lines


@needs_git
def test_a_headless_sessions_agent_is_found_by_the_name_beside_its_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    write_activity(home, "lead-api-v2", [_said(_at(t0, 99))], run="fedcba9876543210", headless=True)
    assert rs.agent_check(state, "lead-api", now=_at(t0, 100))["verdict"] == "stop"
    write_activity(home, "lead-api", [_said(_at(t0, 99))], headless=True)
    assert rs.agent_check(state, "lead-api", now=_at(t0, 100))["verdict"] == "extended"


@needs_git
def test_a_predecessors_activity_does_not_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, t0 = _lead_world(tmp_path, monkeypatch)
    write_activity(home, "lead-api", [_said(_at(t0, 50))])
    assert rs.last_activity(home, "lead-api", _at(t0, 51)) is None
    assert rs.last_activity(home, "lead-api", _at(t0, 50)) is not None


@needs_git
def test_activity_that_cannot_be_read_is_no_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    now = _at(t0, 100)
    assert rs.agent_check(state, "lead-api", now=now)["verdict"] == "stop", "no folder"
    undated = {"type": "assistant"}
    path = write_activity(home, "lead-api", ["{broken", "7", undated, {**undated, "timestamp": 5}, {**undated, "timestamp": "soon"}])
    path.with_name("agent-ax.meta.json").write_text("{", encoding="utf-8")
    assert rs.agent_check(state, "lead-api", now=now)["verdict"] == "stop"
    # only the end of a long file is read: an entry before it is not seen, one inside it is
    filler = json.dumps({"type": "user", "pad": "x" * 1000})
    write_activity(home, "lead-api", [_said(_at(t0, 99)), *[filler] * 300])
    assert rs.last_activity(home, "lead-api", None) is None
    write_activity(home, "lead-api", [*[filler] * 300, _said(_at(t0, 99))])
    assert rs.last_activity(home, "lead-api", None) is not None


@needs_git
def test_check_stops_after_two_extensions_whatever_the_activity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, state, t0 = _lead_world(tmp_path, monkeypatch)
    write_activity(home, "lead-api", [_said(_at(t0, m)) for m in (90, 150, 210)])
    verdicts = {m: rs.agent_check(state, "lead-api", now=_at(t0, m))["verdict"] for m in (91, 151, 211)}
    assert verdicts == {91: "extended", 151: "extended", 211: "stop"}


@needs_git
def test_stalled_relaunch_of_an_active_lead_extends_and_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, wt, _state, t0 = _lead_world(tmp_path, monkeypatch)
    # the last sign 30 seconds into a minute: the relaunch comes at 91 minutes and 1 second, 90 when rounded down
    set_mtime(wt / "tasks" / "roadmap" / "api.md", t0 + 30)
    write_activity(home, "lead-api", [_said(_at(t0, 85))])
    written = _state_file(home).read_bytes()
    out = _relaunch(home, cause="stalled", now=datetime.fromtimestamp(_at(t0, 91) + 31))
    assert (out["relaunched"], out["done_already"], out["extended"], out["relaunches"]) == (False, False, True, 0), out
    assert out["id"] == "api" and out["cause"] == "stalled" and out["until"] == _at(t0, 151) + 31 and out["note"]
    assert _state_file(home).read_bytes() == written


@needs_git
def test_stalled_relaunch_of_a_silent_lead_goes_ahead_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, _wt, _state, t0 = _lead_world(tmp_path, monkeypatch)
    write_activity(home, "lead-api", [_said(_at(t0, 20))])
    out = _relaunch(home, cause="stalled", now=datetime.fromtimestamp(_at(t0, 91)))
    assert out["relaunched"] is True and out["relaunches"] == 1 and "extended" not in out


@needs_git
def test_agent_check_cli_for_an_integrator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    _claude_folder(tmp_path, monkeypatch)
    home, _wt, state, _t0 = _integrator_world(tmp_path, monkeypatch)
    now = time.time()
    rs.agent_start(state, "integrator", "1", cause="dead", now=datetime.fromtimestamp(now - 100 * 60))
    rs.save_state(state)
    written = _state_file(home).read_bytes()
    code, out = _main(home, monkeypatch, capsys, "agent", "check", "integrator-w1")
    assert code == 0 and out["verdict"] == "stop" and out["age"] >= 100, out
    write_activity(home, "integrator-w1", [_said(now - 60)])
    code, out = _main(home, monkeypatch, capsys, "agent", "check", "integrator-w1")
    assert code == 0 and out["verdict"] == "extended" and out["until"] > now, out
    assert _state_file(home).read_bytes() == written
    for tail in (["--for", "5"], ["--cause", "dead"], ["--outcome", "done"]):
        assert _main(home, monkeypatch, capsys, "agent", "check", "integrator-w1", *tail)[0] == 1, tail
    assert _main(home, monkeypatch, capsys, "agent", "check", "librarian-w1")[0] == 1, "no open record"
