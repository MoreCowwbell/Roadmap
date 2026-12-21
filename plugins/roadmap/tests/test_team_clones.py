"""Two clones of one remote, end to end through the command line: two installations side by side on one trunk,
and one installation alone making the same commits and pushes as before the owner key."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the tests folder is not on the path by itself

from test_roadmap_state import (  # noqa: E402
    MACHINE_VALUES, TRIAGE, _anas_running_alpha, _bens_takeover, _checkout_facts, _file_log_lines, _no_rebase_left,
    _origin_file, _origin_head, _push_state, _without_owner, _write_state_text, as_installation, git, make_team,
    needs_git, rs, run_cli,
)

SOLO_BEFORE = Path(__file__).resolve().parent / "fixtures" / "solo_before"
# the minute the before fixture's Log line was stamped at: the solo test runs the command line at it
FIXTURE_MINUTE = (2026, 12, 12, 15, 35)


def _ok(clone: Path, *args: str) -> dict[str, Any]:
    out = run_cli(clone, *args)
    assert out.returncode == 0, (args, out.stdout, out.stderr)
    return json.loads(out.stdout)


def _refused(clone: Path, *args: str) -> str:
    out = run_cli(clone, *args)
    assert out.returncode == 1, (args, out.stdout, out.stderr)
    return json.loads(out.stdout)["error"]


def _triage(tmp_path: Path, name: str, ids: tuple[str, ...], todo_new: bool = False) -> Path:
    path = tmp_path / f"{name}.json"
    slices = [{"id": i, "title": f"Slice {i}", **({"todo_new": True} if todo_new else {})} for i in ids]
    path.write_text(json.dumps({"concurrency": 2, "slices": slices, "gates": []}), encoding="utf-8")
    return path


def _commit(clone: Path, slug: str, *paths: str) -> None:
    git(clone, "add", *paths)
    git(clone, "commit", "-q", "-m", f"Update roadmap {slug}")


def _show(origin: Path, rel: str) -> str:
    return git(origin, "show", f"main:{rel}")


def _record_pushes(origin: Path) -> Path:
    """A post-receive hook on the bare remote: one line `<old> <new> <ref>` per ref each push updates."""
    record = origin / "pushes.txt"
    hook = origin / "hooks" / "post-receive"
    hook.write_bytes(b'#!/bin/sh\ncat >> "$GIT_DIR/pushes.txt"\n')
    hook.chmod(0o755)
    return record


@needs_git
def test_two_installations_run_side_by_side_on_one_trunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    origin, a, b = make_team(tmp_path)
    alpha_triage = tmp_path / "alpha.json"
    alpha_triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    alpha_ids = [row["id"] for row in TRIAGE["slices"]]

    # 1. Ana opens alpha, installs its rules, commits and pushes
    as_installation(monkeypatch, "ana-pc")
    _ok(a, "init", "alpha", "--home", str(a), "--from", str(alpha_triage))
    _ok(a, "rules", "install")
    _commit(a, "alpha", "CLAUDE.md", "docs/roadmap")
    assert _ok(a, "trunk", "push")["pushed"] is True

    # 2. Ben pulls: no roadmap of his is open here; alpha is Ana's
    as_installation(monkeypatch, "ben-pc")
    git(b, "pull", "-q", "--ff-only", "origin", "main")
    assert _refused(b, "locate") == "no open roadmap in this repository"
    teammates = _ok(b, "teammates")
    assert teammates["trunk"] == "main"
    assert [(r["slug"], r["owner_label"], r["open"]) for r in teammates["roadmaps"]] == [("alpha", "Ana", True)]
    assert teammates["ids"] == alpha_ids

    # 3. Ben's init: one of alpha's slice ids is refused and writes nothing; his own ids are accepted
    clash = _triage(tmp_path, "beta-clash", ("api", "search"))
    error = _refused(b, "init", "beta", "--home", str(b), "--from", str(clash))
    assert error == "slice id api is used by roadmap alpha (Ana): choose another"
    assert not (b / rs.STATE_DIR / "beta.md").exists()
    beta_triage = _triage(tmp_path, "beta", ("search", "export"))
    _ok(b, "init", "beta", "--home", str(b), "--from", str(beta_triage))

    # 4. Ben installs his rules: CLAUDE.md holds both roadmap lines; commit and push
    _ok(b, "rules", "install")
    claude_md = (b / "CLAUDE.md").read_text(encoding="utf-8")
    assert "- Roadmap alpha: state in docs/roadmap/alpha.md;" in claude_md
    assert "- Roadmap beta: state in docs/roadmap/beta.md;" in claude_md
    _commit(b, "beta", "CLAUDE.md", "docs/roadmap")
    assert _ok(b, "trunk", "push")["pushed"] is True

    # 5. Ana writes alpha and its TODOS section, unpushed; Ben adds his TODOS section and pushes first;
    #    Ana's push is rejected and her one commit replayed
    as_installation(monkeypatch, "ana-pc")
    _ok(a, "set", "header", "wave=2")
    _ok(a, "todo", "add", "--from", str(_triage(tmp_path, "alpha-todo", ("api",), todo_new=True)))
    _commit(a, "alpha", "docs/roadmap", "TODOS.md")
    as_installation(monkeypatch, "ben-pc")
    _ok(b, "todo", "add", "--from", str(_triage(tmp_path, "beta-todo", ("search",), todo_new=True)))
    _commit(b, "beta", "docs/roadmap", "TODOS.md")
    assert _ok(b, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    as_installation(monkeypatch, "ana-pc")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}

    # 6. origin holds both state files, each with its own owner, both TODOS sections, and no merge commit
    assert git(origin, "rev-parse", "main") == git(a, "rev-parse", "HEAD")
    alpha = rs.parse_state(_show(origin, "docs/roadmap/alpha.md"))
    beta = rs.parse_state(_show(origin, "docs/roadmap/beta.md"))
    assert rs.owner_of(alpha) == ("ana-pc", "Ana") and alpha.header["wave"] == "2"
    assert rs.owner_of(beta) == ("ben-pc", "Ben")
    todos = _show(origin, "TODOS.md")
    assert "## Roadmap alpha" in todos and "## Roadmap beta" in todos and "<<<<<<<" not in todos
    assert git(origin, "rev-list", "--merges", "main") == ""

    # 7. Ana cannot change Ben's roadmap: refused, his file on her disk unchanged
    beta_on_a = a / rs.STATE_DIR / "beta.md"
    written = beta_on_a.read_bytes()
    assert "roadmap beta belongs to Ben" in _refused(a, "set", "header", "wave=3", "--slug", "beta")
    assert beta_on_a.read_bytes() == written

    # 8. Ben cannot take alpha over while he runs beta here
    as_installation(monkeypatch, "ben-pc")
    git(b, "pull", "-q", "--ff-only", "origin", "main")
    alpha_on_b = (b / rs.STATE_DIR / "alpha.md").read_bytes()
    error = _refused(b, "takeover", "alpha")
    assert error == "this installation already runs roadmap beta here: close it before you take over roadmap alpha"
    assert (b / rs.STATE_DIR / "alpha.md").read_bytes() == alpha_on_b
    assert git(b, "status", "--porcelain") == ""


# the state script run as its command line runs it, with `datetime.now()` pinned at the minute the before
# fixture's Log line was stamped at (as the unit test of that fixture pins it); nothing else of the script changes
PINNED_CLI = (
    "import datetime as _d, runpy, sys\n"
    "class _Pinned(_d.datetime):\n"
    "    @classmethod\n"
    "    def now(cls, tz=None):\n"
    f"        return cls{FIXTURE_MINUTE}.replace(tzinfo=tz)\n"
    "_d.datetime = _Pinned\n"
    "sys.argv = sys.argv[1:]\n"
    "sys.path.insert(0, sys.argv[0].rsplit('/', 1)[0])\n"
    "runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


def _pinned_ok(clone: Path, *args: str) -> dict[str, Any]:
    """`_ok` through this file's own subprocess helper: the script's command line, the clock pinned."""
    out = subprocess.run([sys.executable, "-c", PINNED_CLI, rs.SCRIPT_PATH.as_posix(), *args], cwd=clone,
                         capture_output=True, encoding="utf-8")
    assert out.returncode == 0, (args, out.stdout, out.stderr)
    return json.loads(out.stdout)


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n")


@needs_git
def test_a_solo_roadmap_makes_the_same_commits_and_pushes_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, _b = make_team(tmp_path)
    start = git(origin, "rev-parse", "main")
    pushes = _record_pushes(origin)
    as_installation(monkeypatch, "ana-pc")
    triage = tmp_path / "alpha.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")

    _pinned_ok(a, "init", "alpha", "--home", str(a), "--from", str(triage))
    state_file = a / rs.STATE_DIR / "alpha.md"
    as_written = state_file.read_bytes().decode("utf-8")
    _pinned_ok(a, "rules", "install")
    claude_md = (a / "CLAUDE.md").read_bytes().decode("utf-8")
    _commit(a, "alpha", "CLAUDE.md", "docs/roadmap")
    assert _pinned_ok(a, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    _pinned_ok(a, "set", "header", "wave=2")
    _commit(a, "alpha", "docs/roadmap")
    assert _pinned_ok(a, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}

    # the commits: the same subjects as before, in order, on the local trunk and on origin
    subjects = ["Update roadmap alpha", "Update roadmap alpha", "init"]
    assert git(a, "log", "--format=%s", "main").splitlines() == subjects
    assert git(origin, "log", "--format=%s", "main").splitlines() == subjects
    assert git(origin, "rev-list", "--merges", "main") == ""
    # the pushes origin received, from its post-receive hook: one per trunk push, in order, none forced
    received = [line.split() for line in pushes.read_text(encoding="utf-8").splitlines()]
    assert [(ref, git(origin, "log", "-1", "--format=%s", new)) for _old, new, ref in received] == [
        ("refs/heads/main", "Update roadmap alpha"),
        ("refs/heads/main", "Update roadmap alpha"),
    ]
    assert received[0][0] == start and received[1][0] == received[0][1], "each push starts where the last one ended"
    assert received[1][1] == git(origin, "rev-parse", "main") == git(a, "rev-parse", "HEAD")
    for old, new, _ref in received:  # a fast-forward each: never forced
        assert subprocess.run(["git", "merge-base", "--is-ancestor", old, new], cwd=origin).returncode == 0

    # the state file as init wrote it: the before fixture but for the owner line and the home path
    home = rs.parse_state(as_written).header["home"]
    lines = _lf(as_written).split("\n")
    assert [line for line in lines if line.startswith("owner: ")] == ["owner: ana-pc Ana"]
    without_owner = "\n".join(line for line in lines if not line.startswith("owner: "))
    assert without_owner.replace(home, "$HOME") == _lf((SOLO_BEFORE / "state_alpha.md").read_text(encoding="utf-8"))
    # CLAUDE.md: the before fixture with the home path put in
    assert _lf(claude_md) == _lf((SOLO_BEFORE / "claude_md_install_empty.md").read_text(encoding="utf-8")).replace(
        "$HOME", home)


@needs_git
def test_a_second_setup_behind_origin_keeps_both_claude_md_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Setup step 2: a second installation whose trunk is behind the first one's setup commit brings the trunk up
    to origin before `rules install`, so its rules section holds both roadmaps and its push lands."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    origin, a, b = make_team(tmp_path)
    alpha_triage = tmp_path / "alpha.json"
    alpha_triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    as_installation(monkeypatch, "ana-pc")
    _ok(a, "init", "alpha", "--home", str(a), "--from", str(alpha_triage))
    _ok(a, "rules", "install")
    _commit(a, "alpha", "CLAUDE.md", "docs/roadmap")
    assert _ok(a, "trunk", "push")["pushed"] is True

    as_installation(monkeypatch, "ben-pc")  # Ben has not pulled since Ana's setup commit
    git(b, "fetch", "-q", "origin")
    behind = git(b, "rev-list", "--count", "main..origin/main")
    assert behind == "1" and not (b / "CLAUDE.md").exists()
    _ok(b, "init", "beta", "--home", str(b), "--from", str(_triage(tmp_path, "beta", ("search", "export"))))
    git(b, "fetch", "-q", "origin")  # the text's two commands, as written
    git(b, "merge", "-q", "--ff-only", "origin/main")
    _ok(b, "rules", "install")
    _commit(b, "beta", "CLAUDE.md", "docs/roadmap")
    assert _ok(b, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}

    claude_md = _show(origin, "CLAUDE.md")
    assert claude_md.count("- Roadmap alpha: state in docs/roadmap/alpha.md;") == 1
    assert claude_md.count("- Roadmap beta: state in docs/roadmap/beta.md;") == 1
    assert claude_md.count(rs.TEAM_RULE_LINE) == 1
    assert "<<<<<<<" not in claude_md and ">>>>>>>" not in claude_md
    assert git(origin, "rev-list", "--merges", "main") == ""


@needs_git
def test_a_second_intake_behind_origin_keeps_both_claude_md_and_todos_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Intake beside a teammate brings home's trunk up to origin before `init` and `todo add` write anything, so the
    TODOS.md it leaves uncommitted does not stop setup's fast-forward, and setup's push lands with both roadmaps'
    lines in CLAUDE.md and TODOS.md."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    origin, a, b = make_team(tmp_path)
    alpha_triage = tmp_path / "alpha.json"
    alpha_triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    as_installation(monkeypatch, "ana-pc")
    _ok(a, "init", "alpha", "--home", str(a), "--from", str(alpha_triage))
    _ok(a, "todo", "add", "--from", str(_triage(tmp_path, "alpha-todo", ("api",), todo_new=True)))
    _ok(a, "rules", "install")
    _commit(a, "alpha", "CLAUDE.md", "docs/roadmap", "TODOS.md")
    assert _ok(a, "trunk", "push")["pushed"] is True

    as_installation(monkeypatch, "ben-pc")  # Ben has not pulled since Ana's setup commit
    assert [r["slug"] for r in _ok(b, "teammates", "--fetch")["roadmaps"]] == ["alpha"]  # intake §1 fetches
    assert git(b, "rev-list", "--count", "main..origin/main") == "1"
    git(b, "merge", "-q", "--ff-only", "origin/main")  # intake §4, beside a teammate
    beta_triage = _triage(tmp_path, "beta", ("search", "export"), todo_new=True)
    _ok(b, "init", "beta", "--home", str(b), "--from", str(beta_triage), "--status", "intake")
    _ok(b, "todo", "add", "--from", str(beta_triage))  # intake §7, left uncommitted
    assert "TODOS.md" in git(b, "status", "--porcelain")
    git(b, "fetch", "-q", "origin")  # setup step 2's two commands: nothing new, the merge does nothing
    git(b, "merge", "-q", "--ff-only", "origin/main")
    _ok(b, "rules", "install")
    _commit(b, "beta", "CLAUDE.md", "docs/roadmap", "TODOS.md")  # setup step 9
    assert _ok(b, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}

    claude_md = _show(origin, "CLAUDE.md")
    assert claude_md.count("- Roadmap alpha: state in docs/roadmap/alpha.md;") == 1
    assert claude_md.count("- Roadmap beta: state in docs/roadmap/beta.md;") == 1
    assert claude_md.count(rs.TEAM_RULE_LINE) == 1
    todos = _show(origin, "TODOS.md")
    assert "## Roadmap alpha" in todos and "## Roadmap beta" in todos
    assert subprocess.run(["git", "grep", "-q", "-e", "<<<<<<<", "-e", ">>>>>>>", "main"], cwd=origin).returncode == 1
    assert git(origin, "rev-list", "--merges", "main") == ""
    assert git(b, "status", "--porcelain") == ""


# --------------------------------------------------------------------------
# two machines whose checkouts share one absolute path (devcontainers, Codespaces, two cloud boxes)
# --------------------------------------------------------------------------


def _move(source: Path, target: Path) -> None:
    """Rename a folder; on Windows a process that just let go of it can hold it a moment longer."""
    for attempt in range(50):
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.1)


class _Machines:
    """Ana's clone `a` and Ben's clone `b` as two machines. `shared`: each takes its turn at one absolute path
    (`<tmp>/ws`), renamed into it and parked again under its own name after, so the two keep their own `.git`
    (and marker) at the same path. Otherwise each stays where `make_team` put it."""

    def __init__(self, tmp_path: Path, a: Path, b: Path, shared: bool = True) -> None:
        self.ws = tmp_path / "ws"
        self.parked = {"a": a, "b": b}
        self.shared = shared
        self.here: str | None = None

    def turn(self, monkeypatch: pytest.MonkeyPatch, clone: str, installation: str) -> Path:
        """Run what follows as `installation` in `clone`; its folder."""
        as_installation(monkeypatch, installation)
        if not self.shared:
            return self.parked[clone]
        if self.here != clone:
            if self.here is not None:
                _move(self.ws, self.parked[self.here])
            _move(self.parked[clone], self.ws)
            self.here = clone
        return self.ws


def _anas_running_alpha_at_one_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_Machines, Path]:
    """`_anas_running_alpha` with Ana's clone at the shared path (her home, marker and registry entry name it);
    Ben pulls from his parked clone. Ends as Ben, his clone at the shared path."""
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    ws = machines.turn(monkeypatch, "a", "ana-pc")
    _anas_running_alpha(monkeypatch, ws, b)
    assert rs.marker_read(ws)["home"] == ws.resolve().as_posix()
    return machines, machines.turn(monkeypatch, "b", "ben-pc")


@needs_git
def test_takeover_at_the_same_path_empties_the_old_machines_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    out = run_cli(ws, "takeover", "alpha")
    assert out.returncode == 0, out.stdout + out.stderr
    posix = ws.resolve().as_posix()
    assert json.loads(out.stdout) == {"slug": "alpha", "from": "Ana", "status": "setup", "home": posix}
    state = rs.load_state(ws, "alpha")
    assert state.header["owner"] == "ben-pc Ben" and rs.owner_of(state) == ("ben-pc", "Ben")
    assert state.header["home"] == posix and state.header["home-created"] == "no"
    assert [state.header[key] for key in rs.MACHINE_HEADER_KEYS] == ["", "", "", ""]
    assert rs.MACHINE_HEADER_KEYS == tuple(MACHINE_VALUES)
    for row in state.slices:
        assert (row["worktree"], row["port"], row["lead-id"]) == ("", "", ""), row["id"]
    api = rs.slice_row(state, "api")
    assert (api["branch"], api["pr"]) == ("feature/api", "https://example.invalid/pull/11"), "what origin holds stays"
    assert rs.slice_row(state, "ui")["blocked"] == "", "a pause for a lead of the old machine is dropped"
    assert rs.slice_row(state, "docs")["blocked"] == "the design is not agreed", "a person's block stays"
    assert _file_log_lines(ws / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from ana-pc to ben-pc")
    assert rs.is_mine(state, ws)


def _anas_roadmap_from_before_the_update(machines: _Machines, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Ana opens alpha as a version before the owner key wrote it (no `owner:` line) in her clone, writes her
    marker and registry entry there, commits and pushes. Ends as Ana; her clone's folder."""
    home = machines.turn(monkeypatch, "a", "ana-pc")
    state = rs.init_state("alpha", home, TRIAGE, status="setup", root=home)
    state.path = home / rs.STATE_DIR / "alpha.md"
    _write_state_text(state, _without_owner(rs.render_state(state)))
    rs.track_roadmap(state, home)
    _push_state(home, "alpha")
    return home


