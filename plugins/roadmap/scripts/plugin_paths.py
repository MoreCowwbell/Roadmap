#!/usr/bin/env python3
"""Where roadmap finds its sibling plugins, its data folder and the Claude config folder.

origin()
    The part after ``@`` in this copy's plugin id, read from where it runs: the marketplace it was
    installed from, or ``synced`` for a copy that claude.ai brought (Anthropic's plugin directory).
plugin_root(name)
    The folder of the sibling plugin ``<name>@<origin>`` (roadgit, roadwiki, contract), the one
    the session loads. Order: env ``ROADMAP_PLUGIN_<NAME>`` (tests); a cached answer in
    ``<data>/plugin-paths.json`` younger than CACHE_TTL_S whose path still exists; else
    ``claude plugin list --json``, the authority, whose enabled entry gives ``readFromFolder``
    (a marketplace added from a folder) or else ``installPath``. A disabled or absent entry
    clears the cached answer and raises PluginMissing. Only when no ``claude`` executable is on
    PATH (CI, tests) does the sibling folder beside this plugin count.
plugin_path(name, *parts)
    A file or folder inside a sibling plugin. When the cached folder lacks it (an update or a
    disable since the answer was cached), the CLI is asked once more before the caller reports
    the plugin missing or at another version.
remember(entries)
    Rewrite the cached answers from one fresh ``claude plugin list --json`` (doctor).
data_dir()
    roadmap's data folder: the CLI's global ``--data``, env ``ROADMAP_DATA_DIR``, env
    ``CLAUDE_PLUGIN_DATA`` when it names roadmap's own folder (``roadmap-<marketplace>``; a
    session can carry another plugin's), else RoadmapError.
config_dir()
    env ``CLAUDE_CONFIG_DIR``, else ``~/.claude``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HOME_MARKETPLACE = "cowwbell"
SYNCED = "synced"  # the origin Claude Code gives every plugin of the user's claude.ai account
SYNCED_PAGE = "https://claude.ai/customize/plugins"
CACHE_FILE = "plugin-paths.json"
CACHE_TTL_S = 600
CLI_TIMEOUT_S = 60
SIBLINGS: Tuple[str, ...] = ("roadgit", "roadwiki", "contract")
DATA_PREFIX = "roadmap-"
NO_DATA = "roadmap's data folder is unknown; run this through a /roadmap command"

# the CLI's global --data, set by set_data_option before anything asks for data_dir()
_DATA_OPTION: Optional[str] = None


class RoadmapError(RuntimeError):
    """Raised when the script cannot produce a usable answer."""


# --------------------------------------------------------------------------
# where this copy comes from
# --------------------------------------------------------------------------


def _origin_of(root: Path) -> str:
    """The origin of a roadmap copy at `root`. The layouts, as Claude Code keeps them:
    `plugins/cache/<marketplace>/roadmap/<version>` and `plugins/synced/<account>/roadmap[~g<n>]`.
    A copy loaded in place is named by the nearest marketplace.json above it, looked for before
    `synced`, so a checkout in a folder of that name is not taken for one."""
    above = root.parents
    if len(above) > 2 and above[0].name == "roadmap" and above[2].name == "cache":
        return above[1].name
    for folder in list(above)[:3]:
        try:
            data = json.loads((folder / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = data.get("name") if isinstance(data, dict) else None
        if isinstance(name, str) and name:
            return name
    if len(above) > 1 and above[1].name == SYNCED:
        return SYNCED
    return HOME_MARKETPLACE


def origin() -> str:
    return _origin_of(Path(__file__).resolve().parents[1])


def plugin_id(name: str) -> str:
    """The id of roadmap or a sibling, `<name>@<origin>`: the four come from one place."""
    return f"{name}@{origin()}"


def install_fix(name: str) -> str:
    """How the user gets a missing sibling. A synced plugin has no install command."""
    if origin() == SYNCED:
        return f"turn {name} on at {SYNCED_PAGE}, then restart Claude Code"
    return f"claude plugin install {plugin_id(name)}"


def update_fix(*names: str, restart: bool = True) -> str:
    """How the user brings plugins of this origin up to date. `restart` False leaves the restart out
    where the scripts alone need the update; a synced plugin always needs it, that is what fetches it."""
    if origin() == SYNCED:
        return "restart Claude Code, which fetches the current plugins from claude.ai"
    steps = [f"claude plugin update {plugin_id(name)}" for name in names]
    return ", then ".join(steps + ["restart Claude Code"] if restart else steps)


class PluginMissing(Exception):
    """A sibling plugin is not installed or is disabled; the message is the user's one line."""

    def __init__(self, name: str) -> None:
        fix = install_fix(name)
        if origin() == SYNCED:  # on at claude.ai, it can still be disabled on this machine
            fix += f"; when it is on there, run claude plugin enable {plugin_id(name)}"
        super().__init__(f"The {name} plugin is not installed or is disabled. Fix: {fix}")
        self.name = name


