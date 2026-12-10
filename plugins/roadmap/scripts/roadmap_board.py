#!/usr/bin/env python3
"""Read-only local browser board for running roadmaps.

Usage
-----
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/roadmap_board.py" --state <md> [--state <md> ...] [--port N] [--no-gh]

(``python`` where there is no ``python3``, as on most Windows machines.) The usual way is
``roadmap_state.py board start``, which records the board in the state file.

Each ``--state`` is a ``<repo>/docs/roadmap/<slug>.md`` file (resolved against the cwd); each
gets one tab. The board imports ``roadmap_state`` in-process and calls ``gather_status`` every
few seconds; it serves the page, ``/api/state`` and ``/api/events`` (server-sent events) on
127.0.0.1 only.

Read-only: the board never writes a state file, never fetches, and never runs a git command
that changes anything. ``gh`` is asked at most once a minute (never with ``--no-gh`` or
``ROADMAP_NO_GH=1``).

Startup prints exactly one JSON line on stdout and nothing else:
``{"url": "http://127.0.0.1:<port>/", "port": <int>, "pid": <int>, "roadmaps": [<slug>, ...]}``,
or ``{"error": "<text>"}`` with exit code 1.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent))

from plugin_paths import PluginMissing, RoadmapError  # noqa: E402

try:
    import roadmap_state as rs  # noqa: E402
except (PluginMissing, RoadmapError) as _exc:  # roadgit missing, or at another version: one plain line
    print(str(_exc), file=sys.stderr)
    sys.exit(1)

gs = rs.gs

# --------------------------------------------------------------------------
# slice cards
# --------------------------------------------------------------------------

COLUMNS: tuple[tuple[str, str], ...] = (
    ("planning", "Planning"), ("planned", "Planned"), ("building", "Building"),
    ("pr-open", "PR open"), ("merged", "Merged"),
)
_STATUS_COLUMN: dict[str, str | None] = {
    "triaged": "planning", "planned": "planned", "queued": "planned", "building": "building",
    "pr-open": "pr-open", "merged": "merged", "parked": None,
    # intake's pills: every card sits in Planning until setup plans it
    "discussing": "planning", "settled": "planning",
}


def column_of(item: dict[str, Any]) -> str | None:
    """The column a slice card sits in; None for a parked slice. A blocked or paused slice sits
    where its facts put it: an open PR, a lead in a worktree, a plan, or nothing yet."""
    status = item.get("status", "")
    if status not in ("blocked", "paused"):
        return _STATUS_COLUMN.get(status)
    if item.get("pr_number"):
        return "pr-open"
    if item.get("lead-id") and item.get("worktree"):
        return "building"
    if item.get("plan"):
        return "planned"
    return "planning"


def led_of(item: dict[str, Any]) -> str:
    """`on` live, `bad` needs attention, `ok` merged, `pr` PR open, `off` idle."""
    status = item.get("status", "")
    flags = item.get("flags") or []
    if status == "merged":
        return "ok"
    if status == "pr-open":
        return "pr"
    if status == "blocked":
        # a cut agent resolving a conflict is with the run, not a block
        cut = cut_state(item)
        return "off" if cut and cut.get("state") == "resolving" else "bad"
    if (status == "building" and ("stale" in flags or "gone" in flags)):
        return "bad"
    if status == "building":
        return "on"
    if status == "triaged" and item.get("lead-id"):
        return "on"
    return "off"


def read_checklist(worktree: str, slice_id: str) -> list[dict[str, Any]]:
    """The lead's checklist `<worktree>/tasks/roadmap/<id>.md` as `[{"text", "done"}]`;
    `[]` when the worktree or the file is missing."""
    if not worktree:
        return []
    path = Path(worktree) / "tasks" / "roadmap" / f"{slice_id}.md"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        match = rs.TODO_RE.match(line)
        if match:
            out.append({"text": match.group(2), "done": match.group(1) != " "})
    return out


def _int(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = str(value or "").strip()
    return int(text) if text.isdigit() else 0


def _pause_of_item(item: dict[str, Any]) -> dict[str, Any]:
    """A paused card's `{cause, retry_after, due?}`: the payload's `paused`, else the state script's own
    judge of the row's `blocked` text (a payload without the key)."""
    return item.get("paused") or rs.pause_of(item.get("blocked", "") or "") or {}


def pause_words(item: dict[str, Any]) -> str:
    """A paused card's line, from the payload's `paused` (or the state script's own judge of the
    row's `blocked` text, for a payload without it)."""
    pause = _pause_of_item(item)
    if pause.get("cause") == "limit":
        return f"Paused: usage limit; the run relaunches it after {pause.get('retry_after')}."
    return "Paused: waiting for a lead slot; the run relaunches it when one is free."


def waiting_kind(item: dict[str, Any], running: bool, by_id: dict[str, dict[str, Any]]) -> str:
    """What a planned or queued slice waits for while the run is on: `slot` (a planned slice waits for a
    free lead slot), `deps` (a queued slice with an unmerged dependency; the card's `why` names them),
    `wave` (a queued slice of a later wave); "" for any other slice, and for every slice outside a run."""
    status = item.get("status", "")
    if not running or status not in ("planned", "queued"):
        return ""
    if status == "planned":
        return "slot"
    unmerged = [
        dep for dep in rs.split_list(item.get("depends-on", "")) if by_id.get(dep, {}).get("status") != "merged"
    ]
    return "deps" if unmerged else "wave"