@needs_git
def test_a_roadmap_from_before_the_update_is_not_the_teammates_at_the_same_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    _anas_roadmap_from_before_the_update(machines, monkeypatch)
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    path = ws / rs.STATE_DIR / "alpha.md"
    assert "owner:" not in path.read_text(encoding="utf-8") and rs.marker_read(ws) is None
    assert [(item["slug"], item["mine"]) for item in rs.local_roadmaps(ws)] == [("alpha", False)]
    assert _refused(ws, "locate") == "no open roadmap in this repository"
    assert [(r["slug"], r["owner_id"], r["open"]) for r in _ok(ws, "teammates")["roadmaps"]] == [("alpha", "", True)]
    written = path.read_bytes()
    _refused(ws, "set", "header", "wave=2", "--slug", "alpha")
    assert path.read_bytes() == written

    # on Ana's clone it is still hers, and a save adds no owner line
    ws = machines.turn(monkeypatch, "a", "ana-pc")
    assert _ok(ws, "locate")["slug"] == "alpha"
    _ok(ws, "set", "header", "wave=2")
    state = rs.load_state(ws, "alpha")
    assert state.header["wave"] == "2" and state.header["owner"] == ""
    assert "owner:" not in (ws / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8")


def _bens_takeover_landed(machines: _Machines, monkeypatch: pytest.MonkeyPatch, home: Path) -> Path:
    """Ben, in his clone at `home`, takes alpha over, commits and pushes it (`trunk push`); Ana pulls with a
    fast-forward. With apart clones, Ben's folder then leaves Ana's disk, as it is on another machine.
    Ends as Ana; her clone's folder."""
    _bens_takeover(home)
    assert rs.trunk_push(home, "main", "alpha")["pushed"] is True
    if not machines.shared:
        _move(home, home.with_name("bens-machine"))
        machines.parked["b"] = home.with_name("bens-machine")
    ana = machines.turn(monkeypatch, "a", "ana-pc")
    git(ana, "pull", "-q", "--ff-only", "origin", "main")
    return ana


def _taken_from_here_brief(brief: dict[str, Any], session: Path, owner: str = "Ben") -> dict[str, Any]:
    """What `next` tells the machine a roadmap was taken from: none of its own is open, alpha is `owner`'s."""
    return {
        "where": f"No roadmap of yours is open here. Open: alpha ({owner}, being planned).", "todo": [],
        "next": {"command": "/roadmap:intake", "folder": session.resolve().as_posix()},
        "board": {"url": None, "alive": False, "offer": False}, "stale": [], "interrupted": False,
        "maybe_live": False, "resume": None, "home": None, "here": True, "unattended": brief["unattended"],
        "default_mode": brief["default_mode"], "go": True,
        "standing_go": {"on": False, "section": None, "since": None, "spoken": False},
    }


def _told_it_was_taken_over(ana: Path, owner: str = "Ben") -> None:
    """Ana, whose marker names alpha: `next` points at intake and reads only; `locate` says `owner` took it over,
    clears the marker, and then finds no roadmap of hers."""
    brief = rs.next_brief(ana)
    assert brief["where"] != rs.NEXT_LOST_ID.format(slug="alpha", label=owner, home=ana.resolve().as_posix())
    assert brief == _taken_from_here_brief(brief, ana, owner)
    assert rs.marker_read(ana)["slug"] == "alpha", "next reads only"
    with pytest.raises(rs.RoadmapError) as raised:
        rs.locate_roadmap(ana)
    assert str(raised.value) == rs.TAKEN_OVER.format(slug="alpha", label=owner)
    assert rs.marker_read(ana) is None
    with pytest.raises(rs.RoadmapError, match=f"^{rs.NO_ROADMAP}$"):
        rs.locate_roadmap(ana)


@needs_git
@pytest.mark.parametrize("shared", [True, False], ids=["one-path", "apart"])
def test_the_old_machine_at_the_same_path_is_told_it_was_taken_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared: bool,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b, shared)
    ana = machines.turn(monkeypatch, "a", "ana-pc")
    bens = machines.ws if shared else b
    _anas_running_alpha(monkeypatch, ana, b)  # Ben pulls into his clone wherever it waits
    ben = machines.turn(monkeypatch, "b", "ben-pc")
    assert ben == bens
    ana = _bens_takeover_landed(machines, monkeypatch, ben)
    _told_it_was_taken_over(ana)


