#!/usr/bin/env python3
"""doctor: is this machine ready for roadmap? Every check in plain words, each with its fix.

Run as ``roadmap_state.py doctor`` (``/roadmap:install`` does). It checks Python, git, the
GitHub CLI and its login, the Claude Code version floor, Git Bash on Windows, the plugins
roadmap needs (superpowers required, codex optional) and that the four plugins of this
marketplace are at one version, the permission mode (information only), whether the folder
sits in a synced folder, the settings, and the board: started, served and stopped again.

The plugin list is read fresh, once, every time: doctor also rewrites the plugin-path cache
from it, so a fix the user just made shows at once.

``roadmap_state.py board selftest`` runs the board check alone. ``settings show|set`` read and
write the six settings (settings.py).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import settings  # noqa: E402
from plugin_paths import (  # noqa: E402
    HOME_MARKETPLACE, SIBLINGS, PluginMissing, RoadmapError, claude_executable, cli_entries, config_dir,
    install_fix, loaded_id, origin, plugin_id, remember, update_fix,
)

MIN_PYTHON: Tuple[int, int] = (3, 9)
# the oldest Claude Code roadmap was observed on: plugin dependencies, userConfig and configure (2.1.325),
# then the compaction hooks and the per-model window, for which the version notes state no version (2.1.332)
MIN_CLAUDE_VERSION = "2.1.332"
TOOL_TIMEOUT_S = 30
OURS: Tuple[str, ...] = ("roadmap", "roadgit", "roadwiki", "contract")
# the official ids, which the install fix names; a copy from any other marketplace counts as well
OTHER_IDS: Dict[str, str] = {"superpowers": "superpowers@claude-plugins-official", "codex": "codex@openai-codex"}
# what the top-level `ok` needs; codex is optional and the permission mode is information only
REQUIRED_PLUGINS: Tuple[str, ...] = ("roadgit", "roadwiki", "contract", "superpowers")
INSTALL: Dict[str, str] = {
    "git": "install git from https://git-scm.com/downloads, then restart Claude Code",
    "gh": "install the GitHub CLI from https://cli.github.com, then restart Claude Code",
}
PLUGIN_INSTALL: Dict[str, str] = {
    "superpowers": "claude plugin install superpowers@claude-plugins-official",
    "codex": "claude plugin marketplace add openai/codex-plugin-cc, then claude plugin install codex@openai-codex",
}
GIT_BASH_FIX = "install Git for Windows (it brings Git Bash), then restart Claude Code"
SELFTEST_SLUG = "selftest"
SELFTEST_SERVE_S = 10.0
SELFTEST_STOP_S = 10.0
SELFTEST_OPEN_PAUSE_S = 3.0  # an opened tab gets this long to load the page before the board stops


def _first_line(command: List[str]) -> Optional[str]:
    """The first line `command` prints, or None when it cannot run, fails or prints nothing."""
    try:
        proc = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = (proc.stdout or "").strip().splitlines()
    return lines[0].strip() if proc.returncode == 0 and lines else None


def _version_tuple(text: str) -> Tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


# --------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------


def check_python() -> Dict[str, Any]:
    v = sys.version_info
    ok = (v.major, v.minor) >= MIN_PYTHON
    return {"ok": ok, "version": f"{v.major}.{v.minor}.{v.micro}", "need": "3.9",
            "fix": None if ok else "install Python 3.9 or newer from https://www.python.org/downloads/"}


def check_tool(name: str) -> Dict[str, Any]:
    """`git` or `gh`: on PATH, and the first line of its `--version`."""
    exe = shutil.which(name)
    if exe is None:
        return {"ok": False, "version": None, "fix": INSTALL.get(name, f"install {name}, then restart Claude Code")}
    return {"ok": True, "version": _first_line([exe, "--version"]), "fix": None}


def check_gh_auth() -> Dict[str, Any]:
    exe = shutil.which("gh")
    if exe is None:
        return {"ok": False, "fix": f"{INSTALL['gh']}; then gh auth login"}
    try:
        # github.com only: gh exits 1 when a login on any other host is bad
        proc = subprocess.run([exe, "auth", "status", "--hostname", "github.com"], capture_output=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_S)
        ok = proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    return {"ok": ok, "fix": None if ok else "gh auth login"}


def check_codex_cli() -> Dict[str, Any]:
    """The `codex` program Codex reviews run on: on PATH, and logged in (`codex login status`
    exits 0). `logged_in` is None (unknown) when the check timed out or could not start, so a
    logged-in user is never told to log in. Information only: Codex is optional, so neither
    fact makes the doctor fail."""
    exe = shutil.which("codex")
    if exe is None:
        return {"installed": False, "logged_in": False}
    logged_in: Optional[bool]
    try:
        proc = subprocess.run([exe, "login", "status"], capture_output=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_S)
        logged_in = proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        logged_in = None
    return {"installed": True, "logged_in": logged_in}


def check_claude() -> Dict[str, Any]:
    exe = claude_executable()
    line = _first_line([exe, "--version"]) if exe else None
    match = re.search(r"\d+(?:\.\d+)+", line or "")
    version = match.group(0) if match else None
    ok = version is not None and _version_tuple(version) >= _version_tuple(MIN_CLAUDE_VERSION)
    fix = None if ok else ("install Claude Code" if exe is None else "update Claude Code (claude update), then restart it")
    return {"ok": ok, "version": version, "need": MIN_CLAUDE_VERSION, "fix": fix}


def git_bash() -> Optional[str]:
    """Git Bash on Windows: CLAUDE_CODE_GIT_BASH_PATH, a `bash` on PATH that is not the WSL
    launcher, or the bash.exe of the Git for Windows that holds the `git` on PATH."""
    named = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", "")
    if named and Path(named).is_file():
        return named
    found = shutil.which("bash")
    if found and not re.search(r"[\\/](system32|windowsapps)[\\/]", found, re.IGNORECASE):
        return found
    git = shutil.which("git")
    if git:
        for parent in list(Path(git).resolve().parents)[:3]:
            candidate = parent / "bin" / "bash.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def platform() -> str:
    """`sys.platform`, behind one seam: a test patches this, never `sys.platform` itself, which
    would send `shutil.which` and `subprocess` down another system's code path."""
    return sys.platform


