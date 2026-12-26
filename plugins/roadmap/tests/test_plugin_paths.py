"""Tests for plugin_paths: sibling plugins, the data folder and the config folder."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any, Dict

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plugin_paths as pp  # noqa: E402
import roadmap_state as rs  # noqa: E402  (imported while conftest still points at the siblings)

PLUGINS = SCRIPTS.parents[1]
STATE_SCRIPT = SCRIPTS / "roadmap_state.py"
BOARD_SCRIPT = SCRIPTS / "roadmap_board.py"
COPIED_SCRIPTS = ("roadmap_state.py", "roadmap_board.py", "plugin_paths.py", "settings.py", "doctor.py")
ORIGINAL_PATH = os.environ.get("PATH", "")
GIT = shutil.which("git") or "git"
MISSING_ROADGIT = "The roadgit plugin is not installed or is disabled. Fix: claude plugin install roadgit@cowwbell"
MISSING_ROADWIKI = "The roadwiki plugin is not installed or is disabled. Fix: claude plugin install roadwiki@cowwbell"
VERSIONS_LINE = (
    "roadmap and roadgit are at different versions. Fix: claude plugin update roadgit@cowwbell, then claude "
    "plugin update roadmap@cowwbell, then restart Claude Code"
)

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


@pytest.fixture(autouse=True)
def _no_sibling_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """conftest points every sibling at this checkout; these tests resolve them for real."""
    for key in [k for k in os.environ if k.startswith("ROADMAP_PLUGIN_")]:
        monkeypatch.delenv(key)
    monkeypatch.setattr(pp, "_DATA_OPTION", None)


def _install(base: Path, name: str, version: str) -> Path:
    """A plugin cache folder as the CLI lays it out: <config>/plugins/cache/cowwbell/<name>/<version>."""
    path = base / "plugins" / "cache" / "cowwbell" / name / version
    (path / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (path / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    return path


def _cache(data: Path) -> Dict[str, Any]:
    path = data / pp.CACHE_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _env(**extra: str) -> Dict[str, str]:
    """os.environ without any sibling override or inherited data folder, plus `extra`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ROADMAP_PLUGIN_")}
    env.pop("CLAUDE_PLUGIN_DATA", None)
    env.update(extra)
    return env


def _run(script: Path, cwd: Path, env: Dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, env=env, capture_output=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)


def _copy_scripts(base: Path) -> Path:
    """roadmap's scripts at <base>/plugins/roadmap/scripts, with no sibling plugin beside them."""
    scripts = base / "plugins" / "roadmap" / "scripts"
    scripts.mkdir(parents=True)
    for name in COPIED_SCRIPTS:
        shutil.copy2(SCRIPTS / name, scripts / name)
    return scripts


def _load_copy(scripts: Path, tag: str) -> ModuleType:
    """Import a copied plugin_paths.py under its own module name (its __file__ is the copy)."""
    spec = importlib.util.spec_from_file_location(f"plugin_paths_{tag}", scripts / "plugin_paths.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run([GIT, "init", "-q", str(path)], check=True, capture_output=True)
    return path


def _empty_path(base: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """PATH holds one empty folder: no `claude` anywhere."""
    empty = base / "empty-bin"
    empty.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PATH", str(empty))
    return empty


# --------------------------------------------------------------------------
# plugin_root
# --------------------------------------------------------------------------


def test_env_override_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> None:
    listed = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", listed)]).install(monkeypatch)
    chosen = tmp_path / "chosen roadgit"
    chosen.mkdir()
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADGIT", str(chosen))
    assert pp.plugin_root("roadgit") == chosen
    assert pp.plugin_root("roadgit", refresh=True) == chosen
    assert fake.calls() == [], "an override never asks the CLI"
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADGIT", str(tmp_path / "nowhere"))
    with pytest.raises(pp.PluginMissing, match="^The roadgit plugin is not installed"):
        pp.plugin_root("roadgit")


def test_sibling_only_without_claude_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                         make_entry: Any) -> None:
    _empty_path(tmp_path, monkeypatch)
    assert pp.claude_executable() is None
    assert pp.plugin_root("roadgit") == PLUGINS / "roadgit"
    assert _cache(pp.data_dir()) == {}, "a sibling answer is never cached"
    with pytest.raises(pp.PluginMissing):
        pp.plugin_root("no-such-plugin")
    # with a CLI present, the CLI is the authority: a disabled plugin is missing although the
    # sibling folder exists
    sibling = PLUGINS / "roadgit"
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", sibling, enabled=False)]).install(monkeypatch)
    with pytest.raises(pp.PluginMissing) as caught:
        pp.plugin_root("roadgit")
    assert str(caught.value) == MISSING_ROADGIT
    assert len(fake.calls()) == 1


def test_cli_lookup_is_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1)]).install(monkeypatch)
    assert pp.plugin_root("roadgit") == v1
    assert fake.calls() == ["plugin list --json"]
    assert pp.plugin_root("roadgit") == v1
    assert len(fake.calls()) == 1, "the second call spawns nothing"
    entry = _cache(pp.data_dir())["roadgit"]
    assert Path(entry["path"]) == v1 and entry["version"] == "0123456789ab"
    assert abs(entry["checked"] - time.time()) < 60
    pp.plugin_root("roadgit", refresh=True)
    assert len(fake.calls()) == 2, "refresh=True skips the cache"