@needs_git
def test_the_old_machine_at_the_same_path_takes_back_without_the_new_machines_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    _bens_takeover(ws)
    assert rs.trunk_push(ws, "main", "alpha")["pushed"] is True
    state = rs.load_state(ws, "alpha")  # Ben's run writes his own machine's values and pushes them
    rs.apply_set(state, "slice", "api", ["worktree=/ben/worktrees/api", "port=4201", "lead-id=lead-ben"])
    state.header["board-url"] = "http://127.0.0.1:4200"
    rs.save_state(state)
    _push_state(ws, "alpha")
    ws = machines.turn(monkeypatch, "a", "ana-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    assert rs.marker_read(ws)["slug"] == "alpha"  # no locate since: her marker still names it
    out = run_cli(ws, "takeover", "alpha")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"slug": "alpha", "from": "Ben", "status": "setup", "home": ws.resolve().as_posix()}
    state = rs.load_state(ws, "alpha")
    assert rs.owner_of(state) == ("ana-pc", "Ana")
    assert [state.header[key] for key in rs.MACHINE_HEADER_KEYS] == ["", "", "", ""]
    for row in state.slices:
        assert (row["worktree"], row["port"], row["lead-id"]) == ("", "", ""), row["id"]
    assert rs.slice_row(state, "api")["branch"] == "feature/api"
    assert _file_log_lines(ws / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from ben-pc to ana-pc")


@needs_git
def test_the_old_machine_at_the_same_path_of_a_roadmap_from_before_the_update_is_told_it_was_taken_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    _anas_roadmap_from_before_the_update(machines, monkeypatch)
    assert [entry["slug"] for entry in rs.registry_list()] == ["alpha"]
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    ana = _bens_takeover_landed(machines, monkeypatch, ws)
    assert _file_log_lines(ana / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from none to ben-pc")
    _told_it_was_taken_over(ana)


@needs_git
@pytest.mark.parametrize("shared", [True, False], ids=["one-path", "apart"])
def test_a_lost_id_after_a_takeover_from_before_the_update_keeps_its_worktrees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared: bool,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b, shared)
    _anas_roadmap_from_before_the_update(machines, monkeypatch)
    ben = machines.turn(monkeypatch, "b", "ben-pc")
    git(ben, "pull", "-q", "--ff-only", "origin", "main")
    _bens_takeover(ben)
    assert rs.trunk_push(ben, "main", "alpha")["pushed"] is True
    state = rs.load_state(ben, "alpha")
    rs.apply_set(state, "slice", "api", ["worktree=/ben/worktrees/api", "port=4201", "lead-id=lead-ben"])
    rs.save_state(state)
    before = rs.load_state(ben, "alpha")
    path = ben / rs.STATE_DIR / "alpha.md"
    written = path.read_bytes()
    ben = machines.turn(monkeypatch, "b", "ben-pc-again")  # Ben's data folder was removed: a new id, no registry
    posix = ben.resolve().as_posix()
    brief = rs.next_brief(ben)
    assert brief["where"] == rs.NEXT_LOST_ID.format(slug="alpha", label="Ben", home=posix)
    assert brief["next"] is None and brief["resume"] is None and brief["go"] is False
    assert path.read_bytes() == written and rs.marker_read(ben)["slug"] == "alpha"
    assert rs.takeover(ben, "alpha", False) == {"slug": "alpha", "from": "Ben", "status": "setup", "home": posix}
    after = rs.load_state(ben, "alpha")
    assert after.header["owner"] == "ben-pc-again Ben"
    assert {k: v for k, v in after.header.items() if k != "owner"} == {k: v for k, v in before.header.items() if k != "owner"}
    assert after.slices == before.slices and rs.slice_row(after, "api")["worktree"] == "/ben/worktrees/api"
    assert _file_log_lines(path)[-1].endswith(" takeover: from ben-pc to ben-pc-again")


# --------------------------------------------------------------------------
# a roadmap from before the update, alone: closed, or open with its marker gone
# --------------------------------------------------------------------------


def _solo_roadmap_from_before_the_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> Path:
    """Ana alone: alpha as a version before the owner key wrote it, at `status`, tracked (marker and registry
    entry), committed and pushed. Her clone."""
    _origin, a, _b = make_team(tmp_path)
    as_installation(monkeypatch, "ana-pc")
    state = rs.init_state("alpha", a, TRIAGE, root=a)
    state.header["status"] = status
    state.path = a / rs.STATE_DIR / "alpha.md"
    _write_state_text(state, _without_owner(rs.render_state(state)))
    rs.track_roadmap(state, a)
    _push_state(a, "alpha")
    return a


@needs_git
def test_a_closed_roadmap_from_before_the_update_stays_its_clones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    a = _solo_roadmap_from_before_the_update(tmp_path, monkeypatch, "released")
    rs.marker_clear(a, "alpha")  # as /roadmap:done leaves it: no marker, no registry entry
    assert rs.marker_read(a) is None and rs.registry_list() == []
    brief = rs.next_brief(a)
    assert brief["where"] == "Roadmap alpha is closed. No roadmap is open in this repository."
    assert brief["next"] == {"command": "/roadmap:intake", "folder": a.resolve().as_posix()}
    state = rs.load_state(a, "alpha")
    assert state.header["status"] == "released" and state.header["owner"] == ""


@needs_git
def test_an_open_roadmap_from_before_the_update_without_its_marker_stays_its_installations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    a = _solo_roadmap_from_before_the_update(tmp_path, monkeypatch, "setup")
    git(a, "config", "--unset", "roadmap.open")
    assert rs.marker_read(a) is None and [entry["slug"] for entry in rs.registry_list()] == ["alpha"]
    assert [(item["slug"], item["mine"]) for item in rs.local_roadmaps(a)] == [("alpha", True)]
    assert _ok(a, "locate")["slug"] == "alpha"
    _ok(a, "set", "header", "wave=2")
    state = rs.load_state(a, "alpha")
    assert state.header["wave"] == "2" and state.header["owner"] == ""
    assert "owner:" not in (a / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# a roadmap taken over twice: Ana to Ben to Cara, all at one path
# --------------------------------------------------------------------------


def _alpha_taken_twice_at_one_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Ana runs alpha at the shared path; Ben takes it over there and pushes; Cara, a third clone at the same path,
    takes it over from Ben, writes her machine's values and pushes; Ana pulls. Ends as Ana, her marker still naming
    alpha; the shared path."""
    machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    _bens_takeover(ws)
    assert rs.trunk_push(ws, "main", "alpha")["pushed"] is True
    c = tmp_path / "c"
    subprocess.run(["git", "clone", "-q", "-c", "core.autocrlf=false", str(tmp_path / "origin.git"), str(c)],
                   check=True, capture_output=True)
    cara = "Cara"
    git(c, "config", "user.name", cara)
    git(c, "config", "user.email", f"{cara.lower()}@example.invalid")
    machines.parked["c"] = c
    ws = machines.turn(monkeypatch, "c", "cara-pc")
    assert rs.takeover(ws, "alpha", False)["from"] == "Ben"
    state = rs.load_state(ws, "alpha")
    rs.apply_set(state, "slice", "api", ["worktree=/cara/worktrees/api", "port=4301", "lead-id=lead-cara"])
    state.header["board-url"] = "http://127.0.0.1:4300"
    rs.save_state(state)
    _push_state(ws, "alpha")
    ws = machines.turn(monkeypatch, "a", "ana-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    assert _file_log_lines(ws / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from ben-pc to cara-pc")
    assert rs.marker_read(ws)["slug"] == "alpha"
    return ws


@needs_git
def test_the_first_machine_at_the_same_path_is_told_a_roadmap_taken_twice_was_taken_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    ana = _alpha_taken_twice_at_one_path(tmp_path, monkeypatch)
    _told_it_was_taken_over(ana, "Cara")


@needs_git
def test_the_first_machine_at_the_same_path_takes_back_a_roadmap_taken_twice_without_the_last_machines_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    ws = _alpha_taken_twice_at_one_path(tmp_path, monkeypatch)
    assert rs.takeover(ws, "alpha", False)["from"] == "Cara"
    state = rs.load_state(ws, "alpha")
    assert rs.owner_of(state) == ("ana-pc", "Ana")
    assert [state.header[key] for key in rs.MACHINE_HEADER_KEYS] == ["", "", "", ""]
    for row in state.slices:
        assert (row["worktree"], row["port"], row["lead-id"]) == ("", "", ""), row["id"]
    assert _file_log_lines(ws / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from cara-pc to ana-pc")


# --------------------------------------------------------------------------
# a rejected push whose only conflict is CLAUDE.md's Roadmap sessions section: the replay settles it
# --------------------------------------------------------------------------

# a project CLAUDE.md of twenty lines outside the section, for the tests that edit far-apart lines of it
NUMBERED = "# Project\n\n" + "".join(f"line {n}\n" for n in range(1, 21))


def _with_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)


def _origin_bytes(origin: Path, rel: str) -> bytes:
    return subprocess.run(["git", "show", f"main:{rel}"], cwd=origin, capture_output=True, check=True).stdout


def _seed(a: Path, b: Path, rel: str, data: bytes) -> None:
    """Ana commits and pushes `rel` with these bytes; Ben pulls it."""
    (a / rel).write_bytes(data)
    git(a, "add", rel)
    git(a, "commit", "-q", "-m", f"Add {rel}")
    git(a, "push", "-q", "origin", "main")
    git(b, "pull", "-q", "--ff-only", "origin", "main")


def _replace(clone: Path, rel: str, old: str, new: str) -> None:
    """Replace `old` once in the file `rel`, its bytes otherwise as they are."""
    path = clone / rel
    data = path.read_bytes().decode("utf-8")
    assert data.count(old) == 1, (rel, old)
    path.write_bytes(data.replace(old, new).encode("utf-8"))


def _both_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, a: Path, b: Path,
                  ana: Callable[[Path], None] | None = None, ben: Callable[[Path], None] | None = None) -> None:
    """Ana opens alpha, installs its rules and runs `ana`, committed and not pushed; Ben opens beta, installs its rules
    and runs `ben`, committed and pushed first. Ends as Ana, her push not yet made."""
    for clone, who, slug, ids, more in ((a, "ana-pc", "alpha", ("api", "ui"), ana),
                                        (b, "ben-pc", "beta", ("search", "export"), ben)):
        as_installation(monkeypatch, who)
        _ok(clone, "init", slug, "--home", str(clone), "--from", str(_triage(tmp_path, slug, ids)))
        _ok(clone, "rules", "install")
        if more is not None:
            more(clone)
        _commit(clone, slug, ".")
    assert _ok(b, "trunk", "push")["pushed"] is True
    as_installation(monkeypatch, "ana-pc")


def _home_of(origin: Path, slug: str) -> str:
    return rs.parse_state(_show(origin, f"{rs.STATE_DIR}/{slug}.md")).header["home"]


def _section_lines(text: str) -> list[str]:
    """The non-blank lines of the Roadmap sessions section."""
    span = rs.rules_find(text)
    assert span is not None, text
    return [line for line in text.splitlines()[span[0]:span[1]] if line.strip()]


def _settled(origin: Path, a: Path, slugs: tuple[str, ...] = ("alpha", "beta")) -> str:
    """Ana's push landed with no merge commit, no conflict marker on origin, and Ana's checkout clean at origin's
    head, her CLAUDE.md as origin holds it. Each slug's line is in the section once, with no drift for its roadmap.
    Returns origin's CLAUDE.md, line ends made `\\n`."""
    assert _origin_head(origin) == git(a, "rev-parse", "HEAD")
    assert git(origin, "rev-list", "--merges", "main") == ""
    assert subprocess.run(["git", "grep", "-q", "-e", "<<<<<<<", "-e", ">>>>>>>", "main"], cwd=origin).returncode == 1
    assert git(a, "status", "--porcelain") == ""
    _no_rebase_left(a)
    raw = _origin_bytes(origin, "CLAUDE.md")
    assert (a / "CLAUDE.md").read_bytes() == raw
    text = _lf(raw.decode("utf-8"))
    assert text.count(rs.RULES_HEADING) == 1
    for slug in slugs:
        assert text.count(f"- Roadmap {slug}: state in docs/roadmap/{slug}.md;") == 1, slug
        assert rs.rules_check(text, slug, _home_of(origin, slug))["drift"] == [], slug
    return text


def _refused_as_it_was(origin: Path, a: Path, error: str) -> None:
    """Ana's push is refused with `error`; her checkout, CLAUDE.md's bytes and origin as they were, no rebase left,
    the state file's lock free."""
    facts = _checkout_facts(a)
    claude_md = (a / "CLAUDE.md").read_bytes()
    pushed = _origin_head(origin)
    assert _refused(a, "trunk", "push") == error
    assert _checkout_facts(a) == facts, "branch head, index and working tree as before"
    assert (a / "CLAUDE.md").read_bytes() == claude_md
    _no_rebase_left(a)
    assert _origin_head(origin) == pushed, "nothing was pushed"
    probe = os.open(str(rs._state_lock_path(a / rs.STATE_DIR / "alpha.md")), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        rs._lock_file(probe, "probe", wait=0)  # the lock is free
        rs._unlock_file(probe)
    finally:
        os.close(probe)


@needs_git
def test_a_replay_settles_two_first_roadmaps_rules_sections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No CLAUDE.md at the start: both machines add it (git's add/add). The replay keeps both roadmaps' lines."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _both_install(tmp_path, monkeypatch, a, b)
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    assert text.count(rs.TEAM_RULE_LINE) == 1


@needs_git
def test_a_replay_settles_two_installs_beside_an_existing_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Origin's CLAUDE.md holds project text before and after the section, and a third roadmap's line."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    before, after = "# Project\n\nIntro text.\n\n", "\n## Build\n\nRun the tests.\n"
    _seed(a, b, "CLAUDE.md", (before + rs.rules_render("gamma", "~/gamma") + after).encode("utf-8"))
    _both_install(tmp_path, monkeypatch, a, b)
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    assert text.count("- Roadmap gamma: state in docs/roadmap/gamma.md; home is ~/gamma.") == 1
    assert text.count(rs.TEAM_RULE_LINE) == 1
    assert text.startswith(before + rs.RULES_HEADING + "\n") and text.endswith(after)


@needs_git
def test_a_replay_settles_two_retires(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Origin holds both lines and the team line; Ben retires beta and pushes first, Ana's commit retires alpha."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    for clone, who, slug, ids in ((a, "ana-pc", "alpha", ("api", "ui")), (b, "ben-pc", "beta", ("search", "export"))):
        as_installation(monkeypatch, who)
        git(clone, "pull", "-q", "--ff-only", "origin", "main")
        _ok(clone, "init", slug, "--home", str(clone), "--from", str(_triage(tmp_path, slug, ids)))
        _ok(clone, "rules", "install")
        _commit(clone, slug, "CLAUDE.md", "docs/roadmap")
        assert _ok(clone, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    as_installation(monkeypatch, "ana-pc")
    git(a, "pull", "-q", "--ff-only", "origin", "main")
    assert _section_lines(_lf((a / "CLAUDE.md").read_text(encoding="utf-8"))).count(rs.TEAM_RULE_LINE) == 1
    _ok(a, "rules", "retire")
    _commit(a, "alpha", "CLAUDE.md", "docs/roadmap")
    as_installation(monkeypatch, "ben-pc")
    _ok(b, "rules", "retire")
    _commit(b, "beta", "CLAUDE.md", "docs/roadmap")
    assert _ok(b, "trunk", "push")["pushed"] is True
    as_installation(monkeypatch, "ana-pc")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a, slugs=())
    permanent = [line for line in rs.rules_render("alpha", "~").splitlines() if rs.PERMANENT_MARK in line]
    assert _section_lines(text) == [rs.RULES_HEADING, *permanent]
    assert rs.TEAM_RULE_LINE not in text and "- Roadmap " not in text


@needs_git
def test_a_replay_settles_the_section_beside_clean_edits_outside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each side also edits a different line outside the section, far apart, in the same commit."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _seed(a, b, "CLAUDE.md", NUMBERED.encode("utf-8"))
    _both_install(tmp_path, monkeypatch, a, b,
                  ana=lambda clone: _replace(clone, "CLAUDE.md", "line 3\n", "line 3 from Ana\n"),
                  ben=lambda clone: _replace(clone, "CLAUDE.md", "line 12\n", "line 12 from Ben\n"))
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    assert "\nline 3 from Ana\n" in text and "\nline 12 from Ben\n" in text
    assert text.startswith(NUMBERED.replace("line 3\n", "line 3 from Ana\n").replace("line 12\n", "line 12 from Ben\n"))


@needs_git
def test_a_replay_still_stops_on_a_conflict_outside_the_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _seed(a, b, "CLAUDE.md", NUMBERED.encode("utf-8"))
    _both_install(tmp_path, monkeypatch, a, b,
                  ana=lambda clone: _replace(clone, "CLAUDE.md", "line 5\n", "line 5 from Ana\n"),
                  ben=lambda clone: _replace(clone, "CLAUDE.md", "line 5\n", "line 5 from Ben\n"))
    _refused_as_it_was(origin, a, "cannot replay onto origin/main: conflict in CLAUDE.md")


@needs_git
def test_a_replay_still_stops_when_a_second_path_conflicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The section conflict is settled and staged first (CLAUDE.md sorts before README.md); README.md's conflict then
    stops the replay, and the abort puts everything back."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _both_install(tmp_path, monkeypatch, a, b,
                  ana=lambda clone: (clone / "README.md").write_bytes(b"hi from Ana\n"),
                  ben=lambda clone: (clone / "README.md").write_bytes(b"hi from Ben\n"))
    settled: list[bool] = []
    real = rs._resolve_rules_conflict

    def recorder(*args: Any) -> bool:
        settled.append(real(*args))
        return settled[-1]

    monkeypatch.setattr(rs, "_resolve_rules_conflict", recorder)
    facts = _checkout_facts(a)
    pushed = _origin_head(origin)
    with pytest.raises(rs.RoadmapError) as raised:
        rs.trunk_push(a, "main", "alpha")
    assert str(raised.value) == "cannot replay onto origin/main: conflict in CLAUDE.md, README.md"
    assert settled == [True], "CLAUDE.md was settled and staged before README.md stopped the replay"
    assert _checkout_facts(a) == facts, "branch head, index and working tree as before"
    assert (a / "README.md").read_bytes() == b"hi from Ana\n"
    _no_rebase_left(a)
    assert _origin_head(origin) == pushed, "nothing was pushed"


@needs_git
def test_a_replay_still_stops_on_a_hand_edit_inside_the_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana's commit also adds a line of her own inside the section: rebuilt from origin's side, it would be lost."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _both_install(tmp_path, monkeypatch, a, b,
                  ana=lambda clone: _replace(clone, "CLAUDE.md", rs.RULES_HEADING + "\n",
                                             rs.RULES_HEADING + "\n- Ana's own note.\n"))
    _refused_as_it_was(origin, a, "cannot replay onto origin/main: conflict in CLAUDE.md")


@needs_git
def test_a_replay_still_stops_when_origins_section_holds_lines_the_rules_do_not_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ben's commit also adds lines directly under the section, with no blank line between: they are in the section,
    and the rebuild would drop them."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    tail = b"<!-- a block -->\nText directly under the section.\n<!-- /a block -->\n"
    _both_install(tmp_path, monkeypatch, a, b,
                  ben=lambda clone: (clone / "CLAUDE.md").write_bytes((clone / "CLAUDE.md").read_bytes() + tail))
    _refused_as_it_was(origin, a, "cannot replay onto origin/main: conflict in CLAUDE.md")


@needs_git
def test_a_replay_keeps_crlf_line_ends_of_claude_md(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _seed(a, b, "CLAUDE.md", b"# Project\r\n\r\nText.\r\n")
    _both_install(tmp_path, monkeypatch, a, b)
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    raw = _origin_bytes(origin, "CLAUDE.md")
    assert raw.startswith(b"# Project\r\n\r\nText.\r\n\r\n## Roadmap sessions\r\n")
    assert raw.count(b"\n") == raw.count(b"\r\n"), "no line ends but CRLF"
    assert text.count(rs.TEAM_RULE_LINE) == 1


# --------------------------------------------------------------------------
# the replay beside the repo wiki's pointer block, which `wiki init` writes after the section: a blank line, the block
# --------------------------------------------------------------------------


def _wiki_init() -> Any:
    """The roadwiki plugin's `wiki_init.py`, loaded from its file: its `apply_pointer_block` and `POINTER_BLOCK`."""
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "roadwiki" / "scripts" / "wiki_init.py"
    spec = importlib.util.spec_from_file_location("roadwiki_wiki_init", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


WIKI = _wiki_init()


def _pointer_back(clone: Path) -> None:
    """Write the pointer block into CLAUDE.md as `wiki init` does (`apply_pointer_block`)."""
    path = clone / "CLAUDE.md"
    path.write_bytes(WIKI.apply_pointer_block(path.read_bytes().decode("utf-8")).encode("utf-8"))


def _without_block(text: str) -> str:
    """`text` before the pointer block `apply_pointer_block` appended (a blank line, then the block)."""
    assert text.endswith("\n" + WIKI.POINTER_BLOCK), text
    return text[:-len("\n" + WIKI.POINTER_BLOCK)]


def _block_once(text: str) -> None:
    assert text.count(WIKI.POINTER_BLOCK) == 1 and text.count(WIKI.OPEN_MARKER) == 1, text


@needs_git
def test_a_replay_settles_two_installs_beside_the_wiki_pointer_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Origin holds project text, the section with an earlier roadmap's line, then the pointer block. Each side installs
    its rules and puts the block back as `wiki init` writes it. The result is what installing both, then writing the
    block, leaves: the same blank lines."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    before = "# Project\n\nIntro text.\n\n" + rs.rules_render("gamma", "~/gamma")
    _seed(a, b, "CLAUDE.md", WIKI.apply_pointer_block(before).encode("utf-8"))
    _both_install(tmp_path, monkeypatch, a, b, ana=_pointer_back, ben=_pointer_back)
    bens = _lf(_origin_bytes(origin, "CLAUDE.md").decode("utf-8"))
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    assert text.count("- Roadmap gamma: state in docs/roadmap/gamma.md; home is ~/gamma.") == 1
    assert text.count(rs.TEAM_RULE_LINE) == 1
    _block_once(text)
    assert text == WIKI.apply_pointer_block(rs.rules_install(_without_block(bens), "alpha", _home_of(origin, "alpha")))


@needs_git
def test_a_replay_settles_two_first_roadmaps_each_with_the_pointer_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No CLAUDE.md at the start; each side writes the section, a blank line and the pointer block (git's add/add)."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _both_install(tmp_path, monkeypatch, a, b, ana=_pointer_back, ben=_pointer_back)
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    assert text.count(rs.TEAM_RULE_LINE) == 1
    _block_once(text)
    homes = {slug: _home_of(origin, slug) for slug in ("alpha", "beta")}
    assert text == WIKI.apply_pointer_block(
        rs.rules_install(rs.rules_install("", "beta", homes["beta"]), "alpha", homes["alpha"]))


@needs_git
def test_a_replay_settles_two_retires_beside_the_pointer_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Origin holds both lines, the team line and the pointer block; Ben retires beta and pushes first, Ana's commit
    retires alpha. The block stays."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    for clone, who, slug, ids in ((a, "ana-pc", "alpha", ("api", "ui")), (b, "ben-pc", "beta", ("search", "export"))):
        as_installation(monkeypatch, who)
        git(clone, "pull", "-q", "--ff-only", "origin", "main")
        _ok(clone, "init", slug, "--home", str(clone), "--from", str(_triage(tmp_path, slug, ids)))
        _ok(clone, "rules", "install")
        _pointer_back(clone)
        _commit(clone, slug, "CLAUDE.md", "docs/roadmap")
        assert _ok(clone, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    as_installation(monkeypatch, "ana-pc")
    git(a, "pull", "-q", "--ff-only", "origin", "main")
    both = _lf((a / "CLAUDE.md").read_text(encoding="utf-8"))
    assert both.count(rs.TEAM_RULE_LINE) == 1
    _block_once(both)
    _ok(a, "rules", "retire")
    _commit(a, "alpha", "CLAUDE.md", "docs/roadmap")
    as_installation(monkeypatch, "ben-pc")
    _ok(b, "rules", "retire")
    _commit(b, "beta", "CLAUDE.md", "docs/roadmap")
    assert _ok(b, "trunk", "push")["pushed"] is True
    as_installation(monkeypatch, "ana-pc")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a, slugs=())
    _block_once(text)
    permanent = [line for line in rs.rules_render("alpha", "~").splitlines() if rs.PERMANENT_MARK in line]
    assert _section_lines(_without_block(text)) == [rs.RULES_HEADING, *permanent]
    assert rs.TEAM_RULE_LINE not in text and "- Roadmap " not in text
    assert text == WIKI.apply_pointer_block(rs.rules_retire(rs.rules_retire(_without_block(both), "beta"), "alpha"))


@needs_git
def test_a_replay_stops_when_only_the_replayed_side_adds_the_pointer_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stated limit: both sides add CLAUDE.md, and only Ana's has the pointer block. Outside the section one side
    added text the other did not, from an empty base: `git merge-file` conflicts, and the replay stops."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    _both_install(tmp_path, monkeypatch, a, b, ana=_pointer_back)
    _refused_as_it_was(origin, a, "cannot replay onto origin/main: conflict in CLAUDE.md")


# --------------------------------------------------------------------------
# a takeover replayed over a change the old machine pushed in between: the taker keeps none of its machine values
# --------------------------------------------------------------------------

BELOW = ("export", "search", "billing")


def _alpha_with_rows_below(monkeypatch: pytest.MonkeyPatch, a: Path, b: Path) -> None:
    """`_anas_running_alpha`, then Ana adds the slices `BELOW` under docs, machine cells empty, and pushes; Ben pulls.
    Ben's takeover rewrites the rows of api and ui. docs, just under ui, stays as it is: git takes a change on the
    line next to the other side's change for a conflict, so only a change to the rows under docs merges cleanly with
    his. Ends as Ben."""
    _anas_running_alpha(monkeypatch, a, b)
    as_installation(monkeypatch, "ana-pc")
    state = rs.load_state(a, "alpha")
    rows, _gates = rs._triage_rows({"slices": [{"id": ident, "title": f"Slice {ident}"} for ident in BELOW]})
    state.slices.extend(rows)
    rs.save_state(state)
    _commit(a, "alpha", "docs/roadmap")
    assert _ok(a, "trunk", "push")["pushed"] is True
    as_installation(monkeypatch, "ben-pc")
    git(b, "pull", "-q", "--ff-only", "origin", "main")
    git(b, "branch", "-q", "--set-upstream-to=origin/main", "main")  # as in any clone of a pushed trunk


def _bens_cli_takeover(b: Path) -> None:
    """The skill's §4 in b, as Ben: `takeover alpha`, then its commit; nothing pushed."""
    out = run_cli(b, "takeover", "alpha")
    assert out.returncode == 0, out.stdout + out.stderr
    _commit(b, "alpha", "docs/roadmap")


def _anas_change(monkeypatch: pytest.MonkeyPatch, a: Path, line: str, header: dict[str, str] | None = None,
                 rows: dict[str, list[str]] | None = None, added: dict[str, list[str]] | None = None) -> str:
    """As Ana, still running alpha: the header values `header`, the `set` pairs `rows` per slice, the slices `added`
    (each with its pairs) and one Log line `line`, committed and pushed with `trunk push`. Returns origin's head.
    Ends as Ben."""
    as_installation(monkeypatch, "ana-pc")
    state = rs.load_state(a, "alpha")
    state.header.update(header or {})
    if added:
        new, _gates = rs._triage_rows({"slices": [{"id": ident, "title": f"Slice {ident}"} for ident in added]})
        state.slices.extend(new)
    for ident, pairs in {**(added or {}), **(rows or {})}.items():
        rs.apply_set(state, "slice", ident, pairs)
    rs.append_log(state, line)
    rs.save_state(state)
    _commit(a, "alpha", "docs/roadmap")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    as_installation(monkeypatch, "ben-pc")
    return git(a, "rev-parse", "HEAD")


def _bens_push_lands(origin: Path, b: Path, anas: str, anas_line: str, taken_from: str = "ana-pc",
                     after: tuple[str, ...] = ()) -> rs.State:
    """Ben's `trunk push` replays his one takeover commit onto Ana's head `anas` and lands: origin and his checkout
    hold one file, owned by Ben, with no value of Ana's machine, Ana's Log line before his one `takeover:` line
    (`taken_from` the id it names), then the Log lines `after`, the last ones."""
    out = run_cli(b, "trunk", "push")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"pushed": True, "replayed": 1, "recompile": False}
    text = _origin_file(origin, "docs/roadmap/alpha.md")
    assert "<<<<<<<" not in text and ">>>>>>>" not in text and "=======" not in text.split("\n")
    landed = rs.parse_state(text)
    assert rs.owner_of(landed) == ("ben-pc", "Ben") and landed.header["home"] == b.resolve().as_posix()
    assert {key: landed.header[key] for key in rs.MACHINE_HEADER_KEYS} == dict.fromkeys(rs.MACHINE_HEADER_KEYS, "")
    machine = {row["id"]: [row[column] for column in rs.MACHINE_SLICE_COLUMNS] for row in landed.slices}
    assert machine == {ident: ["", "", ""] for ident in machine}, "no worktree, port or lead id of Ana's machine"
    logged = rs._raw_log_lines(landed.sections["Log"])
    texts = [line.split(" ", 3)[-1] for line in logged]
    assert sum(text.startswith("takeover:") for text in texts) == 1
    at = texts.index(f"takeover: from {taken_from} to ben-pc")
    assert texts[at + 1:] == list(after)
    assert anas_line in texts[:at], "Ana's Log line kept, before Ben's"
    assert (b / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8") == text
    assert _origin_head(origin) == git(b, "rev-parse", "HEAD") and git(origin, "rev-list", "--merges", "main") == ""
    assert git(b, "rev-list", "--count", f"{anas}..HEAD") == "1" and git(b, "rev-parse", "HEAD~1") == anas
    _no_rebase_left(b)
    assert git(b, "status", "--porcelain") == ""
    return landed


def _bens_push_stops(origin: Path, b: Path) -> None:
    """Ben's `trunk push` stops on his own state file and touches nothing; the skill's undo checks still pass."""
    facts = _checkout_facts(b)
    written = (b / rs.STATE_DIR / "alpha.md").read_bytes()
    pushed = _origin_head(origin)
    out = run_cli(b, "trunk", "push")
    assert out.returncode == 1, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"error": "cannot replay onto origin/main: conflict in docs/roadmap/alpha.md"}
    assert _checkout_facts(b) == facts and (b / rs.STATE_DIR / "alpha.md").read_bytes() == written
    assert _origin_head(origin) == pushed
    _no_rebase_left(b)
    # §4 step 1: HEAD is the takeover commit just made, the one commit origin lacks
    assert git(b, "log", "-1", "--format=%s") == "Update roadmap alpha"
    assert git(b, "rev-list", "--count", "origin/main..HEAD") == "1"


@needs_git
def test_a_takeover_replayed_over_the_old_machines_dispatch_keeps_none_of_its_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After Ben's pull, Ana's run dispatched export, a row Ben's takeover did not change: its worktree, port and lead
    id merge cleanly with his commit. His replayed takeover holds none of them."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "export dispatched",
                        rows={"export": ["worktree=/old/worktrees/a/export", "port=4102", "lead-id=lead-export"]})
    landed = _bens_push_lands(origin, b, anas, "export dispatched")
    assert rs.slice_row(landed, "docs")["blocked"] == "the design is not agreed"
    assert not any(line.endswith(" go: off") for line in rs._raw_log_lines(landed.sections["Log"])), "no go was on"


@needs_git
def test_a_takeover_replayed_over_the_old_machines_board_keeps_none_of_its_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana had stopped her board before Ben's pull (the header's machine keys empty); after it she started it again
    and set her integration worktree. Ben's takeover did not change those lines: they merge cleanly with his commit,
    and his replayed takeover holds none of them."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _anas_change(monkeypatch, a, "board stopped", header=dict.fromkeys(rs.MACHINE_HEADER_KEYS, ""))
    git(b, "pull", "-q", "--ff-only")
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "board started", header=MACHINE_VALUES)
    _bens_push_lands(origin, b, anas, "board started")


@needs_git
def test_a_takeover_replayed_over_the_old_machines_change_keeps_what_is_not_a_machine_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After Ben's pull Ana opened export's pull request, blocked search on a person's word and paused billing. The
    pull request, its branch and the block stay; the pause waits for a lead of Ana's machine and goes."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "export in review", rows={
        "export": ["branch=feature/export", "pr=https://example.invalid/pull/21", "worktree=/old/worktrees/a/export"],
        "search": ["blocked=waiting for the legal review"],
        "billing": [f"blocked={rs.PAUSE_SLOT_TEXT}"],
    })
    landed = _bens_push_lands(origin, b, anas, "export in review")
    export = rs.slice_row(landed, "export")
    assert (export["branch"], export["pr"]) == ("feature/export", "https://example.invalid/pull/21")
    assert rs.slice_row(landed, "search")["blocked"] == "waiting for the legal review"
    assert rs.slice_row(landed, "billing")["blocked"] == "", "a pause of Ana's machine is dropped"
    assert rs.slice_row(landed, "docs")["blocked"] == "the design is not agreed"
    api = rs.slice_row(landed, "api")
    assert (api["branch"], api["pr"]) == ("feature/api", "https://example.invalid/pull/11")