def wait_line(item: dict[str, Any], waiting: str, by_id: dict[str, dict[str, Any]]) -> str:
    """The one line a paused or waiting card says on the board: the cause and, for a usage limit, the
    retry time. It waits on the run, never on the owner, so the board draws it quiet. "" for any other card."""
    if item.get("status") == "paused":
        pause = _pause_of_item(item)
        if pause.get("cause") == "limit":
            retry = str(pause.get("retry_after") or "").replace("T", " ")
            return f"paused: usage limit; retry after {retry}" + (" (due now)" if pause.get("due") else "")
        return "paused: waiting for a lead slot"
    if waiting == "slot":
        return "waiting for a lead slot"
    if waiting == "deps":
        names = [
            dep for dep in rs.split_list(item.get("depends-on", "")) if by_id.get(dep, {}).get("status") != "merged"
        ]
        return "waiting for " + ", ".join(names) if names else "waiting for a later wave"
    if waiting == "wave":
        return "waiting for a later wave"
    return ""


def _helpers(value: Any) -> list[dict[str, str]]:
    """A lead's open helpers (`[{name, since}]`) as the payload carries them; [] for a payload without them."""
    if not isinstance(value, list):
        return []
    return [
        {"name": str(h.get("name", "")), "since": str(h.get("since") or "")}
        for h in value if isinstance(h, dict) and h.get("name")
    ]


def cut_state(item: dict[str, Any]) -> dict[str, str] | None:
    """A blocked slice's cut text as `{"state", "branch", "question", "recommended"}`, from the
    payload's `cut` (or the state script's own judge of the row's `blocked` text, for a payload
    without the key); None for any other block."""
    if item.get("status") != "blocked":
        return None
    if "cut" in item:
        return item["cut"] if isinstance(item["cut"], dict) else None
    return rs.cut_of(item.get("blocked", "") or "")


def cut_reply_lines(slice_id: str) -> str:
    """The reply lines of the run skill's §6.1, one per line."""
    return "\n".join((
        f"Reply `cut {slice_id} yes` to do what is recommended,",
        f"`cut {slice_id} <what to do instead>` for another way,",
        f"or resolve it yourself in the worktree and reply `cut {slice_id} done`.",
    ))


def _action(item: dict[str, Any], slice_id: str) -> str:
    if item.get("status") != "blocked":
        return ""
    cut = cut_state(item)
    if cut is None:
        return item.get("blocked", "")
    return cut_reply_lines(slice_id) if cut.get("state") == "question" else ""


def _why(item: dict[str, Any], by_id: dict[str, dict[str, Any]], stale_after: int, waiting: str = "") -> str:
    status = item.get("status", "")
    flags = item.get("flags") or []
    lead = item.get("lead-id", "")
    age = item.get("age_min")
    if status == "discussing":
        return "Open questions wait on you in intake."
    if status == "settled":
        return "Settled; setup plans it."
    if status == "triaged":
        return f"Planner {lead} writing the spec and plan." if lead else "Not planned yet."
    if status == "planned":
        if waiting == "slot":
            return "Waiting for a lead slot; the run dispatches it when one is free."
        return "Planned; dispatches when a lead slot is free."
    if status == "queued":
        waiting = [
            dep for dep in rs.split_list(item.get("depends-on", ""))
            if by_id.get(dep, {}).get("status") != "merged"
        ]
        return f"Waits on {', '.join(waiting)}." if waiting else "Waits for a later wave."
    if status == "building":
        if "gone" in flags:
            return f"Worktree {item.get('worktree', '')} is gone."
        if "stale" in flags:
            return f"No commit or checklist change for {age}m (stale after {stale_after}m)."
        if age is None:
            return f"Lead {lead} building; no beat yet."
        return f"Lead {lead} building; last beat {age}m ago."
    if status == "pr-open":
        number = item.get("pr_number")
        pr = f"PR #{number}" if number else "PR"
        return f"{pr} open; waiting on checks or the integration branch."
    if status == "merged":
        return "Merged into the trunk."
    if status == "blocked":
        cut = cut_state(item)
        if cut and cut.get("state") == "resolving":
            return "A merge conflict at the cut is with an agent; the run handles it."
        if cut and cut.get("state") == "question":
            return f"Needs your answer: {cut.get('question')} Recommended: {cut.get('recommended')}"
        return f"Blocked: {item.get('blocked', '')}"
    if status == "paused":
        return pause_words(item)
    if status == "parked":
        return "Parked: not part of this roadmap's run."
    return ""


