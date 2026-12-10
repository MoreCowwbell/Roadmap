"""Tests for hooks/roadmap-compact.py, the PreCompact hook, and its entry in hooks/hooks.json.

Every run is a real process with a real `git` in a temporary repository, as Claude Code starts
the hook: the input JSON on stdin, then stdin closed. The hook prints its text only in the home of
a roadmap at a status `/roadmap:run` drives, and always exits 0.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
HOOKS = PLUGIN / "hooks"
COMPACT = HOOKS / "roadmap-compact.py"
OPEN = HOOKS / "roadmap-open.py"
HOOKS_JSON = HOOKS / "hooks.json"
RUN = ("setup", "planning", "manifest", "running", "tuning")
NOT_RUN = ("intake", "merged", "released")


def expected_text(slug: str, home: str) -> str:
    return (
        f"If this session is the orchestrator of roadmap {slug} (it typed /roadmap:run in {home}): the state"
        " file holds the run's state, so keep in the summary only what it does not hold. Keep: the roadmap's"
        " name and home; anything the user said or answered that is not yet written to the state file; the"
        " step you are in the middle of and its next command; the ids of the background tasks that still run."
        " Drop: tool output, status payloads, kickoff and report text, and everything `brief` prints."
    )


def load_open_hook():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("roadmap_open_for_test", OPEN)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def posix_shell() -> Optional[str]:
    """The shell Claude Code runs a shell-form entry under: Git Bash on Windows (never the WSL
    launcher in System32), else bash or sh."""
    if sys.platform == "win32":
        import doctor

        return doctor.git_bash()
    return shutil.which("bash") or shutil.which("sh")


def write_script(path: Path, body: str) -> None:
    path.write_bytes(("#!/bin/sh\n" + body).encode("utf-8"))  # LF only
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class Sandbox:
    """A temp folder with its own git config, registry and plugin data, and a way to run the hook."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.data = tmp / "data"
        self.env = dict(os.environ)
        self.env["ROADMAP_REGISTRY"] = str(tmp / "roadmaps.json")
        self.env["CLAUDE_PLUGIN_DATA"] = str(self.data)
        self.env["GIT_CONFIG_GLOBAL"] = os.devnull
        self.env["GIT_CONFIG_NOSYSTEM"] = "1"
        self.env["GIT_CEILING_DIRECTORIES"] = str(tmp)

    def git(self, cwd: Path, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=cwd, env=self.env, check=True, capture_output=True)

    def repo(self, name: str, marker: Optional[str] = None) -> Path:
        repo = self.tmp / name
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q")
        if marker is not None:
            self.git(repo, "config", "roadmap.open", marker)
        return repo

    def home(self, status: str, name: str = "home", slug: str = "demo") -> Path:
        home = self.tmp / name
        self.repo(name, f"{slug} {status} {home}")
        return home

    @staticmethod
    def payload(cwd: Optional[Path], **extra: Any) -> bytes:
        data: Dict[str, Any] = {
            "session_id": "s-1", "transcript_path": "/x/s-1.jsonl", "hook_event_name": "PreCompact",
            "trigger": "auto", "custom_instructions": None,
        }
        if cwd is not None:
            data["cwd"] = str(cwd)
        data.update(extra)
        return json.dumps(data).encode("utf-8")

    def run(self, cwd: Path, stdin: Optional[bytes], argv: Optional[List[str]] = None,
            env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
        proc = subprocess.run(
            argv or [sys.executable, str(COMPACT)], cwd=cwd, env=env or self.env,
            input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True, timeout=60,
        )
        return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8", errors="replace")


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


# ---------------------------------------------------------------- H1: the text at each run status

def test_precompact_prints_its_text_at_each_run_status(box: Sandbox) -> None:
    for status in RUN:
        home = box.home(status, name=f"home-{status}")
        code, out, err = box.run(home, box.payload(home))
        assert (code, err) == (0, ""), (status, err)
        assert out == expected_text("demo", str(home)) + "\n", status
        text = out.strip()
        assert text.startswith("If this session is the orchestrator of roadmap demo")
        keep = text.split("Keep: ", 1)[1].split(" Drop: ", 1)[0]
        for item in ("the roadmap's name and home", "anything the user said or answered that is not yet written to"
                     " the state file", "the step you are in the middle of and its next command",
                     "the ids of the background tasks that still run"):
            assert item in keep, (status, item)
        assert "everything `brief` prints" in text.split(" Drop: ", 1)[1]
    # a manual /compact speaks the same, and an input with no `cwd` is read in the process's folder
    home = box.tmp / "home-running"
    assert box.run(home, box.payload(home, trigger="manual", custom_instructions="be short"))[1] \
        == expected_text("demo", str(home)) + "\n"
    assert box.run(home, box.payload(None))[1] == expected_text("demo", str(home)) + "\n"


# ---------------------------------------------------------------- H3: silence elsewhere

def test_precompact_is_silent_outside_the_home_and_outside_the_run_statuses(box: Sandbox) -> None:
    home = box.home("running")
    box.git(home, "commit", "-q", "--allow-empty", "-m", "init")
    lead = box.tmp / "worktrees" / "home-api"
    box.git(home, "worktree", "add", "-q", "-b", "feature/api", str(lead))
    sub = home / "src"
    sub.mkdir()
    other = box.repo("other")
    other_marked = box.repo("other-marked", f"demo running {home}")
    assert box.run(home, box.payload(home))[1] != "", "the home itself speaks: the cases below are silent for their own reason"
    for cwd in (lead, sub, other, other_marked):
        assert box.run(cwd, box.payload(cwd)) == (0, "", ""), cwd
    # the input's folder decides, not the process's
    assert box.run(home, box.payload(lead)) == (0, "", "")
    for status in NOT_RUN:
        at = box.home(status, name=f"home-{status}")
        assert box.run(at, box.payload(at)) == (0, "", ""), status


def test_precompact_is_silent_for_a_subagent(box: Sandbox) -> None:
    home = box.home("running")
    assert box.run(home, box.payload(home, agent_id=""))[1] == expected_text("demo", str(home)) + "\n"
    for agent in ({"agent_id": "agent-abc123", "agent_type": "general-purpose"}, {"agent_id": "a1"}):
        assert box.run(home, box.payload(home, **agent)) == (0, "", ""), agent


# ---------------------------------------------------------------- H4: never blocks

def test_precompact_exits_0_and_prints_nothing_when_it_cannot_speak(box: Sandbox) -> None:
    home = box.home("running")
    good = box.payload(home)
    assert box.run(home, good)[1] == expected_text("demo", str(home)) + "\n", "the control speaks"

    no_git = dict(box.env)
    empty_bin = box.tmp / "empty-bin"
    empty_bin.mkdir()
    no_git["PATH"] = str(empty_bin)
    assert box.run(home, good, env=no_git) == (0, "", ""), "no git on PATH"

    plain = box.tmp / "plain"
    plain.mkdir()
    no_marker = box.repo("no-marker")
    gone = box.tmp / "gone"
    gone_home = box.repo("gone-home", f"demo running {gone}")
    cases: List[Tuple[str, Path, Optional[bytes]]] = [
        ("not a repository", plain, box.payload(plain)),
        ("no marker", no_marker, box.payload(no_marker)),
        ("a marker whose home is gone", gone_home, box.payload(gone_home)),
        ("an input naming the gone home", gone_home, box.payload(gone)),
        ("an empty stdin", home, b""),
        ("no stdin", home, None),
        ("a stdin that is not JSON", home, b"not json {"),
        ("a JSON list", home, b"[1, 2]"),
        ("a JSON string", home, b'"text"'),
        ("a stdin that is not UTF-8", home, good[:-1] + b', "session_id": "\xff\xfe"}'),
    ]
    for shape in ("demo", "demo running", "a b"):
        repo = box.repo(f"shape-{len(cases)}", shape)
        cases.append((f"a marker of another shape: {shape!r}", repo, box.payload(repo)))
    for name, cwd, stdin in cases:
        assert box.run(cwd, stdin) == (0, "", ""), name


def test_precompact_exits_0_when_its_body_raises(box: Sandbox) -> None:
    home = box.home("running")
    good = box.payload(home)

    def copy(name: str, open_text: Optional[str]) -> Path:
        hooks = box.tmp / name / "hooks"
        hooks.mkdir(parents=True)
        shutil.copy2(str(COMPACT), str(hooks / COMPACT.name))
        if open_text is not None:
            (hooks / OPEN.name).write_text(open_text, encoding="utf-8")
        return hooks / COMPACT.name

    real = OPEN.read_text(encoding="utf-8")
    called = "def orchestrator_marker(hook_input: Dict[str, Any]) -> Optional[Dict[str, str]]:\n"
    assert real.count(called) == 1
    variants = {
        "its module raises at import": copy("raises-at-import", 'raise RuntimeError("broken for the test")\n'),
        "its module is missing": copy("missing", None),
        "its module raises when called": copy(
            "raises-when-called", real.replace(called, called + '    raise RuntimeError("broken for the test")\n')),
        "its module exits": copy("exits", "import sys\nsys.exit(3)\n"),
    }
    for name, script in variants.items():
        assert box.run(home, good, argv=[sys.executable, str(script)]) == (0, "", ""), name


# ---------------------------------------------------------------- H5: one tuple, held to `next`

def test_run_statuses_are_the_ones_next_brief_gives_to_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """For every status the state script knows, `next` (its real output, from a marker whose home
    is gone, where the status alone decides) names /roadmap:run exactly when the tuple holds it."""
    import roadmap_state as rs

    run_statuses = load_open_hook().RUN_STATUSES
    assert len(set(run_statuses)) == len(run_statuses), run_statuses
    assert set(run_statuses) <= set(rs.STATUSES), set(run_statuses) - set(rs.STATUSES)
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    config = tmp_path / "claude-config"
    config.mkdir()
    (config / "settings.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    gives_run: Dict[str, bool] = {}
    for status in rs.STATUSES:
        subprocess.run(["git", "config", "roadmap.open", f"demo {status} {tmp_path / 'gone'}"], cwd=repo, check=True)
        brief = rs.next_brief(repo)
        assert brief["next"] is not None, (status, brief)
        gives_run[status] = brief["next"]["command"].split(" ")[0] == "/roadmap:run"
    assert gives_run == {status: status in run_statuses for status in rs.STATUSES}


# ---------------------------------------------------------------- H6: short, no plugin variable

def test_precompact_output_is_short_and_holds_no_plugin_variable(box: Sandbox) -> None:
    slug = "s" * 60
    home = box.tmp / "h"
    need = 240 - len(str(home))
    parts: List[str] = []
    while need > 0:
        size = min(50, need - 1) if need > 1 else 1
        parts.append("x" * size)
        need -= size + 1
    home = home.joinpath(*parts)
    assert len(str(home)) == 240, len(str(home))
    home.mkdir(parents=True)
    # the repository's own files live in a short folder: Windows paths stop at 260 characters
    box.git(home, "init", "-q", "--separate-git-dir", str(box.tmp / "g.git"))
    box.git(home, "config", "roadmap.open", f"{slug} running {home}")
    unfilled = dict(box.env, CLAUDE_PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT}", CLAUDE_PLUGIN_DATA="${CLAUDE_PLUGIN_DATA}")
    for env in (box.env, unfilled):
        code, out, err = box.run(home, box.payload(home), env=env)
        assert (code, err) == (0, "")
        assert out == expected_text(slug, str(home)) + "\n"
        assert len(out) < 10000, len(out)
        assert "${" not in out


# ---------------------------------------------------------------- H7: the hooks.json entry

def test_the_hooks_json_precompact_entry_exits_0_through_the_shell(box: Sandbox) -> None:
    shell = posix_shell()
    if shell is None:
        pytest.skip("no usable bash (Git Bash on Windows) to run the registered entry")
    hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    entries = [h for group in hooks["hooks"]["PreCompact"] for h in group["hooks"]]
    assert len(entries) == 1, entries
    assert entries[0]["type"] == "command"
    command = entries[0]["command"]
    assert "${CLAUDE_PLUGIN_ROOT}/hooks/roadmap-compact.py" in command and command.endswith("|| true")
    # python3 and python on PATH as the real interpreter, as on a machine that has one
    bin_dir = box.tmp / "bin"
    bin_dir.mkdir()
    real = Path(sys.executable).as_posix()
    for name in ("python3", "python"):
        write_script(bin_dir / name, f'exec "{real}" "$@"\n')

    def run_entry(cwd: Path, root: str, stdin: bytes) -> Tuple[int, str, str]:
        env = dict(box.env, CLAUDE_PLUGIN_ROOT=root)
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
        filled = command.replace("${CLAUDE_PLUGIN_ROOT}", root)
        return box.run(cwd, stdin, argv=[shell, "-c", filled], env=env)

    plain = box.tmp / "plain"
    plain.mkdir()
    assert run_entry(plain, PLUGIN.as_posix(), b"")[:2] == (0, ""), "empty stdin, no git repository"
    assert run_entry(plain, (box.tmp / "no-such-root").as_posix(), b"")[:2] == (0, ""), "the script cannot start"
    home = box.home("running")
    code, out, _ = run_entry(home, (box.tmp / "no-such-root").as_posix(), box.payload(home))
    assert (code, out) == (0, ""), "the script cannot start, in a home at a run status"
    code, out, _ = run_entry(home, PLUGIN.as_posix(), box.payload(home))
    assert (code, out) == (0, expected_text("demo", str(home)) + "\n"), "the entry speaks once in the home"