def test_stale_cache_is_refreshed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                  make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1)]).install(monkeypatch)
    assert pp.plugin_root("roadgit") == v1
    shutil.rmtree(v1)
    v2 = _install(tmp_path / "cfg", "roadgit", "ba9876543210")
    fake.set_entries([make_entry("roadgit", v2, version="ba9876543210")])
    assert pp.plugin_root("roadgit") == v2, "a cached path that is gone is looked up again"
    assert len(fake.calls()) == 2
    assert Path(_cache(pp.data_dir())["roadgit"]["path"]) == v2


def test_cache_expires(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1)]).install(monkeypatch)
    pp.plugin_root("roadgit")
    cache_file = pp.data_dir() / pp.CACHE_FILE
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["roadgit"]["checked"] = time.time() - pp.CACHE_TTL_S - 5
    cache_file.write_text(json.dumps(data), encoding="utf-8")
    assert pp.plugin_root("roadgit") == v1
    assert len(fake.calls()) == 2, "an answer older than CACHE_TTL_S asks the CLI again"
    pp.plugin_root("roadgit")
    assert len(fake.calls()) == 2, "the fresh answer is cached again"


def test_disabled_after_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    wiki = _install(tmp_path / "cfg", "roadwiki", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1), make_entry("roadwiki", wiki)]).install(monkeypatch)
    pp.plugin_root("roadgit")
    pp.plugin_root("roadwiki")
    fake.set_entries([make_entry("roadgit", v1, enabled=False), make_entry("roadwiki", wiki)])
    assert pp.plugin_root("roadgit") == v1, "inside the window the cache still answers"
    with pytest.raises(pp.PluginMissing) as caught:
        pp.plugin_root("roadgit", refresh=True)
    assert str(caught.value) == MISSING_ROADGIT
    cached = _cache(pp.data_dir())
    assert "roadgit" not in cached, "the cache entry is gone"
    assert Path(cached["roadwiki"]["path"]) == wiki, "the other plugins' entries stay"
    with pytest.raises(pp.PluginMissing):
        pp.plugin_root("roadgit")


def test_upgrade_after_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1)]).install(monkeypatch)
    assert pp.plugin_root("roadgit") == v1
    v2 = _install(tmp_path / "cfg", "roadgit", "ba9876543210")
    fake.set_entries([make_entry("roadgit", v2, version="ba9876543210")])
    assert v1.is_dir()
    assert pp.plugin_root("roadgit", refresh=True) == v2
    assert _cache(pp.data_dir())["roadgit"]["version"] == "ba9876543210"
    # a cached version that is not the one in its path is not trusted
    cache_file = pp.data_dir() / pp.CACHE_FILE
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["roadgit"]["path"] = str(v1)
    cache_file.write_text(json.dumps(data), encoding="utf-8")
    calls = len(fake.calls())
    assert pp.plugin_root("roadgit") == v2
    assert len(fake.calls()) == calls + 1


