"""wiki_init.py against real temporary git repos (git is never mocked)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import fields
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / "scripts" / "wiki_init.py"
sys.path.insert(0, str(SCRIPT.parent))

from wiki_init import (  # noqa: E402
    POINTER_BLOCK,
    InitRefused,
    InitResult,
    apply_pointer_block,
    init_wiki,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


@pytest.fixture
def scripts(tmp_path: Path) -> Path:
    """A plugin scripts folder holding the linter the template's lint.py looks for."""
    root = tmp_path / "plugin" / "scripts"
    root.mkdir(parents=True)
    shutil.copy2(PLUGIN / "scripts" / "wiki_lint.py", root / "wiki_lint.py")
    return root


@pytest.fixture
def env(scripts: Path) -> dict[str, str]:
    return {"ROADWIKI_SCRIPTS": str(scripts)}


def repo(tmp_path: Path, branch: str = "main") -> Path:
    """A repo with one commit holding `CLAUDE.md` = "# Project\\n", on ``branch``."""
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-b", branch)
    git(path, "config", "user.name", "Test User")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "core.autocrlf", "false")
    (path / "CLAUDE.md").write_bytes(b"# Project\n")
    git(path, "add", "CLAUDE.md")
    git(path, "commit", "-m", "Initial commit")
    return path


def commit_file(path: Path, name: str, body: str, message: str) -> str:
    target = path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    git(path, "add", name)
    git(path, "commit", "-m", message)
    return git(path, "rev-parse", "HEAD")


def current(path: Path) -> str:
    return git(path, "symbolic-ref", "--short", "-q", "HEAD")


def head_files(path: Path) -> list[str]:
    return git(path, "show", "--name-only", "--format=", "HEAD").splitlines()


def test_pointer_block_cases() -> None:
    assert apply_pointer_block(None) == POINTER_BLOCK
    assert apply_pointer_block("x") == "x\n\n" + POINTER_BLOCK
    old = "# Top\n\n<!-- roadwiki -->\nold body\n<!-- /roadwiki -->\n\n## Tail\n"
    new = apply_pointer_block(old)
    assert new == "# Top\n\n" + POINTER_BLOCK + "\n## Tail\n"
    assert "old body" not in new
    assert apply_pointer_block("a\n<!-- roadwiki -->\nb\n") is None
    two = "<!-- roadwiki -->\n<!-- /roadwiki -->\n" * 2
    assert apply_pointer_block(two) is None
    assert apply_pointer_block("<!-- /roadwiki -->\n<!-- roadwiki -->\n") is None


def test_pointer_block_matches_the_skill_and_names_the_repos_changelog() -> None:
    skill = (PLUGIN / "skills" / "init" / "SKILL.md").read_text(encoding="utf-8")
    start = skill.index("   <!-- roadwiki -->\n")
    end = skill.index("   <!-- /roadwiki -->\n", start) + len("   <!-- /roadwiki -->\n")
    copy = "".join(line[3:] for line in skill[start:end].splitlines(keepends=True))
    assert copy == POINTER_BLOCK, "the skill's copy of the pointer block drifted from wiki_init.py"
    assert "When the repo keeps a changelog,\neach of its entries gets a matching raw note" in POINTER_BLOCK
    assert "CHANGELOG" not in POINTER_BLOCK, "the block names no changelog file"