def slice_card(
    item: dict[str, Any], by_id: dict[str, dict[str, Any]], log_tail: list[str], stale_after: int,
    running: bool = False,
) -> dict[str, Any]:
    """One status item as the card board.js renders. `heartbeat` and `tasks` pass through
    from the status payload; without them the sparkline is empty and the counts come from the
    lead's checklist. `running`: the roadmap's run is on, so a planned or queued slice is waiting."""
    slice_id = item.get("id", "")
    waiting = waiting_kind(item, running, by_id)
    checklist = read_checklist(item.get("worktree", ""), slice_id)
    tasks = item.get("tasks")
    if not isinstance(tasks, dict):
        tasks = {"done": sum(1 for c in checklist if c["done"]), "total": len(checklist)}
    heartbeat = item.get("heartbeat")
    token = re.compile(rf"(?<![\w-]){re.escape(slice_id)}(?![\w-])")
    deps_up = [
        {"id": dep, "status": by_id.get(dep, {}).get("status", "unknown")}
        for dep in rs.split_list(item.get("depends-on", ""))
    ]
    deps_down = [
        {"id": other.get("id", ""), "status": other.get("status", "unknown")}
        for other in by_id.values()
        if slice_id in rs.split_list(other.get("depends-on", ""))
    ]
    return {
        "kind": "slice", "id": slice_id, "title": item.get("title", ""), "size": item.get("size", ""),
        "wave": item.get("wave", ""),
        "description": item.get("description", "") or "", "model": item.get("model", "") or "",
        "tunes": item.get("tunes", "") or "", "codex_result": item.get("codex_result", "") or "",
        # the other repository an `other:<name>` slice is built in; "" for this repository's slices
        "repo": item.get("repo") or rs.slice_repo({"lane": item.get("lane") or "repo"}),
        "status": item.get("status", ""), "column": column_of(item), "flags": list(item.get("flags") or []),
        "led": led_of(item), "lead_id": item.get("lead-id", ""), "contract": item.get("contract") == "yes",
        "relaunches": _int(item.get("relaunches")), "age_min": item.get("age_min"),
        "heartbeat": [int(n) for n in heartbeat] if isinstance(heartbeat, list) else [],
        "tasks": {"done": _int(tasks.get("done")), "total": _int(tasks.get("total"))},
        "checklist": checklist,
        "port": item.get("port", ""), "worktree": item.get("worktree", ""), "branch": item.get("branch", ""),
        "pr_number": item.get("pr_number"), "pr_url": item.get("pr_url"),
        "wiki_notes": _int(item.get("wiki_notes")),
        "deps_up": deps_up, "deps_down": deps_down,
        "why": _why(item, by_id, stale_after, waiting),
        # what a paused or waiting card waits for, in words, and the kind of wait; both wait on the run
        "waiting": waiting, "wait_line": wait_line(item, waiting, by_id),
        "helpers": _helpers(item.get("helpers")),
        # a paused slice or a resolving cut waits on the run, never on the user: no action line
        "action": _action(item, slice_id),
        "cut": dict(cut) if (cut := cut_state(item)) else None,
        "paused": dict(item["paused"]) if isinstance(item.get("paused"), dict) else None,
        "log": [line for line in log_tail if token.search(line)],
    }


# --------------------------------------------------------------------------
# roadmap view and payload
# --------------------------------------------------------------------------

_COLUMN_IDS = [cid for cid, _ in COLUMNS]
LOG_TAIL_LINES = 20


def state_repo(state: rs.State, root: Path) -> Path:
    """The repo holding the state file's `docs/roadmap/` folder; `root` for a state with no path."""
    if state.path is None:
        return root
    path = Path(state.path).resolve()
    if path.parent.name != "roadmap" or path.parent.parent.name != "docs" or path.stem != state.slug:
        raise rs.RoadmapError(f"{path} is not at <repo>/{rs.STATE_DIR}/{state.slug}.md")
    return path.parents[2]


def _gate_open(gate: dict[str, Any]) -> bool:
    return gate.get("ticked") != "yes" and gate.get("open", True) is not False


GATE_STATE_COLUMN: dict[str, str] = {"waiting": "planning", "ready": "building", "done": "merged"}


def gate_card(
    gate: dict[str, Any], by_id: dict[str, dict[str, Any]], preview_url: str, you_path: str = "",
) -> dict[str, Any] | None:
    """A dashed gate card. With the derived `state` it follows the gate: waiting in planning,
    ready in building, done (ticked) in merged. A gate without `state` (an older payload) keeps
    the old rule: None once ticked, else the leftmost column of the unmerged, unparked slices it
    blocks, or merged when it blocks none of them."""
    state = gate.get("state", "")
    if state not in GATE_STATE_COLUMN:
        state = ""
    if not state and not _gate_open(gate):
        return None
    blocks = list(dict.fromkeys(rs.split_list(gate.get("blocks", "")) + rs.split_list(gate.get("handoff-blocks", ""))))
    if state:
        column = GATE_STATE_COLUMN[state]
    else:
        columns = [
            column_of(by_id[sid]) for sid in blocks
            if sid in by_id and by_id[sid].get("status") not in ("merged", "parked")
        ]
        indexes = [_COLUMN_IDS.index(c) for c in columns if c in _COLUMN_IDS]
        column = _COLUMN_IDS[min(indexes)] if indexes else "merged"
    return {
        "kind": "gate", "id": gate.get("id", ""), "title": gate.get("title", ""), "column": column,
        # "" for an older payload; board.js then shows no state line
        "state": state, "waits_for": (gate.get("waits_for") or "") if state == "waiting" else "",
        "ready_when": gate.get("ready-when", "") or "",
        "owner": gate.get("owner", ""), "gate_kind": gate.get("kind") or "advisory", "blocks": blocks,
        "done_when": gate.get("done-when", ""), "preview_url": preview_url, "kickoff": gate.get("kickoff", ""),
        "line": f"/roadmap:status tick {gate.get('id', '')}",
        "you_path": you_path,
        # what the owner opens: a URL (a link), an absolute path (a copy button) or a sentence; "" for an older payload
        "look_at": str(gate.get("look_at") or ""),
    }


CLOSE_STATES: tuple[str, ...] = ("merged", "tuning", "released")
# exactly the line `set header - status=released` writes (`/roadmap:done`), nothing that merely holds the words
_RELEASED_LOG_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) \d{2}:\d{2} set header - status=released$")