@needs_git
def test_a_takeover_replayed_over_a_slice_the_old_machine_added_empties_its_machine_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After Ben's pull Ana added the slice late and dispatched it at once: the row stays, without her worktree, port,
    lead id or pause."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "late added", added={
        "late": ["worktree=/old/worktrees/a/late", "port=4105", "lead-id=lead-late", "branch=feature/late",
                 f"blocked={rs.PAUSE_SLOT_TEXT}"],
    })
    landed = _bens_push_lands(origin, b, anas, "late added")
    late = rs.slice_row(landed, "late")
    assert (late["title"], late["branch"], late["blocked"]) == ("Slice late", "feature/late", "")
    assert [row["id"] for row in landed.slices] == ["api", "ui", "docs", *BELOW, "late"]


@needs_git
def test_a_takeover_redone_after_a_conflict_lands_over_a_clean_change_without_the_old_machines_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The skill's undo-and-retry (§4), then a clean change of Ana's before the second push: Ben's first push stops on
    a row both changed; the skill's commands undo his commit and take over again; Ana dispatches export, a row the
    second takeover did not change; Ben's second push lands with none of her machine values."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    first = _anas_change(monkeypatch, a, "api in review again", rows={"api": ["pr=https://example.invalid/pull/12"]})
    _bens_push_stops(origin, b)
    git(b, "reset", "-q", "--keep", "HEAD~1")
    git(b, "pull", "-q", "--ff-only")
    assert git(b, "rev-parse", "HEAD") == first
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "export dispatched",
                        rows={"export": ["worktree=/old/worktrees/a/export", "port=4102", "lead-id=lead-export"]})
    landed = _bens_push_lands(origin, b, anas, "export dispatched")
    assert rs.slice_row(landed, "api")["pr"] == "https://example.invalid/pull/12"
    assert any(line.endswith(" api in review again") for line in rs._raw_log_lines(landed.sections["Log"]))


