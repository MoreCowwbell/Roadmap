"""Tests for the roadgit plugin's manifest, skill documents and portability."""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / "scripts" / "gitstate.py"
sys.path.insert(0, str(SCRIPT.parent))

import gitstate  # noqa: E402

SKILLS = ["roadgit", "go", "release", "prod", "integrate", "vtag"]

SCRIPT_COMMAND = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gitstate.py"'
INTERPRETER_LINE = (
    "If `python3` is not found (usual on Windows), run the same command with `python`."
)

# Shapes, not words: a path into one user's Claude config, a drive or user path, a slash command
# outside this marketplace's plugins, a git config key outside `roadmap.` and git's own, and an
# environment variable the plugins do not define.
MACHINE_PATHS = [re.compile(re.escape(p)) for p in ("$HOME/.claude", "~/.claude/skills")] + [
    re.compile(r"(?<![\w\\])[A-Za-z]:(?:\\{1,2}|/)(?=\w)"),
    re.compile(r"(?:/Users/|/home/|\\Users\\)(?![<$%{~*])\w"),
]
NAMESPACED = re.compile(r"(?<![\w./~-])/([a-z][a-z0-9-]*):")
BARE_COMMAND = re.compile(r"`/([a-z][a-z0-9-]*)(?=[` ])")
CONFIG_KEY = re.compile(r"git config (?:--[\w-]+ )*`?([a-z][\w-]*)\.[a-zA-Z]")
GIT_CONFIG_NAMESPACES = {"roadmap", "user", "core", "commit", "tag", "init"}
ENV_VAR = re.compile(r"\$\{?([A-Z][A-Z0-9_]*)(?![a-z])")
ENV_PREFIXES = ("CLAUDE_PLUGIN_", "GITSTATE_", "ROADMAP_", "HOME", "ARGUMENTS")


def _marketplace() -> dict:
    return json.loads((PLUGIN.parents[1] / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))