def test_disabled_plugin_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                    make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    wiki = _install(tmp_path / "cfg", "roadwiki", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1, enabled=False), make_entry("roadwiki", wiki)])
    fake.install(monkeypatch)
    with pytest.raises(pp.PluginMissing) as caught:
        pp.plugin_root("roadgit")
    assert str(caught.value) == MISSING_ROADGIT and caught.value.name == "roadgit"
    assert pp.plugin_root("roadwiki") == wiki
    fake.set_entries([])
    with pytest.raises(pp.PluginMissing, match="contract plugin is not installed"):
        pp.plugin_root("contract", refresh=True)
    # another marketplace's plugin of the same name is not this one
    fake.set_entries([{**make_entry("roadgit", v1), "id": "roadgit@elsewhere"}])
    with pytest.raises(pp.PluginMissing):
        pp.plugin_root("roadgit", refresh=True)
    # the same plugin at user and project scope: the enabled entry is the one
    project = _install(tmp_path / "proj", "roadgit", "0123456789ab")
    fake.set_entries([make_entry("roadgit", v1, enabled=False), make_entry("roadgit", project, scope="project")])
    assert pp.plugin_root("roadgit", refresh=True) == project


def test_plugin_path_asks_again_before_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                              make_entry: Any) -> None:
    """After an update the cached folder still exists but lacks a file the new version has: the
    CLI is asked once more before anyone reports the file, or the plugin, missing."""
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1)]).install(monkeypatch)
    assert pp.plugin_root("roadgit") == v1
    v2 = _install(tmp_path / "cfg", "roadgit", "ba9876543210")
    (v2 / "scripts").mkdir()
    (v2 / "scripts" / "new.py").write_text("", encoding="utf-8")
    fake.set_entries([make_entry("roadgit", v2, version="ba9876543210")])
    assert pp.plugin_root("roadgit") == v1, "inside the window the cache still answers"
    calls = len(fake.calls())
    assert pp.plugin_path("roadgit", "scripts", "new.py") == v2 / "scripts" / "new.py"
    assert len(fake.calls()) == calls + 1, "one fresh lookup"
    assert pp.plugin_root("roadgit") == v2, "and the cache now holds the new folder"
    # a file present in the cached folder costs no lookup; one absent everywhere costs one
    assert pp.plugin_path("roadgit", "scripts", "new.py") == v2 / "scripts" / "new.py"
    assert len(fake.calls()) == calls + 1
    assert not pp.plugin_path("roadgit", "scripts", "gone.py").exists()
    assert len(fake.calls()) == calls + 2


def test_plugin_path_after_a_disable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                     make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadwiki", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadwiki", v1)]).install(monkeypatch)
    assert pp.plugin_root("roadwiki") == v1
    fake.set_entries([make_entry("roadwiki", v1, enabled=False)])
    with pytest.raises(pp.PluginMissing) as caught:
        pp.plugin_path("roadwiki", "scripts", "wiki_compile.py")
    assert str(caught.value) == MISSING_ROADWIKI, "the fresh list, not the cached folder, has the last word"


def _prime(data: Path, name: str, folder: Path, version: str) -> None:
    data.mkdir(parents=True, exist_ok=True)
    entry = {"path": str(folder), "version": version, "checked": time.time(), "source": "installPath"}
    (data / pp.CACHE_FILE).write_text(json.dumps({name: entry}), encoding="utf-8")