@needs_git
def test_a_takeover_that_loses_twice_stays_undoable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As the retry above, but Ana's second change again touches a row the takeover changed: Ben's second push stops
    the same way, the skill's checks still pass, and its undo leaves nothing unpushed."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    _anas_change(monkeypatch, a, "api in review again", rows={"api": ["pr=https://example.invalid/pull/12"]})
    _bens_push_stops(origin, b)
    git(b, "reset", "-q", "--keep", "HEAD~1")
    git(b, "pull", "-q", "--ff-only")
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "api in review once more", rows={"api": ["pr=https://example.invalid/pull/13"]})
    _bens_push_stops(origin, b)
    git(b, "reset", "-q", "--keep", "HEAD~1")
    assert git(b, "rev-list", "--count", "origin/main..HEAD") == "0"
    assert git(b, "rev-parse", "HEAD") != anas and _origin_head(origin) == anas


@needs_git
def test_a_takeover_on_the_machine_that_holds_the_home_keeps_its_values_over_a_clean_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana's id is lost on the machine that holds the home: her takeover there keeps every worktree. Before she
    pushes it, her second clone, still under the old id, changes api's port and docs' lead id and pushes. The replay
    keeps the taker's own values, not the old id's, and does not empty them."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    as_installation(monkeypatch, "ana-pc")
    triage = tmp_path / "alpha.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    _ok(a, "init", "alpha", "--home", str(a), "--from", str(triage))
    wt = (tmp_path / "worktrees" / "a" / "api").as_posix()
    _ok(a, "set", "slice", "api", f"worktree={wt}", "port=4101", "lead-id=lead-api")
    state = rs.load_state(a, "alpha")
    state.header.update(MACHINE_VALUES)
    rs.save_state(state)
    _commit(a, "alpha", "docs/roadmap")
    assert _ok(a, "trunk", "push")["pushed"] is True
    git(b, "pull", "-q", "--ff-only", "origin", "main")
    as_installation(monkeypatch, "ana-pc-again")  # the data folder was removed: a new id
    assert _ok(a, "takeover", "alpha")["home"] == a.resolve().as_posix()
    _commit(a, "alpha", "docs/roadmap")
    as_installation(monkeypatch, "ana-pc")  # the second clone, under the old id
    theirs = rs.load_state(b, "alpha")
    rs.apply_set(theirs, "slice", "api", ["port=4999"])
    rs.apply_set(theirs, "slice", "docs", ["lead-id=lead-docs-b"])
    rs.append_log(theirs, "from the second clone")
    rs.save_state(theirs)
    _commit(b, "alpha", "docs/roadmap")
    git(b, "push", "-q", "origin", "main")
    as_installation(monkeypatch, "ana-pc-again")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _origin_file(origin, "docs/roadmap/alpha.md")
    landed = rs.parse_state(text)
    assert rs.owner_of(landed) == ("ana-pc-again", "Ana") and landed.header["home"] == a.resolve().as_posix()
    assert {key: landed.header[key] for key in rs.MACHINE_HEADER_KEYS} == MACHINE_VALUES
    api = rs.slice_row(landed, "api")
    assert (api["worktree"], api["port"], api["lead-id"]) == (wt, "4101", "lead-api"), "the taker's own values"
    assert rs.slice_row(landed, "docs")["lead-id"] == ""
    logged = rs._raw_log_lines(landed.sections["Log"])
    assert logged[-2].endswith(" from the second clone")
    assert logged[-1].endswith(" takeover: from ana-pc to ana-pc-again")
    assert (a / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8") == text
    _no_rebase_left(a)


@needs_git
def test_a_takeover_and_a_later_commit_replayed_over_a_clean_change_keep_the_takers_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ben takes over, commits, then dispatches api here and commits again; Ana dispatched export in between. Both
    commits are replayed: the takeover keeps none of Ana's values, and the later commit, made by the same owner, is
    merged as any replay merges it: Ben's own api values stay."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    wt = (tmp_path / "worktrees" / "b" / "api").as_posix()
    _ok(b, "set", "slice", "api", f"worktree={wt}", "port=4201", "lead-id=lead-api-b")
    _ok(b, "log", "api dispatched here")
    _commit(b, "alpha", "docs/roadmap")
    anas = _anas_change(monkeypatch, a, "export dispatched",
                        rows={"export": ["worktree=/old/worktrees/a/export", "port=4102", "lead-id=lead-export"]})
    out = run_cli(b, "trunk", "push")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout) == {"pushed": True, "replayed": 2, "recompile": False}
    text = _origin_file(origin, "docs/roadmap/alpha.md")
    landed = rs.parse_state(text)
    assert rs.owner_of(landed) == ("ben-pc", "Ben")
    api = rs.slice_row(landed, "api")
    assert (api["worktree"], api["port"], api["lead-id"]) == (wt, "4201", "lead-api-b"), "Ben's own values"
    machine = {row["id"]: [row[column] for column in rs.MACHINE_SLICE_COLUMNS]
               for row in landed.slices if row["id"] != "api"}
    assert machine == {ident: ["", "", ""] for ident in machine}
    assert {key: landed.header[key] for key in rs.MACHINE_HEADER_KEYS} == dict.fromkeys(rs.MACHINE_HEADER_KEYS, "")
    logged = [line.split(" ", 3)[-1] for line in rs._raw_log_lines(landed.sections["Log"])]
    assert logged[-4:-2] == ["export dispatched", "takeover: from ana-pc to ben-pc"], "Ana's line first"
    assert logged[-2].startswith("set slice api ") and logged[-1] == "api dispatched here", "then Ben's later lines"
    assert (b / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8") == text
    assert git(b, "rev-list", "--count", f"{anas}..HEAD") == "2" and _origin_head(origin) == git(b, "rev-parse", "HEAD")
    assert git(origin, "rev-list", "--merges", "main") == ""
    _no_rebase_left(b)


@needs_git
def test_a_takeover_replayed_over_the_old_machines_standing_go_switches_it_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After Ben's pull Ana switched a standing go on and dispatched export. A go given for her run is no go for Ben's:
    his replayed takeover switches it off after the joined Log lines, as the takeover does."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    as_installation(monkeypatch, "ana-pc")
    assert _ok(a, "go", "on")["standing_go"]["on"] is True
    anas = _anas_change(monkeypatch, a, "export dispatched",
                        rows={"export": ["worktree=/old/worktrees/a/export", "port=4102", "lead-id=lead-export"]})
    assert "go: on section=planning" in _origin_file(origin, "docs/roadmap/alpha.md")
    landed = _bens_push_lands(origin, b, anas, "export dispatched", after=("go: off",))
    texts = [line.split(" ", 3)[-1] for line in rs._raw_log_lines(landed.sections["Log"])]
    assert texts.index("go: on section=planning") < texts.index("takeover: from ana-pc to ben-pc")
    assert texts.count("go: off") == 1
    assert rs.standing_go(landed)["on"] is False
    assert rs.standing_go(rs.load_state(b, "alpha"))["on"] is False
    assert _ok(b, "go", "show")["standing_go"]["on"] is False


@needs_git
def test_a_takeover_of_a_roadmap_from_before_the_owner_key_replayed_over_a_clean_change_keeps_none_of_its_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana's roadmap has no `owner:` line: she owns it by her marker. After Ben's pull she dispatched export; Ben's
    replayed takeover (`from none`) holds none of her values."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    as_installation(monkeypatch, "ana-pc")
    state = rs.init_state("alpha", a, TRIAGE, root=a)
    state.header["owner"] = ""
    state.path = a / rs.STATE_DIR / "alpha.md"
    rows, _gates = rs._triage_rows({"slices": [{"id": ident, "title": f"Slice {ident}"} for ident in BELOW]})
    state.slices.extend(rows)
    state.header.update(MACHINE_VALUES)
    rs.apply_set(state, "slice", "api", ["worktree=/old/worktrees/a/api", "port=4101", "lead-id=lead-api"])
    rs.save_state(state)
    rs.marker_write(state, a)
    rs.track_roadmap(state, a)
    _commit(a, "alpha", "docs/roadmap")
    assert _ok(a, "trunk", "push")["pushed"] is True
    assert "owner:" not in _origin_file(origin, "docs/roadmap/alpha.md")
    as_installation(monkeypatch, "ben-pc")
    git(b, "pull", "-q", "--ff-only", "origin", "main")
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "export dispatched",
                        rows={"export": ["worktree=/old/worktrees/a/export", "port=4102", "lead-id=lead-export"]})
    assert "owner:" not in _origin_file(origin, "docs/roadmap/alpha.md"), "Ana's file still has no owner line"
    _bens_push_lands(origin, b, anas, "export dispatched", taken_from="none")


