"""Tests for settings: roadmap's six settings, their layers and the worktree location."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import settings as st  # noqa: E402
from plugin_paths import RoadmapError  # noqa: E402

FIX_TEXT = "worktree_root must be an absolute path or start with ~; fix it with /roadmap:install"


@pytest.fixture(autouse=True)
def _nothing_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test file, no option variable, an empty config folder: the layers each test adds."""
    monkeypatch.delenv("ROADMAP_SETTINGS", raising=False)
    for key in [k for k in os.environ if k.startswith("CLAUDE_PLUGIN_OPTION_")]:
        monkeypatch.delenv(key)
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    return config


def _store(config: Path, options: dict, plugin: str = "roadmap@cowwbell") -> Path:
    path = config / "settings.json"
    path.write_text(json.dumps({"permissions": {"defaultMode": "default"},
                                "pluginConfigs": {plugin: {"options": options}}}), encoding="utf-8")
    return path


def test_defaults_when_nothing_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    # the one test that pins lean_agents' default: every other test sets the value it needs
    assert st.DEFAULTS == {"worktree_root": "~/worktrees", "top_tier": "top", "builder_tier": "second",
                           "memory_command": "", "lean_agents": "on", "compact_window": "250000"}
    values = st.load_settings()
    assert values == {**st.DEFAULTS, "worktree_root": (Path.home() / "worktrees").as_posix()}
    assert Path(values["worktree_root"]) == Path.home() / "worktrees"


def test_env_option_overrides_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _nothing_set: Path) -> None:
    stored = tmp_path / "stored"
    _store(_nothing_set, {"worktree_root": str(stored), "memory_command": "/notes:save", "top_tier": "second"})
    values = st.load_settings()
    assert Path(values["worktree_root"]) == stored and values["memory_command"] == "/notes:save"
    assert values["top_tier"] == "second" and values["builder_tier"] == "second"
    from_env = tmp_path / "from env"
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_WORKTREE_ROOT", str(from_env))
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_BUILDER_TIER", "third")
    values = st.load_settings()
    assert Path(values["worktree_root"]) == from_env and values["builder_tier"] == "third"
    assert values["memory_command"] == "/notes:save", "a key the env does not name still comes from the store"
    # ROADMAP_SETTINGS (tests) sits above both
    override = tmp_path / "override.json"
    override.write_text(json.dumps({"worktree_root": str(tmp_path / "top"), "memory_command": ""}), encoding="utf-8")
    monkeypatch.setenv("ROADMAP_SETTINGS", str(override))
    values = st.load_settings()
    assert Path(values["worktree_root"]) == tmp_path / "top" and values["memory_command"] == ""
    assert values["builder_tier"] == "third"


def test_store_reads_plugin_configs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _nothing_set: Path) -> None:
    root = tmp_path / "wt"
    _store(_nothing_set, {"worktree_root": str(root), "memory_command": "echo saved"})
    assert st.load_settings()["memory_command"] == "echo saved"
    # another plugin's options are not roadmap's
    _store(_nothing_set, {"memory_command": "echo theirs"}, plugin="roadmap@elsewhere")
    assert st.load_settings()["memory_command"] == ""
    # a file with a BOM, as some editors save it
    path = _store(_nothing_set, {"top_tier": "third"})
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert st.load_settings()["top_tier"] == "third"
    # missing, unreadable or odd files mean the defaults, never an error
    for body in ("not json", "[]", json.dumps({"pluginConfigs": []}),
                 json.dumps({"pluginConfigs": {"roadmap@cowwbell": {"options": "x"}}})):
        path.write_text(body, encoding="utf-8")
        assert st.load_settings()["top_tier"] == "top", body
    path.unlink()
    assert st.load_settings()["top_tier"] == "top"
    path.mkdir()
    assert st.load_settings()["top_tier"] == "top", "a folder where the file should be"