# --------------------------------------------------------------------------
# the config folder and the data folder
# --------------------------------------------------------------------------


def config_dir() -> Path:
    override = os.environ.get("CLAUDE_CONFIG_DIR", "")
    return Path(override).expanduser() if override else Path.home() / ".claude"


def data_option(argv: List[str]) -> Optional[str]:
    """The value of a global ``--data`` (``--data X`` or ``--data=X``) placed before the
    subcommand, the first word that is neither an option nor an option's value."""
    takes_value = {"--data", "--slug"}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("--data="):
            return arg[len("--data="):] or None
        if arg in takes_value:
            if i + 1 >= len(argv):
                return None
            if arg == "--data":
                return argv[i + 1] or None
            i += 2
            continue
        if not arg.startswith("-"):
            return None
        i += 1
    return None


def set_data_option(value: Optional[str]) -> None:
    """Record the CLI's ``--data``; also exported as ROADMAP_DATA_DIR, so a process this one
    starts (the board, a fix command) uses the same folder. None leaves everything as it is."""
    global _DATA_OPTION
    if value:
        _DATA_OPTION = value
        os.environ["ROADMAP_DATA_DIR"] = value


def _own_plugin_data(value: str) -> bool:
    return Path(value.rstrip("/\\")).name.startswith(DATA_PREFIX)


def data_dir() -> Path:
    """roadmap's data folder, created when missing."""
    plugin_data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    for value in (_DATA_OPTION, os.environ.get("ROADMAP_DATA_DIR", ""),
                  plugin_data if plugin_data and _own_plugin_data(plugin_data) else ""):
        if value:
            path = Path(value).expanduser()
            path.mkdir(parents=True, exist_ok=True)
            return path
    raise RoadmapError(NO_DATA)


def _data_dir_or_none() -> Optional[Path]:
    try:
        return data_dir()
    except (RoadmapError, OSError):
        return None


# --------------------------------------------------------------------------
# sibling plugins
# --------------------------------------------------------------------------


def claude_executable() -> Optional[str]:
    """The full path of the ``claude`` CLI (``claude.cmd`` or ``claude.exe`` on Windows), or None."""
    return shutil.which("claude")


def _sibling(name: str) -> Path:
    path = Path(__file__).resolve().parents[2] / name
    if (path / ".claude-plugin" / "plugin.json").is_file():
        return path
    raise PluginMissing(name)


def _cache_read(path: Optional[Path]) -> Dict[str, Any]:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _cache_write(path: Optional[Path], data: Dict[str, Any]) -> None:
    """Best effort: a cache that cannot be written only costs the next call a CLI lookup."""
    if path is None:
        return
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(str(tmp), str(path))
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def _cached(entry: Any) -> Optional[Path]:
    """A cached answer still to be trusted: young enough, on disk, and (for an install cache
    folder) the version it was stored with is the one in its path."""
    if not isinstance(entry, dict):
        return None
    path, version, checked = entry.get("path"), entry.get("version"), entry.get("checked")
    if not isinstance(path, str) or not isinstance(checked, (int, float)) or isinstance(checked, bool):
        return None
    if not 0 <= time.time() - checked < CACHE_TTL_S:
        return None
    folder = Path(path)
    if not folder.is_dir():
        return None
    if entry.get("source") not in ("readFromFolder", SYNCED) and folder.name != version:
        return None
    return folder