def check_shell() -> Dict[str, Any]:
    """Every command a skill prints is POSIX shell: on Windows that needs Git Bash."""
    if platform() != "win32":
        return {"ok": True, "fix": None}
    ok = git_bash() is not None
    return {"ok": ok, "fix": None if ok else GIT_BASH_FIX}


def _entries_for(entries: List[Dict[str, Any]], plugin_id: str) -> List[Dict[str, Any]]:
    return [entry for entry in entries if entry.get("id") == plugin_id]


def check_versions(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The four plugins of this origin at one and the same version. The version most of
    them share (roadmap's on a tie) is the current one; each other one is stale. Only roadmap's own
    marketplace gives the four one version (its commit); from anywhere else each has its own, so
    different ones say nothing and the check passes."""
    versions: Dict[str, str] = {}
    for name in OURS:
        listed = _entries_for(entries, plugin_id(name))
        listed.sort(key=lambda entry: entry.get("enabled") is not True)  # the enabled entry first
        if listed:
            versions[name] = str(listed[0].get("version") or "")
    if len(set(versions.values())) <= 1 or origin() != HOME_MARKETPLACE:
        return {"ok": True, "versions": versions, "fix": None}
    counts = Counter(versions.values())
    top = max(counts.values())
    leaders = [v for v, n in counts.items() if n == top]
    current = versions["roadmap"] if "roadmap" in versions and versions["roadmap"] in leaders else leaders[0]
    stale = [name for name in OURS if name in versions and versions[name] != current]
    return {"ok": False, "versions": versions, "stale": stale, "fix": update_fix(*stale)}


def check_permission_mode() -> Dict[str, Any]:
    """The configured default mode; information only (the session's own mode can differ)."""
    mode = settings.default_mode() or None
    return {"default_mode": mode, "unattended": mode == "bypassPermissions"}


def _entries_named(entries: List[Dict[str, Any]], name: str) -> List[Dict[str, Any]]:
    """Every entry of plugin `name` from any marketplace (`name@<marketplace>`), the enabled
    ones first and the official id first among equals."""
    listed = [entry for entry in entries if str(entry.get("id") or "").startswith(f"{name}@")]
    listed.sort(key=lambda entry: (entry.get("enabled") is not True, entry.get("id") != OTHER_IDS.get(name)))
    return listed


def check_plugins(entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """roadmap's siblings, superpowers (required) and codex (optional), from the plugin list.
    The siblings count only from roadmap's own origin (or the installed copy that replaces a synced
    one); superpowers and codex from any marketplace
    (`superpowers@<any>`), so a copy installed elsewhere is never proposed a second time. With
    no copy at all, the fix installs the official one."""
    ids = {**{name: loaded_id(entries, name) for name in SIBLINGS}, **OTHER_IDS}
    out: Dict[str, Dict[str, Any]] = {}
    for name, wanted in ids.items():
        if name in OTHER_IDS:
            listed = _entries_named(entries, name)
            wanted = str(listed[0]["id"]) if listed else wanted
            install = PLUGIN_INSTALL[name]
        else:
            listed = _entries_for(entries, wanted)
            install = install_fix(name)
        installed = bool(listed)
        enabled = any(entry.get("enabled") is True for entry in listed)
        fix = None if enabled else (f"claude plugin enable {wanted}" if installed else install)
        out[name] = {"installed": installed, "enabled": enabled, "id": wanted, "fix": fix}
    return out


# Dropbox, OneDrive, iCloud and Google Drive keep their folders in sync with every machine; a
# worktree created there is copied file by file while it is being made
SYNCED_PREFIXES: Tuple[Tuple[str, str], ...] = (
    ("dropbox", "Dropbox"), ("onedrive", "OneDrive"), ("icloud", "iCloud"), ("google drive", "Google Drive"),
    ("googledrive", "Google Drive"),
)


def synced_folder(path: Path) -> Optional[str]:
    """`Dropbox`, `iCloud`, `OneDrive` or `Google Drive` when a part of `path` is such a folder
    (`Dropbox*`, `OneDrive*`, `iCloud*`, `Mobile Documents`, `Google Drive*`, or the provider
    folder under macOS's `CloudStorage`); None otherwise. Either slash separates parts."""
    parts = [part for part in re.split(r"[\\/]+", str(path)) if part]
    for index, part in enumerate(parts):
        low = part.lower()
        if low == "mobile documents":
            return "iCloud"
        if low == "cloudstorage":
            provider = parts[index + 1] if index + 1 < len(parts) else ""
            named = next((name for prefix, name in SYNCED_PREFIXES if provider.lower().startswith(prefix)), None)
            return named or (provider.split("-")[0] if provider else "CloudStorage")
        named = next((name for prefix, name in SYNCED_PREFIXES if low.startswith(prefix)), None)
        if named:
            return named
    return None


# --------------------------------------------------------------------------
# the board selftest
# --------------------------------------------------------------------------


WIN_ERROR_INVALID_PARAMETER = 87  # OpenProcess: no process has this id


def _win_kernel32() -> Any:
    """kernel32 with its last error kept per call, and the types `pid_running` calls it with."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel32


def _win_open_process(kernel32: Any, pid: int) -> Tuple[int, int]:
    """`(handle, 0)` for a process this user may wait on, `(0, <last error>)` when Windows refuses."""
    import ctypes

    handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    return (handle, 0) if handle else (0, ctypes.get_last_error())


def pid_running(pid: int) -> Optional[bool]:
    """Three answers: True (running), False (gone), None (cannot be checked: on Windows a
    process this user may not open, ERROR_ACCESS_DENIED, or any other refusal but "no such
    process"). Never signals it (on Windows signal 0 is CTRL_C_EVENT); an exited child of this
    process is reaped. On POSIX a process that exists but belongs to another user is running."""
    if platform() == "win32":
        kernel32 = _win_kernel32()
        handle, error = _win_open_process(kernel32, pid)
        if not handle:
            return False if error == WIN_ERROR_INVALID_PARAMETER else None
        try:
            waited = kernel32.WaitForSingleObject(handle, 0)
        finally:
            kernel32.CloseHandle(handle)
        if waited == 0x102:  # WAIT_TIMEOUT: still running
            return True
        return False if waited == 0 else None  # WAIT_OBJECT_0: it exited; WAIT_FAILED: unknown
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def pid_alive(pid: int) -> bool:
    """Is `pid` running? A process that cannot be checked reads as not running (pid_running)."""
    return pid_running(pid) is True


def _wait(check: Any, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def _selftest_repo(base: Path) -> Path:
    """A throwaway git repository with one commit; the board reads its state through git."""
    git = shutil.which("git")
    if git is None:
        raise RoadmapError("git is not on PATH; the board reads every roadmap through git")
    repo = base / "selftest"
    repo.mkdir()
    ident = ["-c", "user.name=roadmap selftest", "-c", "user.email=selftest", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], [*ident, "commit", "-q", "--allow-empty", "-m", "selftest"]):
        proc = subprocess.run([git, *args], cwd=repo, capture_output=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_S)
        if proc.returncode != 0:
            raise RoadmapError(f"git {args[-1]} failed in a temporary folder: {(proc.stderr or '').strip()[:200]}")
    return repo


def board_selftest() -> Dict[str, Any]:
    """Start the board on a throwaway roadmap in a temporary folder, ask it for `api/state`,
    open it in the browser unless ROADMAP_NO_BROWSER is set, then stop it and remove the folder.
    `started`: the board printed its startup line; `served`: it answered; `opened`: a browser
    tab was opened; `stopped`: its process is gone. `error` says what failed."""
    result: Dict[str, Any] = {"started": False, "served": False, "opened": False, "stopped": False,
                              "url": None, "pid": None, "error": None}
    base = Path(tempfile.mkdtemp(prefix="roadmap-selftest-"))
    old_no_gh = os.environ.get("ROADMAP_NO_GH")
    os.environ["ROADMAP_NO_GH"] = "1"  # the throwaway roadmap has no pull requests to ask about
    rs: Any = None
    state: Any = None
    try:
        import roadmap_state as rs  # noqa: F811  (the CLI registers itself under this name)

        repo = _selftest_repo(base)
        state = rs.init_state(SELFTEST_SLUG, repo, {"concurrency": 1, "slices": [], "gates": []})
        state.path = repo / rs.STATE_DIR / f"{SELFTEST_SLUG}.md"
        rs.save_state(state)
        started = rs.board_start(state, None)
        result.update(started=True, url=started["url"], pid=started["pid"], opened=bool(started["opened"]))
        result["served"] = _wait(lambda: rs.board_alive(started["url"], SELFTEST_SLUG, timeout=2.0,
                                                        pid=started["pid"]), SELFTEST_SERVE_S)
        if not result["served"]:
            result["error"] = f"the board started at {started['url']} but did not answer"
        elif result["opened"]:
            time.sleep(SELFTEST_OPEN_PAUSE_S)
    except (PluginMissing, RoadmapError, OSError, ValueError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc) or type(exc).__name__
    finally:
        pid = result["pid"]
        if isinstance(pid, int):
            result["stopped"] = _stop_board(rs, state, pid, result["url"])
            if not result["stopped"] and not result["error"]:
                result["error"] = f"the board (process {pid}) did not stop"
        if old_no_gh is None:
            os.environ.pop("ROADMAP_NO_GH", None)
        else:
            os.environ["ROADMAP_NO_GH"] = old_no_gh
        shutil.rmtree(base, ignore_errors=True)
    return result


def _stop_board(rs: Any, state: Any, pid: int, url: str) -> bool:
    """board stop, then the pid itself when it still runs, but only while `url` still answers with
    the selftest's slug and this pid (`board_stop`'s rule): a board that ended meanwhile may have
    left its pid to another process. A pid that runs and does not answer as this board is not
    signalled, and the stop reads as failed."""
    try:
        rs.board_stop(state)
    except (RoadmapError, OSError, ValueError):
        pass
    if _wait(lambda: not pid_alive(pid), SELFTEST_STOP_S):
        return True
    if not (url and rs.board_alive(url, SELFTEST_SLUG, pid=pid)):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    return _wait(lambda: not pid_alive(pid), SELFTEST_STOP_S)


# --------------------------------------------------------------------------
# all of it
# --------------------------------------------------------------------------


def plugins_check() -> Dict[str, Any]:
    """`plugins`: the plugin facts alone, from one `claude plugin list --json`; no board, no other
    check. /roadmap:intake, /roadmap:plan and /roadmap:tune read superpowers from it before they
    write anything. `plugin_list.ok` false: the list could not be read, so nothing is known."""
    try:
        entries = cli_entries()
    except RoadmapError as exc:
        return {"plugins": check_plugins([]), "plugin_list": {"ok": False, "error": str(exc)}}
    return {"plugins": check_plugins(entries), "plugin_list": {"ok": True, "error": None}}


def run_doctor(cwd: Path) -> Dict[str, Any]:
    """Every check. `ok` is true when roadmap can run here; codex and the permission mode never
    make it false, and neither does a synced folder (a warning)."""
    listing: Dict[str, Any] = {"ok": True, "error": None}
    entries: List[Dict[str, Any]] = []
    try:
        entries = cli_entries()
        remember(entries)
    except RoadmapError as exc:
        listing = {"ok": False, "error": str(exc)}
    report: Dict[str, Any] = {
        "python": check_python(), "git": check_tool("git"), "gh": check_tool("gh"), "gh_auth": check_gh_auth(),
        "claude": check_claude(), "shell": check_shell(), "board": board_selftest(),
        "plugins": check_plugins(entries), "plugin_list": listing, "versions": check_versions(entries),
        "codex_cli": check_codex_cli(),
        "permission_mode": check_permission_mode(), "synced_folder": synced_folder(cwd),
        "settings": settings.settings_show(),
    }
    board = report["board"]
    report["ok"] = bool(
        all(report[key]["ok"] for key in ("python", "git", "gh", "gh_auth", "claude", "shell", "versions"))
        and board["started"] and board["served"] and board["stopped"]
        and all(report["plugins"][name]["enabled"] for name in REQUIRED_PLUGINS)
        and listing["ok"] and not report["settings"]["problems"]
    )
    return report


# --------------------------------------------------------------------------
# memory skills: what /roadmap:install offers as the memory command (needs no git)
# --------------------------------------------------------------------------

# a skill whose own name (never its plugin's) holds one of these is offered as the memory command
MEMORY_SKILL_RE = re.compile(r"note|capture|save|memor", re.IGNORECASE)


def _skill_frontmatter(path: Path) -> Dict[str, str]:
    """The `key: value` lines of a SKILL.md's frontmatter; empty when it has none or cannot be read."""
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return {}
    if not lines or lines[0].strip() != "---":
        return {}
    found: Dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return found
        key, sep, value = line.partition(":")
        if sep and line[:1].strip():
            found[key.strip()] = value.strip().strip("'\"")
    return {}


def _yaml_true(value: str) -> bool:
    """A frontmatter value is YAML `true`: a trailing ` # comment` and quotes dropped first."""
    return re.sub(r"\s#.*$", "", value).strip().strip("'\"").lower() == "true"


def _skills_in(folder: Path, prefix: str) -> List[Tuple[str, str, bool]]:
    """`(command, name, user_only)` for each `<folder>/*/SKILL.md`: the command is
    `/<prefix><name>`, the name the frontmatter gives or else the folder's; user-only is
    `disable-model-invocation: true`."""
    out: List[Tuple[str, str, bool]] = []
    for skill in sorted(folder.glob("*/SKILL.md")):
        front = _skill_frontmatter(skill)
        name = front.get("name") or skill.parent.name
        out.append((f"/{prefix}{name}", name, _yaml_true(front.get("disable-model-invocation", ""))))
    return out


def memory_skills() -> Dict[str, Any]:
    """`memory skills`: the slash commands /roadmap:install can offer as the memory command and the
    ones it must warn about. Reads the user's own skills (`<config dir>/skills`) and the skills of
    every enabled plugin (`claude plugin list --json`). `candidates`: the skill's own name
    suggests memory and the session may start it. `user_only`: every skill marked
    `disable-model-invocation: true`, which Claude Code starts only when the user types it, so
    the run's memory step cannot. Never raises: a plugin list that cannot be read leaves the
    plugins out and says so in `plugin_list`."""
    found = _skills_in(config_dir() / "skills", "")
    listing: Dict[str, Any] = {"ok": True, "error": None}
    try:
        entries = cli_entries()
    except RoadmapError as exc:
        entries, listing = [], {"ok": False, "error": str(exc)}
    for entry in entries:
        plugin, _, _ = str(entry.get("id") or "").partition("@")
        folder = entry.get("readFromFolder") or entry.get("installPath")
        if entry.get("enabled") is True and plugin and isinstance(folder, str) and folder:
            found += _skills_in(Path(folder) / "skills", f"{plugin}:")
    return {
        "candidates": sorted({command for command, name, user_only in found if not user_only and MEMORY_SKILL_RE.search(name)}),
        "user_only": sorted({command for command, _, user_only in found if user_only}),
        "plugin_list": listing,
    }


# --------------------------------------------------------------------------
# the CLI pieces roadmap_state.py takes in
# --------------------------------------------------------------------------


def add_commands(sub: Any, common: argparse.ArgumentParser) -> None:
    """`doctor`, `plugins` and `settings show|set` on roadmap_state.py's subcommand parser."""
    sub.add_parser("doctor", help="is this machine ready for roadmap: every check with its fix", parents=[common])
    sub.add_parser("plugins", help="the plugins roadmap needs, installed and enabled or not (no other check)",
                   parents=[common])
    se = sub.add_parser("settings", help="show the six settings and where each came from, or set them",
                        parents=[common])
    se.add_argument("action", choices=("show", "set"))
    se.add_argument("pairs", nargs="*", metavar="KEY=VALUE", help="set: the values to write")


def dispatch(args: argparse.Namespace, cwd: Path) -> Dict[str, Any]:
    if args.command == "doctor":
        return run_doctor(cwd)
    if args.command == "plugins":
        return plugins_check()
    if args.action == "show":
        if args.pairs:
            raise RoadmapError("settings show takes no KEY=VALUE. Fix: settings set KEY=VALUE")
        return settings.settings_show()
    return settings.settings_set(args.pairs)


def cli_without_gitstate(argv: List[str], why: str) -> int:
    """`doctor`, `plugins`, `settings` and `memory skills` when roadgit cannot be loaded: they need
    no git, and doctor is the command that says what to fix. `why` is the line the other commands
    would print."""
    parser = argparse.ArgumentParser(prog="roadmap_state.py")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--slug", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    parser.add_argument("--slug", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--data", default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    add_commands(sub, common)
    # roadmap_state.py's own parser holds `memory` with every action; here only `skills` runs
    sub.add_parser("memory", parents=[common]).add_argument("action", choices=("skills",))
    args = parser.parse_args(argv)
    try:
        payload = memory_skills() if args.command == "memory" else dispatch(args, Path.cwd())
    except RoadmapError as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 1
    if args.command == "doctor":
        payload["gitstate"] = why
    print(json.dumps(payload, indent=2))
    return 0