def test_worktree_root_normalised(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def root(value: str) -> Path:
        monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_WORKTREE_ROOT", value)
        return Path(st.load_settings()["worktree_root"])

    assert root("~/wt/") == Path.home() / "wt"
    assert root("~") == Path.home()
    assert root(str(tmp_path / "abs") + os.sep) == tmp_path / "abs"
    assert st.load_settings()["worktree_root"] == (tmp_path / "abs").as_posix()
    if sys.platform == "win32":
        assert root("~\\wt\\") == Path.home() / "wt"
    assert root("") == Path.home() / "worktrees", "an empty value means the default"
    for bad in ("wt", "./wt", "wt/"):
        monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_WORKTREE_ROOT", bad)
        with pytest.raises(RoadmapError) as caught:
            st.load_settings()
        assert str(caught.value) == FIX_TEXT


# ---------------------------------------------------------------- model tiers


STATE_SCRIPT = SCRIPTS / "roadmap_state.py"
ROLES = ("triage", "planner", "plan-check", "integrator", "merge-forward", "evaluator",
         "lead", "implementer", "librarian", "reviewer")
TOP_ROLES = ("triage", "planner", "plan-check", "integrator", "merge-forward", "evaluator")
BUILDER_ROLES = ("lead", "implementer", "librarian", "reviewer")
TIER_FIX_TAIL = "must be one of top, second, third, inherit; fix it with /roadmap:install"


def _models_show(tmp_path: Path) -> subprocess.CompletedProcess:
    """`models show` through the CLI, outside any repository: it needs no state file."""
    return subprocess.run([sys.executable, str(STATE_SCRIPT), "--data", str(tmp_path / "data"), "models", "show"],
                          cwd=tmp_path, capture_output=True, encoding="utf-8")


def test_tier_aliases_and_role_tiers_are_the_one_model_table() -> None:
    assert st.TIER_ALIASES == {"top": "fable", "second": "opus", "third": "sonnet", "inherit": None}
    assert st.ROLE_TIERS == {**{role: "top" for role in TOP_ROLES}, **{role: "builder" for role in BUILDER_ROLES}}
    assert tuple(st.ROLE_TIERS) == ROLES


def test_model_for_every_role_on_defaults() -> None:
    for role in TOP_ROLES:
        assert st.model_for(role) == "fable", role
    for role in BUILDER_ROLES:
        assert st.model_for(role) == "opus", role


def test_builder_tier_third_gives_builders_sonnet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_BUILDER_TIER", "third")
    for role in BUILDER_ROLES:
        assert st.model_for(role) == "sonnet", role
    assert st.model_for("planner") == "fable", "the top tier does not move"


def test_top_tier_inherit_passes_no_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TOP_TIER", "inherit")
    for role in TOP_ROLES:
        assert st.model_for(role) is None, role
    assert st.model_for("lead") == "opus"
    out = _models_show(tmp_path)
    assert out.returncode == 0, out.stderr
    assert '"planner": null' in out.stdout, "null in the JSON, not a string"
    roles = json.loads(out.stdout)["roles"]
    assert all(roles[role] is None for role in TOP_ROLES) and roles["lead"] == "opus"


def test_model_for_unknown_role_is_refused() -> None:
    with pytest.raises(RoadmapError) as caught:
        st.model_for("designer")
    assert "designer" in str(caught.value)


def test_unknown_tier_value_is_refused_with_the_fix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TOP_TIER", "opus")
    with pytest.raises(RoadmapError) as caught:
        st.model_for("planner")
    assert str(caught.value) == f"top_tier {TIER_FIX_TAIL}"
    assert st.model_for("lead") == "opus", "only the roles on the bad tier are refused"
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_BUILDER_TIER", "fourth")
    out = _models_show(tmp_path)
    assert out.returncode == 1 and "Traceback" not in out.stderr
    assert TIER_FIX_TAIL in json.loads(out.stdout)["error"]
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_TOP_TIER", " Second ")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_BUILDER_TIER", "")
    assert st.model_for("planner") == "opus" and st.model_for("lead") == "opus", "case and spaces; empty is default"


def test_models_show_json_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_LEAN_AGENTS", "on")
    out = _models_show(tmp_path)
    assert out.returncode == 0, out.stderr
    payload = json.loads(out.stdout)
    assert set(payload) == {"roles", "agents", "tiers", "tier_names", "session_note", "source"}
    assert payload["source"] == "machine", "outside a repository: the machine's settings"
    assert tuple(payload["agents"]) == ROLES
    assert payload["tier_names"] == {"top": "fable", "second": "opus", "third": "sonnet", "inherit": None}
    assert payload["roles"] == {**{r: "fable" for r in TOP_ROLES}, **{r: "opus" for r in BUILDER_ROLES}}
    assert tuple(payload["roles"]) == ROLES
    assert payload["tiers"] == {"top": {"setting": "top_tier", "tier": "top", "alias": "fable"},
                                "builder": {"setting": "builder_tier", "tier": "second", "alias": "opus"}}
    assert isinstance(payload["session_note"], str) and "fable" in payload["session_note"]
    assert {**st.models_show(), "source": "machine"} == payload


