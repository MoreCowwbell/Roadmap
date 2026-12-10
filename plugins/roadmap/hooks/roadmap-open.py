"""SessionStart hook: remind the session of open roadmaps.

In a git repo whose common config carries the roadmap marker
(`git config roadmap.open` = `<slug> <status> <home>`), print one line naming the roadmap,
its status in words and its home (only when that is a folder on this machine; every value printed
is one capped line), ending `Type /roadmap:next.` Then, when this machine's
registry (`roadmaps.json` in the plugin data folder, or env `ROADMAP_REGISTRY`) lists roadmaps in
other repos, print one line naming them. The lines go out as one JSON object on stdout:
`systemMessage` shows them to the user, `hookSpecificOutput.additionalContext` gives them to the
model (plain stdout would reach the model only). Silent when there is nothing to say.

Once per session start. The hook is one shell-form entry (`python3 ... 2>/dev/null || python
...`), so one start runs it once; a marker `<data>/hook-seen-<session_id>` still keeps a
second run of the same start quiet. A resumed session keeps its id, so a marker older than
`WINDOW_S` is renewed and the reminder prints again. Markers older than a day are removed.

After a compaction (input `source` = `compact`) in the home of a roadmap at a status that
`/roadmap:run` drives (`RUN_STATUSES`), the reminder line gives way to the orchestrator's text: read
the run skill's core at its real path, then run `brief` with the real state command. Worded as a
condition, since every session in home sees it; never given when the input names an agent
(`agent_id`: a compacted subagent gets the hook too) or outside the home. That text has a gate of
its own (`hook-seen-compact-<session_id>`), so a compaction soon after a start still gets it;
everywhere else the output is the reminder as before. `roadmap-compact.py` (PreCompact) loads this
file for `RUN_STATUSES`, `read_input` and `orchestrator_marker`.

Stdlib only, starts fast, never blocks on stdin, always exits 0: a non-zero exit would run the
`python` fallback of the entry and print twice.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

MARKER_KEY = "roadmap.open"
TRUNK_KEY = "roadmap.trunk"
WINDOW_S = 10  # a second run of one start lands within this; a resume comes later
MARKER_PREFIX = "hook-seen-"
MARKER_MAX_AGE_S = 24 * 3600
STDIN_WAIT_S = 2.0  # Claude Code writes the hook input at once and closes stdin
GIT_TIMEOUT_S = 5
VALUE_MAX = 300  # the longest value printed from the marker or the registry

_PLANNED = {"setup", "planning", "manifest"}
# the statuses for which the state script's `next` names /roadmap:run (held to it by a test)
RUN_STATUSES = ("setup", "planning", "manifest", "running", "tuning")
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CORE = ("skills", "run", "SKILL.md")
# printed as a path, never imported: the hook starts without the state script and its siblings
STATE_SCRIPT = "scripts/roadmap_state.py"
PYTHON_LINE = "If `python3` is not found (usual on Windows), run the same command with `python`."


def status_words(status: str, tune_round: int, trunk: str = "") -> str:
    if status == "intake":
        return "being scoped"
    if status in _PLANNED:
        return "being planned"
    if status == "running":
        return "running"
    if status == "merged":
        return f"merged, waiting for your look at {trunk}" if trunk else "merged, waiting for your look"
    if status == "tuning":
        return f"in tune round {tune_round}"
    if status == "released":
        return "released but not closed; type /roadmap:done"
    return status


_GIT: List[Optional[str]] = []  # the git to run, found once per process


def git_command() -> Optional[str]:
    """The git to run: `git` off Windows. On Windows a bare `git` is looked up in the current
    folder before PATH, so a `git.exe` lying in a repository would run in every session opened
    there: use the first `git.exe` of an absolute PATH entry that is not the current folder;
    None when there is none."""
    if os.name != "nt":
        return "git"
    if not _GIT:
        found = None
        try:
            here = os.getcwd()
        except OSError:
            here = ""
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            if not folder or not os.path.isabs(folder):
                continue  # an empty or relative entry is read from the current folder
            candidate = os.path.join(folder, "git.exe")
            if os.path.isfile(candidate) and not (here and _same_path(folder, here)):
                found = candidate
                break
        _GIT.append(found)
    return _GIT[0]


def _git_config(key: str, cwd: Optional[str] = None) -> Optional[str]:
    """The value of `key` seen from `cwd` (default the process's); None outside git, when unset,
    or on any failure."""
    git = git_command()
    if git is None:
        return None
    try:
        proc = subprocess.run(
            [git, "config", "--get", key],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT_S, cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = proc.stdout.strip()
    return value if proc.returncode == 0 and value else None


def read_marker(cwd: Optional[str] = None) -> Optional[Dict[str, str]]:
    """`{slug, status, home}` from the marker seen from `cwd` (default the process's); None
    outside git or when unset."""
    value = _git_config(MARKER_KEY, cwd)
    parts = (value or "").split(" ", 2)
    if len(parts) != 3 or not all(parts):
        return None
    return {"slug": parts[0], "status": parts[1], "home": parts[2]}


def data_dir() -> Optional[Path]:
    value = os.environ.get("CLAUDE_PLUGIN_DATA")
    return Path(value) if value else None


def registry_path() -> Optional[Path]:
    override = os.environ.get("ROADMAP_REGISTRY")
    if override:
        return Path(override)
    data = data_dir()
    return data / "roadmaps.json" if data is not None else None


def read_registry() -> List[Dict[str, Any]]:
    """The entries on disk; a missing, unknown or corrupt file reads as none."""
    path = registry_path()
    if path is None:
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [entry for entry in data if isinstance(entry, dict)]


def _same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def _tune_round(entry: Dict[str, Any]) -> int:
    try:
        return int(entry.get("tune_round", 0))
    except (TypeError, ValueError):
        return 0


def printable(value: Any) -> str:
    """A value fit for the reminder: one line, no control or format character, at most
    VALUE_MAX characters. The marker and the registry copy a committed state file, which anyone
    who can push may write: its text is printed into every session's context."""
    text = "".join(ch for ch in str(value) if ch == " " or ch.isprintable())
    return text if len(text) <= VALUE_MAX else text[:VALUE_MAX - 3] + "..."


def is_folder(path: str) -> bool:
    """`path` is a folder on this machine, named whole: absolute and without `..` (on Windows a
    path whose `..` part follows any text still counts as a folder, so a folder test alone lets
    any text through)."""
    try:
        return os.path.isabs(path) and ".." not in Path(path).parts and Path(path).is_dir()
    except (OSError, ValueError):
        return False


def _home_exists(entry: Dict[str, Any]) -> bool:
    home = entry.get("home")
    return isinstance(home, str) and bool(home) and is_folder(home)


def build_lines(marker: Optional[Dict[str, str]], entries: List[Dict[str, Any]], trunk: str = "") -> List[str]:
    lines: List[str] = []
    if marker is not None:
        tune_round = 0
        for entry in entries:
            if entry.get("slug") == marker["slug"] and _same_path(str(entry.get("home", "")), marker["home"]):
                tune_round = _tune_round(entry)
                break
        words = status_words(marker["status"], tune_round, trunk)
        # a home that is no folder here is never printed: its text is not known to be a path
        home = (f"Home: {printable(marker['home'])}." if is_folder(marker["home"])
                else "Its home folder is not on this machine.")
        lines.append(f"Roadmap {printable(marker['slug'])} is {printable(words)}. {home} Type /roadmap:next.")
    line = elsewhere_line(marker, entries)
    if line is not None:
        lines.append(line)
    return lines


def elsewhere_line(marker: Optional[Dict[str, str]], entries: List[Dict[str, Any]]) -> Optional[str]:
    """The registry's roadmaps whose home exists and is not the marker's, in one line."""
    elsewhere = [
        entry
        for entry in entries
        if _home_exists(entry) and (marker is None or not _same_path(entry["home"], marker["home"]))
    ]
    if elsewhere:
        listed = ", ".join(
            f"{printable(entry.get('repo', '?'))}"
            f" ({printable(status_words(str(entry.get('status', '')), _tune_round(entry)))})"
            for entry in elsewhere
        )
        noun = "roadmap" if len(elsewhere) == 1 else "roadmaps"
        return f"{len(elsewhere)} {noun} open elsewhere: {listed}"
    return None


# ---------------------------------------------------------------- after a compaction

def session_folder(hook_input: Dict[str, Any]) -> str:
    """The session's folder: the input's `cwd` when it names one, else the process's."""
    cwd = hook_input.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else os.getcwd()


def orchestrator_marker(hook_input: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The marker, when this hook may speak to an orchestrator: the input is a JSON object that
    names no agent, the session's folder is the marker's home itself (a lead's worktree, a
    sub-folder or another repository is not), and the status is one `/roadmap:run` drives."""
    if not hook_input or hook_input.get("agent_id"):
        return None
    folder = session_folder(hook_input)
    marker = read_marker(folder)
    if marker is None or marker["status"] not in RUN_STATUSES:
        return None
    if not Path(marker["home"]).is_dir() or not _same_path(folder, marker["home"]):
        return None
    return marker


def state_command() -> Optional[str]:
    """The state script's `brief`, written out: the plugin's real path, and `--data` only when
    the plugin's data folder is known. None when the script is not there."""
    script = PLUGIN_ROOT / STATE_SCRIPT
    if not script.is_file():
        return None
    command = f'python3 "{script.as_posix()}"'
    data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    if data and "${" not in data:
        command += f' --data "{Path(data).as_posix()}"'
    return command + " brief"


def compact_text(marker: Dict[str, str]) -> Optional[str]:
    """The orchestrator's text after a compaction; None when the core or the script is missing,
    or when a plugin variable would be left in it."""
    core = PLUGIN_ROOT.joinpath(*CORE)
    command = state_command()
    if not core.is_file() or command is None:
        return None
    text = (
        f"Roadmap {printable(marker['slug'])} is open in this folder."
        " If this session is its orchestrator (it typed /roadmap:run here):"
        f" before anything else, Read {core.as_posix()} unless all of it is in view,"
        f" then run `{command}` and follow what it names. Start no lead and arm no watchdog before that."
        # a core opened with Read keeps its STATE line unfilled: this command is the definition
        " Wherever the run files write `STATE`, it stands for the command above without its last word `brief`."
        f" {PYTHON_LINE}"
    )
    return None if "${" in text else text


# ---------------------------------------------------------------- the hook input

def read_input(wait_s: float = STDIN_WAIT_S, strict: bool = False) -> Dict[str, Any]:
    """The hook's JSON input; anything unreadable is `{}` (see `parse_input`)."""
    return parse_input(read_stdin(wait_s), strict)


def parse_input(raw: bytes, strict: bool = False) -> Dict[str, Any]:
    """The JSON object in `raw`, else `{}`. Bytes that are not UTF-8 are replaced, or with
    `strict` make the whole input `{}`."""
    try:
        text = raw.decode("utf-8", errors="strict" if strict else "replace")
    except UnicodeDecodeError:
        return {}
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def read_stdin(wait_s: float = STDIN_WAIT_S) -> bytes:
    """Stdin's bytes, read on a side thread from the raw descriptor, so a stdin that stays open
    never blocks the hook."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return b""
        fd = sys.stdin.fileno()
    except (OSError, ValueError, AttributeError):
        return b""
    chunks: List[bytes] = []

    def reader() -> None:
        try:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    return
                chunks.append(chunk)
        except OSError:
            return

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    thread.join(wait_s)
    return b"".join(chunks)


# ---------------------------------------------------------------- once per session start

def _marker_name(session_id: str) -> str:
    return MARKER_PREFIX + re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:120]


def _create(marker: Path) -> bool:
    try:
        fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except OSError:
        return False
    os.close(fd)
    return True


def first_of_this_start(folder: Path, session_id: str, now: float) -> bool:
    """True for the one run of a session start that prints. A fresh marker: this run creates
    it. A marker younger than WINDOW_S: another run of this start won. An older one (a resumed
    session): the run that moves it aside wins, deletes it and makes a fresh one."""
    marker = folder / _marker_name(session_id)
    if _create(marker):
        return True
    try:
        if now - marker.stat().st_mtime < WINDOW_S:
            return False
    except OSError:
        return False  # gone between the two calls: another run is renewing it
    aside = marker.with_name(f"{marker.name}.{os.getpid()}")
    try:
        os.rename(str(marker), str(aside))
    except OSError:
        return False  # another run moved it first
    try:
        fresh = now - aside.stat().st_mtime < WINDOW_S
    except OSError:
        fresh = False
    if fresh:  # the winner's new marker, taken by a run that read the old one: put it back
        try:
            os.rename(str(aside), str(marker))
        except OSError:
            _unlink(aside)
        return False
    _unlink(aside)
    _create(marker)
    return True


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def sweep(folder: Path, now: float) -> None:
    """Remove markers (and set-aside copies) older than a day."""
    try:
        names = os.listdir(str(folder))
    except OSError:
        return
    for name in names:
        if not name.startswith(MARKER_PREFIX):
            continue
        path = folder / name
        try:
            if now - path.stat().st_mtime > MARKER_MAX_AGE_S:
                path.unlink()
        except OSError:
            pass


def run() -> None:
    raw = read_stdin()
    hook_input = parse_input(raw)
    now = time.time()
    folder = data_dir()
    if folder is not None:
        sweep(folder, now)
    lines: List[str] = []
    gate = ""  # the orchestrator's text has its own once-per-start marker
    strict = parse_input(raw, strict=True)
    if strict.get("source") == "compact":
        orchestrator = orchestrator_marker(strict)
        text = compact_text(orchestrator) if orchestrator is not None else None
        if text is not None:
            lines = [text]
            other = elsewhere_line(orchestrator, read_registry())
            if other is not None:
                lines.append(other)
            gate = "compact-"
    if not lines:
        marker = read_marker()
        trunk = (_git_config(TRUNK_KEY) or "") if marker is not None and marker["status"] == "merged" else ""
        lines = build_lines(marker, read_registry(), trunk)
    if not lines:
        return
    session_id = hook_input.get("session_id")
    if folder is not None and isinstance(session_id, str) and session_id:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if folder.is_dir() and not first_of_this_start(folder, gate + session_id, now):
            return
    said = "\n".join(lines)
    text = json.dumps({
        "systemMessage": said,
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": said},
    }, ensure_ascii=False) + "\n"
    try:  # UTF-8 whatever the console's code page: a home path may hold any character
        sys.stdout.buffer.write(text.encode("utf-8"))
    except AttributeError:
        sys.stdout.write(text)


def main() -> int:
    try:
        run()
    except BaseException:  # noqa: BLE001 - a reminder must never break session start
        pass
    try:
        sys.stdout.flush()
    except BaseException:  # noqa: BLE001
        pass
    # a stdin reader still waiting must not hold the exit
    os._exit(0)


if __name__ == "__main__":
    main()