def close_card(facts: dict[str, Any]) -> dict[str, Any] | None:
    """The user's Close card, last in Merged, from `merged` on; None before. `facts`: status,
    tune_round, preview_url, home, trunk, main (the detected main branch, default `main`),
    home_created and main_checkout (done is typed from the main checkout when intake made home,
    since the close removes it), you_path, released_on. `lines` are the three Close lines: done, tune, then where to look
    and the one folder both are typed in."""
    state = facts.get("status", "")
    if state not in CLOSE_STATES:
        return None
    home = facts.get("home") or "home"
    trunk = facts.get("trunk") or "the trunk"
    main = facts.get("main") or "main"
    preview = facts.get("preview_url") or ""
    tune_round = _int(facts.get("tune_round"))
    # the state tool's wording for the release `/roadmap:done` makes (`you render`)
    release = (
        f"asks once before releasing {trunk} → {main}, then closes" if trunk != main
        else f"closes; {main} already holds the work"
    )
    if state == "tuning":
        text = f"Tune round {tune_round} in progress"
    elif state == "released":
        text = f"Closed {facts['released_on']}" if facts.get("released_on") else "Closed"
    else:
        text = "Waiting on you"
    return {
        "kind": "close", "id": "close", "title": "Close", "column": "merged", "owner": "you",
        "state": state, "tune_round": tune_round, "preview_url": preview, "text": text,
        "lines": [
            f"Satisfied: /roadmap:done ({release})",
            "Not satisfied: /roadmap:tune",
            (f"Look at {trunk} first ({preview})." if preview else f"Look at {trunk} first.")
            + (
                f" Type /roadmap:done from the main checkout, {facts['main_checkout']}; /roadmap:tune from home ({home})."
                if facts.get("home_created") and facts.get("main_checkout") else f" Type both from {home}."
            ),
        ],
        "you_path": facts.get("you_path") or "",
    }


def strip_status(status: str, tune_round: int) -> str:
    """The strip's status words: the raw status, except from `merged` on."""
    if status == "merged":
        return "merged · waiting on you"
    if status == "tuning":
        return f"tune round {tune_round}"
    return status


def attention_of(status: dict[str, Any]) -> dict[str, int]:
    """The status's own `attention`, else today's semantics: stale slices, blocked slices, and
    open gates of kind slice or release (or, with no kind column, any gate that blocks a slice)."""
    given = status.get("attention")
    if isinstance(given, dict):
        return {key: _int(given.get(key)) for key in ("stale", "blocked", "gates")}
    slices = status.get("slices", [])
    gates = 0
    for gate in status.get("gates", []):
        if not _gate_open(gate):
            continue
        if "kind" in gate:
            gates += gate["kind"] in ("slice", "release")
        else:
            gates += bool(rs.split_list(gate.get("blocks", "")) + rs.split_list(gate.get("handoff-blocks", "")))
    return {
        "stale": sum(1 for s in slices if "stale" in (s.get("flags") or [])),
        "blocked": sum(
            1 for s in slices
            if s.get("status") == "blocked" and (cut_state(s) or {}).get("state") != "resolving"
        ),
        "gates": gates,
    }


def _log_tail(state: rs.State, status: dict[str, Any]) -> list[str]:
    given = status.get("log_tail")
    if isinstance(given, list) and given:
        return [str(line) for line in given]
    lines = [line for line in state.sections.get("Log", "").splitlines() if line.strip()]
    return lines[-LOG_TAIL_LINES:]


def _all_log(state: rs.State) -> list[str]:
    return [line for line in state.sections.get("Log", "").splitlines() if line.strip()]


def _lead_cap(state: rs.State, status: dict[str, Any]) -> int:
    given = status.get("concurrency")
    if isinstance(given, int) and not isinstance(given, bool):
        return given
    value = state.header.get("concurrency", "")
    return int(value) if value.isdigit() else rs.effective_concurrency(state)


def _banner(state: rs.State, status: dict[str, Any]) -> str:
    """The all-merged line: only once every work slice, in this repository or another, is in."""
    work = [s for s in status.get("slices", []) if rs.is_work({"lane": s.get("lane") or "repo"})]
    if not work or any(s.get("status") not in ("merged", "parked") for s in work):
        return ""
    merged = sum(1 for s in work if s.get("status") == "merged")
    parts = [f"Roadmap {state.slug} is on {status.get('trunk') or 'the trunk'}: {merged} slices merged."]
    for gate in status.get("gates", []):
        if _gate_open(gate) and gate.get("kind") == "release":
            parts.append(f"Release gate: {gate.get('id', '')} — {gate.get('done-when', '')}.")
    # one command closes a roadmap, whether or not the trunk is main
    parts.append("Next: /roadmap:done")
    return " ".join(parts)


def _repo_label(home: str) -> str:
    """The repository's name: the main checkout's folder, not home's (a home under
    `<worktree_root>/<repo>/<trunk>` is named after its trunk). A home that is gone or unreadable
    falls back to its own folder name."""
    if not home:
        return ""
    path = Path(home)
    if path.is_dir():
        try:
            return rs._main_repo_name(path)
        except (OSError, gs.GitStateError):
            pass
    return path.name