def test_installs_on_feature_branch_from_main(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    main_sha = git(path, "rev-parse", "main")

    result = init_wiki(path, env=env)

    assert result.branch == "feature/repo-wiki" and result.created_branch
    assert current(path) == "feature/repo-wiki"
    wiki = path / "docs" / "wiki"
    assert (wiki / "CLAUDE.md").is_file() and not (wiki / "CLAUDE-wiki.md").exists()
    assert not [p for p in wiki.rglob("*.md") if "{{repo}}" in p.read_text(encoding="utf-8")]
    # The template's empty folders keep their .gitkeep; raw/ ships its README.
    assert "docs/wiki/entities/.gitkeep" in result.installed_paths
    assert "docs/wiki/raw/README.md" in result.installed_paths
    assert result.installed_paths == sorted(result.installed_paths)
    assert git(path, "log", "-1", "--format=%s") == "Add repo wiki scaffold"
    assert result.commit == git(path, "rev-parse", "HEAD")
    assert result.claude_md == "committed" and result.pointer_block is None
    assert "CLAUDE.md" in head_files(path)
    assert "<!-- roadwiki -->" in (path / "CLAUDE.md").read_text(encoding="utf-8")
    assert git(path, "rev-parse", "main") == main_sha
    assert result.template_source == (PLUGIN / "templates" / "wiki").as_posix()


def test_trunk_config_is_the_start_point(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    git(path, "switch", "-c", "dev")
    dev_sha = commit_file(path, "dev.txt", "dev\n", "Add dev work")
    git(path, "config", "roadmap.trunk", "dev")

    result = init_wiki(path, env=env)

    assert result.branch == "feature/repo-wiki" and result.created_branch
    assert git(path, "rev-parse", "HEAD^") == dev_sha


def test_branch_flag_commits_in_place_on_the_trunk(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)

    result = init_wiki(path, branch="main", env=env)

    assert result.branch == "main" and not result.created_branch
    assert current(path) == "main"
    assert git(path, "log", "-1", "--format=%s", "main") == "Add repo wiki scaffold"
    assert git(path, "branch", "--list", "feature/repo-wiki") == ""


def test_other_branch_commits_in_place(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    git(path, "switch", "-c", "feature/x")

    result = init_wiki(path, env=env)

    assert result.branch == "feature/x" and not result.created_branch
    assert git(path, "log", "-1", "--format=%s", "feature/x") == "Add repo wiki scaffold"


def test_refuses_a_non_empty_wiki(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    commit_file(path, "docs/wiki/x.md", "x\n", "Add wiki page")

    with pytest.raises(InitRefused, match="already exists"):
        init_wiki(path, env=env)

    assert git(path, "branch", "--list", "feature/repo-wiki") == ""
    assert git(path, "status", "--porcelain", "--untracked-files=all") == ""


def test_refusal_after_switch_rolls_back(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    git(path, "switch", "-c", "dev")
    commit_file(path, "docs/wiki/index.md", "# Index\n", "Add wiki on dev")
    git(path, "config", "roadmap.trunk", "dev")
    git(path, "switch", "main")

    with pytest.raises(InitRefused, match="already exists"):
        init_wiki(path, env=env)

    assert current(path) == "main"
    assert git(path, "branch", "--list", "feature/repo-wiki") == ""
    assert not (path / "docs" / "wiki").exists()


def test_empty_wiki_dir_is_replaced(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    (path / "docs" / "wiki").mkdir(parents=True)

    init_wiki(path, env=env)

    assert (path / "docs" / "wiki" / "index.md").is_file()
    assert not list((path / "docs").glob(".wiki-install-*"))


def test_detached_head_refuses(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    git(path, "checkout", "--detach")

    with pytest.raises(InitRefused, match="detached HEAD"):
        init_wiki(path, env=env)

    assert not (path / "docs").exists()


def test_dirty_claude_md_is_held(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    (path / "CLAUDE.md").write_text("# Project\n\nuser edit\n", encoding="utf-8")

    result = init_wiki(path, env=env)

    assert result.claude_md == "held: dirty"
    assert "CLAUDE.md" not in head_files(path)
    text = (path / "CLAUDE.md").read_text(encoding="utf-8")
    assert "<!-- roadwiki -->" in text and "user edit" in text
    assert git(path, "diff", "--cached") == ""


def test_non_utf8_claude_md_is_held_with_the_block(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    (path / "CLAUDE.md").write_bytes("# Project\r\n".encode("utf-16"))  # PowerShell 5.1's `>`
    git(path, "commit", "-am", "Re-encode CLAUDE.md")
    before = (path / "CLAUDE.md").read_bytes()
    cmd = [sys.executable, str(SCRIPT), str(path)]

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env={**os.environ, **env})

    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["claude_md"] == "held: marker problem"
    assert payload["pointer_block"] == POINTER_BLOCK
    assert (path / "CLAUDE.md").read_bytes() == before
    assert "CLAUDE.md" not in head_files(path)
    assert git(path, "log", "-1", "--format=%s") == "Add repo wiki scaffold"


def test_user_staged_file_stays_staged_and_out(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    (path / "other.txt").write_text("mine\n", encoding="utf-8")
    git(path, "add", "other.txt")

    result = init_wiki(path, env=env)

    assert result.claude_md == "committed"
    assert "other.txt" not in head_files(path)
    assert git(path, "diff", "--cached", "--name-only") == "other.txt"


def test_branch_flag_naming_another_existing_branch_refuses(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    git(path, "branch", "feature/y")
    y_sha = git(path, "rev-parse", "feature/y")

    with pytest.raises(InitRefused):
        init_wiki(path, branch="feature/y", env=env)

    assert current(path) == "main"
    assert not (path / "docs" / "wiki").exists()
    assert git(path, "rev-parse", "feature/y") == y_sha


def test_commit_failure_rolls_everything_back(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    hook = path / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\necho 'hook says no' >&2\nexit 1\n")
    hook.chmod(0o755)
    (path / "other.txt").write_text("mine\n", encoding="utf-8")
    git(path, "add", "other.txt")
    claude_before = (path / "CLAUDE.md").read_bytes()
    cmd = [sys.executable, str(SCRIPT), str(path)]

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env={**os.environ, **env})

    assert proc.returncode == 1, proc.stdout + proc.stderr
    error = json.loads(proc.stdout)["error"]
    assert error.startswith("hook says no"), error
    assert current(path) == "main"
    assert git(path, "branch", "--list", "feature/repo-wiki") == ""
    assert not (path / "docs").exists()
    assert (path / "CLAUDE.md").read_bytes() == claude_before
    assert git(path, "diff", "--cached", "--name-only") == "other.txt"
    assert git(path, "status", "--porcelain", "--untracked-files=all") == "A  other.txt"


def test_every_child_gets_closed_stdin_and_a_timeout(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = repo(tmp_path)
    real_run = subprocess.run
    calls: list[tuple[list[str], dict]] = []

    def recording_run(cmd, *args, **kwargs):
        calls.append((list(cmd), kwargs))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    init_wiki(path, env=env)
    seen = list(calls)
    monkeypatch.undo()

    assert any("commit" in cmd for cmd, _ in seen)
    assert any(cmd[-1].endswith("lint.py") for cmd, _ in seen)
    for cmd, kwargs in seen:
        assert kwargs.get("stdin") is subprocess.DEVNULL, cmd
        assert kwargs.get("timeout"), cmd


def test_commit_timeout_rolls_back(
    tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = repo(tmp_path)
    real_run = subprocess.run

    def hanging_commit(cmd, *args, **kwargs):
        if "commit" in cmd:
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout") or 0)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", hanging_commit)
    with pytest.raises(InitRefused, match="timed out"):
        init_wiki(path, env=env)
    monkeypatch.undo()

    assert current(path) == "main"
    assert git(path, "branch", "--list", "feature/repo-wiki") == ""
    assert not (path / "docs").exists()
    assert git(path, "status", "--porcelain", "--untracked-files=all") == ""


def test_cli_prints_json_and_exit_codes(tmp_path: Path, env: dict[str, str]) -> None:
    path = repo(tmp_path)
    run_env = {**os.environ, **env}
    cmd = [sys.executable, str(SCRIPT), str(path), "--trailer", "Co-Authored-By: Test <t@example.com>"]

    first = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=run_env)
    assert first.returncode == 0, first.stdout + first.stderr
    payload = json.loads(first.stdout)
    assert set(payload) == {f.name for f in fields(InitResult)}
    assert git(path, "log", "-1", "--format=%b").strip() == "Co-Authored-By: Test <t@example.com>"

    second = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=run_env)
    assert second.returncode == 1
    assert "error" in json.loads(second.stdout)