@pytest.mark.parametrize("old_body", ["API_VERSION = 99\n", None], ids=["other-api", "no-gitstate"])
def test_cached_roadgit_from_before_an_update(tmp_path: Path, fake_claude: Any, make_entry: Any,
                                              old_body: Any) -> None:
    """The cache still names the roadgit folder from before `claude plugin update` (at another
    API, or without gitstate.py): the state tool asks the CLI once more and runs, instead of
    printing the versions or missing line the user has just fixed."""
    old = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    (old / "scripts").mkdir()
    if old_body is not None:
        (old / "scripts" / "gitstate.py").write_text(old_body, encoding="utf-8")
    new = _install(tmp_path / "cfg", "roadgit", "ba9876543210")
    (new / "scripts").mkdir()
    shutil.copy2(PLUGINS / "roadgit" / "scripts" / "gitstate.py", new / "scripts" / "gitstate.py")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", new, version="ba9876543210")])
    data = tmp_path / "data"
    _prime(data, "roadgit", old, "0123456789ab")
    out = _run(STATE_SCRIPT, tmp_path, _env(**fake.env()), "--data", str(data), "models", "show")
    assert out.returncode == 0, out
    assert "roles" in json.loads(out.stdout) and "Traceback" not in out.stderr
    assert fake.calls() == ["plugin list --json"], "exactly one fresh lookup"
    assert Path(_cache(data)["roadgit"]["path"]) == new
    # with the new folder cached, nothing is asked again
    out = _run(STATE_SCRIPT, tmp_path, _env(**fake.env()), "--data", str(data), "models", "show")
    assert out.returncode == 0 and len(fake.calls()) == 1, out


def test_read_from_folder_wins_over_install_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                                 make_entry: Any) -> None:
    cached = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    source = tmp_path / "marketplace" / "plugins" / "roadgit"
    source.mkdir(parents=True)
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", cached, folder=source)]).install(monkeypatch)
    assert pp.plugin_root("roadgit") == source, "the session loads a folder marketplace from its source"
    assert pp.plugin_root("roadgit") == source
    assert len(fake.calls()) == 1, "a readFromFolder answer is cached too (its path holds no version)"
    shutil.rmtree(source)
    with pytest.raises(pp.PluginMissing):
        pp.plugin_root("roadgit")


def test_cli_failure_is_a_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any) -> None:
    fake = fake_claude(tmp_path / "bin").install(monkeypatch)
    monkeypatch.setenv("FAKE_CLAUDE_EXIT", "3")
    with pytest.raises(pp.RoadmapError, match="claude plugin list --json"):
        pp.plugin_root("roadgit")
    monkeypatch.delenv("FAKE_CLAUDE_EXIT")
    fake.listing.write_text("not json", encoding="utf-8")
    with pytest.raises(pp.RoadmapError, match="claude plugin list --json"):
        pp.plugin_root("roadgit")


