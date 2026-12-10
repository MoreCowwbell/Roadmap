"""PreCompact hook: tell the summary what an orchestrator needs kept.

Claude Code uses a PreCompact hook's plain stdout as instructions for the compaction summary. In
the home of a roadmap at a status that `/roadmap:run` drives, this prints one paragraph worded as a
condition (every session in home compacts with it): keep what the state file does not hold, drop
what `brief` gives back. Silent everywhere else: in a lead's worktree, another repository, at a
status the run does not drive, when the input names an agent (`agent_id`: a compacted subagent),
and when the input is not one JSON object in UTF-8.

The marker, the statuses and the reading of the input come from `roadmap-open.py` beside this
file, loaded by path (its name has a hyphen). Stdlib only, never blocks on stdin, writes nothing on
an error and always exits 0: a failing PreCompact hook can block the compaction.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, Dict

TEXT = (
    "If this session is the orchestrator of roadmap {slug} (it typed /roadmap:run in {home}): the state"
    " file holds the run's state, so keep in the summary only what it does not hold. Keep: the roadmap's"
    " name and home; anything the user said or answered that is not yet written to the state file; the"
    " step you are in the middle of and its next command; the ids of the background tasks that still run."
    " Drop: tool output, status payloads, kickoff and report text, and everything `brief` prints."
)


def load_open_hook() -> Any:
    path = Path(__file__).resolve().parent / "roadmap-open.py"
    spec = importlib.util.spec_from_file_location("roadmap_open_hook", str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compact_text(marker: Dict[str, str]) -> str:
    return TEXT.format(slug=marker["slug"], home=marker["home"])


def run() -> None:
    hook = load_open_hook()
    marker = hook.orchestrator_marker(hook.read_input(strict=True))
    if marker is None:
        return
    text = compact_text(marker)
    if "${" in text:
        return
    data = (text + "\n").encode("utf-8")  # UTF-8 whatever the console's code page
    try:
        sys.stdout.buffer.write(data)
    except AttributeError:
        sys.stdout.write(text + "\n")


def main() -> None:
    try:
        run()
    except BaseException:  # noqa: BLE001 - a failing PreCompact hook can block the compaction
        pass
    try:
        sys.stdout.flush()
    except BaseException:  # noqa: BLE001
        pass
    # a stdin reader still waiting must not hold the exit
    os._exit(0)


if __name__ == "__main__":
    main()
