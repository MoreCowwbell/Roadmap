"""Invariants every roadwiki SKILL.md must keep."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ("check", "init", "compile")
INTERPRETER_LINE = "If `python3` is not found (usual on Windows), run the same command with `python`."


def frontmatter(text):
    assert text.startswith("---\n"), "no frontmatter"
    block = text.split("---\n", 2)[1]
    return {k.strip(): v.strip() for k, v in
            (ln.split(":", 1) for ln in block.splitlines() if ":" in ln)}


def skill_text(name):
    path = ROOT / "skills" / name / "SKILL.md"
    if not path.exists():
        pytest.skip(f"{name} not written yet")
    return path.read_text(encoding="utf-8")


def test_plugin_manifest_lists_every_command():
    manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert sorted(manifest["skills"]) == sorted(f"./skills/{c}" for c in COMMANDS)
    assert manifest["name"] == "roadwiki"
    assert "version" not in manifest
    marketplace = json.loads((ROOT.parents[1] / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    owner = marketplace["owner"]["name"]
    assert isinstance(owner, str) and owner
    assert manifest["author"] == {"name": owner}
    assert manifest["license"] == "MIT"


@pytest.mark.parametrize("name", COMMANDS)
def test_skill_frontmatter_name_matches_folder(name):
    fm = frontmatter(skill_text(name))
    assert fm["name"] == name
    assert f"/roadwiki:{name}" in fm["description"]


@pytest.mark.parametrize("name", ("check", "init", "compile"))
def test_librarian_side_skills_are_user_invoked_only(name):
    assert frontmatter(skill_text(name)).get("disable-model-invocation") == "true"


@pytest.mark.parametrize("name,phrases", [
    ("init", ("docs/wiki", "templates/wiki", "not empty", "{{repo}}",
              "rename", "git-common-dir", "rmdir", "keeps a changelog", "<!-- roadwiki -->",
              "<!-- /roadwiki -->", "newnote.py", "feature/repo-wiki", "roadmap.trunk",
              'git commit -m "Add repo wiki scaffold"', "-- docs/wiki CLAUDE.md", "never pushes",
              "never `--no-verify`", "Type `/roadgit` to open the PR.", 'git -C "<repo>"',
              "check-ignore", "--no-track", "**Rollback:**", "repeat step 2", "origin/HEAD",
              "lone marker", "wiki_init.py", "--branch", "--trailer",
              'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki_init.py"', INTERPRETER_LINE)),
    ("compile", ("wiki_compile.py", "lock", "unlock <token>", "validate", "archive", "one raw note",
                 "roadmap.trunk", "feature/wiki-compile-", "never push", "lease",
                 "trust: reviewed", "untrusted", "touched-path list", "## Provides",
                 "Never `git add docs/wiki`", "ls-files", "lock lost",
                 "Trigger ONLY on /roadwiki:compile, or by a roadmap run's librarian subagent;",
                 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki_compile.py"', INTERPRETER_LINE)),
    ("check", ("docs/wiki/index.md", "## This repo",
               "newnote", "check-<branch>", "never writes a page", "delete the unused",
               'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki_compile.py"', INTERPRETER_LINE)),
])
def test_skill_states_its_load_bearing_rules(name, phrases):
    text = skill_text(name)
    for phrase in phrases:
        assert phrase in text, f"{name}: missing '{phrase}'"


def test_interface_sections_are_cumulative_per_author():
    """Acceptance step 1: three slices' interface blocks for one component kept only one,
    because each replaced the sections wholesale. Compile now merges per author through the
    script, and the schema says so."""
    text = skill_text("compile")
    schema = (ROOT / "templates" / "wiki" / "schema.md").read_text(encoding="utf-8")
    for doc in (text, schema):
        assert "wholesale" not in doc
        assert "one bullet per author" in doc
    assert "interface <page> --note <file>" in text
    assert "never edit these sections by hand" in text.lower()
    assert "schema.md" in text.split("interface <page> --note <file>", 1)[1].split("\n   - ", 1)[0]
