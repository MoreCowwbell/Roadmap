"""pytest root for the roadmap plugin tests."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
PLUGINS = TESTS.parents[1]
FAKE_CLAUDE = TESTS / "fixtures" / "fake_claude.py"
SIBLINGS = ("roadgit", "roadwiki", "contract")

# roadmap_state loads gitstate from the roadgit plugin when it is imported, before any fixture
# runs: every sibling resolves to this checkout's folder unless the caller already chose one
for _name in SIBLINGS:
    os.environ.setdefault(f"ROADMAP_PLUGIN_{_name.upper()}", str(PLUGINS / _name))

sys.path.insert(0, str(SCRIPTS))

from roadmap_state import INSTALLATION_FILE  # noqa: E402
from settings import DEFAULTS  # noqa: E402

# every test's installation id, fixed: a random one rendered into `owner:` can meet a literal a test asserts absent
TEST_INSTALLATION_ID = "3141592653d5897932e8462643f83279"


@pytest.fixture(autouse=True)
def _private_registry(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test writes the machine's registry: every one gets its own registry path."""
    path = tmp_path_factory.mktemp("registry") / "roadmaps.json"
    monkeypatch.setenv("ROADMAP_REGISTRY", str(path))
    return path


@pytest.fixture(autouse=True)
def _private_data(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own data folder, seeded with `TEST_INSTALLATION_ID`, and the default settings; nothing
    is read from the machine's Claude config, and a data folder or option inherited from a session is dropped."""
    data = tmp_path_factory.mktemp("data")
    with open(data / INSTALLATION_FILE, "w", encoding="utf-8", newline="\n") as handle:  # as installation_id() writes it
        handle.write(json.dumps({"version": 1, "id": TEST_INSTALLATION_ID}) + "\n")
    monkeypatch.setenv("ROADMAP_DATA_DIR", str(data))
    store = tmp_path_factory.mktemp("settings") / "settings.json"
    store.write_text(json.dumps(DEFAULTS), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(store))
    monkeypatch.delenv("CLAUDE_PLUGIN_DATA", raising=False)
    for key in [k for k in os.environ if k.startswith("CLAUDE_PLUGIN_OPTION_")]:
        monkeypatch.delenv(key)
    return data


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test opens a browser: `board start` skips webbrowser.open while ROADMAP_NO_BROWSER is set."""
    monkeypatch.setenv("ROADMAP_NO_BROWSER", "1")


class FakeClaude:
    """A fake `claude` on its own PATH folder: `claude.cmd` on win32, an executable `claude`
    elsewhere, both running fixtures/fake_claude.py with this interpreter. The win32 shim reads
    the interpreter and script from the environment, so no path is written into a batch file."""

    def __init__(self, bin_dir: Path, entries: Optional[List[Dict[str, Any]]] = None) -> None:
        bin_dir.mkdir(parents=True, exist_ok=True)
        self.bin_dir = bin_dir
        self.listing = bin_dir / "plugin-list.json"
        self.log = bin_dir / "calls.log"
        if sys.platform == "win32":
            self.exe = bin_dir / "claude.cmd"
            self.exe.write_text('@"%FAKE_CLAUDE_PYTHON%" "%FAKE_CLAUDE_SCRIPT%" %*\r\n', encoding="ascii")
        else:
            self.exe = bin_dir / "claude"
            self.exe.write_text('#!/bin/sh\nexec "$FAKE_CLAUDE_PYTHON" "$FAKE_CLAUDE_SCRIPT" "$@"\n', encoding="utf-8")
            self.exe.chmod(self.exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.set_entries(entries or [])

    def set_entries(self, entries: List[Dict[str, Any]]) -> None:
        self.listing.write_text(json.dumps(entries, indent=2), encoding="utf-8")

    def env(self) -> Dict[str, str]:
        """The variables that put this fake, and no other `claude`, on PATH."""
        return {
            "PATH": str(self.bin_dir), "FAKE_CLAUDE_PYTHON": sys.executable, "FAKE_CLAUDE_SCRIPT": str(FAKE_CLAUDE),
            "FAKE_CLAUDE_LIST": str(self.listing), "FAKE_CLAUDE_LOG": str(self.log),
        }

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "FakeClaude":
        for key, value in self.env().items():
            monkeypatch.setenv(key, value)
        return self

    def calls(self) -> List[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.is_file() else []


@pytest.fixture
def fake_claude() -> type:
    """The FakeClaude class: `fake_claude(bin_dir, entries).install(monkeypatch)`."""
    return FakeClaude


def plugin_entry(name: str, install_path: Path, version: str = "0123456789ab", enabled: bool = True,
                 scope: str = "user", folder: Optional[Path] = None) -> Dict[str, Any]:
    """One `claude plugin list --json` entry, in the shape the CLI prints."""
    entry: Dict[str, Any] = {
        "id": f"{name}@cowwbell", "version": version, "scope": scope, "enabled": enabled,
        "installPath": str(install_path), "installedAt": "2026-11-14T10:00:00.000Z",
        "lastUpdated": "2026-11-14T10:00:00.000Z", "projectEnabled": False,
    }
    if folder is not None:
        entry["readFromFolder"] = str(folder)
    return entry


@pytest.fixture
def make_entry() -> Any:
    return plugin_entry
