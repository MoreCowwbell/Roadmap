"""roadwiki stands alone: nothing that points outside the repository, the wiki page kinds only,
the template scripts find the installed plugin, and a fresh wiki lints clean."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN / "scripts"
TEMPLATE = PLUGIN / "templates" / "wiki"
sys.path.insert(0, str(SCRIPTS))

import wiki_lint as wl  # noqa: E402

# Shapes matched against every non-test file's name and text: a drive or user path, a path into
# one user's Claude config, a slash command outside this marketplace, an environment variable
# roadwiki neither defines nor reads, and a git config key outside `roadmap.` and git's own.
MACHINE_RX = [re.compile(p) for p in (
    r"(?<![\w\\])[A-Za-z]:(?:\\{1,2}|/)(?=\w)", r"(?:/Users/|/home/|\\Users\\)(?![<$%{~*])\w",
    r"\$HOME/\.claude", r"~/\.claude/skills",
)]
COMMAND_RX = re.compile(r"(?<![\w./~-])/([a-z][a-z0-9-]*):")
ENV_RX = re.compile(r"\$\{?([A-Z][A-Z0-9_]*)(?![a-z])|environ(?:\.get)?\(?\[?[\"']([A-Z][A-Z0-9_]+)")
ENV_OK = ("ROADWIKI_", "CLAUDE_PLUGIN_", "CLAUDE_CODE_", "CLAUDE_CONFIG_DIR", "HOME", "USERPROFILE", "PATH")
CONFIG_RX = re.compile(r"git config (?:--[\w-]+ )*`?([a-z][\w-]*)\.[a-zA-Z]|\"config\", (?:\"--[\w-]+\", )*\"([a-z][\w-]*)\.")
SKIP_DIRS = {"tests", "__pycache__"}
NOT_FOUND = "wiki linter not found: install the roadwiki plugin"


def shipped_files() -> list[Path]:
    """Every non-test file but the icon, which is an image and holds no text to read."""
    files = []
    for dirpath, dirnames, filenames in os.walk(PLUGIN):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        files.extend(Path(dirpath) / f for f in filenames)
    return sorted(f for f in files if f != PLUGIN / ".claude-plugin" / "icon.png")


def load_template(name: str) -> ModuleType:
    """Import a template script without leaving a __pycache__ in the shipped template."""
    path = TEMPLATE / name
    spec = importlib.util.spec_from_file_location(f"roadwiki_template_{path.stem}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


def isolated_env(tmp_path: Path) -> dict[str, str]:
    """No locator variable set, an empty plugin cache, and a home with nothing installed."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("ROADWIKI_SCRIPTS", "CLAUDE_CODE_PLUGIN_CACHE_DIR", "CLAUDE_CONFIG_DIR")}
    cache, home = tmp_path / "empty-cache", tmp_path / "home"
    cache.mkdir()
    home.mkdir()
    env.update(CLAUDE_CODE_PLUGIN_CACHE_DIR=str(cache), HOME=str(home), USERPROFILE=str(home))
    return env


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          encoding="utf-8", errors="replace")
    return proc.stdout.strip()


def test_no_vault_anywhere() -> None:
    """roadwiki keeps its notes in the repository: nothing it ships points outside it."""
    files = shipped_files()
    assert any(f.name == "wiki_lint.py" for f in files)
    market = PLUGIN.parents[1] / ".claude-plugin" / "marketplace.json"
    plugins = {entry["name"] for entry in json.loads(market.read_text(encoding="utf-8"))["plugins"]}
    hits = []
    for f in files:
        rel = f.relative_to(PLUGIN).as_posix()
        text = rel + "\n" + f.read_bytes().decode("utf-8", errors="replace")
        hits += [f"{rel}: {rx.pattern}" for rx in MACHINE_RX if rx.search(text)]
        hits += [f"{rel}: command /{ns}:" for ns in COMMAND_RX.findall(text) if ns not in plugins]
        hits += [f"{rel}: variable {a or b}" for a, b in ENV_RX.findall(text) if not (a or b).startswith(ENV_OK)]
        hits += [f"{rel}: git config {a or b}." for a, b in CONFIG_RX.findall(text)
                 if (a or b) not in ("roadmap", "user", "core")]
    assert hits == []


def test_lint_has_no_personal_domains() -> None:
    schema = (TEMPLATE / "schema.md").read_text(encoding="utf-8")
    section = schema.split("## Entity kinds", 1)[1].split("\n## ", 1)[0]
    kinds = set(re.findall(r"^- `([a-z-]+)` —", section, re.M))
    assert kinds == {"component", "decision", "dependency"}
    assert wl.PROJECT_KINDS == kinds
    extra = set().union(*getattr(wl, "KIND_VOCAB", {}).values()) - kinds
    assert extra == set()