def _age(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def agent_rows(status: dict[str, Any], stale_after: int) -> list[dict[str, Any]]:
    """The "Running now" list from the payload's `agents`: `{name, role, subject, attempt, since, age,
    mark, restarts, helpers}`. `mark` is `limit` for an agent that waits out a usage limit (its `wait_until`),
    else `lost` (no live watcher owns the session), else the agent's
    `stage` (`dead`, `stale`), else the stage its age gives by the watcher's own rule; "" when it is fine.
    [] for a payload without `agents`. A lead whose slice is not `building` in the status the board shows
    (after `overlay_pr`: a git-only tick derives `building` for a slice whose PR is open) is left out."""
    rows: list[dict[str, Any]] = []
    final = {s.get("id"): s.get("status") for s in status.get("slices") or []}
    for entry in status.get("agents") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        if entry.get("role") == "lead" and entry.get("subject") in final and final[entry["subject"]] != "building":
            continue
        age = _age(entry.get("age"))
        stage = entry.get("stage") if entry.get("stage") in ("stale", "dead") else rs.watch_stage(age, stale_after)
        rows.append({
            "name": str(entry["name"]), "role": str(entry.get("role") or ""), "subject": str(entry.get("subject") or ""),
            "attempt": _int(entry.get("attempt")), "since": entry.get("since") or "", "age": age,
            # an agent waiting out a usage limit (`wait_until`) runs nowhere: no stage, the plain word `limit`
            "mark": "limit" if "wait_until" in entry else "lost" if entry.get("lost") is True else stage,
            "restarts": _int(entry.get("restarts")),
            "helpers": _helpers(entry.get("helpers")),
        })
    return rows


def integration_view(status: dict[str, Any]) -> dict[str, Any] | None:
    """The wave's integration as steps: `{wave, steps[{kind, id, via, pr, stamp}], current, needs_checks,
    started, landed, blocked}`; None when the payload has none (no integration ran this round, or an older script)."""
    data = status.get("integration")
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        return None
    steps = [
        {"kind": str(step.get("kind") or ""), "id": step.get("id"), "via": step.get("via"), "pr": step.get("pr"),
         "stamp": step.get("stamp") or ""}
        for step in data["steps"] if isinstance(step, dict)
    ]
    return {
        "wave": _int(data.get("wave")), "steps": steps, "current": steps[-1] if steps else None,
        "needs_checks": [str(i) for i in data.get("needs_checks") or []],
        "started": data.get("started") is True, "landed": data.get("landed"), "blocked": data.get("blocked") is True,
    }


def go_view(status: dict[str, Any]) -> dict[str, Any] | None:
    """The go switch `{on, section, since}` the board shows (never switches); None for an older payload."""
    data = status.get("standing_go")
    if not isinstance(data, dict):
        return None
    return {"on": data.get("on") is True, "section": data.get("section"), "since": data.get("since")}


def models_view(status: dict[str, Any]) -> dict[str, Any] | None:
    """The roadmap's tiers `{top, builder, source}` (tier names; `source` is `roadmap` or `machine`);
    None for an older payload."""
    data = status.get("models")
    if not isinstance(data, dict):
        return None
    return {"top": data.get("top"), "builder": data.get("builder"),
            "source": "roadmap" if data.get("source") == "roadmap" else "machine"}


def roadmap_view(state: rs.State, status: dict[str, Any]) -> dict[str, Any]:
    """One tab: the strip facts, five columns of slice cards then gate cards, the parked ids."""
    header = state.header
    slices = status.get("slices", [])
    by_id = {s.get("id", ""): s for s in slices}
    log_tail = _log_tail(state, status)
    stale_after = status.get("stale_after")
    if not isinstance(stale_after, int):
        stale_after = rs.parse_duration(header.get("stale-after", "45m"))
    preview_url = status.get("preview_url") or header.get("preview-url", "") or ""
    # only an address that counts (rs.board_header): the header sits in a committed file a pull request or an
    # agent can change, and the page must never show it as the board's address
    board_url = status.get("board_url") or rs.board_header(state)[0]
    if board_url and not rs.board_url_ok(board_url):
        board_url = ""
    columns: dict[str, list[dict[str, Any]]] = {cid: [] for cid in _COLUMN_IDS}
    parked: list[str] = []
    running = (status.get("status") or header.get("status", "")) in ("running", "tuning")
    counts = {"paused": 0, "waiting": 0}
    for entry in slices:
        card = slice_card(entry, by_id, log_tail, stale_after, running)
        counts["paused"] += card["status"] == "paused"
        counts["waiting"] += bool(card["waiting"])
        if card["column"] in columns:
            columns[card["column"]].append(card)
        else:
            parked.append(card["id"])
    you_path = status.get("you_path") or ""
    for gate in status.get("gates", []):
        card = gate_card(gate, by_id, preview_url, you_path)
        if card is not None:
            columns[card["column"]].append(card)
    raw_status = status.get("status") or header.get("status", "")
    given_round = status.get("tune_round")
    tune_round = given_round if isinstance(given_round, int) and not isinstance(given_round, bool) else _int(
        header.get("tune-round", "0")
    )
    released_on = next(
        (m.group(1) for m in (_RELEASED_LOG_RE.match(line) for line in reversed(_all_log(state))) if m), ""
    )
    close = close_card({
        "status": raw_status, "tune_round": tune_round, "preview_url": preview_url,
        "home": status.get("home") or header.get("home", ""), "trunk": status.get("trunk") or "",
        "main": status.get("main_branch") or "", "you_path": you_path, "released_on": released_on,
        "home_created": status.get("home_created") is True, "main_checkout": status.get("main_checkout") or "",
    })
    if close is not None:
        columns["merged"].append(close)
    repo = _repo_label(header.get("home", ""))
    wave = status.get("wave")
    return {
        "key": f"{repo}/{state.slug}", "slug": state.slug, "repo": repo, "trunk": status.get("trunk") or "",
        "status": strip_status(raw_status, tune_round), "tune_round": tune_round,
        "wave": wave if isinstance(wave, int) else _int(header.get("wave", "1")),
        "policy": status.get("merge_policy") or header.get("merge-policy", ""),
        "leads": {"live": sum(1 for s in slices if s.get("status") == "building"), "cap": _lead_cap(state, status)},
        "attention": attention_of(status),
        # slices that wait on the run, counted apart from the blocked ones: they are never the owner's
        "counts": counts,
        "agents": agent_rows(status, stale_after), "integration": integration_view(status),
        "go": go_view(status), "models": models_view(status),
        # the user's gates that are ready now; the strip reads `<n> yours now`
        "gates_ready": [str(gid) for gid in status.get("gates_ready") or []],
        "last_event": log_tail[-1] if log_tail else "",
        "preview_url": preview_url, "board_url": board_url,
        "next_command": status.get("next_command", ""),
        "banner": _banner(state, status), "error": "", "parked": parked, "log_tail": log_tail,
        "repos": [
            {"name": r.get("name", ""), "trunk": r.get("trunk", ""), "home": r.get("home", "")}
            for r in status.get("repos") or []
        ],
        "columns": [{"id": cid, "title": title, "cards": columns[cid]} for cid, title in COLUMNS],
    }


def board_payload(
    states: list[rs.State], root: Path, *, statuses: list[dict[str, Any]] | None = None, now: float | None = None,
) -> dict[str, Any]:
    """The board JSON: one view per state. `statuses[i]` belongs to `states[i]`; without them
    each status is collected git-only."""
    if statuses is None:
        statuses = [collect_status(state, state_repo(state, root), use_gh=False) for state in states]
    stamp = time.time() if now is None else now
    return {
        "generated_at": datetime.fromtimestamp(stamp).isoformat(timespec="seconds"),
        "roadmaps": [roadmap_view(state, status) for state, status in zip(states, statuses)],
    }


# --------------------------------------------------------------------------
# poller
# --------------------------------------------------------------------------

REFRESH_SECONDS = 5
GH_EVERY_SECONDS = 60
_LOG = logging.getLogger("roadmap_board")


def load_state_file(path: Path) -> rs.State:
    """Parse one state file (a BOM is tolerated) and remember where it came from."""
    path = Path(path)
    state = rs.parse_state(path.read_text(encoding="utf-8-sig"), str(path))
    state.path = path
    return state


def collect_status(state: rs.State, repo: Path, use_gh: bool) -> dict[str, Any]:
    """`gather_status` in-process with no live lead ids (the board never shows `orphaned`) and the watcher's lease facts (`watcher`). A
    `gh` failure retries once git-only, as `watch_once` does. No `launcher` (`launchers=False`): the
    board is a detached process, not the session's, and it polls often."""
    try:
        return rs.gather_status(repo, state.slug, None, use_gh, with_lease=True, launchers=False)
    except gs.GitStateError:
        if not use_gh:
            raise
        return rs.gather_status(repo, state.slug, None, False, with_lease=True, launchers=False)


def overlay_pr(fresh: dict[str, Any], cached: dict[str, Any] | None) -> dict[str, Any]:
    """Carry the last `gh`-backed PR facts into a git-only status: a slice whose `pr` is
    `"unknown"` takes the cached `pr`, `pr_number` and `pr_url`, and a cached `pr-open` beats a
    fresh building, queued or planned. Merged, blocked and parked keep the fresh value."""
    if not cached:
        return fresh
    old = {s.get("id"): s for s in cached.get("slices", [])}
    slices: list[dict[str, Any]] = []
    for entry in fresh.get("slices", []):
        prev = old.get(entry.get("id"))
        if entry.get("pr") == "unknown" and prev is not None:
            entry = {**entry, "pr": prev.get("pr"), "pr_number": prev.get("pr_number"), "pr_url": prev.get("pr_url")}
            if prev.get("status") == "pr-open" and entry.get("status") in ("building", "queued", "planned"):
                entry["status"] = "pr-open"
                entry["flags"] = []
        slices.append(entry)
    return {**fresh, "slices": slices}


class Poller:
    """Loads every state file and rebuilds the payload each tick; `gh` at most every
    GH_EVERY_SECONDS. A path that fails keeps its last good view with an `error` note."""

    def __init__(
        self, paths: list[Path], root: Path, use_gh: bool = True,
        collect: Callable[[rs.State, Path, bool], dict[str, Any]] = collect_status,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.paths: list[Path] = []
        for path in paths:
            resolved = Path(path).resolve()
            if resolved not in self.paths:
                self.paths.append(resolved)
        self.root = root
        self.use_gh = use_gh
        self.collect = collect
        self.clock = clock
        self.payload: dict[str, Any] = {"generated_at": "", "roadmaps": []}
        self.version = 0
        # every tick, changed or not: the `tick` event's facts, kept out of the comparison that makes `version`
        self.ticks = 0
        self.checked = ""   # when the board last read the state files (ISO, to the second)
        self.changed_at = ""  # when the views last changed (the first read counts)
        self._checked_at: float | None = None  # `checked` on the clock, to say how long ago a slow poll last finished
        self._last_gh = float("-inf")
        self._gh_status: dict[Path, dict[str, Any]] = {}
        self._good: dict[Path, tuple[dict[str, Any], str]] = {}
        self._cond = threading.Condition()
        self._tick_lock = threading.Lock()

    def tick(self) -> dict[str, Any]:
        with self._tick_lock:
            now = self.clock()
            ask_gh = self.use_gh and now - self._last_gh >= GH_EVERY_SECONDS
            views: list[dict[str, Any]] = []
            for path in self.paths:
                try:
                    state = load_state_file(path)
                    status = overlay_pr(self.collect(state, state_repo(state, self.root), ask_gh),
                                        self._gh_status.get(path))
                    if ask_gh:
                        self._gh_status[path] = status
                    view = roadmap_view(state, status)
                    self._good[path] = (view, datetime.fromtimestamp(now).strftime("%H:%M:%S"))
                except (rs.RoadmapError, gs.GitStateError, OSError, ValueError) as exc:
                    if path not in self._good:
                        raise
                    last, when = self._good[path]
                    view = {**last, "error": f"{exc} (showing data from {when})"}
                views.append(view)
            if ask_gh:
                self._last_gh = now
            payload = {"generated_at": datetime.fromtimestamp(now).isoformat(timespec="seconds"), "roadmaps": views}
            with self._cond:
                changed = views != self.payload["roadmaps"]
                self.payload = payload
                self.ticks += 1
                self.checked = payload["generated_at"]
                self._checked_at = now
                if changed:
                    self.version += 1
                    self.changed_at = payload["generated_at"]
                self._cond.notify_all()  # the tick event wakes on every tick, the state event on a new version
            return payload

    def wait_for_change(self, seen: int, timeout: float) -> int:
        """Block until `version > seen` or `timeout` seconds pass; the current version."""
        with self._cond:
            self._cond.wait_for(lambda: self.version > seen, timeout)
            return self.version

    def wait_for_tick(self, seen: int, timeout: float) -> int:
        """Block until `ticks > seen` or `timeout` seconds pass; the current tick count."""
        with self._cond:
            self._cond.wait_for(lambda: self.ticks > seen, timeout)
            return self.ticks

    def tick_facts(self) -> dict[str, Any]:
        """The `tick` event's data: when the state was last read (`checked`), when it last changed, its version,
        and `lag`, the whole seconds since the last read finished (0 before the first). A slow poll makes `lag`
        grow while the ticks keep coming."""
        with self._cond:
            lag = 0 if self._checked_at is None else max(0, int(self.clock() - self._checked_at))
            return {"checked": self.checked, "changed": self.changed_at, "version": self.version, "lag": lag}

    def run(self, stop: threading.Event) -> None:
        """Tick every REFRESH_SECONDS until `stop` is set. After the first tick every path has
        a good view, so a failing path only notes its error; anything unexpected is logged to
        stderr and the next tick tries again."""
        while not stop.wait(REFRESH_SECONDS):
            try:
                self.tick()
            except Exception:  # keep the board alive; stdout stays the startup line only
                _LOG.exception("board tick failed")


# --------------------------------------------------------------------------
# HTTP server and CLI
# --------------------------------------------------------------------------

PORT_RANGE = range(5301, 5401)
TICK_SECONDS = 5  # the `tick` event goes out this often, whether or not a poll has finished: the server is alive
# a startup still busy this long writes the main thread's stack to stderr, once: the caller's
# error then says where it stalled (board_start gives up at roadmap_state.BOARD_START_TIMEOUT)
STARTUP_STACK_SECONDS = 10.0
BOARD_DIR = Path(__file__).resolve().parent / "board"
# the build `/api/state` names: a hash of this script and the files it serves, so `board start` can tell an
# old board process from one of the installed version
BUILD = rs.board_build()
# a fixed whitelist: the request path is never joined onto a folder
STATIC: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/board.css": ("board.css", "text/css; charset=utf-8"),
    "/board.js": ("board.js", "text/javascript; charset=utf-8"),
}
_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class BoardServer(ThreadingHTTPServer):
    # on Windows SO_REUSEADDR lets two servers bind one port
    allow_reuse_address = (sys.platform != "win32")
    daemon_threads = True

    def __init__(self, address: tuple[str, int], poller: Poller) -> None:
        self.poller = poller
        super().__init__(address, BoardHandler)

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            # nobody else may share the port, not even a wildcard bind
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # TCPServer's bind, not HTTPServer's: that one names the server by socket.getfqdn(), a
        # reverse DNS lookup that stalls past the startup deadline on macOS runners
        super(HTTPServer, self).server_bind()
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], _CLIENT_GONE):
            return
        super().handle_error(request, client_address)