def test_claude_found_by_which(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> None:
    v1 = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", v1)]).install(monkeypatch)
    assert fake.exe.name == ("claude.cmd" if sys.platform == "win32" else "claude")
    found = pp.claude_executable()
    assert found is not None and os.path.samefile(found, fake.exe)
    assert pp.plugin_root("roadgit") == v1, "the CLI is started by the full path which() found"
    assert fake.calls() == ["plugin list --json"]


# --------------------------------------------------------------------------
# the CLI's plain one-line errors
# --------------------------------------------------------------------------


@needs_git
def test_missing_sibling_is_plain_error(tmp_path: Path, fake_claude: Any) -> None:
    repo = _git_repo(tmp_path / "repo")
    data = tmp_path / "data"
    fake = fake_claude(tmp_path / "bin", [])
    for script, args in ((STATE_SCRIPT, ("--data", str(data), "status")), (BOARD_SCRIPT, ("--state", str(repo / "x.md")))):
        out = _run(script, repo, _env(**fake.env()), *args)
        assert out.returncode == 1, out
        assert out.stderr.strip() == MISSING_ROADGIT, out.stderr
        assert "Traceback" not in out.stderr and out.stdout == ""
    # no CLI and no sibling folder beside the scripts: the same line
    scripts = _copy_scripts(tmp_path / "lonely")
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    out = _run(scripts / "roadmap_state.py", repo, _env(PATH=str(empty)), "--data", str(data), "status")
    assert out.returncode == 1 and out.stderr.strip() == MISSING_ROADGIT, out
    assert "Traceback" not in out.stderr
    # a sibling that goes missing later: roadwiki, resolved only when a command needs it
    env = _env(**fake.env())
    env["PATH"] = os.pathsep.join([str(fake.bin_dir), ORIGINAL_PATH])
    env["ROADMAP_PLUGIN_ROADGIT"] = str(PLUGINS / "roadgit")
    env["ROADMAP_PLUGIN_ROADWIKI"] = str(tmp_path / "uninstalled-roadwiki")
    env["ROADMAP_INSTALLATION"] = rs.installation_id()  # the installation that writes the roadmap below
    (repo / "docs" / "wiki").mkdir(parents=True)
    (repo / "docs" / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    state = rs.init_state("demo", repo, {"concurrency": 1, "slices": [], "gates": []})
    state.path = repo / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    out = _run(STATE_SCRIPT, repo, env, "--data", str(data), "kickoff", "librarian")
    assert out.returncode == 1, out
    assert out.stderr.strip() == MISSING_ROADWIKI, out.stderr
    assert "Traceback" not in out.stderr and out.stdout == ""


def test_gitstate_api_mismatch_is_plain_error(tmp_path: Path) -> None:
    fake = tmp_path / "old roadgit"
    (fake / "scripts").mkdir(parents=True)
    for body in ("API_VERSION = 99\n", "# no API_VERSION at all\n"):
        (fake / "scripts" / "gitstate.py").write_text(body, encoding="utf-8")
        env = _env(ROADMAP_PLUGIN_ROADGIT=str(fake))
        for script, args in ((STATE_SCRIPT, ("--data", str(tmp_path / "data"), "status")),
                             (BOARD_SCRIPT, ("--state", str(tmp_path / "x.md")))):
            out = _run(script, tmp_path, env, *args)
            assert out.returncode == 1, out
            assert out.stderr.strip() == VERSIONS_LINE, out.stderr
            assert "Traceback" not in out.stderr and out.stdout == ""


# --------------------------------------------------------------------------
# data_dir and config_dir
# --------------------------------------------------------------------------


def test_data_dir_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    option, env_dir = tmp_path / "opt", tmp_path / "env"
    plugin_data = tmp_path / "plugins" / "data" / "roadmap-cowwbell"
    monkeypatch.setenv("ROADMAP_DATA_DIR", str(env_dir))
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(plugin_data))
    pp.set_data_option(str(option))
    assert pp.data_dir() == option and option.is_dir(), "--data first, and the folder is created"
    assert os.environ["ROADMAP_DATA_DIR"] == str(option), "child processes inherit the --data folder"
    monkeypatch.setattr(pp, "_DATA_OPTION", None)
    monkeypatch.setenv("ROADMAP_DATA_DIR", str(env_dir))
    assert pp.data_dir() == env_dir and env_dir.is_dir()
    monkeypatch.delenv("ROADMAP_DATA_DIR")
    assert pp.data_dir() == plugin_data and plugin_data.is_dir()
    monkeypatch.delenv("CLAUDE_PLUGIN_DATA")
    with pytest.raises(pp.RoadmapError) as caught:
        pp.data_dir()
    assert str(caught.value) == "roadmap's data folder is unknown; run this through a /roadmap command"
    # the CLI's --data is read from argv, before the subcommand only
    assert pp.data_option(["--data", "x y", "status", "--live", ""]) == "x y"
    assert pp.data_option(["--data=z", "status"]) == "z"
    assert pp.data_option(["--slug", "demo", "--data", "w", "status"]) == "w"
    assert pp.data_option(["status", "--data", "late"]) is None, "only a global option counts"
    assert pp.data_option([]) is None and pp.data_option(["--data"]) is None


def test_claude_plugin_data_trusted_only_when_it_is_roadmaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROADMAP_DATA_DIR")
    other = tmp_path / "plugins" / "data" / "codex-openai-codex"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(other))
    with pytest.raises(pp.RoadmapError, match="data folder is unknown"):
        pp.data_dir()
    assert not other.exists(), "another plugin's folder is left alone"
    own = tmp_path / "plugins" / "data" / "roadmap-cowwbell"
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(own) + os.sep)
    assert pp.data_dir() == own
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", (tmp_path / "roadmapper").as_posix())
    with pytest.raises(pp.RoadmapError):
        pp.data_dir()


def test_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert pp.config_dir() == tmp_path / "cfg"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "~/elsewhere")
    assert pp.config_dir() == Path.home() / "elsewhere"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert pp.config_dir() == Path.home() / ".claude"


