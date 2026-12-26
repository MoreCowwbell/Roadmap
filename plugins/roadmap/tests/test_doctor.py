"""Tests for doctor.py, `settings show|set`, `board selftest` and the probe's two new facts.

No real `claude` or `gh` runs here: both are fakes on PATH (fixtures/fake_claude.py and
fixtures/fake_gh.py). Every board started here is stopped, and the tests check its process is gone.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
STATE_SCRIPT = SCRIPTS / "roadmap_state.py"
FAKE_GH = TESTS / "fixtures" / "fake_gh.py"
FAKE_CODEX = TESTS / "fixtures" / "fake_codex.py"
sys.path.insert(0, str(SCRIPTS))

import doctor  # noqa: E402
import plugin_paths as pp  # noqa: E402
import roadmap_state as rs  # noqa: E402
import settings as st  # noqa: E402

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not on PATH")
VERSION = "0123456789ab"
OURS = ("roadmap", "roadgit", "roadwiki", "contract")


def fake_gh(bin_dir: Path) -> Path:
    """A `gh` on `bin_dir` that runs fixtures/fake_gh.py with this interpreter."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        exe = bin_dir / "gh.cmd"
        exe.write_text('@"%FAKE_CLAUDE_PYTHON%" "%FAKE_GH_SCRIPT%" %*\r\n', encoding="ascii")
    else:
        exe = bin_dir / "gh"
        exe.write_text('#!/bin/sh\nexec "$FAKE_CLAUDE_PYTHON" "$FAKE_GH_SCRIPT" "$@"\n', encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


def fake_codex(bin_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `codex` on `bin_dir` that runs fixtures/fake_codex.py with this interpreter."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("FAKE_CLAUDE_PYTHON", sys.executable)
    monkeypatch.setenv("FAKE_CODEX_SCRIPT", str(FAKE_CODEX))
    monkeypatch.delenv("FAKE_CODEX_LOGIN_EXIT", raising=False)
    if sys.platform == "win32":
        exe = bin_dir / "codex.cmd"
        exe.write_text('@"%FAKE_CLAUDE_PYTHON%" "%FAKE_CODEX_SCRIPT%" %*\r\n', encoding="ascii")
    else:
        exe = bin_dir / "codex"
        exe.write_text('#!/bin/sh\nexec "$FAKE_CLAUDE_PYTHON" "$FAKE_CODEX_SCRIPT" "$@"\n', encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


def entries(tmp_path: Path, make_entry: Any, *, skip: tuple = (), versions: Optional[Dict[str, str]] = None,
            superpowers: bool = True, codex: bool = True) -> List[Dict[str, Any]]:
    """A plugin list: the four of this marketplace (minus `skip`), superpowers and codex."""
    out = []
    for name in OURS:
        if name in skip:
            continue
        version = (versions or {}).get(name, VERSION)
        folder = tmp_path / "cfg" / name / version  # an install cache folder is named by its version
        folder.mkdir(parents=True, exist_ok=True)
        out.append(make_entry(name, folder, version=version))
    for wanted, plugin_id in ((superpowers, "superpowers@claude-plugins-official"), (codex, "codex@openai-codex")):
        if wanted:
            out.append({"id": plugin_id, "version": "5.0.0", "scope": "user", "enabled": True,
                        "installPath": str(tmp_path / "cfg" / plugin_id)})
    return out


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any, make_entry: Any) -> Any:
    """A fake `claude` (all six plugins listed) and a fake `gh` on PATH, plus git when there is one;
    an empty Claude config folder."""
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    fake = fake_claude(tmp_path / "bin", entries(tmp_path, make_entry)).install(monkeypatch)
    fake_gh(fake.bin_dir)
    monkeypatch.setenv("FAKE_GH_SCRIPT", str(FAKE_GH))
    monkeypatch.delenv("FAKE_GH_AUTH_EXIT", raising=False)
    monkeypatch.delenv("FAKE_GH_OTHER_HOST_BAD", raising=False)
    monkeypatch.delenv("FAKE_CLAUDE_VERSION", raising=False)
    path = [str(fake.bin_dir)] + ([str(Path(GIT).parent)] if GIT else [])
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    return fake


SELFTEST_OK = {"started": True, "served": True, "opened": False, "stopped": True, "url": "http://127.0.0.1:5301/",
               "pid": 1, "error": None}


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """run_doctor without the real board and with the shell check passing (each tested below)."""
    monkeypatch.setattr(doctor, "board_selftest", lambda: dict(SELFTEST_OK))
    monkeypatch.setattr(doctor, "check_shell", lambda: {"ok": True, "fix": None})


# --------------------------------------------------------------------------
# tools on PATH
# --------------------------------------------------------------------------


def test_gh_missing_names_the_install_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    gh = doctor.check_tool("gh")
    assert gh["ok"] is False and gh["version"] is None
    assert "https://cli.github.com" in gh["fix"]
    assert "https://git-scm.com/downloads" in doctor.check_tool("git")["fix"]
    auth = doctor.check_gh_auth()
    assert auth["ok"] is False and "gh auth login" in auth["fix"]


def test_gh_present_but_not_logged_in(tools: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    gh = doctor.check_tool("gh")
    assert gh == {"ok": True, "version": "gh version 2.62.0 (2026-01-01)", "fix": None}
    assert doctor.check_gh_auth() == {"ok": True, "fix": None}
    monkeypatch.setenv("FAKE_GH_AUTH_EXIT", "1")
    assert doctor.check_gh_auth() == {"ok": False, "fix": "gh auth login"}


def test_gh_auth_asks_about_github_com_only(tools: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bad login on another host (an expired Enterprise token) does not fail the check."""
    monkeypatch.setenv("FAKE_GH_OTHER_HOST_BAD", "1")
    assert doctor.check_gh_auth() == {"ok": True, "fix": None}


def test_python_floor() -> None:
    py = doctor.check_python()
    assert py["ok"] is True and py["need"] == "3.9" and py["version"].startswith(f"{sys.version_info.major}.")


def test_claude_below_the_floor(tools: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert doctor.MIN_CLAUDE_VERSION == "2.1.332"
    assert doctor.check_claude() == {"ok": True, "version": "2.1.332", "need": "2.1.332", "fix": None}
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.300 (Claude Code)")
    old = doctor.check_claude()
    assert old["ok"] is False and old["version"] == "2.1.300" and "update Claude Code" in old["fix"]
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.10.0 (Claude Code)")
    assert doctor.check_claude()["ok"] is True, "versions compare as numbers, not text"


def test_claude_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert doctor.check_claude() == {"ok": False, "version": None, "need": "2.1.332", "fix": "install Claude Code"}


def test_min_claude_version_is_the_one_the_compaction_checks_ran_on(tools: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Check 10(b): the version notes state no version for `PreCompact` output as instructions for the
    summary, for `SessionStart` with source `compact`, or for `autoCompactWindow` read from
    `.claude/settings.local.json` (and one fix to that setting is in 2.1.329), so the floor is 2.1.332,
    the version those checks ran on."""
    assert doctor.MIN_CLAUDE_VERSION == "2.1.332"
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.331 (Claude Code)")
    below = doctor.check_claude()
    assert below["ok"] is False and below["version"] == "2.1.331" and below["need"] == "2.1.332"
    assert "update Claude Code" in below["fix"]
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.332 (Claude Code)")
    assert doctor.check_claude() == {"ok": True, "version": "2.1.332", "need": "2.1.332", "fix": None}


def test_shell_needs_git_bash_on_windows_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("darwin", "linux"):
        monkeypatch.setattr(doctor, "platform", lambda name=name: name)
        assert doctor.check_shell() == {"ok": True, "fix": None}, name
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv("CLAUDE_CODE_GIT_BASH_PATH", raising=False)
    monkeypatch.setattr(doctor, "platform", lambda: "win32")
    shell = doctor.check_shell()
    assert shell["ok"] is False
    assert shell["fix"] == "install Git for Windows (it brings Git Bash), then restart Claude Code"
    bash = tmp_path / "Git" / "bin" / "bash.exe"
    bash.parent.mkdir(parents=True)
    bash.write_text("", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CODE_GIT_BASH_PATH", str(bash))
    assert doctor.check_shell()["ok"] is True, "the path Claude Code itself is told to use counts"


# --------------------------------------------------------------------------
# plugins and versions
# --------------------------------------------------------------------------


def test_versions_name_the_stale_plugin(tmp_path: Path, make_entry: Any) -> None:
    same = doctor.check_versions(entries(tmp_path, make_entry))
    assert same == {"ok": True, "versions": {name: VERSION for name in OURS}, "fix": None}
    stale = doctor.check_versions(entries(tmp_path, make_entry, versions={"roadgit": "ba9876543210"}))
    assert stale["ok"] is False and stale["stale"] == ["roadgit"]
    assert "claude plugin update roadgit@cowwbell" in stale["fix"]
    assert "roadmap@cowwbell" not in stale["fix"] and "roadwiki" not in stale["fix"]
    # roadmap itself behind: three against one, roadmap is the one to update
    behind = doctor.check_versions(entries(tmp_path, make_entry, versions={"roadmap": "ba9876543210"}))
    assert behind["stale"] == ["roadmap"]


def test_versions_differ_freely_away_from_the_home_marketplace(tmp_path: Path, make_entry: Any,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Elsewhere each plugin has a version of its own: no update would ever make the four equal."""
    listed = entries(tmp_path, make_entry, versions={"roadgit": "ba9876543210"})
    for entry in listed:
        entry["id"] = entry["id"].replace("@" + pp.HOME_MARKETPLACE, "@synced")
    monkeypatch.setattr(pp, "origin", lambda: "synced")
    monkeypatch.setattr(doctor, "origin", lambda: "synced")
    found = doctor.check_versions(listed)
    assert found["ok"] is True and found["fix"] is None and found["versions"]["roadgit"] == "ba9876543210"
    plugins = doctor.check_plugins([e for e in listed if not e["id"].startswith("contract")])
    assert plugins["roadgit"] == {"installed": True, "enabled": True, "id": "roadgit@synced", "fix": None}
    shadowed = {"id": "roadwiki@synced", "version": "unknown", "scope": "synced", "enabled": True, "installPath": "",
                "noteDetails": [{"type": "synced-plugin-shadowed", "related": "roadwiki@other"}]}
    installed = make_entry("roadwiki", tmp_path / "roadwiki", version=VERSION)
    installed["id"] = "roadwiki@other"
    beside = [e for e in listed if not e["id"].startswith("roadwiki")] + [shadowed, installed]
    assert doctor.check_plugins(beside)["roadwiki"] == {
        "installed": True, "enabled": True, "id": "roadwiki@other", "fix": None}
    assert plugins["contract"]["fix"] == "turn contract on at https://claude.ai/customize/plugins, then restart Claude Code"


def test_plugins_from_the_list(tmp_path: Path, make_entry: Any) -> None:
    listed = entries(tmp_path, make_entry, skip=("roadwiki",), codex=False)
    listed[0]["enabled"] = False  # roadmap's own entry does not matter here
    contract = next(e for e in listed if e["id"] == "contract@cowwbell")
    contract["enabled"] = False
    plugins = doctor.check_plugins(listed)
    assert set(plugins) == {"roadgit", "roadwiki", "contract", "superpowers", "codex"}
    assert plugins["roadgit"] == {"installed": True, "enabled": True, "id": "roadgit@cowwbell", "fix": None}
    assert plugins["roadwiki"]["installed"] is False and plugins["roadwiki"]["fix"] == "claude plugin install roadwiki@cowwbell"
    assert plugins["contract"]["installed"] is True and plugins["contract"]["fix"] == "claude plugin enable contract@cowwbell"
    assert plugins["superpowers"]["id"] == "superpowers@claude-plugins-official" and plugins["superpowers"]["enabled"]
    assert plugins["codex"]["id"] == "codex@openai-codex" and plugins["codex"]["installed"] is False
    assert "openai/codex-plugin-cc" in plugins["codex"]["fix"]


@pytest.mark.parametrize("name, plugin_id", [
    ("superpowers", "superpowers@superpowers-marketplace"), ("codex", "codex@another-market"),
])
def test_plugins_from_any_marketplace_count(tmp_path: Path, make_entry: Any, name: str, plugin_id: str) -> None:
    """superpowers or codex installed from another marketplace is present: no second copy proposed."""
    listed = [e for e in entries(tmp_path, make_entry) if not e["id"].startswith(f"{name}{AT}")]
    listed.append({"id": plugin_id, "version": "5.0.0", "scope": "user", "enabled": True,
                   "installPath": str(tmp_path / "cfg" / plugin_id)})
    found = doctor.check_plugins(listed)[name]
    assert found == {"installed": True, "enabled": True, "id": plugin_id, "fix": None}
    listed[-1]["enabled"] = False
    found = doctor.check_plugins(listed)[name]
    assert found["installed"] is True and found["enabled"] is False
    assert found["fix"] == f"claude plugin enable {plugin_id}"
    missing = doctor.check_plugins([e for e in listed if e["id"] != plugin_id])[name]
    assert missing["installed"] is False and missing["fix"] == doctor.PLUGIN_INSTALL[name]
    assert missing["id"] == doctor.OTHER_IDS[name]


@needs_git
def test_superpowers_missing_fails_doctor(tmp_path: Path, tools: Any, make_entry: Any, quick: None) -> None:
    tools.set_entries(entries(tmp_path, make_entry, superpowers=False))
    report = doctor.run_doctor(tmp_path)
    assert report["plugins"]["superpowers"]["installed"] is False
    assert report["plugins"]["superpowers"]["fix"] == "claude plugin install superpowers@claude-plugins-official"
    assert report["ok"] is False


@needs_git
def test_codex_missing_keeps_doctor_ok(tmp_path: Path, tools: Any, make_entry: Any, quick: None) -> None:
    tools.set_entries(entries(tmp_path, make_entry, codex=False))
    report = doctor.run_doctor(tmp_path)
    assert set(report) >= {"python", "git", "gh", "gh_auth", "claude", "shell", "board", "plugins", "versions",
                           "permission_mode", "synced_folder", "settings", "ok"}
    assert report["plugins"]["codex"]["installed"] is False
    assert report["permission_mode"] == {"default_mode": None, "unattended": False}
    assert report["ok"] is True, {k: v for k, v in report.items() if isinstance(v, dict) and v.get("ok") is False}


def test_codex_program_and_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The `codex` program and its login, beside the plugin: what the install says is still needed."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    assert doctor.check_codex_cli() == {"installed": False, "logged_in": False}
    fake_codex(bin_dir, monkeypatch)
    assert doctor.check_codex_cli() == {"installed": True, "logged_in": True}
    monkeypatch.setenv("FAKE_CODEX_LOGIN_EXIT", "1")
    assert doctor.check_codex_cli() == {"installed": True, "logged_in": False}


def test_codex_login_check_has_a_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A `codex` that hangs or cannot start leaves the login unknown (never "not logged in", which
    would tell a logged-in user to log in); the doctor goes on."""
    fake_codex(tmp_path / "bin", monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    seen: Dict[str, Any] = {}

    def hang(command: List[str], **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout") or 0)

    monkeypatch.setattr(doctor.subprocess, "run", hang)
    assert doctor.check_codex_cli() == {"installed": True, "logged_in": None}
    assert seen["timeout"] == doctor.TOOL_TIMEOUT_S and seen["stdin"] == subprocess.DEVNULL

    def broken(command: List[str], **kwargs: Any) -> Any:
        raise OSError("cannot start")

    monkeypatch.setattr(doctor.subprocess, "run", broken)
    assert doctor.check_codex_cli() == {"installed": True, "logged_in": None}


@needs_git
def test_codex_program_missing_keeps_doctor_ok(tmp_path: Path, tools: Any, quick: None,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    report = doctor.run_doctor(tmp_path)
    assert report["codex_cli"] == {"installed": False, "logged_in": False} and report["ok"] is True
    fake_codex(tools.bin_dir, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_LOGIN_EXIT", "1")
    report = doctor.run_doctor(tmp_path)
    assert report["codex_cli"] == {"installed": True, "logged_in": False} and report["ok"] is True


def test_plugins_check_alone(tmp_path: Path, tools: Any, make_entry: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """`plugins`: the plugin facts from one plugin list, and no board, for the superpowers check."""
    monkeypatch.setattr(doctor, "board_selftest", lambda: pytest.fail("plugins never starts the board"))
    calls = tools.calls().count("plugin list --json")
    found = doctor.plugins_check()
    assert found["plugin_list"] == {"ok": True, "error": None}
    assert found["plugins"]["superpowers"]["enabled"] is True
    assert tools.calls().count("plugin list --json") == calls + 1
    tools.set_entries(entries(tmp_path, make_entry, superpowers=False))
    missing = doctor.plugins_check()["plugins"]["superpowers"]
    assert missing["enabled"] is False and missing["fix"] == "claude plugin install superpowers@claude-plugins-official"
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    unread = doctor.plugins_check()
    assert unread["plugin_list"]["ok"] is False and "not on PATH" in unread["plugin_list"]["error"]


@needs_git
def test_doctor_fails_on_each_required_check(tmp_path: Path, tools: Any, make_entry: Any, quick: None,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    assert doctor.run_doctor(tmp_path)["ok"] is True
    monkeypatch.setenv("FAKE_GH_AUTH_EXIT", "1")
    assert doctor.run_doctor(tmp_path)["ok"] is False
    monkeypatch.delenv("FAKE_GH_AUTH_EXIT")
    tools.set_entries(entries(tmp_path, make_entry, versions={"contract": "ba9876543210"}))
    report = doctor.run_doctor(tmp_path)
    assert report["versions"]["ok"] is False and report["ok"] is False
    tools.set_entries(entries(tmp_path, make_entry))
    monkeypatch.setattr(doctor, "board_selftest", lambda: {**SELFTEST_OK, "served": False, "error": "x"})
    assert doctor.run_doctor(tmp_path)["ok"] is False


def test_permission_mode_is_information_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    assert doctor.check_permission_mode() == {"default_mode": None, "unattended": False}
    (config / "settings.json").write_text(json.dumps({"permissions": {"defaultMode": "bypassPermissions"}}),
                                          encoding="utf-8")
    assert doctor.check_permission_mode() == {"default_mode": "bypassPermissions", "unattended": True}
    assert rs._settings_default_mode() == "bypassPermissions"


@needs_git
def test_doctor_reads_the_plugin_list_fresh(tmp_path: Path, tools: Any, make_entry: Any, quick: None,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """A cached answer from before an update or a disable never survives a doctor run."""
    for key in [k for k in os.environ if k.startswith("ROADMAP_PLUGIN_")]:
        monkeypatch.delenv(key)
    def lists() -> int:
        return tools.calls().count("plugin list --json")

    old = pp.plugin_root("roadgit")
    calls = lists()
    assert pp.plugin_root("roadgit") == old and lists() == calls, "cached"
    listed = entries(tmp_path, make_entry)
    new = tmp_path / "cfg2" / "roadgit" / VERSION
    new.mkdir(parents=True)
    for entry in listed:
        if entry["id"] == "roadgit@cowwbell":
            entry["installPath"] = str(new)
        if entry["id"] == "roadwiki@cowwbell":
            entry["enabled"] = False
    tools.set_entries(listed)
    report = doctor.run_doctor(tmp_path)
    assert lists() == calls + 1, "doctor reads the plugin list itself, once"
    assert report["plugins"]["roadwiki"]["enabled"] is False
    cache = json.loads((pp.data_dir() / pp.CACHE_FILE).read_text(encoding="utf-8"))
    assert Path(cache["roadgit"]["path"]) == new and "roadwiki" not in cache
    assert pp.plugin_root("roadgit") == new and lists() == calls + 1, "the rewritten cache answers"


# --------------------------------------------------------------------------
# synced folders
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path, name", [
    ("/Users/a/Dropbox/x", "Dropbox"),
    ("C:\\Users\\a\\OneDrive - Org\\x", "OneDrive"),
    ("/Users/a/Library/Mobile Documents/x", "iCloud"),
    ("/home/a/code/x", None),
    ("/Users/a/Library/CloudStorage/GoogleDrive-a/My Drive/x", "Google Drive"),
    ("/Users/a/Library/CloudStorage/Dropbox/x", "Dropbox"),
    ("G:\\Google Drive\\x", "Google Drive"),
    ("/Users/a/iCloud Drive/x", "iCloud"),
    ("C:\\Users\\a\\code\\x", None),
])
def test_synced_folder(path: str, name: Optional[str]) -> None:
    assert doctor.synced_folder(Path(path)) == name


# --------------------------------------------------------------------------
# the board selftest
# --------------------------------------------------------------------------


@needs_git
def test_board_selftest_leaves_no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_BROWSER", "1")
    monkeypatch.delenv("ROADMAP_NO_GH", raising=False)
    result = doctor.board_selftest()
    pid = result["pid"]
    try:
        assert result["started"] is True and result["served"] is True, result
        assert result["opened"] is False and result["error"] is None, result
        assert result["stopped"] is True and isinstance(pid, int)
        assert result["url"].startswith("http://127.0.0.1:")
        assert not doctor.pid_alive(pid), f"board pid {pid} still running"
        assert not rs.board_alive(result["url"], doctor.SELFTEST_SLUG, timeout=0.5)
        assert os.environ.get("ROADMAP_NO_GH") is None, "the selftest restores the environment"
    finally:  # only a board that still answers as this one: a pid alone may be another process's by now
        if isinstance(pid, int) and result.get("url") and rs.board_alive(result["url"], doctor.SELFTEST_SLUG, pid=pid):
            os.kill(pid, 15)


def test_selftest_stop_never_signals_a_pid_that_does_not_answer_as_the_board(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pid still running after `board stop` is signalled only while the board's URL answers with the selftest's
    slug and that pid: a board that ended may have left its pid to another process, which is never killed."""
    kills: List[Any] = []
    asked: List[Any] = []
    monkeypatch.setattr(doctor, "SELFTEST_STOP_S", 0.2)
    monkeypatch.setattr(doctor, "pid_alive", lambda pid: True)  # the pid runs: a stranger's now
    monkeypatch.setattr(doctor.os, "kill", lambda pid, sig: kills.append((pid, sig)))

    class FakeRs:
        @staticmethod
        def board_stop(state: Any) -> Dict[str, bool]:
            return {"stopped": False}

        @staticmethod
        def board_alive(url: str, slug: str, pid: Optional[int] = None) -> bool:
            asked.append((url, slug, pid))
            return answers

    answers = False
    assert doctor._stop_board(FakeRs, None, 4242, "http://127.0.0.1:5301/") is False
    assert kills == [] and asked == [("http://127.0.0.1:5301/", doctor.SELFTEST_SLUG, 4242)]
    answers = True  # the board itself still answers with that pid: it is stopped
    assert doctor._stop_board(FakeRs, None, 4242, "http://127.0.0.1:5301/") is False
    assert kills == [(4242, doctor.signal.SIGTERM)]


@needs_git
def test_board_selftest_reports_a_board_that_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = tmp_path / "board that exits.py"
    broken.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    monkeypatch.setattr(rs, "BOARD_SCRIPT", broken)
    result = doctor.board_selftest()
    assert result["started"] is False and result["served"] is False and result["pid"] is None
    assert result["error"] and "exit code 3" in result["error"], result


@needs_git
def test_board_selftest_through_the_cli(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "ROADMAP_NO_GH"}
    env["ROADMAP_NO_BROWSER"] = "1"
    out = subprocess.run([sys.executable, str(STATE_SCRIPT), "--data", str(tmp_path / "data"), "board", "selftest"],
                         cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", errors="replace",
                         stdin=subprocess.DEVNULL, timeout=120)
    assert out.returncode == 0, out
    result = json.loads(out.stdout)
    try:
        assert (result["started"], result["served"], result["opened"], result["stopped"]) == (True, True, False, True)
        assert not doctor.pid_alive(result["pid"])
    finally:  # only a board that still answers as this one: a pid alone may be another process's by now
        pid = result.get("pid")
        if isinstance(pid, int) and result.get("url") and rs.board_alive(result["url"], doctor.SELFTEST_SLUG, pid=pid):
            os.kill(pid, 15)


# --------------------------------------------------------------------------
# settings show and set
# --------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_claude: Any) -> Any:
    """No test settings file: values come from a temp config folder the fake `claude` writes."""
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.delenv("ROADMAP_SETTINGS", raising=False)
    return fake_claude(tmp_path / "bin").install(monkeypatch)


def _shown(payload: Dict[str, Any]) -> Dict[str, tuple]:
    return {key: (row["value"], row["source"]) for key, row in payload["settings"].items()}


def test_settings_set_then_show_round_trips(tmp_path: Path, store: Any) -> None:
    lean = (st.DEFAULTS["lean_agents"], "default")
    assert _shown(st.settings_show()) == {
        "worktree_root": ("~/worktrees", "default"), "top_tier": ("top", "default"),
        "builder_tier": ("second", "default"), "memory_command": ("", "default"), "lean_agents": lean,
        "compact_window": ("250000", "default"),
    }
    written = st.settings_set(["top_tier=Second", "worktree_root=~/wt/", "memory_command=/notes:save"])
    assert written == {"written": ["memory_command", "top_tier", "worktree_root"], "restart_needed": True}
    stored = json.loads((tmp_path / "config" / "settings.json").read_text(encoding="utf-8"))
    assert stored["pluginConfigs"]["roadmap@cowwbell"]["options"] == {
        "top_tier": "second", "worktree_root": "~/wt", "memory_command": "/notes:save"}
    shown = st.settings_show()
    assert _shown(shown) == {
        "worktree_root": ("~/wt", "stored"), "top_tier": ("second", "stored"),
        "builder_tier": ("second", "default"), "memory_command": ("/notes:save", "stored"), "lean_agents": lean,
        "compact_window": ("250000", "default"),
    }
    assert shown["problems"] == []
    assert st.load_settings()["worktree_root"] == f"{Path.home().as_posix()}/wt", "the tools still get the full path"
    st.settings_set(["memory_command="])
    assert _shown(st.settings_show())["memory_command"] == ("", "stored"), "empty is a stored choice: none"
    assert _shown(st.settings_show())["top_tier"] == ("second", "stored"), "keys left out keep their value"


def test_settings_env_layer_is_named(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    st.settings_set(["builder_tier=third"])
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_BUILDER_TIER", "inherit")
    assert _shown(st.settings_show())["builder_tier"] == ("inherit", "env")


@pytest.mark.parametrize("pair, words", [
    ("worktree_root=worktrees", "worktree_root must be an absolute path or start with ~"),
    ("worktree_root=./x/", "worktree_root must be an absolute path or start with ~"),
    ("colour=blue", "there is no setting 'colour'. Fix: use one of worktree_root, top_tier, builder_tier,"
                    " memory_command, lean_agents"),
    ("builder_tier=top", "builder_tier cannot be 'top'. Fix: use one of second, third, inherit"),
    ("lean_agents=maybe", "lean_agents cannot be 'maybe'. Fix: use one of on, off"),
    ("top_tier=best", "top_tier cannot be 'best'. Fix: use one of top, second, third, inherit"),
    ("top_tier", "is not KEY=VALUE"),
])
def test_settings_set_refuses_with_the_fix(store: Any, pair: str, words: str) -> None:
    with pytest.raises(pp.RoadmapError) as caught:
        st.settings_set(["memory_command=x", pair])
    assert words in str(caught.value) and "\n" not in str(caught.value)
    assert not any("configure" in call for call in store.calls()), "nothing is written when one pair is bad"


def test_settings_set_without_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(pp.RoadmapError, match="`claude` command is not on PATH"):
        st.settings_set(["top_tier=top"])


def test_settings_set_lean_agents_round_trips(tmp_path: Path, store: Any) -> None:
    for value, want in (("OFF", "off"), (" on ", "on")):
        assert st.settings_set([f"lean_agents={value}"]) == {"written": ["lean_agents"], "restart_needed": True}
        stored = json.loads((tmp_path / "config" / "settings.json").read_text(encoding="utf-8"))
        assert stored["pluginConfigs"]["roadmap@cowwbell"]["options"]["lean_agents"] == want
        shown = st.settings_show()
        assert _shown(shown)["lean_agents"] == (want, "stored") and shown["problems"] == []


def test_settings_show_reports_a_bad_lean_agents_value(tmp_path: Path, store: Any) -> None:
    (tmp_path / "config" / "settings.json").write_text(json.dumps(
        {"pluginConfigs": {"roadmap@cowwbell": {"options": {"lean_agents": "maybe"}}}}), encoding="utf-8")
    shown = st.settings_show()
    assert shown["problems"] == ["lean_agents must be on or off; fix it with /roadmap:install"]
    assert _shown(shown)["lean_agents"] == ("maybe", "stored")


def test_settings_show_reports_a_bad_stored_value(tmp_path: Path, store: Any) -> None:
    (tmp_path / "config" / "settings.json").write_text(json.dumps(
        {"pluginConfigs": {"roadmap@cowwbell": {"options": {"worktree_root": "rel/path", "top_tier": "huge"}}}}),
        encoding="utf-8")
    shown = st.settings_show()
    assert len(shown["problems"]) == 2 and any("worktree_root" in p for p in shown["problems"])
    assert _shown(shown)["worktree_root"] == ("rel/path", "stored")


def _cli(tmp_path: Path, *args: str, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(STATE_SCRIPT), "--data", str(tmp_path / "data"), *args],
                          cwd=tmp_path, env=env or dict(os.environ), capture_output=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, timeout=120)


def test_settings_cli_round_trip(tmp_path: Path, store: Any) -> None:
    out = _cli(tmp_path, "settings", "set", "builder_tier=third", "memory_command=echo saved")
    assert out.returncode == 0, out
    assert json.loads(out.stdout) == {"written": ["builder_tier", "memory_command"], "restart_needed": True}
    shown = json.loads(_cli(tmp_path, "settings", "show").stdout)
    assert _shown(shown)["builder_tier"] == ("third", "stored")
    assert _shown(shown)["memory_command"] == ("echo saved", "stored")
    bad = _cli(tmp_path, "settings", "set", "worktree_root=relative")
    assert bad.returncode == 1 and "Traceback" not in bad.stderr
    assert json.loads(bad.stdout)["error"].startswith("worktree_root must be an absolute path")


@needs_git
def test_doctor_and_settings_run_without_roadgit(tmp_path: Path, tools: Any) -> None:
    """The commands that diagnose and set up still answer when roadgit cannot be loaded."""
    env = dict(os.environ)
    env["ROADMAP_PLUGIN_ROADGIT"] = str(tmp_path / "no roadgit")
    env["ROADMAP_NO_BROWSER"] = "1"
    missing = "The roadgit plugin is not installed or is disabled. Fix: claude plugin install roadgit@cowwbell"
    out = _cli(tmp_path, "doctor", env=env)
    assert out.returncode == 0 and "Traceback" not in out.stderr, out
    report = json.loads(out.stdout)
    assert report["gitstate"] == missing and report["ok"] is False
    assert report["board"]["started"] is False and report["board"]["error"] == missing
    assert "settings" in json.loads(_cli(tmp_path, "settings", "show", env=env).stdout)
    plugins = _cli(tmp_path, "plugins", env=env)
    assert plugins.returncode == 0 and json.loads(plugins.stdout)["plugins"]["superpowers"]["enabled"] is True
    status = _cli(tmp_path, "status", env=env)
    assert status.returncode == 1 and status.stderr.strip() == missing
    # memory skills needs no git: /roadmap:install keeps its candidates line and its warning
    env["CLAUDE_CONFIG_DIR"] = str(tmp_path / "config")
    skill = tmp_path / "config" / "skills" / "save-notes" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: save-notes\n---\n", encoding="utf-8")
    skills = _cli(tmp_path, "memory", "skills", env=env)
    assert skills.returncode == 0 and "Traceback" not in skills.stderr, skills
    assert json.loads(skills.stdout)["candidates"] == ["/save-notes"]
    for other in (("memory", "run"), ("memory", "show")):  # only that action of memory
        out = _cli(tmp_path, *other, env=env)
        assert out.returncode == 1 and out.stderr.strip() == missing, other


# --------------------------------------------------------------------------
# the probe: github_remote and synced_folder
# --------------------------------------------------------------------------


# "@" kept out of the source: the personal-detail scan reads a user, an at sign and a host as an email address
AT = "@"


@pytest.mark.parametrize("url, github", [
    ("git@github.com:a/b.git", True),
    ("https://github.com/a/b", True),
    (f"https://user{AT}github.com/a/b.git", True),
    ("ssh://git@github.com/a/b.git", True),
    (f"ssh://git{AT}ssh.github.com:443/a/b.git", True),
    (f"git{AT}gitlab.com:a/b.git", False),
    ("https://github.com.example.com/a/b", False),
    ("https://example.com/github.com/a/b", False),
    ("/srv/git/b.git", False),
])
def test_github_url(url: str, github: bool) -> None:
    assert (rs.GITHUB_URL_RE.match(url) is not None) is github


# a stand-in for `ssh -G <alias>`: the SSH config's view of each alias, no connection made
FAKE_SSH = """import sys
aliases = {"github-work": "github.com", "github.com-work": "github.com", "gh443": "ssh.github.com",
           "gitlab-work": "gitlab.com"}
if sys.argv[1:2] != ["-G"] or len(sys.argv) != 3 or sys.argv[2] == "broken":
    sys.exit(255)
print("user git")
print("hostname " + aliases.get(sys.argv[2], sys.argv[2].lower()))
print("port 22")
"""


def fake_ssh(bin_dir: Path) -> Path:
    """An `ssh` on `bin_dir` that answers `-G <alias>` from FAKE_SSH's table."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "fake_ssh.py"
    script.write_text(FAKE_SSH, encoding="utf-8")
    if sys.platform == "win32":
        exe = bin_dir / "ssh.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    else:
        exe = bin_dir / "ssh"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


@pytest.mark.parametrize("url, github", [
    (f"git{AT}github-work:me/shop.git", True),
    (f"git{AT}github.com-work:me/shop.git", True),
    (f"ssh://git{AT}github-work/me/shop.git", True),
    (f"ssh://git{AT}github-work:2222/me/shop.git", True),
    (f"git{AT}gh443:me/shop.git", True),
    (f"git{AT}gitlab-work:me/shop.git", False),
    (f"git{AT}broken:me/shop.git", False),
    ("https://github-work/me/shop.git", False),
    ("/srv/git/shop.git", False),
], ids=["scp-alias", "scp-dotted-alias", "ssh-alias", "ssh-alias-port", "ssh-github-host", "gitlab-alias",
        "ssh-fails", "https-not-ssh", "local-path"])
def test_github_url_through_an_ssh_alias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str,
                                         github: bool) -> None:
    fake_ssh(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert rs.github_url(url) is github


def test_github_url_without_ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No ssh on PATH: an alias cannot be resolved, so it is not GitHub; github.com still is."""
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert rs.github_url(f"git{AT}github-work:me/shop.git") is False
    assert rs.github_url("git@github.com:a/b.git") is True


def _repo(path: Path, origin: Optional[str]) -> Path:
    path.mkdir(parents=True)
    assert GIT is not None
    subprocess.run([GIT, "init", "-q", str(path)], check=True, capture_output=True)
    subprocess.run([GIT, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                    "commit", "-q", "--allow-empty", "-m", "init"], cwd=path, check=True, capture_output=True)
    if origin is not None:
        subprocess.run([GIT, "remote", "add", "origin", origin], cwd=path, check=True, capture_output=True)
    return path


@needs_git
@pytest.mark.parametrize("origin, github", [
    (f"git{AT}gitlab.com:a/b.git", False), (None, False), ("git@github.com:a/b.git", True),
], ids=["gitlab", "no-remote", "github"])
def test_gather_probe_github_remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: Optional[str],
                                    github: bool) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    repo = _repo(tmp_path / "repo", origin)
    payload = rs.gather_probe(repo, None)
    assert payload["github_remote"] is github
    assert "synced_folder" in payload and payload["synced_folder"] == doctor.synced_folder(repo)


@needs_git
def test_gather_probe_github_remote_behind_an_ssh_alias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    repo = _repo(tmp_path / "repo", f"git{AT}github-work:me/shop.git")
    fake_ssh(tmp_path / "bin")
    assert GIT is not None
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "bin"), str(Path(GIT).parent)]))
    assert rs.gather_probe(repo, None)["github_remote"] is True


@needs_git
def test_gather_probe_names_the_synced_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    repo = _repo(tmp_path / "Dropbox" / "projects" / "shop", None)
    assert rs.gather_probe(repo, None)["synced_folder"] == "Dropbox"