# --------------------------------------------------------------------------
# the skill's undo and retry (§4) at one path: the tracking an unlanded takeover wrote does not count
# --------------------------------------------------------------------------


def _anas_roadmap_from_before_the_update_running_at_one_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[_Machines, Path]:
    """`_anas_roadmap_from_before_the_update` at the shared path, then Ana's machine values written into it as
    `_anas_running_alpha` writes them, still with no `owner:` line, and pushed; Ben pulls into his clone at the
    shared path. Ends as Ben; the shared path."""
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    home = _anas_roadmap_from_before_the_update(machines, monkeypatch)
    state = rs.load_state(home, "alpha")
    state.header.update(MACHINE_VALUES)
    rs.apply_set(state, "slice", "api", ["worktree=/old/worktrees/a/api", "port=4101", "lead-id=lead-api",
                                         "branch=feature/api", "pr=https://example.invalid/pull/11"])
    rs.apply_set(state, "slice", "ui", [f"blocked={rs.PAUSE_SLOT_TEXT}"])
    rs.save_state(state)
    assert "owner:" not in (home / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8")
    _push_state(home, "alpha")
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    return machines, ws


def _bens_takeover_undone_at_one_path(origin: Path, machines: _Machines, monkeypatch: pytest.MonkeyPatch, ws: Path,
                                      owner: str) -> Path:
    """At the shared path: Ben's takeover and its commit (the command line); Ana changes api's pull request, a row
    the takeover also changed, and pushes; Ben's `trunk push` stops and the skill's checks pass; its undo
    (`git reset --keep HEAD~1`). After the undo alone, `next` gives Ben the brief for a teammate's roadmap (`owner`
    its name), never the lost-id brief, and reads only; `locate` finds no roadmap of his. Then the skill's
    `git pull --ff-only`. Ends as Ben; the shared path."""
    git(ws, "branch", "-q", "--set-upstream-to=origin/main", "main")  # as in any clone of a pushed trunk
    _bens_cli_takeover(ws)
    ana = machines.turn(monkeypatch, "a", "ana-pc")
    _anas_change(monkeypatch, ana, "api in review again", rows={"api": ["pr=https://example.invalid/pull/12"]})
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    _bens_push_stops(origin, ws)
    git(ws, "reset", "-q", "--keep", "HEAD~1")
    assert rs.marker_read(ws)["slug"] == "alpha", "the undo leaves the marker the takeover wrote"
    brief = rs.next_brief(ws)
    assert brief["where"] != rs.NEXT_LOST_ID.format(slug="alpha", label=owner, home=ws.resolve().as_posix())
    assert brief == _taken_from_here_brief(brief, ws, owner)
    assert rs.marker_read(ws)["slug"] == "alpha", "next reads only"
    assert _refused(ws, "locate") == "no open roadmap in this repository"
    git(ws, "pull", "-q", "--ff-only")
    assert git(ws, "rev-list", "--count", "HEAD..origin/main") == "0"
    return ws


def _bens_retry_lands(origin: Path, ws: Path) -> rs.State:
    """The skill's retry: `takeover alpha`, its commit, `trunk push` (a plain fast-forward now). Origin and Ben's file
    hold one file owned by Ben, with no value of Ana's machine and no pause of hers; her change of api stays."""
    _bens_cli_takeover(ws)
    assert _ok(ws, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    text = _origin_file(origin, "docs/roadmap/alpha.md")
    landed = rs.parse_state(text)
    assert rs.owner_of(landed) == ("ben-pc", "Ben") and landed.header["home"] == ws.resolve().as_posix()
    assert {key: landed.header[key] for key in rs.MACHINE_HEADER_KEYS} == dict.fromkeys(rs.MACHINE_HEADER_KEYS, "")
    machine = {row["id"]: [row[column] for column in rs.MACHINE_SLICE_COLUMNS] for row in landed.slices}
    assert machine == {ident: ["", "", ""] for ident in machine}, "no worktree, port or lead id of Ana's machine"
    assert [row["id"] for row in landed.slices if rs.pause_of(row["blocked"]) is not None] == [], "no pause of hers"
    assert rs.slice_row(landed, "api")["pr"] == "https://example.invalid/pull/12"
    texts = [line.split(" ", 3)[-1] for line in rs._raw_log_lines(landed.sections["Log"])]
    assert sum(text.startswith("takeover:") for text in texts) == 1
    assert (ws / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8") == text
    assert _origin_head(origin) == git(ws, "rev-parse", "HEAD") and git(ws, "status", "--porcelain") == ""
    assert rs.is_mine(rs.load_state(ws, "alpha"), ws)
    return landed


@needs_git
def test_a_takeover_undone_and_retried_at_the_same_path_keeps_none_of_the_old_machines_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The skill's undo puts Ana's file back (her id, home the shared path) beside the marker and the registry entry
    Ben's takeover wrote. Those do not make the retry one on the machine that holds the home: it empties her values."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    origin = tmp_path / "origin.git"
    ws = _bens_takeover_undone_at_one_path(origin, machines, monkeypatch, ws, "Ana")
    put_back = (ws / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8")
    assert rs.owner_of(rs.parse_state(put_back)) == ("ana-pc", "Ana"), "the undo put her file back"
    landed = _bens_retry_lands(origin, ws)
    texts = [line.split(" ", 3)[-1] for line in rs._raw_log_lines(landed.sections["Log"])]
    assert texts[-1] == "takeover: from ana-pc to ben-pc"


@needs_git
def test_a_takeover_of_a_roadmap_from_before_the_update_undone_at_the_same_path_is_not_the_takers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana's file has no `owner:` line. After the skill's undo, the marker and the registry entry Ben's takeover wrote
    do not make it his: it reads as a teammate's, a write is refused, and the retry takes it over without her values."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    machines, ws = _anas_roadmap_from_before_the_update_running_at_one_path(tmp_path, monkeypatch)
    origin = tmp_path / "origin.git"
    ws = _bens_takeover_undone_at_one_path(origin, machines, monkeypatch, ws, "another installation")
    path = ws / rs.STATE_DIR / "alpha.md"
    assert "owner:" not in path.read_text(encoding="utf-8") and rs.marker_read(ws)["slug"] == "alpha"
    assert rs.is_mine(rs.parse_state(path.read_text(encoding="utf-8")), ws) is False
    assert [(item["slug"], item["mine"]) for item in rs.local_roadmaps(ws)] == [("alpha", False)]
    written = path.read_bytes()
    _refused(ws, "set", "header", "wave=2", "--slug", "alpha")
    assert path.read_bytes() == written
    landed = _bens_retry_lands(origin, ws)
    texts = [line.split(" ", 3)[-1] for line in rs._raw_log_lines(landed.sections["Log"])]
    assert texts[-1] == "takeover: from none to ben-pc"


@needs_git
def test_a_lost_id_takeover_undone_and_taken_over_again_keeps_its_worktrees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana's id is lost on the machine that holds the home. Her takeover there is undone with the skill's
    `git reset --keep HEAD~1` (no push made it stop: a lost-id takeover changes only the `owner:` line and the Log),
    then made again: the retry still keeps every worktree, port and lead id, and lands."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, _b = make_team(tmp_path)
    as_installation(monkeypatch, "ana-pc")
    triage = tmp_path / "alpha.json"
    triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    _ok(a, "init", "alpha", "--home", str(a), "--from", str(triage))
    wt = (tmp_path / "worktrees" / "a" / "api").as_posix()
    _ok(a, "set", "slice", "api", f"worktree={wt}", "port=4101", "lead-id=lead-api")
    state = rs.load_state(a, "alpha")
    state.header.update(MACHINE_VALUES)
    rs.save_state(state)
    _commit(a, "alpha", "docs/roadmap")
    assert _ok(a, "trunk", "push")["pushed"] is True
    git(a, "branch", "-q", "--set-upstream-to=origin/main", "main")
    as_installation(monkeypatch, "ana-pc-again")  # the data folder was removed: a new id
    posix = a.resolve().as_posix()
    _ok(a, "takeover", "alpha")
    _commit(a, "alpha", "docs/roadmap")
    assert git(a, "log", "-1", "--format=%s") == "Update roadmap alpha"
    assert git(a, "rev-list", "--count", "origin/main..HEAD") == "1"
    git(a, "reset", "-q", "--keep", "HEAD~1")
    git(a, "pull", "-q", "--ff-only")
    assert rs.owner_of(rs.parse_state((a / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8"))) == ("ana-pc", "Ana")
    assert rs.next_brief(a)["where"] == rs.NEXT_LOST_ID.format(slug="alpha", label="Ana", home=posix)
    assert _ok(a, "takeover", "alpha") == {"slug": "alpha", "from": "Ana", "status": "setup", "home": posix}
    _commit(a, "alpha", "docs/roadmap")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    landed = rs.parse_state(_origin_file(origin, "docs/roadmap/alpha.md"))
    assert rs.owner_of(landed) == ("ana-pc-again", "Ana") and landed.header["home"] == posix
    assert {key: landed.header[key] for key in rs.MACHINE_HEADER_KEYS} == MACHINE_VALUES
    api = rs.slice_row(landed, "api")
    assert (api["worktree"], api["port"], api["lead-id"]) == (wt, "4101", "lead-api")
    assert _file_log_lines(a / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from ana-pc to ana-pc-again")


@needs_git
def test_a_takeover_from_another_machine_that_landed_reads_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once Ben's takeover at the shared path has landed, the record of whom it took the roadmap from changes nothing:
    the roadmap is his, `next` gives his own brief, and a later ordinary tracking (which drops the record) changes
    none of it."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    _bens_cli_takeover(ws)
    assert _ok(ws, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    posix = ws.resolve().as_posix()
    assert [(e["slug"], e.get("taken_from")) for e in rs.registry_list()] == [("alpha", "ana-pc")]
    state = rs.load_state(ws, "alpha")
    assert rs.is_mine(state, ws)
    assert [(item["slug"], item["mine"]) for item in rs.local_roadmaps(ws)] == [("alpha", True)]
    assert _ok(ws, "locate")["slug"] == "alpha"
    brief = rs.next_brief(ws)
    assert brief["where"].startswith("Roadmap alpha is being planned")
    assert brief["next"] == {"command": "/roadmap:run", "folder": posix}
    rs.track_roadmap(state, ws)  # what any later status change does: the entry rebuilt without the record
    assert [(e["slug"], e.get("taken_from")) for e in rs.registry_list()] == [("alpha", None)]
    assert rs.next_brief(ws) == brief
    _ok(ws, "set", "header", "wave=2")
    assert rs.load_state(ws, "alpha").header["wave"] == "2"


# --------------------------------------------------------------------------
# a trunk that is neither `roadmap.trunk`, `dev` nor the main branch
# --------------------------------------------------------------------------


@needs_git
def test_a_roadmap_from_before_the_update_on_a_develop_trunk_is_not_the_teammates_at_the_same_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The trunk is `develop`, checked out in both clones; Ben's fresh clone has no `roadmap.trunk`. Ana's roadmap from
    before the update is on `origin/develop` only: in Ben's clone at the shared path it is not his."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    git(a, "checkout", "-q", "-b", "develop")
    git(a, "push", "-q", "-u", "origin", "develop")
    git(b, "fetch", "-q", "origin")
    git(b, "checkout", "-q", "-b", "develop", "--track", "origin/develop")
    machines = _Machines(tmp_path, a, b)
    home = machines.turn(monkeypatch, "a", "ana-pc")
    git(home, "config", "roadmap.trunk", "develop")
    state = rs.init_state("alpha", home, TRIAGE, status="setup", root=home)
    state.path = home / rs.STATE_DIR / "alpha.md"
    _write_state_text(state, _without_owner(rs.render_state(state)))
    rs.track_roadmap(state, home)
    _push_state(home, "alpha", "develop")
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "develop")
    assert git(ws, "branch", "--show-current") == "develop"
    assert subprocess.run(["git", "config", "--get", "roadmap.trunk"], cwd=ws, capture_output=True).returncode == 1
    assert rs.marker_read(ws) is None and git(ws, "rev-parse", "--verify", "-q", "refs/remotes/origin/develop")
    assert subprocess.run(["git", "cat-file", "-e", "refs/remotes/origin/main:docs/roadmap/alpha.md"],
                          cwd=ws, capture_output=True).returncode != 0, "only origin/develop holds it"
    path = ws / rs.STATE_DIR / "alpha.md"
    assert "owner:" not in path.read_text(encoding="utf-8")
    assert [(item["slug"], item["mine"]) for item in rs.local_roadmaps(ws)] == [("alpha", False)]
    assert _refused(ws, "locate") == "no open roadmap in this repository"
    written = path.read_bytes()
    _refused(ws, "set", "header", "wave=2", "--slug", "alpha")
    assert path.read_bytes() == written


# --------------------------------------------------------------------------
# a stale standing go of the old machine, replayed under a takeover
# --------------------------------------------------------------------------


@needs_git
def test_a_takeover_replayed_over_the_old_machines_stale_go_switches_it_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After Ben's pull Ana's Log gained `go: on section=run` while the status stayed in the planning section: a stale
    go, off now, that would come on when the roadmap starts running. The replayed takeover switches it off, as the
    takeover itself does."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    origin, a, b = make_team(tmp_path)
    _alpha_with_rows_below(monkeypatch, a, b)
    _bens_cli_takeover(b)
    anas = _anas_change(monkeypatch, a, "go: on section=run")
    theirs = rs.parse_state(_origin_file(origin, "docs/roadmap/alpha.md"))
    assert rs.go_line(theirs)["on"] is True and rs.standing_go(theirs)["on"] is False, "stale"
    assert rs.standing_go(theirs, "running")["on"] is True
    landed = _bens_push_lands(origin, b, anas, "go: on section=run", after=("go: off",))
    texts = [line.split(" ", 3)[-1] for line in rs._raw_log_lines(landed.sections["Log"])]
    assert texts[-3:] == ["go: on section=run", "takeover: from ana-pc to ben-pc", "go: off"]
    assert texts.count("go: off") == 1
    assert rs.standing_go(landed, "running")["on"] is False


# --------------------------------------------------------------------------
# CLAUDE.md text that only looks like a conflict marker; origin's side without the section
# --------------------------------------------------------------------------


@needs_git
def test_a_replay_settles_two_first_roadmaps_beside_a_setext_heading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The project text has a heading underlined with exactly seven `=`: a line git's own conflict marker also is,
    held by all three sides. The replay settles the section and keeps both roadmaps' lines."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    project = "Project\n=======\n\nIntro text.\n"
    _seed(a, b, "CLAUDE.md", project.encode("utf-8"))
    _both_install(tmp_path, monkeypatch, a, b)
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}
    text = _settled(origin, a)
    assert text.startswith(project) and text.split("\n").count("=======") == 1
    assert text.count(rs.TEAM_RULE_LINE) == 1


@needs_git
def test_a_replay_stops_when_origins_side_removed_the_section_by_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both sides start from a CLAUDE.md with the section (gamma's line). Ben removes the whole section by hand and
    pushes first; Ana's `rules install` commit is replayed onto it: another conflict in CLAUDE.md, never a fresh
    section holding her line alone."""
    _with_fetch(monkeypatch)
    origin, a, b = make_team(tmp_path)
    before, after = "# Project\n\nIntro text.\n\n", "\n## Build\n\nRun the tests.\n"
    _seed(a, b, "CLAUDE.md", (before + rs.rules_render("gamma", "~/gamma") + after).encode("utf-8"))
    _both_install(tmp_path, monkeypatch, a, b,
                  ben=lambda clone: (clone / "CLAUDE.md").write_bytes((before + after.lstrip("\n")).encode("utf-8")))
    assert rs.RULES_HEADING not in _show(origin, "CLAUDE.md")
    _refused_as_it_was(origin, a, "cannot replay onto origin/main: conflict in CLAUDE.md")


@needs_git
def test_a_landed_takeover_taken_back_is_told_it_was_taken_over_while_its_record_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ben's takeover at the shared path lands; Ana takes alpha back and pushes before Ben changes its status, so his
    registry entry still records that he took it from her, and the file names her again. That is a roadmap taken from
    Ben, not a takeover of his that has not landed: he is told it was taken over, as without the record."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    ana = _bens_takeover_landed(machines, monkeypatch, ws)
    assert rs.takeover(ana, "alpha", False)["from"] == "Ben"
    _push_state(ana, "alpha")
    ben = machines.turn(monkeypatch, "b", "ben-pc")
    git(ben, "pull", "-q", "--ff-only", "origin", "main")
    assert [(e["slug"], e.get("taken_from")) for e in rs.registry_list()] == [("alpha", "ana-pc")]
    assert _file_log_lines(ben / rs.STATE_DIR / "alpha.md")[-1].endswith(" takeover: from ben-pc to ana-pc")
    _told_it_was_taken_over(ben, "Ana")


# --------------------------------------------------------------------------
# a roadmap from before the update, open at this checkout's path, with no marker and no registry entry for it
# --------------------------------------------------------------------------


def _no_owner_brief(brief: dict[str, Any], session: Path) -> dict[str, Any]:
    """What `next` says of alpha, open with its home at `session` and no owner in its file, read as not this
    installation's: the two ways on, and no command of its own (no go)."""
    folder = session.resolve().as_posix()
    return {
        "where": f"Roadmap alpha is open in this checkout ({folder}), but its file names no owner:"
                 " it can be yours or a teammate's.",
        "todo": [f"If you started it on this machine: type /roadmap:takeover alpha in {folder}.",
                 f"If it is a teammate's: leave it. Type /roadmap:intake in {folder} to start your own."],
        "next": None, "board": {"url": None, "alive": False, "offer": False}, "stale": [], "interrupted": False,
        "maybe_live": False, "resume": None, "home": None, "here": False, "unattended": brief["unattended"],
        "default_mode": brief["default_mode"], "go": False,
        "standing_go": {"on": False, "section": None, "since": None, "spoken": False},
    }


@needs_git
def test_a_roadmap_from_before_the_update_in_a_rebuilt_clone_points_at_takeover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana alone: alpha from before the update, open and pushed. Her Codespace is rebuilt: a fresh clone at the same
    path, the same installation id, an empty data folder and registry, no marker. `next` names alpha, says its file
    names no owner and names /roadmap:takeover alpha (never the lost-id brief); the takeover there makes it hers, and
    `next` then gives her own brief."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    _anas_roadmap_from_before_the_update(machines, monkeypatch)
    ws = machines.turn(monkeypatch, "b", "ana-pc")  # the fresh clone, at the same path
    git(ws, "config", "user.name", "Ana")
    rebuilt = tmp_path / "rebuilt"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(rebuilt / "roadmaps.json"))
    monkeypatch.setenv("ROADMAP_DATA_DIR", str(rebuilt / "data"))
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    assert rs.installation_id() == "ana-pc" and rs.marker_read(ws) is None and rs.registry_list() == []
    assert "owner:" not in (ws / rs.STATE_DIR / "alpha.md").read_text(encoding="utf-8")
    brief = rs.next_brief(ws)
    assert brief == _no_owner_brief(brief, ws)
    assert "recorded for another installation" not in brief["where"], "not the lost-id brief"
    posix = ws.resolve().as_posix()
    out = run_cli(ws, "takeover", "alpha")
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout)["slug"] == "alpha"
    state = rs.load_state(ws, "alpha")
    assert rs.owner_of(state) == ("ana-pc", "Ana") and rs.is_mine(state, ws)
    brief = rs.next_brief(ws)
    assert brief["where"].startswith("Roadmap alpha is being planned")
    assert brief["next"] is not None and brief["next"]["folder"] == posix


@needs_git
def test_a_roadmap_from_before_the_update_in_the_teammates_clone_at_the_same_path_gets_the_same_brief(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ben's clone at the shared path holds Ana's alpha from before the update: on disk the same state as a rebuilt
    clone of hers. `next` gives the same brief, and writes nothing: the file, the marker, the registry and the
    working tree stay as they were."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    _anas_roadmap_from_before_the_update(machines, monkeypatch)
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    path = ws / rs.STATE_DIR / "alpha.md"
    registry = Path(os.environ["ROADMAP_REGISTRY"])

    def facts() -> tuple[Any, ...]:
        held = registry.read_bytes() if registry.is_file() else None
        return path.read_bytes(), rs.marker_read(ws), held, git(ws, "status", "--porcelain")

    before = facts()
    assert before[1] is None and git(ws, "status", "--porcelain") == ""
    brief = _ok(ws, "next")
    assert brief == _no_owner_brief(brief, ws)
    assert facts() == before


@needs_git
def test_next_on_a_teammates_roadmap_that_names_its_owner_at_the_same_path_reads_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _machines, ws = _anas_running_alpha_at_one_path(tmp_path, monkeypatch)
    brief = rs.next_brief(ws)
    assert brief == _taken_from_here_brief(brief, ws, "Ana")


@needs_git
def test_next_on_a_roadmap_from_before_the_update_whose_home_is_another_path_reads_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b, shared=False)
    _anas_roadmap_from_before_the_update(machines, monkeypatch)
    ben = machines.turn(monkeypatch, "b", "ben-pc")
    git(ben, "pull", "-q", "--ff-only", "origin", "main")
    brief = rs.next_brief(ben)
    assert brief == _taken_from_here_brief(brief, ben, "another installation")


@needs_git
def test_next_on_a_roadmap_from_before_the_update_closed_on_dev_reads_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ana's alpha from before the update reads `merged` on main and `released` on `origin/dev` (the close landed on
    dev only). Ben's fresh clone at the shared path, on main with no `roadmap.trunk`: it is closed, not offered for a
    takeover; `next` says so as before."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    _origin, a, b = make_team(tmp_path)
    machines = _Machines(tmp_path, a, b)
    home = _anas_roadmap_from_before_the_update(machines, monkeypatch)
    rel = f"{rs.STATE_DIR}/alpha.md"
    _replace(home, rel, "status: setup", "status: merged")
    _push_state(home, "alpha")
    git(home, "checkout", "-q", "-b", "dev")
    _replace(home, rel, "status: merged", "status: released")
    _push_state(home, "alpha", "dev")
    ws = machines.turn(monkeypatch, "b", "ben-pc")
    git(ws, "pull", "-q", "--ff-only", "origin", "main")
    git(ws, "fetch", "-q", "origin")
    assert "status: merged" in (ws / rel).read_text(encoding="utf-8") and git(ws, "branch", "--show-current") == "main"
    brief = rs.next_brief(ws)
    assert brief == {**_taken_from_here_brief(brief, ws), "where": "No roadmap is open in this repository."}


# --------------------------------------------------------------------------
# the follow-up sections of two roadmaps through a replayed push (task 2.2, ruling 8)
# --------------------------------------------------------------------------

def _follow_up_gates(clone: Path, slug: str, ids: tuple[str, ...], kickoff: str, done_when: str) -> None:
    """After-release tasks of one roadmap, each with the same when, steps and done-when."""
    for ident in ids:
        state = rs.load_state(clone, slug)
        state.gates.append(rs._blank_gate(id=ident, title=f"Deploy {ident}", kickoff=kickoff,
                                          **{"done-when": done_when, "ready-when": "status:released"}))
        rs.save_state(state)


def _body(kickoff: str, done_when: str) -> list[str]:
    when, step = kickoff.split("; ")
    return [f"  - {when}.", "  - Do this:", f"    1. {step}.", f"  - Done when: {done_when}"]


@needs_git
@pytest.mark.parametrize("alpha, beta", [
    pytest.param(("When: Saturday; Run the feed script", "the feed is fresh"),
                 ("When: Sunday; Run the mail script", "the mail went out"), id="own-lines"),
    pytest.param(("When: Saturday; Run the feed script", "the job ran once"),
                 ("When: Sunday; Run the mail script", "the job ran once"), id="same-last-line"),
    pytest.param(("When: Saturday; Run the deploy script", "the job ran once"),
                 ("When: Saturday; Run the deploy script", "the job ran once"), id="same-lines"),
])
def test_a_replay_keeps_each_follow_up_item_with_its_own_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alpha: tuple[str, str], beta: tuple[str, str],
) -> None:
    """Ana and Ben each write their roadmap's follow-up section, two items each, the `Do this:` line in all four;
    Ben pushes first and Ana's push is replayed, and the replay settles the conflict in TODOS.md task by task.
    Every item keeps its own indented lines directly under it, and no line is lost or doubled, also when the two
    sections end on the same line or hold the same run of lines (git's union merge wrote those only once)."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.delenv("ROADMAP_NO_FETCH", raising=False)
    monkeypatch.delenv("GITSTATE_NO_FETCH", raising=False)
    origin, a, b = make_team(tmp_path)
    alpha_triage = tmp_path / "alpha.json"
    alpha_triage.write_text(json.dumps(TRIAGE), encoding="utf-8")
    as_installation(monkeypatch, "ana-pc")
    _ok(a, "init", "alpha", "--home", str(a), "--from", str(alpha_triage))
    _ok(a, "todo", "add", "--from", str(_triage(tmp_path, "alpha-todo", ("api",), todo_new=True)))
    _commit(a, "alpha", "docs/roadmap", "TODOS.md")
    assert _ok(a, "trunk", "push")["pushed"] is True
    as_installation(monkeypatch, "ben-pc")
    git(b, "pull", "-q", "--ff-only", "origin", "main")
    _ok(b, "init", "beta", "--home", str(b), "--from", str(_triage(tmp_path, "beta", ("search", "export"))))
    _commit(b, "beta", "docs/roadmap")
    assert _ok(b, "trunk", "push")["pushed"] is True

    as_installation(monkeypatch, "ana-pc")  # Ana has not pulled Ben's commit
    _follow_up_gates(a, "alpha", ("feed", "index"), *alpha)
    assert _ok(a, "todo", "sync")["added"] == ["feed", "index"]
    _commit(a, "alpha", "docs/roadmap", "TODOS.md")
    as_installation(monkeypatch, "ben-pc")
    _follow_up_gates(b, "beta", ("mail", "queue"), *beta)
    assert _ok(b, "todo", "sync")["added"] == ["mail", "queue"]
    _commit(b, "beta", "docs/roadmap", "TODOS.md")
    assert _ok(b, "trunk", "push") == {"pushed": True, "replayed": 0, "recompile": False}
    as_installation(monkeypatch, "ana-pc")
    assert _ok(a, "trunk", "push") == {"pushed": True, "replayed": 1, "recompile": False}

    lines = _show(origin, "TODOS.md").splitlines()
    for slug, ident, body in (("alpha", "feed", _body(*alpha)), ("alpha", "index", _body(*alpha)),
                              ("beta", "mail", _body(*beta)), ("beta", "queue", _body(*beta))):
        at = lines.index(f"- [ ] Deploy {ident} (roadmap {slug}: {ident})")
        assert lines[at + 1:at + 1 + len(body)] == body, (ident, "\n".join(lines))
    for slug in ("alpha", "beta"):
        assert lines.count(f"## Roadmap {slug}: follow-up") == 1
    assert lines.count("  - Do this:") == 4 and len([line for line in lines if line.strip()]) == 2 + 2 * (1 + 2 * 5)
    assert git(origin, "rev-list", "--merges", "main") == "" and git(a, "status", "--porcelain") == ""