# --------------------------------------------------------------------------
# a home folder with a space and an accent
# --------------------------------------------------------------------------


@needs_git
def test_paths_with_space_and_accent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any,
                                     make_entry: Any) -> None:
    base = tmp_path / "sp ace é"
    data = base / "data é"
    # the data folder
    monkeypatch.setenv("ROADMAP_DATA_DIR", str(data))
    assert pp.data_dir() == data and data.is_dir()
    # an override
    chosen = base / "chosen roadgit"
    chosen.mkdir(parents=True)
    monkeypatch.setenv("ROADMAP_PLUGIN_ROADGIT", str(chosen))
    assert pp.plugin_root("roadgit") == chosen
    monkeypatch.delenv("ROADMAP_PLUGIN_ROADGIT")
    # the sibling folder, no CLI
    scripts = _copy_scripts(base)
    sibling = base / "plugins" / "roadgit"
    (sibling / ".claude-plugin").mkdir(parents=True)
    (sibling / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    copy = _load_copy(scripts, "accent")
    _empty_path(base, monkeypatch)
    assert copy.plugin_root("roadgit") == sibling
    # the CLI, its cache, readFromFolder, a disabled plugin
    v1 = _install(base / "cfg é", "roadgit", "0123456789ab")
    fake = fake_claude(base / "bin é", [make_entry("roadgit", v1)]).install(monkeypatch)
    assert pp.plugin_root("roadgit") == v1 and pp.plugin_root("roadgit") == v1
    assert len(fake.calls()) == 1
    assert Path(_cache(data)["roadgit"]["path"]) == v1
    source = base / "source é" / "roadgit"
    source.mkdir(parents=True)
    fake.set_entries([make_entry("roadgit", v1, folder=source)])
    assert pp.plugin_root("roadgit", refresh=True) == source
    fake.set_entries([make_entry("roadgit", v1, enabled=False)])
    with pytest.raises(pp.PluginMissing):
        pp.plugin_root("roadgit", refresh=True)
    # the CLI run from the accented folder: siblings by override, data by --data
    repo = _git_repo(base / "repo é")
    env = _env(ROADMAP_PLUGIN_ROADGIT=str(PLUGINS / "roadgit"), ROADMAP_PLUGIN_ROADWIKI=str(PLUGINS / "roadwiki"),
               ROADMAP_PLUGIN_CONTRACT=str(PLUGINS / "contract"), ROADMAP_NO_GH="1", ROADMAP_NO_FETCH="1")
    env["PATH"] = os.pathsep.join([str(fake.bin_dir), ORIGINAL_PATH])
    out = _run(scripts / "roadmap_state.py", repo, env, "--data", str(data), "status")
    assert "Traceback" not in out.stderr, out.stderr
    assert out.returncode in (0, 1) and isinstance(json.loads(out.stdout), dict), out
    # the same copy with no sibling and no CLI: the plain line
    shutil.rmtree(sibling)
    out = _run(scripts / "roadmap_state.py", repo, _env(PATH=str(base / "empty-bin")), "--data", str(data), "status")
    assert out.returncode == 1 and out.stderr.strip() == MISSING_ROADGIT, out


# --------------------------------------------------------------------------
# where this copy comes from
# --------------------------------------------------------------------------


def _roadmap_copy(root: Path, tag: str) -> ModuleType:
    """plugin_paths.py imported from a roadmap copy at `root`, as a session loads it from there."""
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPTS / "plugin_paths.py", root / "scripts" / "plugin_paths.py")
    return _load_copy(root / "scripts", tag)


