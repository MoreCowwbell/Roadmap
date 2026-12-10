"""wiki_compile's branch check against real temporary git repos (git is never mocked).

A tag named like the trunk never blocks a compile.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import wiki_compile as cc  # noqa: E402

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


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    return repo


def test_a_tag_named_like_the_trunk_does_not_block_compile(tmp_path: Path) -> None:
    """Bare `dev` resolves to the tag, so `--abbrev-ref HEAD` printed `heads/dev` and the
    trunk check refused the trunk checkout itself."""
    repo = make_repo(tmp_path)
    git(repo, "tag", "dev")
    git(repo, "checkout", "-q", "-b", "dev")
    git(repo, "commit", "-q", "--allow-empty", "-m", "dev work")
    git(repo, "config", "roadmap.trunk", "dev")
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "heads/dev"
    assert cc.current_branch(repo) == "dev"
    assert cc.compile_allowed_here(repo) is None


def test_current_branch_is_head_when_detached(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    assert cc.current_branch(repo) == "main"
    git(repo, "checkout", "-q", "--detach")
    assert cc.current_branch(repo) == "HEAD"
    assert "this checkout is on 'HEAD'" in (cc.compile_allowed_here(repo) or "")


def test_current_branch_raises_outside_a_repository(tmp_path: Path) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        cc.current_branch(tmp_path)