def _skill_text(name: str) -> str:
    return (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def _frontmatter(text: str) -> list[str]:
    assert text.startswith("---\n"), "SKILL.md must open with frontmatter"
    end = text.index("\n---", 4)
    return text[4:end].splitlines()


def _shipped_files() -> list[Path]:
    files = []
    for path in sorted(PLUGIN.rglob("*")):
        parts = path.relative_to(PLUGIN).parts
        if not path.is_file() or "tests" in parts or "__pycache__" in parts:
            continue
        if path.suffix == ".pyc" or parts == (".claude-plugin", "icon.png"):  # the one image, no text
            continue
        files.append(path)
    return files


def test_manifest() -> None:
    raw = (PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    manifest = json.loads(raw)
    assert manifest["name"] == "roadgit"
    assert "version" not in manifest
    assert "email" not in raw
    marketplace = json.loads((PLUGIN.parents[1] / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    owner = marketplace["owner"]["name"]
    assert isinstance(owner, str) and owner
    assert manifest["author"] == {"name": owner}
    assert manifest["license"] == "MIT"
    assert len(manifest["skills"]) == len(SKILLS)
    assert sorted(manifest["skills"]) == sorted(f"./skills/{name}" for name in SKILLS)
    for name in SKILLS:
        assert (PLUGIN / "skills" / name / "SKILL.md").is_file()


def test_no_author_machine_strings() -> None:
    files = _shipped_files()
    assert files
    market = _marketplace()
    plugins = {entry["name"] for entry in market["plugins"]}
    hits = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            where = f"{path.relative_to(PLUGIN)}:{number}"
            hits += [f"{where}: machine path" for rx in MACHINE_PATHS if rx.search(line)]
            commands = [m.group(1) for rx in (NAMESPACED, BARE_COMMAND) for m in rx.finditer(line)]
            hits += [f"{where}: command /{c}" for c in commands if c not in plugins | {"clear"}]
            hits += [f"{where}: config key {m.group(1)}." for m in CONFIG_KEY.finditer(line)
                     if m.group(1) not in GIT_CONFIG_NAMESPACES]
            hits += [f"{where}: variable {m.group(1)}" for m in ENV_VAR.finditer(line)
                     if not m.group(1).startswith(ENV_PREFIXES)]
            if re.search(re.escape(market["name"]) + r"\.[a-z]", line):
                hits.append(f"{where}: the marketplace name as a config namespace")
    assert hits == []


def test_script_path_form() -> None:
    runs = 0
    for name in SKILLS:
        for line in _skill_text(name).splitlines():
            if "gitstate.py" in line:
                runs += 1
                assert SCRIPT_COMMAND in line, f"{name}: {line}"
    assert runs > 0


# A skill document the agent opens with Read keeps the plugin-folder variable unexpanded, so a
# command learned from it has no usable path: a skill that points at another one states every
# gitstate.py command it reaches in its own body.
COMMAND_FORM = re.compile(r'(?:cd "<path>" && )?' + re.escape(SCRIPT_COMMAND) + r" [a-z-]+")
SUBCOMMAND = re.compile(re.escape(SCRIPT_COMMAND) + r" ([a-z-]+)")
SKILL_REFERENCE = re.compile(r"skills/([a-z-]+)/SKILL\.md|\bthe ([a-z-]+) skill\b")
DEFERRED_RUN = re.compile(
    r"(?i)\b(?:run|re-run|execute)\b.*?\b(?:from|as in)\b.*?(?:SKILL\.md|\bthe [a-z-]+ skill\b)"
)
STATED_COMMAND = re.compile(r"`[^`]* [^`]*`")


def _referenced_skills(name: str) -> set[str]:
    refs = set()
    for match in SKILL_REFERENCE.finditer(_skill_text(name)):
        ref = match.group(1) or match.group(2)
        if ref in SKILLS and ref != name:
            refs.add(ref)
    return refs


def test_referring_skill_states_the_referenced_subcommands() -> None:
    pairs = 0
    for name in SKILLS:
        own = set(SUBCOMMAND.findall(_skill_text(name)))
        for ref in _referenced_skills(name):
            pairs += 1
            missing = set(SUBCOMMAND.findall(_skill_text(ref))) - own
            assert not missing, f"{name} relies on {ref} for gitstate.py {sorted(missing)}"
    assert pairs > 0


def test_go_states_every_command_form_of_the_ladder() -> None:
    assert "roadgit" in _referenced_skills("go")
    ladder = set(COMMAND_FORM.findall(_skill_text("roadgit")))
    assert f"{SCRIPT_COMMAND} state" in ladder
    assert f'cd "<path>" && {SCRIPT_COMMAND} state' in ladder
    go = _skill_text("go")
    missing = sorted(form for form in ladder if form not in go)
    assert missing == [], missing
    assert "spelled out only in this document" in " ".join(go.split())


UNFILLED_LINE = (
    "A file you open with Read keeps its plugin paths unfilled: run each gitstate command the roadgit"
    " skill shows as `ROADGIT <subcommand>`"
)


def test_skills_that_read_roadgit_say_how_to_run_its_commands() -> None:
    """go, release and integrate open the roadgit skill with Read, where the plugin folder stays
    unfilled: each one names the filled command, the alias pattern the roadmap skills use."""
    for name in ("go", "release", "integrate"):
        text = _skill_text(name)
        assert "roadgit" in _referenced_skills(name), name
        assert f"In the roadgit skill, `ROADGIT` stands for: {SCRIPT_COMMAND}" in text, name
        assert UNFILLED_LINE in " ".join(text.split()), name


def test_no_command_deferred_to_another_file() -> None:
    sample = "Run the probe as in the roadgit skill."
    assert DEFERRED_RUN.search(sample) and not STATED_COMMAND.search(sample)
    hits = []
    for name in SKILLS:
        text = " ".join(_skill_text(name).splitlines())
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if DEFERRED_RUN.search(sentence) and not STATED_COMMAND.search(sentence):
                hits.append(f"{name}: {sentence}")
    assert hits == []


def test_interpreter_line_in_every_skill() -> None:
    for name in SKILLS:
        assert _skill_text(name).count(INTERPRETER_LINE) == 1, name


def test_python39_floor() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    body = ast.parse(source).body
    assert isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
    first = body[1]
    assert isinstance(first, ast.ImportFrom) and first.module == "__future__"
    assert [alias.name for alias in first.names] == ["annotations"]
    # Best effort: rejects syntax newer than 3.9 (match statements and the like).
    ast.parse(source, feature_version=(3, 9))


def test_bare_command_name() -> None:
    assert "name: roadgit" in _frontmatter(_skill_text("roadgit"))


def test_frontmatter_kept() -> None:
    for name in SKILLS:
        assert "disable-model-invocation: true" in _frontmatter(_skill_text(name)), name


def test_api_version() -> None:
    assert gitstate.API_VERSION == 1


def test_release_question_matches_the_roadmap_close() -> None:
    """A merge into main may deploy a live site; roadgit asks it in the words /roadmap:done uses."""
    release = _skill_text("release")
    question = "Release <trunk> → <main>: <n> commits. This pushes to <main>, which may deploy your live site. Go?"
    assert question in release.splitlines()
    done = (PLUGIN.parents[1] / "plugins" / "roadmap" / "skills" / "done" / "SKILL.md").read_text(encoding="utf-8")
    assert question in [line.strip() for line in done.splitlines()]
    assert "production" not in release and "every user" not in release


def test_risky_suffixes_are_listed_in_the_skill() -> None:
    """Every suffix gitstate flags is named in the skill's flag_risky_files row, and the size rule too."""
    row = next(line for line in _skill_text("roadgit").splitlines() if line.startswith("| `flag_risky_files` |"))
    for suffix in sorted(gitstate.RISKY_SUFFIXES - {".pem", ".key", ".p12", ".pfx"}):
        assert f"`{suffix}`" in row, suffix
    assert gitstate.MAX_SAFE_BYTES == 5 * 1024 * 1024 and "over 5 MB" in row


def test_every_flag_has_a_row_in_the_flag_table() -> None:
    """Every flag gitstate can return is explained in the roadgit skill's flag table."""
    flags = set(re.findall(r'"(flag_[a-z_]+)"', SCRIPT.read_text(encoding="utf-8")))
    assert "flag_fork_pr" in flags
    rows = set(re.findall(r"^\| `(flag_[a-z_]+)` \|", _skill_text("roadgit"), re.MULTILINE))
    assert sorted(flags - rows) == []


def test_go_never_merges_a_fork_pr() -> None:
    go = " ".join(_skill_text("go").split())
    assert "A PR from a fork is never merged and never stops the climb" in go
    lines = " ".join(_skill_text("roadgit").split())
    assert "A PR from a fork (`cross_repo`) is named in the `clean` line, never merged, and never blocks" in lines
    row = next(line for line in _skill_text("roadgit").splitlines() if line.startswith("| `flag_fork_pr` |"))
    assert "never merges a fork's PR" in row and "on GitHub themselves" in row