def test_origin_is_read_from_where_the_copy_lies(tmp_path: Path) -> None:
    plugins = tmp_path / "cfg" / "plugins"
    installed = _roadmap_copy(plugins / "cache" / "other-place" / "roadmap" / "0123456789ab", "installed")
    assert installed.origin() == "other-place" and installed.plugin_id("roadgit") == "roadgit@other-place"
    assert installed.install_fix("contract") == "claude plugin install contract@other-place"
    assert installed.update_fix("roadgit", "roadmap") == (
        "claude plugin update roadgit@other-place, then claude plugin update roadmap@other-place,"
        " then restart Claude Code")
    assert installed.update_fix("roadwiki", restart=False) == "claude plugin update roadwiki@other-place"
    for n, folder in enumerate(("roadmap", "roadmap~g2")):  # Claude Code adds ~g<n> when it replaces a synced copy
        synced = _roadmap_copy(plugins / "synced" / "an-account" / folder, f"synced{n}")
        assert synced.origin() == "synced" and synced.plugin_id("roadgit") == "roadgit@synced"
        assert synced.install_fix("contract") == (
            "turn contract on at https://claude.ai/customize/plugins, then restart Claude Code")
        assert "claude plugin" not in synced.update_fix("roadgit", restart=False), "a synced plugin has no update command"
        missing = str(synced.PluginMissing("roadgit"))
        assert "Fix: turn roadgit on at " in missing and missing.endswith("run claude plugin enable roadgit@synced")
    moved = _roadmap_copy(tmp_path / "claude-plugins" / "synced" / "an-account" / "roadmap", "moved")
    assert moved.origin() == "synced", "the plugins folder may be a link to a folder of another name"


def test_origin_of_a_copy_loaded_in_place(tmp_path: Path) -> None:
    """Loaded from its marketplace's own folder: the marketplace file names it, this checkout's included.
    A checkout that lies under a folder named `cache` is no install; without a file, the home marketplace."""
    repo = tmp_path / "cache" / "work"
    copy = _roadmap_copy(repo / "plugins" / "roadmap", "in_place")
    assert copy.origin() == pp.HOME_MARKETPLACE
    (repo / ".claude-plugin").mkdir()
    (repo / ".claude-plugin" / "marketplace.json").write_text('{"name": "a-fork"}', encoding="utf-8")
    assert copy.origin() == "a-fork"
    named = tmp_path / "synced"  # a checkout in a folder of that name
    (named / ".claude-plugin").mkdir(parents=True)
    (named / ".claude-plugin" / "marketplace.json").write_text('{"name": "a-fork"}', encoding="utf-8")
    assert _roadmap_copy(named / "plugins" / "roadmap", "in_place_synced").origin() == "a-fork"
    assert pp.origin() == pp.HOME_MARKETPLACE


def test_synced_sibling_is_found_and_its_answer_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       fake_claude: Any, make_entry: Any) -> None:
    """The listing as Claude Code 2.1.358 prints it for synced plugins: scope `synced`, version `unknown`, a
    folder not named after the version. The same plugin from a marketplace is taken only when the
    listing says that it is the copy that loads: the synced entry then has no path and names it."""
    account = tmp_path / "cfg" / "plugins" / "synced" / "an-account"
    copy = _roadmap_copy(account / "roadmap", "synced_sibling")
    sibling = account / "roadgit~g2"
    sibling.mkdir()
    market = _install(tmp_path / "cfg", "roadgit", "0123456789ab")
    entry = {"id": "roadgit@synced", "version": "unknown", "scope": "synced", "enabled": True,
             "installPath": str(sibling)}
    fake = fake_claude(tmp_path / "bin", [make_entry("roadgit", market), entry]).install(monkeypatch)
    assert copy.plugin_root("roadgit") == sibling and copy.plugin_root("roadgit") == sibling
    assert len(fake.calls()) == 1, "the second lookup reads the cache"
    fake.set_entries([make_entry("roadgit", market), {**entry, "enabled": False}])
    with pytest.raises(copy.PluginMissing):
        copy.plugin_root("roadgit", refresh=True)
    shadowed = {**entry, "installPath": "", "noteDetails": [
        {"type": "synced-plugin-shadowed", "related": "roadgit@cowwbell"}]}
    fake.set_entries([shadowed, make_entry("roadgit", market)])
    assert copy.plugin_root("roadgit", refresh=True) == market and copy.plugin_root("roadgit") == market
    fake.set_entries([shadowed, {**make_entry("roadgit", market), "enabled": False}])
    with pytest.raises(copy.PluginMissing):
        copy.plugin_root("roadgit", refresh=True)