def _cli_entries(exe: str) -> List[Dict[str, Any]]:
    """`claude plugin list --json`, started by its full path, never through a shell."""
    command = "claude plugin list --json"
    try:
        proc = subprocess.run(
            [exe, "plugin", "list", "--json"], capture_output=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=CLI_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise RoadmapError(f"`{command}` did not answer within {CLI_TIMEOUT_S}s") from None
    except OSError as exc:
        raise RoadmapError(f"`{command}` could not start: {exc}") from None
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["no output"]
        raise RoadmapError(f"`{command}` failed (exit {proc.returncode}): {tail[0]}")
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        raise RoadmapError(f"`{command}` printed no JSON list") from None
    if not isinstance(data, list):
        raise RoadmapError(f"`{command}` printed no JSON list")
    return [entry for entry in data if isinstance(entry, dict)]


def loaded_id(entries: List[Dict[str, Any]], name: str) -> str:
    """The id under which sibling `name` loads: `<name>@<origin>`, except that a copy installed from
    a marketplace wins over the synced one. The listing then shows the synced entry enabled, with an
    empty installPath and a `synced-plugin-shadowed` note that names the copy in use."""
    wanted = plugin_id(name)
    for entry in entries:
        if entry.get("id") != wanted or entry.get("enabled") is not True:
            continue
        details = entry.get("noteDetails")
        for note in details if isinstance(details, list) else []:
            if isinstance(note, dict) and note.get("type") == "synced-plugin-shadowed":
                related = note.get("related")
                if isinstance(related, str) and related.startswith(f"{name}@"):
                    return related
    return wanted


def _enabled_entry(entries: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
    """The first enabled entry of the sibling's loaded id (it may be listed at user and project scope)."""
    wanted = loaded_id(entries, name)
    for entry in entries:
        if entry.get("id") == wanted and entry.get("enabled") is True:
            return entry
    return None


def cli_entries() -> List[Dict[str, Any]]:
    """One fresh `claude plugin list --json`; RoadmapError when no `claude` is on PATH or it fails."""
    exe = claude_executable()
    if exe is None:
        raise RoadmapError("Claude Code's `claude` command is not on PATH")
    return _cli_entries(exe)


def _answer(entries: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
    """The cache entry a listing gives for `name`, or None when it is absent, disabled or its
    folder is not on disk."""
    entry = _enabled_entry(entries, name)
    if entry is None:
        return None
    folder = entry.get("readFromFolder")
    source = "readFromFolder" if isinstance(folder, str) and folder else "installPath"
    raw = folder if source == "readFromFolder" else entry.get("installPath")
    if not isinstance(raw, str) or not raw or not Path(raw).is_dir():
        return None
    if source == "installPath" and entry.get("scope") == SYNCED:
        source = SYNCED  # its folder is named after the plugin, not after its version
    return {"path": raw, "version": str(entry.get("version") or ""), "checked": time.time(), "source": source}


def _cache_path() -> Optional[Path]:
    data = _data_dir_or_none()
    return data / CACHE_FILE if data is not None else None


def remember(entries: List[Dict[str, Any]], names: Tuple[str, ...] = SIBLINGS) -> None:
    """Rewrite the cached answers for `names` from a fresh listing: a sibling it shows enabled
    gets its folder, any other loses its entry. Best effort, like every cache write."""
    cache_path = _cache_path()
    cache = _cache_read(cache_path)
    for name in names:
        answer = _answer(entries, name)
        if answer is None:
            cache.pop(name, None)
        else:
            cache[name] = answer
    _cache_write(cache_path, cache)


def plugin_root(name: str, refresh: bool = False) -> Path:
    """The sibling plugin's folder, as the session loads it (see the module docstring)."""
    override = os.environ.get(f"ROADMAP_PLUGIN_{name.upper()}", "")
    if override:
        path = Path(override).expanduser()
        if not path.is_dir():
            raise PluginMissing(name)
        return path
    exe = claude_executable()
    if exe is None:
        return _sibling(name)
    cache_path = _cache_path()
    cache = _cache_read(cache_path)
    if not refresh:
        hit = _cached(cache.get(name))
        if hit is not None:
            return hit
    answer = _answer(_cli_entries(exe), name)
    if answer is None:
        if cache.pop(name, None) is not None:
            _cache_write(cache_path, cache)
        raise PluginMissing(name)
    cache[name] = answer
    _cache_write(cache_path, cache)
    return Path(answer["path"])


def plugin_path(name: str, *parts: str, refresh: bool = False) -> Path:
    """`<plugin_root(name)>/<parts>`. A cached folder that lacks it may be the one from before an
    update: the CLI is asked once more and the fresh folder's path is returned, there or not,
    so the caller's "missing" or "different versions" line never outlives its own fix."""
    path = plugin_root(name, refresh=refresh).joinpath(*parts)
    if refresh or path.exists():
        return path
    return plugin_root(name, refresh=True).joinpath(*parts)
