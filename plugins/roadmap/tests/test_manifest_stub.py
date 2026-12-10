from __future__ import annotations

import json
from pathlib import Path
from typing import List

import pytest

REPO = Path(__file__).resolve().parents[3]
PLUGINS = ("roadmap", "roadgit", "roadwiki", "contract")


def _manifests() -> List[Path]:
    return sorted(REPO.glob("plugins/*/.claude-plugin/plugin.json"))


def test_marketplace_parses_and_lists_four_plugins() -> None:
    data = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert data["name"] == "cowwbell"
    names = [entry["name"] for entry in data["plugins"]]
    assert sorted(names) == sorted(PLUGINS)
    for entry in data["plugins"]:
        assert entry["source"] == "./plugins/" + entry["name"]
        assert "version" not in entry


def test_every_plugin_has_a_manifest() -> None:
    found = sorted(path.parents[1].name for path in _manifests())
    assert found == sorted(PLUGINS)


@pytest.mark.parametrize("path", _manifests(), ids=lambda p: p.parents[1].name)
def test_plugin_manifest_parses(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["name"] == path.parents[1].name
    assert "version" not in data
    marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    owner = marketplace["owner"]["name"]
    assert isinstance(owner, str) and owner
    assert data["author"] == {"name": owner}