# ---------------------------------------------------------------- lean agents

AGENT_ROLES = ("lead", "planner", "implementer")
LEAN_FIX = "lean_agents must be on or off; fix it with /roadmap:install"
MANIFEST = SCRIPTS.parent / ".claude-plugin" / "plugin.json"


def test_agent_types_are_the_one_table() -> None:
    assert st.AGENT_TYPES == {role: f"roadmap:{role}" for role in AGENT_ROLES}
    assert set(st.AGENT_TYPES) <= set(st.ROLE_TIERS), "every role with a definition has a tier"


@pytest.mark.parametrize("value", ["on", " ON ", "off", "Off"])
def test_lean_agents_names_the_agent_types_or_none(value: str, monkeypatch: pytest.MonkeyPatch,
                                                   tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_LEAN_AGENTS", value)
    on = value.strip().lower() == "on"
    for role in ROLES:
        want = st.AGENT_TYPES[role] if on and role in AGENT_ROLES else None
        assert st.agent_type(role) == want, role
    out = _models_show(tmp_path)
    assert out.returncode == 0, out.stderr
    agents = json.loads(out.stdout)["agents"]
    assert agents == {role: (st.AGENT_TYPES[role] if on and role in AGENT_ROLES else None) for role in ROLES}
    if not on:
        assert '"lead": null' in out.stdout, "null in the JSON, not a string"


def test_lean_agents_empty_means_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_LEAN_AGENTS", " ")
    assert st.load_settings()["lean_agents"] == st.DEFAULTS["lean_agents"]
    want = st.AGENT_TYPES["lead"] if st.DEFAULTS["lean_agents"] == "on" else None
    assert st.agent_type("lead") == want


def test_lean_agents_bad_value_is_refused_with_the_fix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_LEAN_AGENTS", "maybe")
    with pytest.raises(RoadmapError) as caught:
        st.agent_type("lead")
    assert str(caught.value) == LEAN_FIX
    with pytest.raises(RoadmapError):
        st.models_show()
    out = _models_show(tmp_path)
    assert out.returncode == 1 and "Traceback" not in out.stderr
    assert json.loads(out.stdout)["error"] == LEAN_FIX
    with pytest.raises(RoadmapError) as caught:
        st.agent_type("designer")
    assert "designer" in str(caught.value)


def test_plugin_json_declares_the_switch_and_its_options() -> None:
    """`claude plugin configure` refuses a key the manifest does not declare, and the manifest
    must give a field with options a default (test below): it is DEFAULTS' value, so the two
    never drift."""
    declared = json.loads(MANIFEST.read_text(encoding="utf-8"))["userConfig"]
    assert set(declared) == set(st.DEFAULTS)
    for key, options in st.SET_OPTIONS.items():
        assert tuple(declared[key]["options"]) == options, key
    assert declared["lean_agents"]["default"] == st.DEFAULTS["lean_agents"], "one default, in both places"
    assert "on" in declared["lean_agents"]["description"] and "off" in declared["lean_agents"]["description"]


def test_every_option_field_has_a_default_among_its_options() -> None:
    """The plugin validator's rule: a `userConfig` field with `options` needs a `default` that is
    one of them, or `required: true`; otherwise the manifest is invalid and the plugin does not load."""
    declared = json.loads(MANIFEST.read_text(encoding="utf-8"))["userConfig"]
    for key, field in declared.items():
        if "options" in field:
            assert field.get("required") is True or field.get("default") in field["options"],                 f"userConfig.{key}: a field with options needs a default among them, or required: true"


# ---------------------------------------------------------------- a roadmap's own tiers

def test_model_for_and_models_show_take_a_roadmaps_tiers() -> None:
    tiers = {"top": "third", "builder": "inherit"}
    assert st.model_for("planner", tiers) == "sonnet" and st.model_for("lead", tiers) is None
    assert st.model_for("planner") == "fable", "no tiers: the machine's settings"
    shown = st.models_show(tiers)
    assert shown["tiers"]["top"] == {"setting": "top_tier", "tier": "third", "alias": "sonnet"}
    assert shown["roles"]["implementer"] is None and shown["roles"]["evaluator"] == "sonnet"
    assert st.models_show()["roles"]["implementer"] == "opus", "the machine's settings are not changed"


def test_check_tier_takes_what_install_offers_and_names_the_rest() -> None:
    assert st.check_tier("top", " Top ") == "top" and st.check_tier("builder", "THIRD") == "third"
    for group, bad, allowed in (("builder", "top", "second, third, inherit"),
                                ("top", "opus", "top, second, third, inherit"),
                                ("top", "", "top, second, third, inherit")):
        with pytest.raises(RoadmapError) as caught:
            st.check_tier(group, bad)
        assert str(caught.value).endswith(f"Fix: use one of {allowed}"), str(caught.value)
    assert {g: st.SET_OPTIONS[k] for g, k in st.TIER_SETTINGS.items()} == {
        "top": ("top", "second", "third", "inherit"), "builder": ("second", "third", "inherit")}


# ---------------------------------------------------------------- the compaction window (step 5, task 14)

COMPACT_FIX = ("compact_window must be off or a whole number of at least 100000, and is treated as off until"
               " then; fix it with /roadmap:install")


def test_compact_window_default_and_off(monkeypatch: pytest.MonkeyPatch, _nothing_set: Path) -> None:
    """250000 by default, declared in the manifest with the same default; `off` (any case) and a whole
    number of at least 100000 are valid, from the store or the env layer; empty means the default."""
    assert st.DEFAULTS["compact_window"] == "250000"
    declared = json.loads(MANIFEST.read_text(encoding="utf-8"))["userConfig"]["compact_window"]
    assert declared["type"] == "string" and declared["default"] == st.DEFAULTS["compact_window"]
    assert "off" in declared["description"]
    assert st.load_settings()["compact_window"] == "250000" and st.compact_window() == 250000
    assert st.settings_show()["settings"]["compact_window"] == {"value": "250000", "source": "default"}
    assert st.settings_show()["problems"] == []
    _store(_nothing_set, {"compact_window": 300000})  # a number in the store reads as its text
    assert st.load_settings()["compact_window"] == "300000" and st.compact_window() == 300000
    assert st.settings_show()["settings"]["compact_window"] == {"value": "300000", "source": "stored"}
    for value, want, number in (("off", "off", None), (" OFF ", "off", None), ("100000", "100000", 100000),
                                (" 400000 ", "400000", 400000), ("", "250000", 250000), (" ", "250000", 250000)):
        monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_COMPACT_WINDOW", value)
        assert st.load_settings()["compact_window"] == want, value
        assert st.compact_window() == number, value
        shown = st.settings_show()
        assert shown["problems"] == [], value
        assert shown["settings"]["compact_window"]["value"] == want, value
    assert st.compact_window({"compact_window": "off"}) is None, "a values dict given is read, not the layers"


@pytest.mark.parametrize("value", ["99999", "abc", "250k", "-250000", "250000.5", "2.5e5", "on", "0"])
def test_compact_window_invalid_is_reported_and_treated_as_off(value: str, monkeypatch: pytest.MonkeyPatch,
                                                               _nothing_set: Path) -> None:
    """A value that is neither `off` nor a whole number of at least 100000: `settings show` (the check
    `/roadmap:install` runs, through the doctor) reports it with its fix and shows it as written; the tools
    treat it as `off` and never raise; `settings set` refuses it before anything is written."""
    _store(_nothing_set, {"compact_window": value})
    assert st.load_settings()["compact_window"] == "off"
    assert st.compact_window() is None
    shown = st.settings_show()
    assert shown["problems"] == [COMPACT_FIX]
    assert shown["settings"]["compact_window"] == {"value": value, "source": "stored"}
    with pytest.raises(RoadmapError) as caught:
        st._parse_pair(f"compact_window={value}")
    assert str(caught.value) == (f"compact_window cannot be {value!r}. Fix: use off or a whole number of at least"
                                 " 100000")
    assert st._parse_pair("compact_window= Off ") == ("compact_window", "off")
    assert st._parse_pair("compact_window=300000") == ("compact_window", "300000")


def test_options_are_read_under_this_copys_own_id(monkeypatch: pytest.MonkeyPatch, _nothing_set: Path) -> None:
    """A copy that claude.ai synced, or one from another marketplace, stores its options under its own id."""
    monkeypatch.setattr(st, "plugin_id", lambda name: f"{name}@synced")
    _store(_nothing_set, {"top_tier": "third"})
    assert st.stored_options() == {}, "another copy's options are not this one's"
    _store(_nothing_set, {"top_tier": "third"}, plugin="roadmap@synced")
    assert st.stored_options() == {"top_tier": "third"}