@pytest.mark.parametrize("name", ["lint.py", "newnote.py"])
def test_template_locator_env_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    name: str) -> None:
    module = load_template(name)
    cache = tmp_path / "cache" / "market" / "roadwiki" / "abc123" / "scripts"
    cache.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", str(tmp_path))  # the plugins root, not cache/ itself
    monkeypatch.setenv("ROADWIKI_SCRIPTS", str(tmp_path))
    assert module.find_roadwiki_scripts() == tmp_path
    monkeypatch.delenv("ROADWIKI_SCRIPTS")
    assert module.find_roadwiki_scripts() == cache


@pytest.mark.parametrize("name", ["lint.py", "newnote.py"])
def test_template_locator_cache_newest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       name: str) -> None:
    module = load_template(name)
    cache = tmp_path / "plugins é" / "cache"
    now = 1_900_000_000

    def version(plugin: str, ver: str, age: int, orphaned: bool = False) -> Path:
        scripts = cache / "market" / plugin / ver / "scripts"
        scripts.mkdir(parents=True)
        if orphaned:
            (scripts.parent / ".orphaned_at").write_text("1", encoding="utf-8")
        for p in (scripts, scripts.parent):
            os.utime(p, (now - age, now - age))
        return scripts

    version("roadwiki", "old111", 3000)
    newer = version("roadwiki", "new222", 2000)
    version("roadwiki", "gone333", 10, orphaned=True)  # superseded copy awaiting cleanup
    version("other", "zzz999", 0)                      # a different plugin's newer scripts
    monkeypatch.delenv("ROADWIKI_SCRIPTS", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", str(cache.parent))
    assert module.find_roadwiki_scripts() == newer


def test_template_lint_without_plugin_exits_zero(tmp_path: Path) -> None:
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    shutil.copy2(TEMPLATE / "lint.py", wiki / "lint.py")
    proc = subprocess.run([sys.executable, str(wiki / "lint.py")], cwd=str(tmp_path),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", env=isolated_env(tmp_path), timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip() == NOT_FOUND


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_init_then_lint_roundtrip(tmp_path: Path) -> None:
    repo = tmp_path / "my repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "CLAUDE.md").write_text("# Project\n", encoding="utf-8")
    git(repo, "add", "CLAUDE.md")
    git(repo, "commit", "-m", "Initial commit")
    env = isolated_env(tmp_path)

    init = subprocess.run([sys.executable, str(SCRIPTS / "wiki_init.py"), str(repo)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=300)
    assert init.returncode == 0, init.stdout + init.stderr
    assert (repo / "docs" / "wiki" / "index.md").is_file()

    lint = subprocess.run([sys.executable, str(SCRIPTS / "wiki_lint.py"), str(repo)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=120)
    assert lint.returncode == 0, lint.stdout + lint.stderr
    assert lint.stdout.strip().endswith("0 error(s), 0 warning(s)"), lint.stdout

    env["ROADWIKI_SCRIPTS"] = str(SCRIPTS)
    local = subprocess.run([sys.executable, str(repo / "docs" / "wiki" / "lint.py"), "--strict"],
                           cwd=str(repo), stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", env=env, timeout=120)
    assert local.returncode == 0, local.stdout + local.stderr
    assert "0 error(s), 0 warning(s)" in local.stdout


@pytest.mark.parametrize("name", ["lint.py", "newnote.py"])
def test_template_locator_finds_a_synced_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """roadwiki from the user's claude.ai account is found, but an installed copy comes first."""
    module = load_template(name)
    monkeypatch.delenv("ROADWIKI_SCRIPTS", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_PLUGIN_CACHE_DIR", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    account = tmp_path / "plugins" / "synced" / "an-account"
    (account / "roadwiki-extra" / "scripts").mkdir(parents=True)  # another plugin
    assert module.find_roadwiki_scripts() is None
    synced = account / "roadwiki~g2" / "scripts"
    synced.mkdir(parents=True)
    assert module.find_roadwiki_scripts() == synced
    installed = tmp_path / "plugins" / "cache" / "market" / "roadwiki" / "abc123" / "scripts"
    installed.mkdir(parents=True)
    os.utime(installed, (1_000_000_000, 1_000_000_000))
    assert module.find_roadwiki_scripts() == installed
