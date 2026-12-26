#!/usr/bin/env python3
"""roadmap's six settings and where each comes from.

Per key, the first layer that has it wins: env ``ROADMAP_SETTINGS`` (the path of a JSON object;
tests), env ``CLAUDE_PLUGIN_OPTION_<KEY>`` (key upper-cased; what the harness passes a hook),
the stored plugin options (``pluginConfigs["roadmap@<origin>"].options`` in
``<config dir>/settings.json``, written by ``claude plugin configure``), then DEFAULTS. A
missing or unreadable file is no layer, never an error.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from plugin_paths import RoadmapError, claude_executable, config_dir, plugin_id

DEFAULTS: Dict[str, str] = {
    "worktree_root": "~/worktrees", "top_tier": "top", "builder_tier": "second", "memory_command": "",
    "lean_agents": "on", "compact_window": "250000",
}
# an empty value means the default for these; memory_command may be empty on purpose
NOT_EMPTY = ("worktree_root", "top_tier", "builder_tier", "lean_agents", "compact_window")
WORKTREE_ROOT_FIX = "worktree_root must be an absolute path or start with ~; fix it with /roadmap:install"
# the compaction window /roadmap:run offers to write for the session's model: `off`, or a whole number of
# tokens of at least this; anything else is reported and treated as `off`
COMPACT_WINDOW_MIN = 100000
COMPACT_FIX = ("compact_window must be off or a whole number of at least 100000, and is treated as off until"
               " then; fix it with /roadmap:install")


def _json_object(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _known(values: Any) -> Dict[str, str]:
    """The known keys out of `values`, scalars as text; anything else is ignored."""
    if not isinstance(values, dict):
        return {}
    return {key: str(values[key]) for key in DEFAULTS
            if isinstance(values.get(key), (str, int, float)) and not isinstance(values.get(key), bool)}


def stored_options() -> Dict[str, str]:
    """The values `claude plugin configure` stored for roadmap."""
    configs = _json_object(config_dir() / "settings.json").get("pluginConfigs")
    plugin = configs.get(plugin_id("roadmap")) if isinstance(configs, dict) else None
    return _known(plugin.get("options") if isinstance(plugin, dict) else None)


def _env_options() -> Dict[str, str]:
    return {key: os.environ[f"CLAUDE_PLUGIN_OPTION_{key.upper()}"]
            for key in DEFAULTS if f"CLAUDE_PLUGIN_OPTION_{key.upper()}" in os.environ}


def _test_options() -> Dict[str, str]:
    override = os.environ.get("ROADMAP_SETTINGS", "")
    return _known(_json_object(Path(override))) if override else {}


def normalise_worktree_root(value: str) -> str:
    """`~` expanded, no trailing separator, absolute; POSIX slashes. Else RoadmapError."""
    path = Path(os.path.expanduser(value.strip()))
    if not path.is_absolute():
        raise RoadmapError(WORKTREE_ROOT_FIX)
    return path.as_posix()


def load_settings() -> Dict[str, str]:
    values = dict(DEFAULTS)
    for layer in (stored_options(), _env_options(), _test_options()):
        values.update(layer)
    for key in NOT_EMPTY:
        if not values[key].strip():
            values[key] = DEFAULTS[key]
    values["worktree_root"] = normalise_worktree_root(values["worktree_root"])
    try:
        values["compact_window"] = _compact(values["compact_window"])
    except RoadmapError:
        values["compact_window"] = "off"
    return values


def _compact(value: str) -> str:
    """`off` (case and spaces ignored), or a whole number of at least COMPACT_WINDOW_MIN as its digits;
    else RoadmapError naming the fix."""
    text = value.strip().lower()
    if text == "off":
        return text
    if not re.fullmatch(r"[0-9]+", text) or int(text) < COMPACT_WINDOW_MIN:
        raise RoadmapError(COMPACT_FIX)
    return str(int(text))


def compact_window(values: Optional[Dict[str, str]] = None) -> Optional[int]:
    """The window to offer, in tokens; None when the option is `off` or not valid (reported by
    `settings show`). `values`: settings already loaded; None reads them."""
    shown = (load_settings() if values is None else values)["compact_window"]
    try:
        checked = _compact(shown)
    except RoadmapError:
        return None
    return None if checked == "off" else int(checked)


def default_mode() -> str:
    """`permissions.defaultMode` in `<config dir>/settings.json`; "" when unset or unreadable."""
    permissions = _json_object(config_dir() / "settings.json").get("permissions")
    mode = permissions.get("defaultMode", "") if isinstance(permissions, dict) else ""
    return mode if isinstance(mode, str) else ""


# ---------------------------------------------------------------- settings show and set

# the values each tier setting and the lean_agents switch take, as plugin.json's userConfig
# `options` lists them
SET_OPTIONS: Dict[str, Tuple[str, ...]] = {
    "top_tier": ("top", "second", "third", "inherit"), "builder_tier": ("second", "third", "inherit"),
    "lean_agents": ("on", "off"),
}
CONFIGURE_TIMEOUT_S = 60
STORE_NOTE = (f'stored values live in <config dir>/settings.json under pluginConfigs["{plugin_id("roadmap")}"].options;'
              " env means a CLAUDE_PLUGIN_OPTION_<KEY> variable or the ROADMAP_SETTINGS test file")


def _checked(key: str, value: str) -> str:
    """The value as the tools use it, or RoadmapError naming the fix."""
    if key == "worktree_root":
        return normalise_worktree_root(value)
    if key == "lean_agents":
        return _switch(value)
    if key == "compact_window":
        return _compact(value)
    if key in SET_OPTIONS:
        tier = value.strip().lower()
        if tier not in TIER_ALIASES:
            raise RoadmapError(TIER_FIX.format(key=key))
        return tier
    return value


def settings_show() -> Dict[str, Any]:
    """`settings show`: each key's value, where it came from (default, stored or env) and any
    problem with it. Never raises: a bad value is shown with its fix. `worktree_root` is shown as
    written (`~/worktrees`, not the expanded path), so the install prints what the user gave."""
    layers = (("stored", stored_options()), ("env", _env_options()), ("env", _test_options()))
    shown: Dict[str, Dict[str, str]] = {}
    problems: List[str] = []
    for key, default in DEFAULTS.items():
        value, source = default, "default"
        for name, layer in layers:
            if key in layer:
                value, source = layer[key], name
        if key in NOT_EMPTY and not value.strip():
            value, source = default, "default"
        try:
            checked = _checked(key, value)
        except RoadmapError as exc:
            problems.append(str(exc))
        else:
            value = value.strip() if key == "worktree_root" else checked
        shown[key] = {"value": value, "source": source}
    return {"settings": shown, "problems": problems, "note": STORE_NOTE}


def _parse_pair(pair: str) -> Tuple[str, str]:
    key, sep, value = pair.partition("=")
    key = key.strip()
    names = ", ".join(DEFAULTS)
    if not sep:
        raise RoadmapError(f"{pair!r} is not KEY=VALUE. Fix: write it as one of {names} followed by =<value>")
    if key not in DEFAULTS:
        raise RoadmapError(f"there is no setting {key!r}. Fix: use one of {names}")
    value = value.strip()
    if "\n" in value or "\r" in value:
        raise RoadmapError(f"{key} must be one line. Fix: give it without line breaks")
    if key in SET_OPTIONS:
        value = value.lower()
        if value not in SET_OPTIONS[key]:
            raise RoadmapError(f"{key} cannot be {value!r}. Fix: use one of {', '.join(SET_OPTIONS[key])}")
    elif key == "worktree_root":
        if not value:
            value = DEFAULTS[key]
        normalise_worktree_root(value)  # a relative path is refused with its fix
        value = value.rstrip("/\\") or value
    elif key == "compact_window":
        try:
            value = _compact(value or DEFAULTS[key])
        except RoadmapError:
            raise RoadmapError(f"{key} cannot be {value!r}. Fix: use off or a whole number of at least"
                               f" {COMPACT_WINDOW_MIN}") from None
    return key, value


def settings_set(pairs: List[str]) -> Dict[str, Any]:
    """`settings set KEY=VALUE...`: every pair is checked before anything is written, then all
    of them go to `claude plugin configure roadmap@<origin> --values-stdin`, which keeps the
    keys left out. The scripts read the new values at once; the skills and hooks of a running
    session only after Claude Code restarts."""
    if not pairs:
        raise RoadmapError(f"settings set needs KEY=VALUE. Fix: name one of {', '.join(DEFAULTS)}")
    values: Dict[str, str] = {}
    for pair in pairs:
        key, value = _parse_pair(pair)
        values[key] = value
    exe = claude_executable()
    if exe is None:
        raise RoadmapError("Claude Code's `claude` command is not on PATH. Fix: run this from a Claude Code session")
    own_id = plugin_id("roadmap")
    command = f"claude plugin configure {own_id} --values-stdin"
    try:
        proc = subprocess.run(
            [exe, "plugin", "configure", own_id, "--values-stdin"], input=json.dumps(values),
            capture_output=True, encoding="utf-8", errors="replace", timeout=CONFIGURE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise RoadmapError(f"`{command}` did not answer within {CONFIGURE_TIMEOUT_S}s") from None
    except OSError as exc:
        raise RoadmapError(f"`{command}` could not start: {exc}") from None
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["no output"]
        raise RoadmapError(f"`{command}` failed (exit {proc.returncode}): {tail[0]}")
    return {"written": sorted(values), "restart_needed": True}


# ---------------------------------------------------------------- model tiers

# The one place a model name lives (references/models.md). When the tiers move to new models,
# edit only this table: documents and kickoffs name roles and tiers, never a model. None means
# "pass no model": the agent runs on the session's model.
TIER_ALIASES: Dict[str, Optional[str]] = {"top": "fable", "second": "opus", "third": "sonnet", "inherit": None}
# every agent roadmap starts, by role; "top" reads the setting top_tier, "builder" builder_tier
ROLE_TIERS: Dict[str, str] = {
    "triage": "top", "planner": "top", "plan-check": "top", "integrator": "top", "merge-forward": "top",
    "evaluator": "top", "lead": "builder", "implementer": "builder", "librarian": "builder", "reviewer": "builder",
}
TIER_SETTINGS = {"top": "top_tier", "builder": "builder_tier"}
TIER_FIX = "{key} must be one of " + ", ".join(TIER_ALIASES) + "; fix it with /roadmap:install"


def _tier(values: Dict[str, str], group: str) -> str:
    """The tier a setting names (case and spaces ignored), or RoadmapError with the fix."""
    key = TIER_SETTINGS[group]
    tier = values[key].strip().lower()
    if tier not in TIER_ALIASES:
        raise RoadmapError(TIER_FIX.format(key=key))
    return tier


# ---------------------------------------------------------------- agent definitions

# The one place an agent type name lives (references/models.md): the roles started from this
# plugin's agents/<name>.md when lean_agents is on. Every other role has no definition.
AGENT_TYPES: Dict[str, str] = {role: f"roadmap:{role}" for role in ("lead", "planner", "implementer")}
LEAN_FIX = "lean_agents must be on or off; fix it with /roadmap:install"


def _switch(value: str) -> str:
    """`on` or `off` (case and spaces ignored, empty means the default), or RoadmapError."""
    switch = value.strip().lower() or DEFAULTS["lean_agents"]
    if switch not in SET_OPTIONS["lean_agents"]:
        raise RoadmapError(LEAN_FIX)
    return switch


def agent_type(role: str) -> Optional[str]:
    """The agent type to pass as `subagent_type` when starting `role`; None: pass none."""
    if role not in ROLE_TIERS:
        raise RoadmapError(f"unknown role {role!r}; the roles are {', '.join(ROLE_TIERS)}")
    if _switch(load_settings()["lean_agents"]) == "off":
        return None
    return AGENT_TYPES.get(role)


def with_tiers(values: Dict[str, str], tiers: Optional[Dict[str, str]]) -> Dict[str, str]:
    """The settings with a roadmap's two tiers (`{"top": <tier>, "builder": <tier>}`) laid over the machine's;
    `tiers` None leaves them as they are."""
    if not tiers:
        return values
    return {**values, TIER_SETTINGS["top"]: tiers["top"], TIER_SETTINGS["builder"]: tiers["builder"]}


def check_tier(group: str, value: str) -> str:
    """A tier the user may choose for `group` (`top` or `builder`), lower-cased, or RoadmapError naming the
    values allowed: the ones `/roadmap:install` offers for that setting (`SET_OPTIONS`)."""
    tier = str(value).strip().lower()
    allowed = SET_OPTIONS[TIER_SETTINGS[group]]
    if tier not in allowed:
        raise RoadmapError(f"the {group} tier cannot be {str(value).strip()!r}. Fix: use one of {', '.join(allowed)}")
    return tier


def model_for(role: str, tiers: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The model alias to pass when starting an agent in `role`; None: pass no model. `tiers` is a roadmap's
    own two tiers; None means the machine's settings."""
    if role not in ROLE_TIERS:
        raise RoadmapError(f"unknown role {role!r}; the roles are {', '.join(ROLE_TIERS)}")
    return TIER_ALIASES[_tier(with_tiers(load_settings(), tiers), ROLE_TIERS[role])]


def models_show(tiers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """`models show`: every role's alias (null: pass no model), every role's agent type (null:
    pass no subagent_type), the two tiers, today's model for every tier (`/roadmap:install` names
    them), and a note on the session's own model, which roadmap never sets. `tiers` is a roadmap's
    own two tiers; None means the machine's settings."""
    values = with_tiers(load_settings(), tiers)
    lean = _switch(values["lean_agents"]) == "on"
    shown = {group: {"setting": key, "tier": _tier(values, group), "alias": TIER_ALIASES[_tier(values, group)]}
             for group, key in TIER_SETTINGS.items()}
    top = shown["top"]["alias"]
    note = ("roadmap passes these models only to the agents it starts; this session keeps the model you chose"
            " (/model). null means pass no model: that agent runs on this session's model.")
    if top:
        note += f" Recommended for the session that runs /roadmap:run: {top}, the top tier."
    return {"roles": {role: shown[group]["alias"] for role, group in ROLE_TIERS.items()},
            "agents": {role: AGENT_TYPES.get(role) if lean else None for role in ROLE_TIERS},
            "tiers": shown, "tier_names": dict(TIER_ALIASES), "session_note": note}
