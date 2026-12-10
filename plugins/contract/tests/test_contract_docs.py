"""Invariants the /contract SKILL.md keeps for a roadmap slice lead, and the git behaviour they rely on."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
SKILL = PLUGIN / "skills" / "contract" / "SKILL.md"
MANIFEST = PLUGIN / ".claude-plugin" / "plugin.json"
AGENT = PLUGIN / "agents" / "evaluator.md"
AGENT_NAME = "contract:evaluator"
RUNNER = '"${CLAUDE_PLUGIN_ROOT}/scripts/verify.py"'
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


def test_roadmap_section_states_its_three_overrides() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert "## 7. Inside a roadmap slice" in text
    assert "rev-parse --git-path info/exclude" in text and ".harness/" in text
    assert "SendMessage" in text and "the orchestrator" in text
    assert "tasks/roadmap/<id>.md" in text and "overriding \"don't maintain both\"" in text
    assert text.index("## 7. Inside a roadmap slice") < text.index("## Anti-scope")


@needs_git
def test_harness_exclude_keeps_a_linked_worktree_clean(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# repo\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-m", "Initial commit")
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-b", "feature/s", str(wt))

    exclude = Path(git(wt, "rev-parse", "--git-path", "info/exclude"))
    if not exclude.is_absolute():
        exclude = wt / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write(".harness/\n")
    harness = wt / ".harness"
    harness.mkdir()
    for name in ("contract.md", "progress.md", "log.md"):
        (harness / name).write_text(f"# {name}\n", encoding="utf-8")

    assert git(wt, "status", "--porcelain", "--untracked-files=all") == ""
    # In a linked worktree `.git` is a file, so the naive `.git/info/exclude` path would not exist.
    assert not (wt / ".git").is_dir()


def test_manifest_names_the_plugin_without_version_or_email() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["name"] == "contract"
    assert "version" not in manifest
    marketplace = json.loads((PLUGIN.parents[1] / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    owner = marketplace["owner"]["name"]
    assert isinstance(owner, str) and owner
    assert manifest["author"] == {"name": owner}
    assert manifest["license"] == "MIT"
    assert "@" not in MANIFEST.read_text(encoding="utf-8")


def test_evaluator_agent_ships_with_the_plugin() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    text = AGENT.read_text(encoding="utf-8")
    assert re.search(r"(?m)^name: evaluator$", text)
    assert re.search(r"(?m)^tools: Read, Grep, Glob, Bash$", text)
    assert "stub" not in text.lower()
    # Auto-discovered from agents/; a manifest that lists agents must still include this one.
    if "agents" in manifest:
        assert "evaluator.md" in json.dumps(manifest["agents"])


def test_skill_names_the_agent_and_the_runner_path() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert re.search(r"(?m)^name: contract$", text)
    assert "disable-model-invocation" not in text
    assert f"`{AGENT_NAME}`" in text
    assert RUNNER in text
    assert f"python3 {RUNNER}" in text
    # The variable never appears outside double quotes.
    assert text.count("${CLAUDE_PLUGIN_ROOT}") == text.count('"${CLAUDE_PLUGIN_ROOT}/')
    assert "this skill's directory" not in text and "this skill's `scripts/verify.py`" not in text


def _frontmatter(text: str) -> str:
    assert text.startswith("---\n"), "frontmatter must open the file"
    return text[4 : text.index("\n---", 4)]


def test_skill_and_evaluator_pin_no_model() -> None:
    for path in (SKILL, AGENT):
        assert not re.search(r"(?m)^model\s*:", _frontmatter(path.read_text(encoding="utf-8"))), path.name


def test_skill_reads_no_user_config() -> None:
    """The skill runs on its own words: it points at no settings file and at no named section of
    a user's CLAUDE.md, since neither exists on another machine."""
    text = SKILL.read_text(encoding="utf-8")
    assert "settings.json" not in text
    assert not re.search(r"CLAUDE\.md [A-Z][a-z]+ [A-Z][a-z]+", text), "a named CLAUDE.md section"


def test_codex_line_still_names_its_fallback() -> None:
    text = SKILL.read_text(encoding="utf-8")
    line = next(row for row in text.splitlines() if "codex:codex-rescue" in row and "adversarially" in row)
    assert "by Codex when available" in line
    assert "otherwise from the evaluator's seat yourself" in line
    assert "Codex is a second opinion, never a dependency" in line


def test_skill_keeps_maintenance_and_anti_scope() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert "## Anti-scope" in text
    assert "Do not add process steps to this file." in text
    assert (
        "*Maintenance: re-read this skill against each new model release; "
        "delete anything the model now does for free.*"
    ) in text
