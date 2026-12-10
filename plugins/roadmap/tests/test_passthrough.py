"""The two passthroughs: a sibling plugin's script, reached through roadmap_state.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "roadmap_state.py"


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "plain repo"
    repo.mkdir()
    for args in (("init", "-q"), ("config", "user.email", "t@example.com"), ("config", "user.name", "t"),
                 ("commit", "-q", "--allow-empty", "-m", "init")):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    return repo


def _run(cwd: Path, data: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--data", str(data), *args], cwd=cwd,
                          capture_output=True, encoding="utf-8")


def test_gitstate_passthrough_runs_roadgit_gitstate(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    out = _run(repo, tmp_path / "data", "gitstate", "state")
    assert out.returncode == 0, out.stderr
    payload = json.loads(out.stdout)
    assert "branch" in payload and "Traceback" not in out.stderr
    prod = _run(repo, tmp_path / "data", "gitstate", "prod-state", "--target", "HEAD")
    assert prod.returncode == 0 and json.loads(prod.stdout)["prod_sha"] is None, "options reach gitstate"
    bad = _run(repo, tmp_path / "data", "gitstate", "nonsense")
    assert bad.returncode != 0 and "Traceback" not in bad.stderr


def test_wiki_passthrough_runs_roadwiki_scripts(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    data = tmp_path / "data"
    found = _run(repo, data, "wiki", "find", "zzzz")
    assert found.returncode == 0 and found.stdout.strip() == "no page matches", found.stderr
    assert "Traceback" not in found.stderr
    page = repo / "docs" / "wiki" / "concepts" / "cart.md"
    page.parent.mkdir(parents=True)
    page.write_text("---\ntitle: Cart\n---\nTLDR: the cart total.\n", encoding="utf-8")
    hit = _run(repo, data, "wiki", "find", "cart")
    assert hit.returncode == 0 and hit.stdout.startswith("[[cart]] — the cart total."), hit.stdout
    elsewhere = _run(tmp_path, data, "wiki", "find", "--wiki", (repo / "docs" / "wiki").as_posix(), "cart")
    assert elsewhere.stdout.startswith("[[cart]]"), "--wiki names another folder"
    listed = _run(repo, data, "wiki", "compile", "--wiki", (repo / "docs" / "wiki").as_posix(), "list")
    assert listed.returncode == 0 and "Traceback" not in listed.stderr
    init = _run(repo, data, "wiki", "init", "--help")
    assert init.returncode == 0 and "wiki_init.py" in init.stdout