class BoardHandler(BaseHTTPRequestHandler):
    """GET only: the three static files, `/api/state`, and the `/api/events` stream."""

    server: BoardServer

    def log_message(self, *args: Any):
        pass

    def _send(self, code: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _host_ok(self) -> bool:
        """Only a loopback Host with our own port: a DNS-rebinding page arrives under its own
        host name, so it is refused before it can read `/api/state`."""
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").strip().lower()
        return host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            if not self._host_ok():
                self._send(403, b"forbidden host\n", "text/plain; charset=utf-8")
            elif path in STATIC:
                name, content_type = STATIC[path]
                self._send(200, (BOARD_DIR / name).read_bytes(), content_type)
            elif path == "/api/state":
                # `pid` is the serving interpreter's own, the one `board stop` must signal
                # `build`, `checked` and `changed` are the board's own, outside the views the dedupe compares
                poller = self.server.poller
                facts = poller.tick_facts()
                body = {**poller.payload, "pid": os.getpid(), "build": BUILD,
                        "checked": facts["checked"], "changed": facts["changed"], "lag": facts["lag"]}
                self._send(200, json.dumps(body).encode("utf-8"), "application/json")
            elif path == "/api/events":
                self._events()
            else:
                self._send(404, b"not found\n", "text/plain; charset=utf-8")
        except _CLIENT_GONE:
            self.close_connection = True

    def _not_allowed(self) -> None:
        try:
            if not self._host_ok():
                self._send(403, b"forbidden host\n", "text/plain; charset=utf-8")
                return
            self._send(405, b"method not allowed\n", "text/plain; charset=utf-8", {"Allow": "GET"})
        except _CLIENT_GONE:
            self.close_connection = True

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _not_allowed  # noqa: N815

    def _push(self, payload: dict[str, Any]) -> None:
        self.wfile.write(b"event: state\ndata: " + json.dumps(payload).encode("utf-8") + b"\n\n")
        self.wfile.flush()

    def _push_tick(self) -> None:
        facts = json.dumps(self.server.poller.tick_facts())
        self.wfile.write(b"event: tick\ndata: " + facts.encode("utf-8") + b"\n\n")
        self.wfile.flush()

    def _events(self) -> None:
        """`event: state` now and on every version change; `event: tick` now and every TICK_SECONDS after
        (a slow poll does not hold it back: it carries the last `checked`, and `lag` says how old that is).
        A closed tab surfaces as a write error, which ends this request quietly."""
        poller = self.server.poller
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.close_connection = True
        seen = poller.version
        self._push(poller.payload)
        self._push_tick()
        while True:
            deadline = time.monotonic() + TICK_SECONDS
            while seen == poller.version and time.monotonic() < deadline:
                poller.wait_for_change(seen, max(0.0, deadline - time.monotonic()))
            if poller.version > seen:
                seen = poller.version
                self._push(poller.payload)
            self._push_tick()


def make_server(poller: Poller, port: int | None) -> ThreadingHTTPServer:
    """Bind 127.0.0.1: exactly `port`, or the first free port of PORT_RANGE."""
    if port is not None:
        try:
            return BoardServer(("127.0.0.1", port), poller)
        except OSError as exc:
            raise OSError(f"port {port} is not free on 127.0.0.1: {exc}") from exc
    for candidate in PORT_RANGE:
        try:
            return BoardServer(("127.0.0.1", candidate), poller)
        except OSError:
            continue
    raise OSError(f"no free port in {PORT_RANGE.start}..{PORT_RANGE.stop - 1} on 127.0.0.1")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise rs.RoadmapError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="roadmap_board.py", description="Read-only local board for running roadmaps.")
    parser.add_argument("--state", action="append", required=True, metavar="MD",
                        help="a <repo>/docs/roadmap/<slug>.md file; repeat for one tab per roadmap")
    parser.add_argument("--port", type=int, default=None, help=f"bind exactly this port (default: first free "
                        f"in {PORT_RANGE.start}..{PORT_RANGE.stop - 1})")
    parser.add_argument("--no-gh", action="store_true", help="never ask gh (ROADMAP_NO_GH=1 does the same)")
    return parser


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _report_stalled_startup(started: threading.Event) -> None:
    """Unless `started` is set within STARTUP_STACK_SECONDS, write the main thread's stack to
    stderr (most recent call first), once."""
    if started.wait(STARTUP_STACK_SECONDS):
        return
    frame = sys._current_frames().get(threading.main_thread().ident or -1)
    lines = [f"board startup still busy after {STARTUP_STACK_SECONDS:g} s; main thread, most recent call first:"]
    while frame is not None:
        lines.append(f'  File "{frame.f_code.co_filename}", line {frame.f_lineno}, in {frame.f_code.co_name}')
        frame = frame.f_back
    try:
        sys.stderr.write("\n".join(lines) + "\n")
        sys.stderr.flush()
    except (AttributeError, OSError, ValueError):  # no stderr (pythonw), or a closed one
        pass


def main(argv: list[str] | None = None) -> int:
    # read-only: never `git fetch` from inside gather_status
    os.environ["ROADMAP_NO_FETCH"] = "1"
    started = threading.Event()
    threading.Thread(target=_report_stalled_startup, args=(started,), name="startup-watch", daemon=True).start()
    try:
        args = build_parser().parse_args(argv)
        use_gh = not args.no_gh and not gs._env_off("ROADMAP_NO_GH")
        # the first tick is git-only so startup stays fast; the first background tick asks gh
        poller = Poller([Path(p).resolve() for p in args.state], Path.cwd(), use_gh=False)
        poller.tick()
        poller.use_gh = use_gh
        server = make_server(poller, args.port)
    except (rs.RoadmapError, gs.GitStateError, OSError, ValueError) as exc:
        started.set()
        _emit({"error": str(exc)})
        return 1
    port = server.server_address[1]
    stop = threading.Event()
    threading.Thread(target=poller.run, args=(stop,), name="poller", daemon=True).start()

    def on_signal(signum: int, frame: Any) -> None:
        stop.set()
        # shutdown() blocks until serve_forever returns, so never call it on the serving thread
        threading.Thread(target=server.shutdown, daemon=True).start()

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), on_signal)
    # only now: whoever reads the startup line may send the stop signal at once, and before the
    # handlers are set its default action ends the board (exit -15; 0xC000013A on Windows)
    started.set()
    _emit({
        "url": f"http://127.0.0.1:{port}/", "port": port, "pid": os.getpid(),
        "roadmaps": [view["slug"] for view in poller.payload["roadmaps"]],
    })
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
